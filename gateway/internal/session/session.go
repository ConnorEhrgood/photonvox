package session

import (
	"context"
	"errors"
	"io"
	"net/netip"
	"slices"
	"strconv"
	"sync"
	"sync/atomic"
	"time"

	"github.com/coder/websocket"

	"github.com/ConnorEhrgood/photonvox/gateway/internal/devauth"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/limits"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/logx"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/protocol"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/registry"
)

// Errors a Request may end with.
var (
	ErrNoAck  = errors.New("session: the device did not ack in time")
	ErrClosed = errors.New("session: the session closed")
)

var (
	errTooLarge = errors.New("session: a frame over 64 KiB")
	errNotText  = errors.New("session: a binary frame")
)

// featureOf is the feature a message type needs announced; core messages need none.
var featureOf = map[string]string{"reoffer": protocol.FeatureHold, "dtmf": protocol.FeatureDTMF, "transfer": protocol.FeatureTransfer,
	"park": protocol.FeaturePark, "pickup": protocol.FeaturePark, "presence_watch": protocol.FeaturePresence,
	"presence_unwatch": protocol.FeaturePresence}

// Session is one socket: before connect, a challenge; after it, a device's session.
type Session struct {
	hub  *Hub
	conn *websocket.Conn
	ip   netip.Addr

	// Set once at connect, before the session is registered; read-only afterwards.
	id, device, domain, user, org, phoneSystem, platform string

	ctx       context.Context // ends when the session starts to close
	cancel    context.CancelFunc
	closeOnce sync.Once
	done      chan struct{} // closed when the socket is closed
	final     atomic.Bool   // signed_out or going_away has gone out

	seq      atomic.Uint64
	lastRead atomic.Int64 // wall clock, unix ns
	bucket   limits.Bucket
	inbox    chan inbound // the device's requests, for the worker
	urgent   chan inbound // emergency calls' requests, for the urgent worker (urgentLane)

	// urgentCalls: the calls whose requests go to the urgent lane, the newest last (at most RememberedUrgent). The read loop's alone.
	urgentCalls []string

	attached bool // the engine was told of this session (Attach); read and written under the device's Hub.orderOf lock

	mu      sync.Mutex
	pending map[string]chan protocol.Ack
	acks    map[string]*protocol.Ack // nil while the first copy is being handled
	order   []string
	line    protocol.Line
	readied bool // ready went out: a changed line is sent from now on, and only recorded before
	revoked string
}

// inbound is a device's request waiting for the session's worker, with when it was read.
type inbound struct {
	m  protocol.Message
	at time.Time
}

func newSession(h *Hub, conn *websocket.Conn, ip netip.Addr) *Session {
	ctx, cancel := context.WithCancel(context.Background())
	s := &Session{hub: h, conn: conn, ip: ip, ctx: ctx, cancel: cancel, done: make(chan struct{}), inbox: make(chan inbound, InboxSize),
		urgent: make(chan inbound, UrgentInboxSize), pending: map[string]chan protocol.Ack{}, acks: map[string]*protocol.Ack{}}
	s.lastRead.Store(time.Now().UnixNano())
	return s
}

// ID is the session's id (ready.session).
func (s *Session) ID() string { return s.id }

// Device is the device's id.
func (s *Session) Device() string { return s.device }

// Domain is the device's phone system's FusionPBX domain.
func (s *Session) Domain() string { return s.domain }

// User is the device's line's user key.
func (s *Session) User() string { return s.user }

// Org is the device's organization (tenant id).
func (s *Session) Org() string { return s.org }

// PhoneSystem is the device's phone system id.
func (s *Session) PhoneSystem() string { return s.phoneSystem }

// Platform is the device's platform as the registry has it.
func (s *Session) Platform() string { return s.platform }

// Context ends when the session starts to close.
func (s *Session) Context() context.Context { return s.ctx }

// Line is the line the device was last sent.
func (s *Session) Line() protocol.Line {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.line
}

