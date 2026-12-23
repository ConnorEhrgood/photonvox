// Package session is vox-gateway's device hub (docs/A1-PLAN.md §10.4; contract/calling/v1): the wss:// endpoint at /v1/device, the checks
// before an upgrade, the connect proof, one session per device (a newer one replaces the older with 4409 and takes over the calls its
// resume lists), revocation that reaches open sessions at once (revoke.go), keepalives, message limits and the drain.
//
// The SIP side is an Engine (P6); until then NoEngine refuses every call message.
package session

import (
	"context"
	"crypto/rand"
	"encoding/base64"
	"hash/fnv"
	"io"
	"log/slog"
	"math/big"
	"net/http"
	"net/netip"
	"slices"
	"strings"
	"sync"
	"sync/atomic"
	"time"

	"github.com/coder/websocket"

	"github.com/ConnorEhrgood/photonvox/gateway/internal/devauth"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/limits"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/logx"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/protocol"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/registry"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/status"
)

// Limits before and after the upgrade (§10.4).
const (
	SocketsPerIP     = 20  // sockets open at once per address (IPv6 by /64)
	UpgradesPerIP    = 30  // upgrades a minute per address
	FailedConnects   = 10  // failed connects in FailedWindow, then blocked for FailedWindow
	MessagesPerSec   = 20  // messages a second per session
	MessageBurst     = 40  // with bursts of
	InboxSize        = 64  // requests waiting for the session's worker; more closes 4429
	UrgentInboxSize  = 16  // emergency calls' requests waiting for the urgent worker (Session.urgentLane); more closes 4429
	RememberedUrgent = 32  // calls the urgent lane remembers (a device holds at most 16 calls)
	RememberedAcks   = 128 // message ids whose ack is kept, so a resent id gets the same ack (ids are idempotent per session)
	RetryAfterMinMS  = 2000
	RetryAfterSpanMS = 3000
)

// An address that a device has proven itself from (December audit, VOX-B-12): an office shares one address, so before this the 21st app
// there, or one broken app that kept failing, cut off everyone behind it, 911 included. Such an address gets room for a large office, and is
// never blocked for failed connects: a wrong signature opens nothing, and the upgrade rate still bounds the work. It stays known while a
// device there is connected and for KnownFor after.
const (
	KnownSocketsPerIP  = 200
	KnownUpgradesPerIP = 300
	KnownFor           = 24 * time.Hour
)

// Connections to the public port that have not upgraded yet, held at most this many per address (IPv6 by /64) and in all: cmd/vox-gateway
// wraps its listener in limits.Listener, which closes more at accept, before their TLS handshake (P12 review, 2026-12-12: before, nothing
// capped them until ReadHeaderTimeout closed each). An upgraded socket counts under SocketsPerIP and Config.MaxSessions instead.
const (
	PendingPerIP = 20
	PendingTotal = 1000
)

// FailedWindow is the failed-connect window and block (§10.4: 10 failed connects in 15 minutes, then 4429 for 15 minutes). A device id that
// keeps failing from one address counts once in the window: one broken app is one failure, not ten.
const FailedWindow = 15 * time.Minute

// Config is the hub's settings.
type Config struct {
	Names       []string // the connect hosts (config.PublicNames)
	Origins     []string // browser origins allowed (exact, lower case); a socket without Origin is a native app and allowed
	MaxSessions int      // sockets open at once, all addresses together
	Features    []string // announced in hello and ready; a device uses a feature's messages only when announced
	Timings     Timings
}

// Timings are the protocol's clocks; tests shorten them.
type Timings struct {
	Connect   time.Duration // no connect after hello: 4408 (10 s)
	Ping      time.Duration // the gateway's ping (25 s)
	Idle      time.Duration // no frame from the device for this long: the link is dead (60 s)
	Write     time.Duration // one frame's write (10 s)
	Ack       time.Duration // the device's ack of a request (10 s)
	DrainPoll time.Duration // how often a drain looks for sessions whose calls have ended (1 s)
}

