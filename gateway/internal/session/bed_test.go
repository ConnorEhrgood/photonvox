package session

// The session tests' testbed: a registry store holding devices with real P-256 keys (pushed sealed, as vox-api does), the hub on an
// httptest server, a fake engine, a fake clock, and a device that speaks contract/calling/v1 with coder/websocket.

import (
	"bytes"
	"context"
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/sha256"
	"crypto/x509"
	"encoding/base64"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"net/netip"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/coder/websocket"

	"github.com/ConnorEhrgood/photonvox/gateway/internal/devauth"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/logx"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/protocol"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/registry"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/status"
)

const (
	instance   = "3f6b2c1e-8a94-4d57-b0e3-6c2d9f1a7e48"
	gwSecret   = "TESTONLY gateway secret for the session tests, protects nothing"
	domain     = "a1.vox.test"
	host       = "gw.vox.test:8443"
	canary     = "TESTONLYcanaryCredential-0042"
	turnCanary = "TESTONLYturnCredential"
)

// clock is a fake time that tests move by hand.
type clock struct{ ns atomic.Int64 }

func (c *clock) now() time.Time          { return time.Unix(0, c.ns.Load()) }
func (c *clock) advance(d time.Duration) { c.ns.Add(int64(d)) }
func newClock(t time.Time) *clock        { c := &clock{}; c.ns.Store(t.UnixNano()); return c }

type device struct {
	id, user, ext, name, ring, state string
	pub                              string // a public key to push in place of the device's own
	credential                       *string
	key                              *ecdsa.PrivateKey
	domain                           string
}

func (d *device) spki() string {
	if d.pub != "" {
		return d.pub
	}
	der, _ := x509.MarshalPKIXPublicKey(&d.key.PublicKey)
	return base64.RawURLEncoding.EncodeToString(der)
}

// sign is the device's connect proof (P1363, padded r and s).
func (d *device) sign(nonce, h string) string {
	digest := sha256.Sum256(devauth.ConnectString(d.id, nonce, h))
	r, s, err := ecdsa.Sign(rand.Reader, d.key, digest[:])
	if err != nil {
		panic(err)
	}
	return base64.RawURLEncoding.EncodeToString(append(r.FillBytes(make([]byte, 32)), s.FillBytes(make([]byte, 32))...))
}

var idSeq atomic.Int64

func newID() string {
	n := idSeq.Add(1)
	return fmt.Sprintf("%08x-0000-4000-8000-%012x", n, n)
}

// syncBuffer is a log sink the race detector accepts.
type syncBuffer struct {
	mu  sync.Mutex
	buf bytes.Buffer
}

func (b *syncBuffer) Write(p []byte) (int, error) {
	b.mu.Lock()
	defer b.mu.Unlock()
	return b.buf.Write(p)
}
func (b *syncBuffer) String() string { b.mu.Lock(); defer b.mu.Unlock(); return b.buf.String() }

type bed struct {
	t       *testing.T
	store   *registry.Store
	hub     *Hub
	engine  *fakeEngine
	clock   *clock
	srv     *httptest.Server
	url     string
	rev     int64
	devices []*device
	logs    *syncBuffer
	iceErr  atomic.Bool
	onICE   atomic.Pointer[func()] // runs inside the next ICE mint: between connect's lookup and the session's registration

	mu      sync.Mutex
	clients []*websocket.Conn
}

type option func(*Config)

// newBedWith runs the bed with another engine than the fake one.
func newBedWith(t *testing.T, e Engine) *bed { return makeBed(t, e, nil) }

// newBedWithRandom runs the bed with another random source (one that fails).
func newBedWithRandom(t *testing.T, r io.Reader) *bed { return makeBed(t, nil, r) }

func newBed(t *testing.T, opts ...option) *bed { return makeBed(t, nil, nil, opts...) }

