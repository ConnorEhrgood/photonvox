package calls_test

// The scenario bed (docs/A1-PLAN.md §10.10): a registry store pushed as vox-api pushes it (sealed), the device hub on an httptest
// WebSocket, the real engine and SIP user agent towards fakefs (a fake FreeSWITCH on a loopback WebSocket, with its fake vox-agent), real
// TURN credentials, and fake devices that speak contract/calling/v1. Every bed ends with the canary sweep (scenario 21): no SIP password,
// SDP line or Authorization header in any log line, and no SIP password or Authorization in any frame a device received.

import (
	"bytes"
	"context"
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/x509"
	"encoding/base64"
	"encoding/json"
	"fmt"
	"log/slog"
	"net/http/httptest"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/ConnorEhrgood/photonvox/gateway/internal/agentclient"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/calls"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/fakedevice"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/fakefs"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/limits"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/logx"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/presence"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/protocol"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/push"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/registry"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/session"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/sipua"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/status"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/turn"
)

const (
	instance    = "3f6b2c1e-8a94-4d57-b0e3-6c2d9f1a7e48"
	gwSecret    = "TESTONLY gateway secret for the call scenarios, protects nothing"
	turnSecret  = "TESTONLY turn secret for the call scenarios, protects nothing"
	agentSecret = "TESTONLY-agent-secret-for-the-call-scenarios"
	domainA     = "a1.vox.test"
	domainB     = "b1.vox.test"
	host        = "gw.vox.test:8443"
	// The SIP password canary: every line's credential is this with the extension after it.
	canary = "TESTONLYsipPasswordCanary-"
)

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

// line is a device as the registry holds it.
type line struct {
	id, user, ext, name, ring, state, domain string
	cred                                     *string
	key                                      *ecdsa.PrivateKey
	push                                     string // an FCM token: the registry then says wake fcm, with it (A3); "" wakes nothing
	platform                                 string // default browser
}

func (l *line) aor() string { return l.ext + "@" + l.domain }

func (l *line) spki() string {
	der, _ := x509.MarshalPKIXPublicKey(&l.key.PublicKey)
	return base64.RawURLEncoding.EncodeToString(der)
}

type bedOptions struct {
	timings    calls.Timings
	sip        sipua.Timings
	maxSilence time.Duration
	ping       time.Duration
	presence   *presence.Config                            // set: the hub's engine is presence.Engine over the call engine, and presence is announced (P11)
	pusher     push.Pusher                                 // A3: the push sender the engine wakes devices with; nil is NoPush
	logs       *syncBuffer                                 // the bed's log, when a test has another component log to it too
	ice        func(time.Time) (protocol.ICEConfig, error) // replaces the minter's, to make ICE servers fail
}

type bed struct {
	t       *testing.T
	o       bedOptions
	fs      *fakefs.FS
	store   *registry.Store
	dir     string
	engine  *calls.Engine
	pres    *presence.Hub
	hub     *session.Hub
	srv     *httptest.Server
	agent   *httptest.Server
	url     string
	logs    *syncBuffer
	rev     int64
	lines   []*line
	limits  *limits.CallLimits
	minter  *turn.Minter
	devMu   sync.Mutex
	devices []*fakedevice.Device
	stopped atomic.Bool
}

var idSeq atomic.Int64

func newID() string {
	n := idSeq.Add(1)
	return fmt.Sprintf("%08x-1111-4000-8000-%012x", n, n)
}

func fast() bedOptions {
	return bedOptions{
		timings: calls.Timings{Grace: 400 * time.Millisecond, Registration: 400 * time.Millisecond, Ring: 3 * time.Second,
			ParkWait: time.Second, ParkPoll: 20 * time.Millisecond},
		sip:        sipua.Timings{BackoffMin: 20 * time.Millisecond, BackoffMax: 200 * time.Millisecond, Pace: 2 * time.Millisecond},
		maxSilence: 168 * time.Hour,
		ping:       time.Hour,
	}
}