// Revoked says the device was signed out while an emergency call kept its session open (D15): new calls are refused.
func (s *Session) Revoked() bool { return s.RevokedReason() != "" }

// RevokedReason is why the device was signed out (signed_out or removed), or "".
func (s *Session) RevokedReason() string {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.revoked
}

func (s *Session) markRevoked(reason string) bool {
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.revoked != "" {
		return false
	}
	s.revoked = reason
	return true
}

func (s *Session) bind(v registry.View) {
	s.device, s.domain, s.user, s.org, s.phoneSystem, s.platform = v.Device.ID, v.Domain, v.Line.User, v.TenantID, v.PhoneSystemID, v.Device.Platform
}

// close starts the close handshake with code; the first close or drop wins.
func (s *Session) close(code websocket.StatusCode, reason string) {
	s.closeOnce.Do(func() {
		s.cancel()
		go func() {
			s.conn.Close(code, reason)
			close(s.done)
		}()
	})
}

// drop closes the socket without a handshake (a dead link).
func (s *Session) drop() {
	s.closeOnce.Do(func() {
		s.cancel()
		go func() {
			s.conn.CloseNow()
			close(s.done)
		}()
	})
}

// run is the socket's life: hello, connect, ready, then messages until it closes.
func (s *Session) run() {
	h := s.hub
	defer func() {
		s.drop()
		<-s.done
	}()
	ch, err := devauth.NewChallenge(h.random, h.now())
	if err != nil {
		h.log.Error("no nonce", "event", "nonce_failed", "err", err)
		return
	}
	hello := protocol.Hello{Protocol: 1, Nonce: ch.Nonce(), ServerTime: protocol.Timestamp(h.now()), ExpiresInS: int(devauth.NonceTTL / time.Second),
		Features: h.Features()}
	if s.send(hello) != nil {
		return
	}
	timer := time.AfterFunc(h.t.Connect, func() { s.close(protocol.CloseNoConnect, "no connect") })
	frame, err := s.read()
	if !timer.Stop() {
		return // closing with 4408
	}
	if err != nil {
		s.readFailed(err)
		return
	}
	m, derr := protocol.Decode(frame, protocol.ToGateway)
	c, isConnect := m.Body.(protocol.Connect)
	if derr != nil || !isConnect {
		h.authFailed(s, "", h.now())
		return
	}
	v, ok := h.connect(s, c, ch)
	if !ok {
		return
	}
	s.ready(v, m.ID, c.Resume)
}

// ready answers connect and serves the session until it closes.
func (s *Session) ready(v registry.View, connectID string, resume []string) {
	h := s.hub
	now := h.now()
	ice, err := h.ice(now)
	if err == nil {
		s.id, err = h.randomID(16)
	}
	if err != nil {
		h.log.Error("no session", "event", "ready_failed", "device", logx.Device(s.device), "err", err)
		return
	}
	s.mu.Lock()
	s.line = h.lineOf(v, now) // the line as connect found it; until ready is out, a newer one is only recorded (updateLine)
	s.mu.Unlock()
	h.register(s)
	// connect looked the device up before register, so a push that swapped the registry in between listed the domain's sessions without
	// this one, and its Changed never reached it. Every later push finds the session: look once more now (revoke.go). A device signed out
	// meanwhile gets signed_out and 4410 in place of ready; one whose emergency call is kept (D15) gets ready, revoked.
	h.recheck(s)
	if s.ctx.Err() == nil {
		s.serve(ice, connectID, resume)
	}
	h.detach(s)
}