func makeBed(t *testing.T, engine Engine, random io.Reader, opts ...option) *bed {
	t.Helper()
	store, err := registry.Load(registry.Config{Dir: t.TempDir(), InstanceID: instance, Secrets: []string{gwSecret}, MaxSilence: 168 * time.Hour})
	if err != nil {
		t.Fatal(err)
	}
	b := &bed{t: t, store: store, engine: newFakeEngine(), clock: newClock(time.Now()), logs: &syncBuffer{}}
	cfg := Config{Names: []string{"other.vox.test", host}, Origins: []string{"http://localhost:5183"}, MaxSessions: 5000,
		Timings: Timings{Connect: 2 * time.Second, Ping: time.Hour, Idle: time.Hour, Ack: 2 * time.Second, DrainPoll: 10 * time.Millisecond}}
	for _, o := range opts {
		o(&cfg)
	}
	if engine == nil {
		engine = b.engine
	}
	if random == nil {
		random = rand.Reader
	}
	b.hub = NewHub(cfg, Deps{Store: store, Engine: engine, Log: logx.New(b.logs, slog.LevelDebug), Counters: &status.Counters{},
		Now: b.clock.now, Random: random, ICE: func(now time.Time) (protocol.ICEConfig, error) {
			if f := b.onICE.Swap(nil); f != nil {
				(*f)()
			}
			if b.iceErr.Load() {
				return protocol.ICEConfig{}, errors.New("no entropy")
			}
			return protocol.ICEConfig{Servers: []protocol.ICEServer{{URLs: []string{"turn:10.10.0.60:3478"}, Username: "1:ab",
				Credential: turnCanary}}, TTLS: 14400}, nil
		}})
	b.engine.hub = b.hub
	b.hub.ipOf = func(r *http.Request) netip.Addr {
		if a := r.Header.Get("X-Test-Addr"); a != "" {
			return netip.MustParseAddr(a)
		}
		return remoteAddr(r)
	}
	b.srv = httptest.NewServer(b.hub)
	t.Cleanup(func() {
		b.mu.Lock()
		for _, c := range b.clients {
			c.CloseNow()
		}
		b.mu.Unlock()
		b.srv.CloseClientConnections()
		b.srv.Close()
		b.hub.wait(5 * time.Second)
	})
	b.url = "ws" + strings.TrimPrefix(b.srv.URL, "http") + "/v1/device"
	b.store.Contact(b.clock.now())
	return b
}

// add makes a device on a new user's line (or on user's, when given).
func (b *bed) add(user string) *device {
	key, _ := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	cred := canary
	d := &device{id: newID(), user: user, ext: fmt.Sprint(200 + len(b.devices)), name: "Ada Park", ring: "everywhere", state: "active",
		credential: &cred, key: key, domain: domain}
	for _, o := range b.devices {
		if o.user == user {
			d.ext, d.name, d.credential = o.ext, o.name, o.credential
		}
	}
	b.devices = append(b.devices, d)
	return d
}

// push seals the testbed's devices of dom as a snapshot and puts it, as vox-api would, then tells the hub as the admin API does.
func (b *bed) push(dom string) {
	b.t.Helper()
	b.put(dom)
	b.hub.Changed(dom)
}

// put is push without telling the hub (a push whose reconcile has not run yet).
func (b *bed) put(dom string) {
	b.t.Helper()
	b.rev++
	lines := []any{}
	devices := []any{}
	seen := map[string]bool{}
	for _, d := range b.devices {
		if d.domain != dom {
			continue
		}
		if d.state == "active" && !seen[d.user] {
			seen[d.user] = true
			var cred any
			if d.credential != nil {
				cred = *d.credential
			}
			lines = append(lines, map[string]any{"user": d.user, "extension": d.ext, "name": d.name, "ring": d.ring, "credential": cred})
		}
		dev := map[string]any{"id": d.id, "user": d.user, "platform": "browser", "public_key": d.spki(), "state": d.state}
		if d.state == "active" {
			dev["wake"] = "none"
		} else {
			dev["until"] = "2099-01-01T00:00:00.000Z"
		}
		devices = append(devices, dev)
	}
	snap, _ := json.Marshal(map[string]any{"schema": registry.Schema, "instance_id": instance, "phone_system_id": "8d2e4f60-1b3c-4a75-9e8d-0f6a2b4c1d93",
		"tenant_id": "0c4d2a9e-7b36-4f8a-a1d5-3e9b7c6f2d40", "domain": dom, "revision": b.rev, "issued_at": "2026-12-15T14:03:11.402Z",
		"status": "active", "lines": lines, "devices": devices})
	sealed, _ := registry.Seal(gwSecret, instance, dom, b.rev, snap, rand.Reader)
	body, _ := json.Marshal(map[string]any{"instance_id": instance, "revision": b.rev, "sealed": sealed})
	if a := b.store.Put(dom, body); a.Status != 200 {
		b.t.Fatalf("push: %+v", a)
	}
}

// refusedSocket dials and reads until the socket closes, for a socket refused after the upgrade (no hello).
func (b *bed) refusedSocket(header http.Header) websocket.StatusCode {
	b.t.Helper()
	conn, _, err := b.dial(header)
	if err != nil {
		b.t.Fatal(err)
	}
	c := &client{t: b.t, conn: conn}
	return c.closed()
}

// ---- the device ----

type client struct {
	t     *testing.T
	conn  *websocket.Conn
	hello protocol.Hello
	seq   int
}