func newBed(t *testing.T, opts ...func(*bedOptions)) *bed {
	t.Helper()
	o := fast()
	for _, f := range opts {
		f(&o)
	}
	fs, err := fakefs.New()
	if err != nil {
		t.Fatal(err)
	}
	b := &bed{t: t, o: o, fs: fs, logs: o.logs, dir: t.TempDir()}
	if b.logs == nil {
		b.logs = &syncBuffer{}
	}
	b.agent = httptest.NewServer(fs.Agent(agentSecret))
	b.start()
	t.Cleanup(b.cleanup)
	return b
}

// start makes the store (from disk, when there is one), the engine and the hub.
func (b *bed) start() {
	t := b.t
	var err error
	b.store, err = registry.Load(registry.Config{Dir: b.dir, InstanceID: instance, Secrets: []string{gwSecret}, MaxSilence: b.o.maxSilence})
	if err != nil {
		t.Fatal(err)
	}
	log := logx.New(b.logs, slog.LevelDebug)
	b.limits = limits.NewCallLimits(limits.NewEmergency(nil))
	b.minter = &turn.Minter{Secret: turnSecret, TTL: 4 * time.Hour, STUN: []string{"stun:10.10.0.60:3478"}, TURN: []string{"turn:10.10.0.60:3478"},
		Random: rand.Reader}
	ice := b.minter.ICE
	if b.o.ice != nil {
		ice = b.o.ice
	}
	b.engine, err = calls.New(calls.Config{ParkCode: "*5900", PickupTemplate: "*{slot}", Timings: b.o.timings,
		SIP: sipua.Config{FSWS: b.fs.URL, UserAgent: "PhotonVox-gateway/test", Timings: b.o.sip}},
		calls.Deps{Store: b.store, Limits: b.limits, ICE: ice, Agent: &agentclient.Client{URL: b.agent.URL, Secret: agentSecret},
			Pusher: b.o.pusher, Log: log})
	if err != nil {
		t.Fatal(err)
	}
	var engine session.Engine = b.engine
	features := calls.Features()
	if b.o.presence != nil {
		b.pres = presence.New(*b.o.presence, presence.Deps{Agent: &agentclient.Client{URL: b.agent.URL, Secret: agentSecret}, Log: log})
		engine = presence.Engine{Engine: b.engine, Presence: b.pres}
		features = append(features, presence.Features()...)
	}
	b.hub = session.NewHub(session.Config{Names: []string{host}, Origins: []string{"http://localhost:5183"}, MaxSessions: 5000,
		Features: features, Timings: session.Timings{Ping: b.o.ping, Idle: time.Hour, DrainPoll: 20 * time.Millisecond}},
		session.Deps{Store: b.store, Engine: engine, ICE: b.minter.ICE, Log: log, Counters: &status.Counters{}, Now: time.Now, Random: rand.Reader})
	b.engine.SetHub(b.hub)
	b.engine.SyncPush("") // as serve does: the devices the registry wakes by push are registered before any of them connects
	b.srv = httptest.NewServer(b.hub)
	b.url = "ws" + strings.TrimPrefix(b.srv.URL, "http") + "/v1/device"
	b.store.Contact(time.Now())
	b.eventually("the link to fakefs", func() bool { up, _ := b.engine.UA().Connected(); return up })
}

// stop closes the hub's server and the engine (a gateway that stopped), leaving fakefs and the store's directory.
func (b *bed) stop() {
	if b.stopped.Swap(true) {
		return
	}
	b.devMu.Lock()
	for _, d := range b.devices {
		d.Drop()
	}
	b.devMu.Unlock()
	b.srv.CloseClientConnections()
	b.srv.Close()
	ctx, cancel := context.WithTimeout(context.Background(), 3*time.Second)
	defer cancel()
	b.engine.Shutdown(ctx)
	if b.pres != nil {
		b.pres.Close()
	}
}

func (b *bed) restart() {
	b.stop()
	b.stopped.Store(false)
	b.start()
}

func (b *bed) cleanup() {
	b.stop()
	b.fs.Close()
	b.agent.Close()
	b.sweep()
}