// serve sends ready, hands the session to the engine and reads the device's frames until the socket closes.
func (s *Session) serve(ice protocol.ICEConfig, connectID string, resume []string) {
	h := s.hub
	line := s.Line()
	calls := h.engine.Calls(s.device)
	if calls == nil {
		calls = []protocol.ResumedCall{}
	}
	ready := protocol.Ready{Session: s.id, Line: line, Features: h.Features(), ICE: ice, Calls: calls,
		Limits: protocol.Limits{Calls: protocol.MaxCalls, MessageBytes: protocol.MaxFrameBytes}}
	s.ack(connectID, ready, nil)
	s.mu.Lock()
	s.readied = true
	latest := s.line
	s.mu.Unlock()
	if latest != line {
		s.send(latest) // a change recorded while ready was being written
	}
	h.attach(s, resume)
	go s.worker(s.inbox)
	go s.worker(s.urgent)
	go s.pinger()
	h.log.Info("connected", "event", "connected", "device", logx.Device(s.device), "org_id", s.org, "request_id", s.id,
		"platform", s.platform, "line_state", line.State, "resumed", len(resume))
	s.readLoop()
}

// read reads one frame: text, at most MaxFrameBytes (it stops reading one byte past that).
func (s *Session) read() ([]byte, error) {
	typ, r, err := s.conn.Reader(context.Background())
	if err != nil {
		return nil, err
	}
	b, err := io.ReadAll(io.LimitReader(r, protocol.MaxFrameBytes+1))
	switch {
	case err != nil:
		return nil, err
	case len(b) > protocol.MaxFrameBytes:
		return nil, errTooLarge
	case typ != websocket.MessageText:
		return nil, errNotText
	}
	return b, nil
}

func (s *Session) readFailed(err error) {
	switch {
	case errors.Is(err, errTooLarge):
		s.close(protocol.CloseTooLarge, "message too large")
	case errors.Is(err, errNotText):
		s.close(protocol.CloseBadMessage, "text frames only")
	}
	// anything else: the socket is gone
}

// readLoop reads the device's frames: acks are matched at once, everything else is limited, deduplicated and queued for a worker: the
// urgent worker for an emergency call's requests (urgentLane), the worker for every other.
func (s *Session) readLoop() {
	h := s.hub
	rate := limits.PerSecond(MessagesPerSec, MessageBurst)
	for {
		frame, err := s.read()
		if err != nil {
			s.readFailed(err)
			return
		}
		s.lastRead.Store(time.Now().UnixNano())
		if !rate.Take(&s.bucket, h.now()) {
			h.counters.RateLimited.Add(h.now())
			h.log.Warn("too many messages", "event", "rate_limited", "device", logx.Device(s.device))
			s.close(protocol.CloseTooMany, "too many messages")
			return
		}
		m, err := protocol.Decode(frame, protocol.ToGateway)
		if err != nil {
			fe := &protocol.FieldError{}
			errors.As(err, &fe)
			if len(fe.Field) > 100 { // a key the device made up is named in the field: keep the line short
				fe.Field = fe.Field[:100]
			}
			h.log.Info("bad message", "event", "bad_message", "device", logx.Device(s.device), "field", fe.Field, "why", fe.Reason)
			s.close(protocol.CloseBadMessage, "bad message")
			return
		}
		if a, ok := m.Body.(protocol.Ack); ok {
			s.acked(a)
			continue
		}
		if a, dup := s.duplicate(m.ID); dup {
			if a != nil {
				s.send(*a)
			}
			continue
		}
		lane := s.inbox
		if s.urgentLane(m) {
			lane = s.urgent
		}
		select {
		case lane <- inbound{m: m, at: h.now()}:
		default:
			h.counters.RateLimited.Add(h.now())
			s.close(protocol.CloseTooMany, "too many messages")
			return
		}
	}
}