func (b *bed) dial(header http.Header) (*websocket.Conn, *http.Response, error) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	conn, r, err := websocket.Dial(ctx, b.url, &websocket.DialOptions{Subprotocols: []string{protocol.Subprotocol}, HTTPHeader: header})
	if conn != nil {
		b.mu.Lock()
		b.clients = append(b.clients, conn)
		b.mu.Unlock()
	}
	return conn, r, err
}

// open dials and reads hello.
func (b *bed) open(header http.Header) *client {
	b.t.Helper()
	conn, _, err := b.dial(header)
	if err != nil {
		b.t.Fatal(err)
	}
	conn.SetReadLimit(-1)
	c := &client{t: b.t, conn: conn}
	m := c.recv()
	hello, ok := m.Body.(protocol.Hello)
	if !ok {
		b.t.Fatalf("first frame %s", m.Type)
	}
	c.hello = hello
	return c
}

// connect opens a socket and connects d, returning ready.
func (b *bed) connect(d *device, resume ...string) (*client, protocol.Ready) {
	b.t.Helper()
	c := b.open(nil)
	id := c.send(protocol.Connect{DeviceID: d.id, Sig: d.sign(c.hello.Nonce, host), Platform: "browser", AppVersion: "0.1.0", Resume: resume})
	a := c.ackFor(id)
	ready, ok := a.Result.(protocol.Ready)
	if !a.OK || !ok {
		b.t.Fatalf("connect: %+v", a)
	}
	return c, ready
}

func (c *client) send(body protocol.Body) string {
	c.t.Helper()
	c.seq++
	id := fmt.Sprint("m-", c.seq)
	c.sendID(id, body)
	return id
}

func (c *client) sendID(id string, body protocol.Body) {
	c.t.Helper()
	frame, err := protocol.Encode(protocol.Message{ID: id, TS: protocol.Timestamp(time.Now()), Body: body}, protocol.ToGateway)
	if err != nil {
		c.t.Fatal(err)
	}
	c.raw(frame)
}

func (c *client) raw(frame []byte) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	c.conn.Write(ctx, websocket.MessageText, frame)
}

// recv reads the next frame, which must be one the contract lets a device accept.
func (c *client) recv() protocol.Message {
	c.t.Helper()
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	_, frame, err := c.conn.Read(ctx)
	if err != nil {
		c.t.Fatalf("read: %v", err)
	}
	m, err := protocol.Decode(frame, protocol.ToDevice)
	if err != nil {
		c.t.Fatalf("the gateway sent a frame a device refuses: %v\n%s", err, frame)
	}
	if strings.Contains(string(frame), canary) {
		c.t.Fatalf("a frame holds the SIP credential: %s", frame)
	}
	return m
}

// ackFor reads until the ack of id, skipping pings and lines.
func (c *client) ackFor(id string) protocol.Ack {
	c.t.Helper()
	for {
		m := c.recv()
		if a, ok := m.Body.(protocol.Ack); ok && a.Ack == id {
			return a
		}
	}
}

// next reads until a frame of type typ.
func (c *client) next(typ string) protocol.Message {
	c.t.Helper()
	for {
		if m := c.recv(); m.Type == typ {
			return m
		}
	}
}

// closed reads until the socket closes and returns its close code.
func (c *client) closed() websocket.StatusCode {
	c.t.Helper()
	ctx, cancel := context.WithTimeout(context.Background(), 8*time.Second)
	defer cancel()
	for {
		if _, _, err := c.conn.Read(ctx); err != nil {
			return websocket.CloseStatus(err)
		}
	}
}

// ---- the fake engine ----

type fakeEngine struct {
	hub *Hub
	mu  sync.Mutex

	calls      map[string][]protocol.ResumedCall
	emergency  map[string]bool
	reason     string
	attached   []string
	attachedS  []*Session
	resumed    [][]string
	detached   []string
	revoked    []string
	changed    []string
	handled    []string
	sawRevoked []bool
	handle     func(s *Session, m protocol.Message) (protocol.AckResult, *protocol.Error)
	onCalls    func(device string) // runs at the start of Calls, outside the lock (ready calls it between registering and attaching)
	urgent     map[string]bool     // call ids Urgent says are an emergency call's (besides a call to 911)
	asked      []string            // the call ids Urgent was asked about, in order
	queued     []time.Duration     // Queued(ctx) of each message Handle was given, in order
}

func newFakeEngine() *fakeEngine {
	return &fakeEngine{calls: map[string][]protocol.ResumedCall{}, emergency: map[string]bool{}}
}