// sweep is scenario 21: the canaries in every log line and every frame.
func (b *bed) sweep() {
	t := b.t
	logs := b.logs.String()
	never := []string{canary, fakefs.FingerprintCanary, fakefs.CandidateCanary, fakefs.IcePwdCanary, fakedevice.FingerprintCanary,
		fakedevice.CandidateCanary, fakedevice.IcePwdCanary, "a=fingerprint", "a=candidate", "Authorization", "authorization:", "response=",
		"WWW-Authenticate", "Proxy-Authenticate", turnSecret, agentSecret, gwSecret, "v=0", pushCanary, accessCanary}
	for _, c := range never {
		if strings.Contains(logs, c) {
			t.Errorf("a log line holds %q", c)
		}
	}
	// TURN credentials: none minted may reach a log line.
	for _, l := range strings.Split(logs, "\n") {
		if strings.Contains(l, `"credential"`) && !strings.Contains(l, logx.Redacted) {
			t.Errorf("a log line names a credential: %s", l)
		}
	}
	b.devMu.Lock()
	defer b.devMu.Unlock()
	for _, d := range b.devices {
		for _, f := range d.Frames() {
			for _, c := range []string{canary, "Authorization", "WWW-Authenticate", "Proxy-Authenticate", "response=", "nonce=\"", turnSecret, pushCanary, accessCanary} {
				if strings.Contains(f, c) {
					t.Errorf("a frame holds %q: %s", c, f)
				}
			}
			if strings.Contains(f, `"credential"`) && !strings.Contains(f, `"ice"`) && !strings.Contains(f, `"servers"`) {
				t.Errorf("a credential outside ice.servers: %s", f)
			}
		}
	}
}

func (b *bed) eventually(what string, cond func() bool) {
	b.t.Helper()
	deadline := time.Now().Add(8 * time.Second)
	for !cond() {
		if time.Now().After(deadline) {
			b.t.Fatalf("never: %s", what)
		}
		time.Sleep(5 * time.Millisecond)
	}
}

// add makes a device on user's line in domain (a new line when user has none yet).
func (b *bed) add(user, domain string) *line {
	key, _ := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	l := &line{id: newID(), user: user, ext: fmt.Sprint(201 + len(b.lines)), name: "Ada Park", ring: "everywhere", state: "active", key: key,
		domain: domain}
	for _, o := range b.lines {
		if o.user == user && o.domain == domain {
			l.ext, l.name, l.cred = o.ext, o.name, o.cred
		}
	}
	if l.cred == nil {
		c := canary + l.ext
		l.cred = &c
	}
	b.lines = append(b.lines, l)
	b.fs.AddUser(domain, l.ext, *l.cred)
	return l
}

// push seals domain's devices as vox-api would, puts them, and tells the hub as the admin API does.
func (b *bed) push(domain string) {
	b.t.Helper()
	b.put(domain)
	b.hub.Changed(domain)
}

func (b *bed) put(domain string) {
	b.t.Helper()
	b.rev++
	lines, devices := []any{}, []any{}
	seen := map[string]bool{}
	for _, l := range b.lines {
		if l.domain != domain {
			continue
		}
		if l.state == "active" && !seen[l.user] {
			seen[l.user] = true
			var cred any
			if l.cred != nil {
				cred = *l.cred
			}
			lines = append(lines, map[string]any{"user": l.user, "extension": l.ext, "name": l.name, "ring": l.ring, "credential": cred})
		}
		platform := l.platform
		if platform == "" {
			platform = "browser"
		}
		dev := map[string]any{"id": l.id, "user": l.user, "platform": platform, "public_key": l.spki(), "state": l.state}
		if l.state == "active" {
			dev["wake"] = "none"
			if l.push != "" {
				dev["wake"], dev["push"] = "fcm", map[string]any{"kind": "fcm", "token": l.push}
			}
		} else {
			dev["until"] = "2099-01-01T00:00:00.000Z"
		}
		devices = append(devices, dev)
	}
	ps, tenant := "8d2e4f60-1b3c-4a75-9e8d-0f6a2b4c1d93", "0c4d2a9e-7b36-4f8a-a1d5-3e9b7c6f2d40"
	if domain == domainB {
		ps, tenant = "9e3f5071-2c4d-4b86-8f9e-1a7b3c5d2e04", "1d5e3b0f-8c47-4a9b-b2e6-4f0c8d7a3e51"
	}
	snap, _ := json.Marshal(map[string]any{"schema": registry.Schema, "instance_id": instance, "phone_system_id": ps, "tenant_id": tenant,
		"domain": domain, "revision": b.rev, "issued_at": "2026-12-15T14:03:11.402Z", "status": "active", "lines": lines, "devices": devices})
	sealed, _ := registry.Seal(gwSecret, instance, domain, b.rev, snap, rand.Reader)
	body, _ := json.Marshal(map[string]any{"instance_id": instance, "revision": b.rev, "sealed": sealed})
	if a := b.store.Put(domain, body); a.Status != 200 {
		b.t.Fatalf("push: %+v", a)
	}
}