func (t Timings) withDefaults() Timings {
	def := func(d *time.Duration, v time.Duration) {
		if *d == 0 {
			*d = v
		}
	}
	def(&t.Connect, 10*time.Second)
	def(&t.Ping, 25*time.Second)
	def(&t.Idle, 60*time.Second)
	def(&t.Write, 10*time.Second)
	def(&t.Ack, 10*time.Second)
	def(&t.DrainPoll, time.Second)
	return t
}

// Deps is what the hub works with.
type Deps struct {
	Store    *registry.Store
	Engine   Engine
	ICE      func(time.Time) (protocol.ICEConfig, error) // fresh STUN/TURN servers (turn.Minter.ICE)
	Log      *slog.Logger
	Counters *status.Counters
	Now      func() time.Time
	Random   io.Reader // crypto/rand.Reader
}

// Hub holds every device session.
type Hub struct {
	cfg      Config
	t        Timings
	store    *registry.Store
	engine   Engine
	ice      func(time.Time) (protocol.ICEConfig, error)
	log      *slog.Logger
	counters *status.Counters
	now      func() time.Time
	random   io.Reader
	patterns []string
	ipOf     func(*http.Request) netip.Addr

	ipSockets *limits.Counter
	upgrades  *limits.Buckets
	known     *limits.Recent  // addresses a device has proven itself from
	knownUps  *limits.Buckets // their upgrades
	failed    *limits.Blocker
	failedBy  *limits.Recent // address and device id of each failed connect counted
	total     atomic.Int64
	draining  atomic.Bool

	mu       sync.Mutex
	sessions map[string]*Session   // connected sessions, by device
	sockets  map[*Session]struct{} // every socket, connected or not
	seen     map[string]time.Time  // when each device not connected now was last connected (its session's end, or its connect)

	// order serializes what the engine is told of one device (Attach, Detach, Revoke), striped by device id: see orderOf.
	order [64]sync.Mutex
}