func (e *fakeEngine) Attach(s *Session, resume []string) {
	e.mu.Lock()
	defer e.mu.Unlock()
	e.attached = append(e.attached, s.Device())
	e.attachedS = append(e.attachedS, s)
	e.resumed = append(e.resumed, resume)
}

func (e *fakeEngine) Detach(device string) {
	e.mu.Lock()
	defer e.mu.Unlock()
	e.detached = append(e.detached, device)
}

func (e *fakeEngine) Calls(device string) []protocol.ResumedCall {
	e.mu.Lock()
	hook := e.onCalls
	e.mu.Unlock()
	if hook != nil {
		hook(device)
	}
	e.mu.Lock()
	defer e.mu.Unlock()
	return append([]protocol.ResumedCall(nil), e.calls[device]...)
}

// Revoke ends every call but an emergency one.
func (e *fakeEngine) Revoke(device string) bool {
	e.mu.Lock()
	defer e.mu.Unlock()
	e.revoked = append(e.revoked, device)
	if e.emergency[device] {
		e.calls[device] = e.calls[device][:1]
		return true
	}
	delete(e.calls, device)
	return false
}

func (e *fakeEngine) setReason(r string) { e.mu.Lock(); defer e.mu.Unlock(); e.reason = r }

func (e *fakeEngine) setHandle(f func(s *Session, m protocol.Message) (protocol.AckResult, *protocol.Error)) {
	e.mu.Lock()
	defer e.mu.Unlock()
	e.handle = f
}

func (e *fakeEngine) setCalls(device string, calls ...protocol.ResumedCall) {
	e.mu.Lock()
	defer e.mu.Unlock()
	e.calls[device] = calls
}

func (e *fakeEngine) LineReason(string, string) string {
	e.mu.Lock()
	defer e.mu.Unlock()
	return e.reason
}
func (e *fakeEngine) Changed(d string) {
	e.mu.Lock()
	defer e.mu.Unlock()
	e.changed = append(e.changed, d)
}

// Urgent: a call to 911, or a call the test named (setUrgent).
func (e *fakeEngine) Urgent(_ *Session, m protocol.Message) bool {
	e.mu.Lock()
	defer e.mu.Unlock()
	e.asked = append(e.asked, protocol.CallOf(m.Body))
	if c, ok := m.Body.(protocol.Call); ok && c.To == "911" {
		return true
	}
	return e.urgent[protocol.CallOf(m.Body)]
}

func (e *fakeEngine) setUrgent(call string) {
	e.mu.Lock()
	defer e.mu.Unlock()
	if e.urgent == nil {
		e.urgent = map[string]bool{}
	}
	e.urgent[call] = true
}

func (e *fakeEngine) Handle(ctx context.Context, s *Session, m protocol.Message) (protocol.AckResult, *protocol.Error) {
	e.mu.Lock()
	e.handled = append(e.handled, m.Type)
	e.queued = append(e.queued, Queued(ctx))
	e.sawRevoked = append(e.sawRevoked, s.Revoked())
	h := e.handle
	e.mu.Unlock()
	if h != nil {
		return h(s, m)
	}
	return nil, nil
}

// endCalls ends a device's calls and says so, as P6's call table will.
func (e *fakeEngine) endCalls(device string) {
	e.mu.Lock()
	delete(e.calls, device)
	delete(e.emergency, device)
	e.mu.Unlock()
	e.hub.CallsEnded(device)
}

// engineView is what the fake engine was told, copied.
type engineView struct {
	attached, detached, revoked, changed, handled []string
	attachedS                                     []*Session
	resumed                                       [][]string
	sawRevoked                                    []bool
	queued                                        []time.Duration
	asked                                         []string
}

func (e *fakeEngine) snapshot() engineView {
	e.mu.Lock()
	defer e.mu.Unlock()
	return engineView{attached: append([]string(nil), e.attached...), attachedS: append([]*Session(nil), e.attachedS...), detached: append([]string(nil), e.detached...),
		revoked: append([]string(nil), e.revoked...), changed: append([]string(nil), e.changed...), handled: append([]string(nil), e.handled...),
		resumed: append([][]string(nil), e.resumed...), sawRevoked: append([]bool(nil), e.sawRevoked...),
		queued: append([]time.Duration(nil), e.queued...), asked: append([]string(nil), e.asked...)}
}

// eventually waits up to 5 s for cond.
func eventually(t *testing.T, what string, cond func() bool) {
	t.Helper()
	deadline := time.Now().Add(5 * time.Second)
	for !cond() {
		if time.Now().After(deadline) {
			t.Fatalf("never: %s", what)
		}
		time.Sleep(5 * time.Millisecond)
	}
}