// urgentLane says whether m goes to the urgent lane (docs/A1-PLAN.md P6c): a request of an emergency call is never queued behind the
// device's other requests, which the worker handles one at a time and some of which wait on FreeSWITCH or vox-agent for seconds (a
// transfer's result, a park's look at the lot, a re-INVITE, a cold presence watch). The engine says which calls are emergency calls
// (Engine.Urgent: a call to a number FreeSWITCH's emergency route takes, or a request naming one it holds); every later request naming a
// call that went to the urgent lane goes there too, so one call's requests are still handled in the order the device sent them, on one
// lane. An ice request goes there too: it waits on nothing and changes nothing, and a device may ask for fresh servers before it places a
// call (the browser client does when its servers are older than 90% of their TTL). Every other request keeps the one order of the worker.
func (s *Session) urgentLane(m protocol.Message) bool {
	if _, ice := m.Body.(protocol.ICERequest); ice {
		return true
	}
	id := protocol.CallOf(m.Body)
	if id == "" {
		return false
	}
	if slices.Contains(s.urgentCalls, id) {
		return true
	}
	if !s.hub.engine.Urgent(s, m) {
		return false
	}
	s.urgentCalls = append(s.urgentCalls, id)
	if len(s.urgentCalls) > RememberedUrgent {
		s.urgentCalls = s.urgentCalls[1:]
	}
	return true
}

// worker handles one lane's requests one at a time, in order.
func (s *Session) worker(lane chan inbound) {
	for {
		select {
		case <-s.ctx.Done():
			return
		case in := <-lane:
			s.handle(in)
		}
	}
}

// handle answers one request. The device's state is checked first, every time, so a revocation applies to an open session at once.
func (s *Session) handle(in inbound) {
	h := s.hub
	m, now := in.m, h.now()
	if v, st := h.store.Lookup(s.device, now); st != registry.Active || v.Domain != s.domain {
		h.revoke(s, reasonFor(st))
		if s.ctx.Err() != nil {
			return
		}
	}
	ctx := context.WithValue(s.ctx, queuedKey{}, max(now.Sub(in.at), 0))
	result, perr := s.answer(ctx, m, now)
	s.ack(m.ID, result, perr)
}

type queuedKey struct{}

// Queued is how long the request Engine.Handle was given ctx for waited for its lane's worker, behind the device's earlier requests (a
// hold's re-INVITE may take FreeSWITCH seconds); 0 for any other context. The device's wait for that request's ack started when it was
// sent, so park and transfer count it against the time they may take (docs/A1-PLAN.md §10.6).
func Queued(ctx context.Context) time.Duration {
	d, _ := ctx.Value(queuedKey{}).(time.Duration)
	return d
}

func (s *Session) answer(ctx context.Context, m protocol.Message, now time.Time) (protocol.AckResult, *protocol.Error) {
	h := s.hub
	switch m.Body.(type) {
	case protocol.ICERequest:
		ice, err := h.ice(now)
		if err != nil {
			return nil, &protocol.Error{Code: protocol.ErrInternal, Detail: "No ICE servers could be made."}
		}
		return ice, nil
	case protocol.Connect:
		return nil, &protocol.Error{Code: protocol.ErrBadRequest, Detail: "This session is already connected."}
	}
	if f := featureOf[m.Type]; f != "" && !slices.Contains(h.cfg.Features, f) {
		return nil, &protocol.Error{Code: protocol.ErrNotSupported, Detail: "This gateway does not offer that yet."}
	}
	return h.engine.Handle(ctx, s, m)
}

// pinger sends ping every Timings.Ping, drops a link silent for Timings.Idle, and checks the device against the registry again: it signs
// out a device the registry no longer holds active, and sends the line when it changed (the registry went stale, the engine lost the line).
func (s *Session) pinger() {
	h := s.hub
	t := time.NewTicker(h.t.Ping)
	defer t.Stop()
	for {
		select {
		case <-s.ctx.Done():
			return
		case <-t.C:
		}
		if time.Since(time.Unix(0, s.lastRead.Load())) > h.t.Idle {
			h.log.Info("link lost", "event", "link_lost", "device", logx.Device(s.device))
			s.drop()
			return
		}
		s.send(protocol.Ping{})
		h.recheck(s) // a revocation whose Changed missed this session is caught here, within one ping
	}
}