// NewHub makes a hub.
func NewHub(cfg Config, d Deps) *Hub {
	h := &Hub{
		cfg: cfg, t: cfg.Timings.withDefaults(), store: d.Store, engine: d.Engine, ice: d.ICE, log: d.Log, counters: d.Counters, now: d.Now,
		random: d.Random, ipOf: remoteAddr,
		ipSockets: limits.NewCounter(SocketsPerIP), upgrades: limits.NewBuckets(limits.Every(UpgradesPerIP, time.Minute)),
		known: limits.NewRecent(KnownFor), knownUps: limits.NewBuckets(limits.Every(KnownUpgradesPerIP, time.Minute)),
		failed: limits.NewBlocker(FailedConnects, FailedWindow, FailedWindow), failedBy: limits.NewRecent(FailedWindow),
		sessions: map[string]*Session{}, sockets: map[*Session]struct{}{}, seen: map[string]time.Time{},
	}
	for _, o := range cfg.Origins {
		// coder/websocket matches its patterns with path.Match after the hub's own exact check: escape what Match would read.
		h.patterns = append(h.patterns, strings.NewReplacer(`\`, `\\`, `*`, `\*`, `?`, `\?`, `[`, `\[`, `]`, `\]`).Replace(o))
	}
	return h
}

func remoteAddr(r *http.Request) netip.Addr {
	ap, _ := netip.ParseAddrPort(r.RemoteAddr) // net/http always sets ip:port
	return ap.Addr()
}

// offers says whether the client offered subprotocol p (Sec-WebSocket-Protocol is a comma-separated list, maybe in several headers).
func offers(h http.Header, p string) bool {
	for _, v := range h.Values("Sec-WebSocket-Protocol") {
		for _, t := range strings.Split(v, ",") {
			if strings.TrimSpace(t) == p {
				return true
			}
		}
	}
	return false
}

// ServeHTTP is /v1/device. Before the upgrade: the drain (503), the subprotocol (400) and the Origin (403). After it, so a device can
// read the close code: a blocked address, the upgrade rate, the sockets per address (more of both for an address a device has proven itself
// from, which is never blocked) and the sockets overall (4429).
func (h *Hub) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	if h.draining.Load() {
		http.Error(w, "The gateway is restarting.", http.StatusServiceUnavailable)
		return
	}
	if !offers(r.Header, protocol.Subprotocol) {
		http.Error(w, "The photonvox.calling.v1 subprotocol is required.", http.StatusBadRequest)
		return
	}
	if o := r.Header.Get("Origin"); o != "" && !slices.Contains(h.cfg.Origins, strings.ToLower(o)) {
		http.Error(w, "This origin may not open a session.", http.StatusForbidden)
		return
	}
	ip := h.ipOf(r)
	conn, err := websocket.Accept(w, r, &websocket.AcceptOptions{Subprotocols: []string{protocol.Subprotocol}, OriginPatterns: h.patterns})
	if err != nil {
		return // Accept has answered
	}
	conn.SetReadLimit(-1) // the session reads at most MaxFrameBytes + 1 of a frame itself, so it can close with 4413
	key, now := limits.IPKey(ip), h.now()
	known, upgrades, sockets := h.known.Has(key, now), h.upgrades, SocketsPerIP
	if known {
		upgrades, sockets = h.knownUps, KnownSocketsPerIP
	}
	switch {
	case !known && h.failed.Blocked(key, now):
		h.tooMany(conn, ip, "blocked after failed connects")
		return
	case !upgrades.Allow(key, now):
		h.tooMany(conn, ip, "too many upgrades")
		return
	case !h.ipSockets.AcquireUpTo(key, sockets):
		h.tooMany(conn, ip, "too many sockets from one address")
		return
	}
	defer h.ipSockets.Release(key)
	if h.total.Add(1) > int64(h.cfg.MaxSessions) {
		h.total.Add(-1)
		h.tooMany(conn, ip, "too many sockets")
		return
	}
	defer h.total.Add(-1)
	s := newSession(h, conn, ip)
	h.mu.Lock()
	h.sockets[s] = struct{}{}
	h.mu.Unlock()
	defer func() {
		h.mu.Lock()
		delete(h.sockets, s)
		h.mu.Unlock()
	}()
	s.run()
}

func (h *Hub) tooMany(conn *websocket.Conn, ip netip.Addr, why string) {
	h.counters.RateLimited.Add(h.now())
	h.log.Warn("socket refused", "event", "socket_refused", "why", why, "ip", ip.String())
	conn.Close(protocol.CloseTooMany, "too many")
}

// connect proves the device's key (§10.4 step 3). A valid signature by an active device's key binds the session to it; by a tombstone's
// key, it gets signed_out and 4410; anything else is 4401, the same for every failure, and counts towards the address's block (authFailed).
func (h *Hub) connect(s *Session, c protocol.Connect, ch *devauth.Challenge) (registry.View, bool) {
	now := h.now()
	nonce, fresh := ch.Take(now)
	v, st := h.store.Lookup(c.DeviceID, now)
	ok := false
	if fresh && st != registry.Unknown {
		pub, err := devauth.ParseSPKI(v.Device.PublicKey)
		ok = err == nil && devauth.VerifyConnect(pub, c.DeviceID, nonce, c.Sig, h.cfg.Names)
	}
	switch {
	case !ok:
		h.authFailed(s, c.DeviceID, now)
		return v, false
	case st == registry.SignedOut:
		s.device = c.DeviceID
		h.log.Info("connect by a signed-out device", "event", "connect_signed_out", "device", logx.Device(c.DeviceID), "domain", v.Domain)
		s.markRevoked("signed_out")
		h.signOut(s)
		return v, false
	case h.draining.Load():
		h.goAway(s)
		return v, false
	}
	h.known.Mark(limits.IPKey(s.ip), now)
	s.bind(v)
	return v, true
}

// authFailed closes s with 4401 and counts the failure against its address: each device id once in FailedWindow, and a frame that names none
// (device "") every time. An address a device has proven itself from is not blocked, only named in the log and counted.
func (h *Hub) authFailed(s *Session, device string, now time.Time) {
	h.counters.AuthFailures.Add(now)
	key := limits.IPKey(s.ip)
	if (h.failedBy.Mark(key+" "+device, now) || device == "") && h.failed.Fail(key, now) {
		if h.known.Has(key, now) {
			h.log.Warn("many failed connects from an address with working devices; it is not blocked", "event", "address_failing", "ip", s.ip.String())
		} else {
			h.counters.BlockedIPs.Add(now)
			h.log.Warn("address blocked", "event", "address_blocked", "ip", s.ip.String(), "minutes", int(FailedWindow/time.Minute))
		}
	}
	h.log.Info("connect refused", "event", "connect_refused", "ip", s.ip.String())
	s.close(protocol.CloseUnauthorized, "not authorized")
}

// orderOf is the lock that orders the engine's Attach, Detach and Revoke for a device, so the engine hears of its sessions in the order
// the hub changed them: an Attach is made only for the device's current, open session, and a Detach only after its Attach. Lock order:
// orderOf, then h.mu.
func (h *Hub) orderOf(device string) *sync.Mutex {
	f := fnv.New32a()
	f.Write([]byte(device))
	return &h.order[f.Sum32()%uint32(len(h.order))]
}

// attach hands s to the engine, unless a newer session replaced it or it closed after it was registered: the engine's last Attach for a
// device is always its current session.
func (h *Hub) attach(s *Session, resume []string) {
	mu := h.orderOf(s.device)
	mu.Lock()
	defer mu.Unlock()
	if s.ctx.Err() != nil || h.Session(s.device) != s {
		return
	}
	s.attached = true
	h.engine.Attach(s, resume)
}

// detach forgets s when it ends, if it is still its device's session, and tells the engine if the engine attached it.
func (h *Hub) detach(s *Session) {
	mu := h.orderOf(s.device)
	mu.Lock()
	defer mu.Unlock()
	h.known.Mark(limits.IPKey(s.ip), h.now())
	if !h.unregister(s) {
		return
	}
	if s.attached {
		h.engine.Detach(s.device)
	}
	h.log.Info("disconnected", "event", "disconnected", "device", logx.Device(s.device), "request_id", s.id)
}

// register makes s its device's session; a session it replaces is closed with 4409.
func (h *Hub) register(s *Session) {
	h.mu.Lock()
	old := h.sessions[s.device]
	h.sessions[s.device] = s
	h.seen[s.device] = h.now()
	h.mu.Unlock()
	if old != nil {
		h.log.Info("session replaced", "event", "session_replaced", "device", logx.Device(s.device))
		old.close(protocol.CloseReplaced, "replaced by a newer session")
	}
}

// unregister forgets s if it is still its device's session, and says whether it was. The device was last seen now.
func (h *Hub) unregister(s *Session) bool {
	h.mu.Lock()
	defer h.mu.Unlock()
	if h.sessions[s.device] != s {
		return false
	}
	delete(h.sessions, s.device)
	h.seen[s.device] = h.now()
	return true
}

// Session is a device's current session, or nil.
func (h *Hub) Session(device string) *Session {
	h.mu.Lock()
	defer h.mu.Unlock()
	return h.sessions[device]
}

func (h *Hub) connected() []*Session {
	h.mu.Lock()
	defer h.mu.Unlock()
	out := make([]*Session, 0, len(h.sessions))
	for _, s := range h.sessions {
		out = append(out, s)
	}
	return out
}

// LineChanged is the engine's word that a device's line may read differently now (its registration was refused or taken, the link to
// FreeSWITCH came or went): its session is checked again at once, and sent its line if the line changed, rather than at the next ping.
// The engine calls it holding none of its own locks.
func (h *Hub) LineChanged(device string) {
	if s := h.Session(device); s != nil {
		h.recheck(s)
	}
}

// Sessions is the number of connected sessions (status sessions).
func (h *Hub) Sessions() int {
	h.mu.Lock()
	defer h.mu.Unlock()
	return len(h.sessions)
}

// Seen is when each device the registry still knows was last connected (GET /v1/devices/seen): now while it is connected, else when its
// last session ended. A device connected without a break is never seen as idle (P3's sweep signs out browser devices unseen for 30 days).
func (h *Hub) Seen() map[string]string {
	now := h.now()
	h.mu.Lock()
	seen := make(map[string]time.Time, len(h.seen)+len(h.sessions))
	for d, t := range h.seen {
		seen[d] = t
	}
	for d := range h.sessions {
		seen[d] = now
	}
	h.mu.Unlock()
	out := map[string]string{}
	for d, t := range seen {
		if _, st := h.store.Lookup(d, now); st != registry.Unknown {
			out[d] = t.UTC().Format(registry.TimeLayout)
		} else {
			h.mu.Lock()
			delete(h.seen, d)
			h.mu.Unlock()
		}
	}
	return out
}

// Prune forgets refilled upgrade counts, ended blocks and addresses no longer known (the gateway calls it every minute), so memory follows
// recent addresses only. The addresses of the devices connected now stay known.
func (h *Hub) Prune() {
	now := h.now()
	for _, s := range h.connected() {
		h.known.Mark(limits.IPKey(s.ip), now)
	}
	h.known.Prune(now)
	h.upgrades.Prune(now)
	h.knownUps.Prune(now)
	h.failed.Prune(now)
	h.failedBy.Prune(now)
}

// Draining says the gateway is restarting: new sockets get 503, idle sessions going_away, and new calls but emergency calls draining.
func (h *Hub) Draining() bool { return h.draining.Load() }

// Features are the features announced.
func (h *Hub) Features() []string { return append([]string{}, h.cfg.Features...) }

// lineOf is a device's line as the device sees it: unavailable when the registry is stale, PhotonVox holds no credential for it, or the
// engine cannot serve it.
func (h *Hub) lineOf(v registry.View, now time.Time) protocol.Line {
	l := protocol.Line{User: v.Line.User, Extension: v.Line.Extension, Name: v.Line.Name, Ring: v.Line.Ring, State: "ready"}
	var reason string
	switch {
	case h.store.Stale(now):
		reason = "registry_stale"
	case v.Line.Credential.Empty():
		reason = "no_credential"
	default:
		reason = h.engine.LineReason(v.Domain, v.Line.User)
	}
	if reason != "" {
		l.State, l.Reason = "unavailable", reason
	}
	return l
}

// randomID is n random bytes in base64url (session ids).
func (h *Hub) randomID(n int) (string, error) {
	b := make([]byte, n)
	if _, err := io.ReadFull(h.random, b); err != nil {
		return "", err
	}
	return base64.RawURLEncoding.EncodeToString(b), nil
}

// retryAfter is going_away's wait: 2 to 5 s with jitter, so restarted devices do not all come back at once.
func retryAfter() int {
	n, _ := rand.Int(rand.Reader, big.NewInt(RetryAfterSpanMS+1))
	return RetryAfterMinMS + int(n.Int64())
}

// goAway tells a session the gateway is restarting: going_away, then 1012.
func (h *Hub) goAway(s *Session) {
	if s.sendOnce(protocol.GoingAway{RetryAfterMS: retryAfter()}) {
		s.close(protocol.CloseRestarting, "restarting")
	}
}

// Drain is the first half of a SIGTERM (§10.9): new sockets get 503; sessions without calls get going_away and 1012 now, the others as
// their calls end; when ctx ends (DRAIN_MAX), every session left gets going_away. It returns when no socket is left, or 5 s after that.
func (h *Hub) Drain(ctx context.Context) {
	h.draining.Store(true)
	h.log.Info("draining", "event", "drain_start", "sessions", h.Sessions())
	for {
		left := 0
		for _, s := range h.connected() {
			if len(h.engine.Calls(s.device)) == 0 {
				h.goAway(s)
			} else {
				left++
			}
		}
		if left == 0 {
			break
		}
		select {
		case <-ctx.Done():
			h.log.Warn("drain time is up", "event", "drain_timeout", "sessions", left)
			for _, s := range h.connected() {
				h.goAway(s)
			}
			h.wait(5 * time.Second)
			return
		case <-time.After(h.t.DrainPoll):
		}
	}
	h.wait(5 * time.Second)
}

// wait waits up to d for every socket to end.
func (h *Hub) wait(d time.Duration) {
	deadline := time.Now().Add(d)
	for {
		h.mu.Lock()
		n := len(h.sockets)
		h.mu.Unlock()
		if n == 0 || time.Now().After(deadline) {
			return
		}
		time.Sleep(10 * time.Millisecond)
	}
}