func (b *bed) options(l *line) fakedevice.Options {
	return fakedevice.Options{URL: b.url, Host: host, DeviceID: l.id, Key: l.key, Platform: l.platform}
}

// connect connects l's device, which must get ready.
func (b *bed) connect(l *line, resume ...string) *fakedevice.Device {
	b.t.Helper()
	o := b.options(l)
	o.Resume = resume
	d, err := fakedevice.Connect(context.Background(), o)
	if err != nil {
		b.t.Fatalf("connect: %v", err)
	}
	b.devMu.Lock()
	b.devices = append(b.devices, d)
	b.devMu.Unlock()
	return d
}

// registered waits until fakefs holds n contacts for l's line.
func (b *bed) registered(l *line, n int) {
	b.t.Helper()
	b.eventually(fmt.Sprintf("%d contacts for %s", n, l.aor()), func() bool { return len(b.fs.Bindings(l.aor())) == n })
}

// call places a call from d and waits for the ack.
func (b *bed) call(d *fakedevice.Device, to string) (string, protocol.Ack) {
	b.t.Helper()
	id := newID()
	a, err := d.Request(context.Background(), protocol.Call{CallID: id, To: to, SDP: fakedevice.SDP("")})
	if err != nil {
		b.t.Fatal(err)
	}
	return id, a
}

func (b *bed) next(d *fakedevice.Device, typ string) protocol.Message {
	b.t.Helper()
	m, err := d.Next(context.Background(), typ)
	if err != nil {
		b.t.Fatal(err)
	}
	return m
}

// answered places a call to 9196 (fakefs answers) and waits until it is up, returning the call id and fakefs's leg.
func (b *bed) answered(d *fakedevice.Device, to string) (string, *fakefs.Leg) {
	b.t.Helper()
	id, a := b.call(d, to)
	if !a.OK {
		b.t.Fatalf("call refused: %+v", a.Error)
	}
	m := b.next(d, "answered")
	if m.Body.(protocol.Answered).CallID != id {
		b.t.Fatal("answered another call")
	}
	inv := b.lastInvite()
	leg := b.fs.Leg(inv.CallID)
	if leg == nil {
		b.t.Fatal("no leg")
	}
	select {
	case <-leg.Acked():
	case <-time.After(5 * time.Second):
		b.t.Fatal("the 200 was never ACKed")
	}
	return id, leg
}

func (b *bed) lastInvite() fakefs.Invite {
	invs := b.fs.Invites()
	if len(invs) == 0 {
		b.t.Fatal("no INVITE")
	}
	return invs[len(invs)-1]
}

// ring has fakefs call l's line and waits for the ring on d.
func (b *bed) ring(d *fakedevice.Device, l *line, opt fakefs.OriginateOptions) (*fakefs.Origination, protocol.Ring) {
	b.t.Helper()
	if opt.FromNumber == "" {
		opt.FromNumber = "+15551234567"
	}
	o := b.fs.Originate(l.aor(), opt)
	m := b.next(d, "ring")
	return o, m.Body.(protocol.Ring)
}

func ackErr(t *testing.T, a protocol.Ack, code string) {
	t.Helper()
	if a.OK || a.Error == nil || a.Error.Code != code {
		t.Fatalf("want error %s, got %+v %+v", code, a, a.Error)
	}
}