// updateLine sends l if it differs from the line the device has. Before ready is out it only records l: ready carries the newest line, and
// a line frame never goes out ahead of it.
func (s *Session) updateLine(l protocol.Line) {
	s.mu.Lock()
	send := l != s.line && s.readied
	s.line = l
	s.mu.Unlock()
	if send {
		s.send(l)
	}
}

func (s *Session) nextID() string { return "g-" + strconv.FormatUint(s.seq.Add(1), 10) }

// Send sends the device a message it acks; it does not wait for the ack.
func (s *Session) Send(body protocol.Body) error { return s.send(body) }

func (s *Session) send(body protocol.Body) error { return s.write(s.nextID(), body) }

func (s *Session) write(id string, body protocol.Body) error {
	frame, err := protocol.Encode(protocol.Message{ID: id, TS: protocol.Timestamp(s.hub.now()), Body: body}, protocol.ToDevice)
	if err != nil {
		s.hub.log.Error("a message the device would refuse", "event", "encode_failed", "type", body.MessageType(), "err", err)
		return err
	}
	ctx, cancel := context.WithTimeout(context.Background(), s.hub.t.Write)
	defer cancel()
	return s.conn.Write(ctx, websocket.MessageText, frame)
}

// sendOnce sends the session's last message (signed_out or going_away), once; it reports whether this call sent it.
func (s *Session) sendOnce(body protocol.Body) bool {
	if !s.final.CompareAndSwap(false, true) {
		return false
	}
	s.send(body)
	return true
}

// Request sends the device a message and waits for its ack (at most Timings.Ack).
func (s *Session) Request(ctx context.Context, body protocol.Body) (protocol.Ack, error) {
	id := s.nextID()
	ch := make(chan protocol.Ack, 1)
	s.mu.Lock()
	s.pending[id] = ch
	s.mu.Unlock()
	defer func() {
		s.mu.Lock()
		delete(s.pending, id)
		s.mu.Unlock()
	}()
	if err := s.write(id, body); err != nil {
		return protocol.Ack{}, err
	}
	t := time.NewTimer(s.hub.t.Ack)
	defer t.Stop()
	select {
	case a := <-ch:
		return a, nil
	case <-t.C:
		return protocol.Ack{}, ErrNoAck
	case <-ctx.Done():
		return protocol.Ack{}, ctx.Err()
	case <-s.ctx.Done():
		return protocol.Ack{}, ErrClosed
	}
}

// acked hands an ack to the Request waiting for it; an ack nobody waits for (a ping's) is dropped.
func (s *Session) acked(a protocol.Ack) {
	s.mu.Lock()
	ch := s.pending[a.Ack]
	s.mu.Unlock()
	if ch != nil {
		select {
		case ch <- a:
		default:
		}
	}
}

// duplicate says whether the device sent id before in this session, with the ack to send again (nil while the first copy is being
// handled). A new id is recorded; the oldest of RememberedAcks is forgotten.
func (s *Session) duplicate(id string) (*protocol.Ack, bool) {
	s.mu.Lock()
	defer s.mu.Unlock()
	if a, ok := s.acks[id]; ok {
		return a, true
	}
	s.acks[id] = nil
	s.order = append(s.order, id)
	if len(s.order) > RememberedAcks {
		delete(s.acks, s.order[0])
		s.order = s.order[1:]
	}
	return nil, false
}

// ack answers message id and keeps the answer for a resent id.
func (s *Session) ack(id string, result protocol.AckResult, perr *protocol.Error) {
	a := protocol.Ack{Ack: id, OK: perr == nil, Error: perr}
	if perr == nil {
		a.Result = result
		if result == nil {
			a.Result = protocol.Empty{}
		}
	}
	s.mu.Lock()
	if _, ok := s.acks[id]; ok {
		s.acks[id] = &a
	}
	s.mu.Unlock()
	s.send(a)
}
