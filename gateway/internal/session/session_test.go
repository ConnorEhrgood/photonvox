package session

import (
	"bytes"
	"context"
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/sha256"
	"encoding/base64"
	"errors"
	"fmt"
	"io"
	"net/http"
	"strings"
	"sync/atomic"
	"testing"
	"testing/iotest"
	"time"

	"github.com/coder/websocket"

	"github.com/ConnorEhrgood/photonvox/gateway/internal/devauth"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/limits"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/protocol"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/registry"
)

func TestBeforeTheUpgrade(t *testing.T) {
	b := newBed(t)
	resp, err := http.Get(b.srv.URL + "/v1/device")
	if err != nil || resp.StatusCode != 400 {
		t.Fatalf("no subprotocol: %v %v", err, resp.StatusCode)
	}
	ctx := context.Background()
	if _, r, err := websocket.Dial(ctx, b.url, nil); err == nil || r.StatusCode != 400 {
		t.Fatalf("a socket without the subprotocol: %v", err)
	}
	for origin, code := range map[string]int{"https://evil.example": 403, "HTTP://LOCALHOST:5183": 101, "": 101} {
		h := http.Header{}
		if origin != "" {
			h.Set("Origin", origin)
		}
		conn, r, err := b.dial(h)
		if r == nil || r.StatusCode != code {
			t.Errorf("origin %q: %v %v", origin, r, err)
		}
		if conn != nil {
			conn.CloseNow()
		}
	}
	conn, _, err := websocket.Dial(ctx, b.url, &websocket.DialOptions{Subprotocols: []string{"other", protocol.Subprotocol}})
	if err != nil {
		t.Fatalf("the subprotocol among others: %v", err)
	}
	conn.CloseNow()
}

func TestConnectAndReady(t *testing.T) {
	b := newBed(t, func(c *Config) { c.Features = []string{protocol.FeatureHold} })
	ada := b.add("u-ada")
	b.push(domain)
	b.engine.setCalls(ada.id, protocol.ResumedCall{CallID: "4f1c2b7e-9a3d-4e51-8b62-0d7f3a9c1e24", State: "active"})
	c := b.open(http.Header{"Origin": {"http://localhost:5183"}})
	if c.hello.Protocol != 1 || c.hello.ExpiresInS != 30 || len(c.hello.Features) != 1 {
		t.Fatalf("hello %+v", c.hello)
	}
	if raw, ok := devauth.Base64URL(c.hello.Nonce); !ok || len(raw) != 32 {
		t.Fatal("the nonce is 32 bytes")
	}
	resume := []string{"4f1c2b7e-9a3d-4e51-8b62-0d7f3a9c1e24"}
	id := c.send(protocol.Connect{DeviceID: ada.id, Sig: ada.sign(c.hello.Nonce, host), Platform: "browser", AppVersion: "0.1.0", Resume: resume})
	a := c.ackFor(id)
	ready := a.Result.(protocol.Ready)
	want := protocol.Line{User: "u-ada", Extension: ada.ext, Name: "Ada Park", Ring: "everywhere", State: "ready"}
	if ready.Line != want || ready.Limits != (protocol.Limits{Calls: 3, MessageBytes: 65536}) || len(ready.Calls) != 1 ||
		ready.ICE.Servers[0].Credential != turnCanary || len(ready.Session) != 22 || ready.Features[0] != protocol.FeatureHold {
		t.Fatalf("ready %+v", ready)
	}
	s := b.hub.Session(ada.id)
	if s == nil || s.ID() != ready.Session || s.Device() != ada.id || s.Domain() != domain || s.User() != "u-ada" || s.Platform() != "browser" ||
		s.Org() != "0c4d2a9e-7b36-4f8a-a1d5-3e9b7c6f2d40" || s.PhoneSystem() != "8d2e4f60-1b3c-4a75-9e8d-0f6a2b4c1d93" || s.Line() != want ||
		s.Revoked() || s.Context().Err() != nil {
		t.Fatalf("session %+v", s)
	}
	eventually(t, "attached", func() bool { return len(b.engine.snapshot().attached) == 1 })
	if e := b.engine.snapshot(); e.attached[0] != ada.id || len(e.resumed[0]) != 1 {
		t.Fatalf("attach %+v", e)
	}
	if b.hub.Sessions() != 1 || b.hub.Seen()[ada.id] == "" {
		t.Fatal("sessions and seen")
	}
	c.conn.Close(websocket.StatusNormalClosure, "")
	eventually(t, "detached", func() bool { return len(b.engine.snapshot().detached) == 1 && b.hub.Sessions() == 0 })
	if !strings.Contains(b.logs.String(), `"event":"connected"`) || strings.Contains(b.logs.String(), canary) {
		t.Fatal("the log")
	}
}

func TestTheLineAsTheDeviceSeesIt(t *testing.T) {
	b := newBed(t)
	ada := b.add("u-ada")
	ada.credential = nil
	b.push(domain)
	if _, r := b.connect(ada); r.Line.State != "unavailable" || r.Line.Reason != "no_credential" {
		t.Fatalf("no credential: %+v", r.Line)
	}
	cy := b.add("u-cy")
	b.push(domain)
	b.engine.setReason("engine_unavailable")
	if _, r := b.connect(cy); r.Line.Reason != "engine_unavailable" {
		t.Fatalf("the engine's reason: %+v", r.Line)
	}
	b.clock.advance(169 * time.Hour)
	if _, r := b.connect(cy); r.Line.Reason != "registry_stale" {
		t.Fatalf("stale: %+v", r.Line)
	}
}

// refused connects one socket with a connect built by mutate and returns the close code.
func (b *bed) refused(mutate func(c *client) protocol.Body) websocket.StatusCode {
	b.t.Helper()
	c := b.open(nil)
	body := mutate(c)
	if cn, ok := body.(protocol.Connect); ok {
		// Raw, so a signature the contract's form refuses (DER) still goes out.
		c.raw([]byte(fmt.Sprintf(`{"id":"m-1","type":"connect","ts":"2026-12-15T14:03:11.402Z","body":{"device_id":%q,"sig":%q,"platform":"browser","app_version":"1"}}`,
			cn.DeviceID, cn.Sig)))
	} else {
		c.send(body)
	}
	return c.closed()
}

func TestEveryAuthenticationFailureIs4401(t *testing.T) {
	b := newBed(t)
	ada := b.add("u-ada")
	b.push(domain)
	other, _ := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	ders := func(c *client) string {
		digest := sha256.Sum256(devauth.ConnectString(ada.id, c.hello.Nonce, host))
		der, _ := ecdsa.SignASN1(rand.Reader, ada.key, digest[:])
		return base64.RawURLEncoding.EncodeToString(der)
	}
	cases := map[string]func(c *client) protocol.Body{
		"an unknown device": func(c *client) protocol.Body {
			return protocol.Connect{DeviceID: newID(), Sig: ada.sign(c.hello.Nonce, host), Platform: "browser", AppVersion: "1"}
		},
		"another key": func(c *client) protocol.Body {
			d := *ada
			d.key = other
			return protocol.Connect{DeviceID: ada.id, Sig: d.sign(c.hello.Nonce, host), Platform: "browser", AppVersion: "1"}
		},
		"another host": func(c *client) protocol.Body {
			return protocol.Connect{DeviceID: ada.id, Sig: ada.sign(c.hello.Nonce, "relay.example"), Platform: "browser", AppVersion: "1"}
		},
		"another nonce": func(c *client) protocol.Body {
			return protocol.Connect{DeviceID: ada.id, Sig: ada.sign(strings.Repeat("A", 43), host), Platform: "browser", AppVersion: "1"}
		},
		"a DER signature": func(c *client) protocol.Body {
			return protocol.Connect{DeviceID: ada.id, Sig: ders(c), Platform: "browser", AppVersion: "1"}
		},
		"not a connect": func(c *client) protocol.Body { return protocol.ICERequest{} },
	}
	for name, mutate := range cases {
		if code := b.refused(mutate); code != protocol.CloseUnauthorized {
			t.Errorf("%s: %d", name, code)
		}
	}
	// A nonce signed after 30 s.
	c := b.open(nil)
	b.clock.advance(31 * time.Second)
	c.send(protocol.Connect{DeviceID: ada.id, Sig: ada.sign(c.hello.Nonce, host), Platform: "browser", AppVersion: "1"})
	if code := c.closed(); code != protocol.CloseUnauthorized {
		t.Errorf("an expired nonce: %d", code)
	}
	if got := b.hub.counters.AuthFailures.Count(b.clock.now()); got != 7 {
		t.Errorf("auth failures %d", got)
	}
	if !strings.Contains(b.logs.String(), `"event":"connect_refused"`) {
		t.Error("a refused connect is logged with its address")
	}
}

func TestAKeyNotOnTheCurveIsRefused(t *testing.T) {
	b := newBed(t)
	ada := b.add("u-ada")
	b.push(domain)
	// A public key whose point is off the curve: the registry's form allows it, the connect refuses it even with the key's signature.
	spki := []byte(ada.spki())
	if spki[40] == 'A' { // a character inside the point's X: still the registry's form, no longer the key's point
		spki[40] = 'B'
	} else {
		spki[40] = 'A'
	}
	ada.pub = string(spki)
	b.push(domain)
	if code := b.refused(func(c *client) protocol.Body {
		return protocol.Connect{DeviceID: ada.id, Sig: ada.sign(c.hello.Nonce, host), Platform: "browser", AppVersion: "1"}
	}); code != protocol.CloseUnauthorized {
		t.Fatalf("%d", code)
	}
}

func TestATombstoneWithAValidSignatureIsToldToWipe(t *testing.T) {
	b := newBed(t)
	ada := b.add("u-ada")
	b.add("u-cy")
	ada.state = "signed_out"
	b.push(domain)
	c := b.open(nil)
	c.send(protocol.Connect{DeviceID: ada.id, Sig: ada.sign(c.hello.Nonce, host), Platform: "browser", AppVersion: "1"})
	m := c.next("signed_out")
	if m.Body.(protocol.SignedOut).Reason != "signed_out" {
		t.Fatalf("%+v", m)
	}
	if code := c.closed(); code != protocol.CloseSignedOut {
		t.Fatalf("%d", code)
	}
	// The same tombstone with a bad signature learns nothing: 4401.
	if code := b.refused(func(c *client) protocol.Body {
		return protocol.Connect{DeviceID: ada.id, Sig: ada.sign(c.hello.Nonce, "relay.example"), Platform: "browser", AppVersion: "1"}
	}); code != protocol.CloseUnauthorized {
		t.Fatalf("%d", code)
	}
}

func TestNoConnectInTimeIs4408(t *testing.T) {
	b := newBed(t, func(c *Config) { c.Timings.Connect = 50 * time.Millisecond })
	c := b.open(nil)
	if code := c.closed(); code != protocol.CloseNoConnect {
		t.Fatalf("%d", code)
	}
}

func TestFramesThatCloseTheSession(t *testing.T) {
	b := newBed(t)
	ada := b.add("u-ada")
	b.push(domain)
	c := b.open(nil)
	c.raw([]byte(strings.Repeat(" ", protocol.MaxFrameBytes+1)))
	if code := c.closed(); code != protocol.CloseTooLarge {
		t.Errorf("a large first frame: %d", code)
	}
	c, _ = b.connect(ada)
	c.raw(append([]byte(`{"id":"m-9","type":"ice","ts":"2026-12-15T14:03:11.402Z","body":{}}`), make([]byte, protocol.MaxFrameBytes)...))
	if code := c.closed(); code != protocol.CloseTooLarge {
		t.Errorf("a large frame: %d", code)
	}
	c, _ = b.connect(ada)
	c.raw([]byte(`{"id":"m-9","type":"ice","ts":"2026-12-15T14:03:11.402Z","body":{"x":1}}`))
	if code := c.closed(); code != protocol.CloseBadMessage {
		t.Errorf("a bad message: %d", code)
	}
	if !strings.Contains(b.logs.String(), `"field":"/body/x"`) {
		t.Error("the bad field is logged")
	}
	c, _ = b.connect(ada)
	c.raw([]byte(`{"id":"m-9","type":"ice","ts":"2026-12-15T14:03:11.402Z","body":{"` + strings.Repeat("k", 500) + `":1}}`))
	if code := c.closed(); code != protocol.CloseBadMessage || !strings.Contains(b.logs.String(), `"field":"/body/`+strings.Repeat("k", 94)+`"`) {
		t.Errorf("a long made-up key is cut in the log: %d", code)
	}
	c, _ = b.connect(ada)
	ctx := context.Background()
	c.conn.Write(ctx, websocket.MessageBinary, []byte("{}"))
	if code := c.closed(); code != protocol.CloseBadMessage {
		t.Errorf("a binary frame: %d", code)
	}
}

func TestANewerSessionReplacesTheOlder(t *testing.T) {
	b := newBed(t)
	ada := b.add("u-ada")
	b.push(domain)
	first, _ := b.connect(ada)
	second, _ := b.connect(ada, "4f1c2b7e-9a3d-4e51-8b62-0d7f3a9c1e24")
	if code := first.closed(); code != protocol.CloseReplaced {
		t.Fatalf("%d", code)
	}
	eventually(t, "two attaches", func() bool { return len(b.engine.snapshot().attached) == 2 })
	e := b.engine.snapshot()
	if len(e.resumed[1]) != 1 || len(e.detached) != 0 {
		t.Fatalf("the replaced session is not detached: %+v", e)
	}
	if id := second.send(protocol.ICERequest{}); !second.ackFor(id).OK {
		t.Fatal("the newer session serves")
	}
}

func TestRequests(t *testing.T) {
	b := newBed(t, func(c *Config) { c.Features = []string{protocol.FeatureHold} })
	ada := b.add("u-ada")
	b.push(domain)
	c, _ := b.connect(ada)
	call := "4f1c2b7e-9a3d-4e51-8b62-0d7f3a9c1e24"
	if a := c.ackFor(c.send(protocol.ICERequest{})); !a.OK || a.Result.(protocol.ICEConfig).TTLS != 14400 {
		t.Fatalf("ice %+v", a)
	}
	if a := c.ackFor(c.send(protocol.Connect{DeviceID: ada.id, Sig: strings.Repeat("A", 86), Platform: "browser", AppVersion: "1"})); a.OK ||
		a.Error.Code != protocol.ErrBadRequest {
		t.Fatalf("connect again %+v", a)
	}
	if a := c.ackFor(c.send(protocol.DTMF{CallID: call, Digits: "1", DurationMS: 100})); a.OK || a.Error.Code != protocol.ErrNotSupported {
		t.Fatalf("dtmf not announced %+v", a)
	}
	if a := c.ackFor(c.send(protocol.PresenceWatch{})); a.OK || a.Error.Code != protocol.ErrNotSupported {
		t.Fatalf("presence not announced %+v", a)
	}
	if a := c.ackFor(c.send(protocol.Reoffer{CallID: call, SDP: "v=0", Purpose: "hold"})); !a.OK {
		t.Fatalf("reoffer announced %+v", a)
	}
	b.engine.handle = func(*Session, protocol.Message) (protocol.AckResult, *protocol.Error) {
		return protocol.SDPResult{SDP: "v=0 answer"}, nil
	}
	if a := c.ackFor(c.send(protocol.Reoffer{CallID: call, SDP: "v=0", Purpose: "hold"})); a.Result.(protocol.SDPResult).SDP != "v=0 answer" {
		t.Fatalf("the engine's result %+v", a)
	}
	b.iceErr.Store(true)
	if a := c.ackFor(c.send(protocol.ICERequest{})); a.OK || a.Error.Code != protocol.ErrInternal {
		t.Fatalf("ice failing %+v", a)
	}
	if e := b.engine.snapshot(); fmt.Sprint(e.handled) != "[reoffer reoffer]" {
		t.Fatalf("handled %v", e.handled)
	}
}

// Queued: how long the request being handled waited for the worker, behind the device's earlier requests. The device's wait for its ack
// started when it sent the request, so park counts the queue against its own time (docs/A1-PLAN.md §10.6, review 2026-12-12: a park behind
// a hold that FreeSWITCH answered after 7 s was acked after 10 s).
func TestQueuedIsTheWaitBehindEarlierRequests(t *testing.T) {
	b := newBed(t, func(c *Config) { c.Features = []string{protocol.FeaturePark} })
	ada := b.add("u-ada")
	b.push(domain)
	c, _ := b.connect(ada)
	call := "4f1c2b7e-9a3d-4e51-8b62-0d7f3a9c1e24"
	stuck, release := make(chan *Session, 1), make(chan struct{})
	var once atomic.Bool
	b.engine.setHandle(func(s *Session, m protocol.Message) (protocol.AckResult, *protocol.Error) {
		if once.CompareAndSwap(false, true) {
			stuck <- s
			<-release
		}
		return protocol.ParkResult{}, nil
	})
	first := c.send(protocol.Park{CallID: call})
	s := <-stuck
	second := c.send(protocol.Park{CallID: call})
	eventually(t, "the second request waits for the worker", func() bool { return len(s.inbox) == 1 })
	b.clock.advance(7 * time.Second) // the first request's answer takes 7 s
	close(release)
	for _, id := range []string{first, second} {
		if a := c.ackFor(id); !a.OK {
			t.Fatal(a)
		}
	}
	if queued := b.engine.snapshot().queued; len(queued) != 2 || queued[0] != 0 || queued[1] != 7*time.Second {
		t.Fatalf("queued %v, want [0s 7s]", queued)
	}
	if Queued(context.Background()) != 0 {
		t.Fatal("a context no request was given has waited")
	}
}

func TestNoEngineRefusesCalls(t *testing.T) {
	b := newBedWith(t, NoEngine{})
	ada := b.add("u-ada")
	b.push(domain)
	c, ready := b.connect(ada)
	if ready.Line.Reason != "engine_unavailable" || len(ready.Calls) != 0 {
		t.Fatalf("%+v", ready)
	}
	a := c.ackFor(c.send(protocol.Call{CallID: "4f1c2b7e-9a3d-4e51-8b62-0d7f3a9c1e24", To: "202", SDP: "v=0"}))
	if a.OK || a.Error.Code != protocol.ErrEngineUnavailable {
		t.Fatalf("%+v", a)
	}
	var e Engine = NoEngine{}
	e.Attach(nil, nil)
	e.Detach("")
	e.Changed("")
	if e.Revoke("") || e.Calls("") != nil {
		t.Fatal("NoEngine holds nothing")
	}
}

func TestAResentIdGetsTheSameAckAndIsHandledOnce(t *testing.T) {
	b := newBed(t)
	ada := b.add("u-ada")
	b.push(domain)
	c, _ := b.connect(ada)
	release := make(chan struct{})
	b.engine.setHandle(func(*Session, protocol.Message) (protocol.AckResult, *protocol.Error) { <-release; return nil, nil })
	call := protocol.Call{CallID: "4f1c2b7e-9a3d-4e51-8b62-0d7f3a9c1e24", To: "202", SDP: "v=0"}
	c.sendID("m-1", call)
	c.sendID("m-1", call) // while the first is in flight: dropped
	close(release)
	if a := c.ackFor("m-1"); !a.OK {
		t.Fatal(a)
	}
	c.sendID("m-1", call) // after: the same ack again
	if a := c.ackFor("m-1"); !a.OK {
		t.Fatal(a)
	}
	if e := b.engine.snapshot(); len(e.handled) != 1 {
		t.Fatalf("handled %v", e.handled)
	}
	// Only the last RememberedAcks ids are kept.
	b.engine.setHandle(nil)
	for i := range RememberedAcks + 1 {
		c.ackFor(c.send(protocol.ICERequest{}))
		if i%30 == 29 {
			b.clock.advance(2 * time.Second) // under the message rate
		}
	}
	s := b.hub.Session(ada.id)
	s.mu.Lock()
	n := len(s.acks)
	s.mu.Unlock()
	if n != RememberedAcks {
		t.Fatalf("%d acks kept", n)
	}
}

func TestRequestWaitsForTheDevicesAck(t *testing.T) {
	b := newBed(t, func(c *Config) { c.Timings.Ack = 200 * time.Millisecond })
	ada := b.add("u-ada")
	b.push(domain)
	c, _ := b.connect(ada)
	s := b.hub.Session(ada.id)
	ring := protocol.Ring{CallID: "e91b4d27-0c6a-4f38-b2d5-8a7e3c1f0b94", From: protocol.Caller{Number: "+12015550123"}, SDP: "v=0",
		ICE: protocol.ICEConfig{Servers: []protocol.ICEServer{}, TTLS: 3600}}
	got := make(chan error, 1)
	go func() {
		a, err := s.Request(context.Background(), ring)
		if err == nil && !a.OK {
			err = errors.New("not ok")
		}
		got <- err
	}()
	m := c.next("ring")
	c.send(protocol.Ack{Ack: "g-unknown", OK: true, Result: protocol.Empty{}}) // an ack nobody waits for is dropped
	c.send(protocol.Ack{Ack: m.ID, OK: true, Result: protocol.Empty{}})
	if err := <-got; err != nil {
		t.Fatal(err)
	}
	if _, err := s.Request(context.Background(), ring); !errors.Is(err, ErrNoAck) {
		t.Fatalf("no ack: %v", err)
	}
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	if _, err := s.Request(ctx, ring); !errors.Is(err, context.Canceled) {
		t.Fatalf("canceled: %v", err)
	}
	if err := s.Send(protocol.Ring{}); err == nil {
		t.Fatal("a message the device would refuse is not sent")
	}
	if _, err := s.Request(context.Background(), protocol.Ring{}); err == nil {
		t.Fatal("a request the device would refuse is not sent")
	}
	if !strings.Contains(b.logs.String(), `"event":"encode_failed"`) {
		t.Fatal("logged")
	}
	go func() {
		time.Sleep(50 * time.Millisecond)
		c.conn.Close(websocket.StatusNormalClosure, "")
	}()
	if _, err := s.Request(context.Background(), ring); !errors.Is(err, ErrClosed) {
		t.Fatalf("closed: %v", err)
	}
}

func TestPingsAndALostLink(t *testing.T) {
	b := newBed(t, func(c *Config) { c.Timings.Ping, c.Timings.Idle = 30*time.Millisecond, 200*time.Millisecond })
	ada := b.add("u-ada")
	b.push(domain)
	c, _ := b.connect(ada)
	ping := c.next("ping")
	c.send(protocol.Ack{Ack: ping.ID, OK: true, Result: protocol.Empty{}})
	// The engine loses the line: the next ping sends the line again.
	b.engine.setReason("credential_refused")
	if l := c.next("line").Body.(protocol.Line); l.Reason != "credential_refused" {
		t.Fatalf("%+v", l)
	}
	// Then nothing from the device: the link is dropped without a close handshake.
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	for {
		if _, _, err := c.conn.Read(ctx); err != nil {
			break
		}
	}
	eventually(t, "dropped", func() bool { return b.hub.Sessions() == 0 })
	if !strings.Contains(b.logs.String(), `"event":"link_lost"`) {
		t.Fatal("logged")
	}
}

func TestMessageLimits(t *testing.T) {
	b := newBed(t)
	ada := b.add("u-ada")
	b.push(domain)
	c, _ := b.connect(ada)
	for range MessageBurst + 5 {
		c.send(protocol.ICERequest{})
	}
	if code := c.closed(); code != protocol.CloseTooMany {
		t.Fatalf("a burst over 40: %d", code)
	}
	// A worker stuck on one request: the inbox fills, then 4429.
	c, _ = b.connect(ada)
	stuck := make(chan struct{})
	defer close(stuck)
	b.engine.setHandle(func(*Session, protocol.Message) (protocol.AckResult, *protocol.Error) { <-stuck; return nil, nil })
	for i := range InboxSize + 2 {
		c.send(protocol.Bye{CallID: "4f1c2b7e-9a3d-4e51-8b62-0d7f3a9c1e24"})
		if i%30 == 29 {
			b.clock.advance(2 * time.Second) // stay under the message rate: only the inbox fills
		}
	}
	if code := c.closed(); code != protocol.CloseTooMany {
		t.Fatalf("a full inbox: %d", code)
	}
	if b.hub.counters.RateLimited.Count(b.clock.now()) != 2 {
		t.Fatal("counted")
	}
}

func TestSocketLimitsPerAddressAndOverall(t *testing.T) {
	b := newBed(t, func(c *Config) { c.MaxSessions = 3 })
	addr := func(a string) http.Header { return http.Header{"X-Test-Addr": {a}} }
	var open []*client
	for i := range 3 {
		open = append(open, b.open(addr(fmt.Sprint("198.51.100.", i+1))))
	}
	if code := b.refusedSocket(addr("198.51.100.9")); code != protocol.CloseTooMany {
		t.Fatalf("over MAX_SESSIONS: %d", code)
	}
	for _, c := range open {
		c.conn.CloseNow()
	}
	eventually(t, "sockets closed", func() bool { return b.hub.total.Load() == 0 })

	b = newBed(t)
	for range SocketsPerIP {
		open = append(open, b.open(addr("2001:db8:1:2::1")))
	}
	if code := b.refusedSocket(addr("2001:db8:1:2::99")); code != protocol.CloseTooMany {
		t.Fatalf("a 21st socket from one /64: %d", code)
	}
	b.open(addr("2001:db8:1:3::1")).conn.CloseNow() // another /64 is another address

	b = newBed(t)
	for range UpgradesPerIP {
		b.open(addr("203.0.113.5")).conn.CloseNow()
	}
	if code := b.refusedSocket(addr("203.0.113.5")); code != protocol.CloseTooMany {
		t.Fatalf("a 31st upgrade in a minute: %d", code)
	}
}

func TestTooManyFailedConnectsBlockTheAddress(t *testing.T) {
	b := newBed(t)
	ada := b.add("u-ada")
	b.push(domain)
	h := http.Header{"X-Test-Addr": {"198.51.100.7"}}
	for i := range FailedConnects + 1 {
		c := b.open(h)
		c.send(protocol.ICERequest{})
		if code := c.closed(); code != protocol.CloseUnauthorized {
			t.Fatalf("failure %d: %d", i+1, code)
		}
	}
	if code := b.refusedSocket(h); code != protocol.CloseTooMany {
		t.Fatalf("blocked: %d", code)
	}
	if b.hub.counters.BlockedIPs.Count(b.clock.now()) != 1 || !strings.Contains(b.logs.String(), `"event":"address_blocked"`) {
		t.Fatal("counted and logged")
	}
	b.clock.advance(FailedWindow)
	b.hub.Prune()
	if b.hub.upgrades.Len() != 0 {
		t.Fatal("refilled upgrade counts are forgotten")
	}
	c := b.open(h)
	if a := c.ackFor(c.send(protocol.Connect{DeviceID: ada.id, Sig: ada.sign(c.hello.Nonce, host), Platform: "browser", AppVersion: "1"})); !a.OK {
		t.Fatal("unblocked after 15 minutes")
	}
}

// VOX-B-12 (December audit 2026-12-22): one office, one address. Once a device there has proven itself, the office may hold more than 20
// apps, and one broken app never cuts the others off, 911 included.
func TestAnOfficeBehindOneAddressIsNotCutOff(t *testing.T) {
	b := newBed(t)
	ada, broken := b.add("u-ada"), b.add("u-broken")
	b.push(domain)
	office := http.Header{"X-Test-Addr": {"203.0.113.40"}}
	works := func(d *device) *client {
		t.Helper()
		c := b.open(office)
		if a := c.ackFor(c.send(protocol.Connect{DeviceID: d.id, Sig: d.sign(c.hello.Nonce, host), Platform: "browser", AppVersion: "1"})); !a.OK {
			t.Fatalf("a good device was refused: %+v", a.Error)
		}
		return c
	}
	fails := func(id string) {
		t.Helper()
		c := b.open(office)
		c.send(protocol.Connect{DeviceID: id, Sig: ada.sign(c.hello.Nonce, "another.host"), Platform: "browser", AppVersion: "1"})
		if code := c.closed(); code != protocol.CloseUnauthorized {
			t.Fatalf("a broken device: %d", code)
		}
	}
	// One broken app counts once, before anybody there has proven a device: a gateway that has just started knows no address yet.
	for range FailedConnects + 5 {
		fails(broken.id)
	}
	first := works(ada)
	// Now the address is known: many broken apps, and the address is still open. It is in the log.
	for range FailedConnects + 5 {
		fails(newID())
	}
	works(ada)
	if !strings.Contains(b.logs.String(), `"event":"address_failing"`) || strings.Contains(b.logs.String(), `"event":"address_blocked"`) ||
		b.hub.counters.BlockedIPs.Count(b.clock.now()) != 0 {
		t.Fatal("named, not blocked")
	}
	first.conn.CloseNow()

	// More than 20 apps at once, and more than 30 connects a minute; but not without end.
	for range KnownSocketsPerIP - 1 {
		b.open(office)
	}
	if code := b.refusedSocket(office); code != protocol.CloseTooMany {
		t.Fatalf("socket %d from one address: %d", KnownSocketsPerIP+1, code)
	}
}

func TestAnAddressStaysKnownWhileADeviceIsThere(t *testing.T) {
	b := newBed(t)
	ada := b.add("u-ada")
	b.push(domain)
	c, _ := b.connect(ada)
	key := limits.IPKey(b.hub.Session(ada.id).ip)
	for range 30 { // a day and a bit, the gateway's own Prune in between
		b.clock.advance(time.Hour)
		b.hub.Prune()
	}
	if !b.hub.known.Has(key, b.clock.now()) {
		t.Fatal("forgotten while a device is connected from it")
	}
	b.clock.advance(20 * time.Hour)
	c.conn.CloseNow()
	eventually(t, "detached", func() bool { return b.hub.Sessions() == 0 })
	b.clock.advance(KnownFor - time.Minute)
	b.hub.Prune()
	if !b.hub.known.Has(key, b.clock.now()) {
		t.Fatal("forgotten within a day of the last device")
	}
	b.clock.advance(time.Minute)
	b.hub.Prune()
	if b.hub.known.Len() != 0 {
		t.Fatal("not forgotten")
	}
}

// Failed connects that name another device each time are an attack, not a broken app: an address nobody has proven a device from is blocked.
func TestManyUnknownDevicesBlockAnUnknownAddress(t *testing.T) {
	b := newBed(t)
	h := http.Header{"X-Test-Addr": {"198.51.100.8"}}
	for range FailedConnects + 1 {
		c := b.open(h)
		c.send(protocol.Connect{DeviceID: newID(), Sig: b.add("u-x").sign(c.hello.Nonce, host), Platform: "browser", AppVersion: "1"})
		if code := c.closed(); code != protocol.CloseUnauthorized {
			t.Fatalf("%d", code)
		}
	}
	if code := b.refusedSocket(h); code != protocol.CloseTooMany {
		t.Fatalf("blocked: %d", code)
	}
}

func TestTheDrain(t *testing.T) {
	b := newBed(t)
	ada, cy := b.add("u-ada"), b.add("u-cy")
	b.push(domain)
	idle, _ := b.connect(ada)
	busy, _ := b.connect(cy)
	b.engine.setCalls(cy.id, protocol.ResumedCall{CallID: "4f1c2b7e-9a3d-4e51-8b62-0d7f3a9c1e24", State: "active"})
	pending := b.open(nil) // hello read, no connect yet
	done := make(chan struct{})
	go func() { b.hub.Drain(context.Background()); close(done) }()
	if m := idle.next("going_away"); m.Body.(protocol.GoingAway).RetryAfterMS < 2000 || m.Body.(protocol.GoingAway).RetryAfterMS > 5000 {
		t.Fatalf("%+v", m)
	}
	if code := idle.closed(); code != protocol.CloseRestarting {
		t.Fatalf("%d", code)
	}
	if !b.hub.Draining() {
		t.Fatal("draining")
	}
	if _, r, _ := b.dial(nil); r == nil || r.StatusCode != 503 {
		t.Fatal("a new socket while draining")
	}
	pending.send(protocol.Connect{DeviceID: ada.id, Sig: ada.sign(pending.hello.Nonce, host), Platform: "browser", AppVersion: "1"})
	if code := pending.closed(); code != protocol.CloseRestarting {
		t.Fatalf("a connect while draining: %d", code)
	}
	b.engine.setCalls(cy.id)
	if code := busy.closed(); code != protocol.CloseRestarting {
		t.Fatalf("after its call: %d", code)
	}
	<-done
}

func TestADrainThatRunsOutOfTime(t *testing.T) {
	b := newBed(t)
	cy := b.add("u-cy")
	b.push(domain)
	busy, _ := b.connect(cy)
	b.engine.setCalls(cy.id, protocol.ResumedCall{CallID: "4f1c2b7e-9a3d-4e51-8b62-0d7f3a9c1e24", State: "active"})
	ctx, cancel := context.WithTimeout(context.Background(), 50*time.Millisecond)
	defer cancel()
	b.hub.Drain(ctx)
	if code := busy.closed(); code != protocol.CloseRestarting {
		t.Fatalf("%d", code)
	}
	if !strings.Contains(b.logs.String(), `"event":"drain_timeout"`) {
		t.Fatal("logged")
	}
}

func TestSeenListsKnownDevicesOnly(t *testing.T) {
	b := newBed(t)
	ada := b.add("u-ada")
	cy := b.add("u-cy")
	b.push(domain)
	c, _ := b.connect(ada)
	c.conn.CloseNow()
	b.connect(cy)
	b.devices = b.devices[1:] // ada leaves the registry
	b.push(domain)
	seen := b.hub.Seen()
	if len(seen) != 1 || seen[cy.id] == "" {
		t.Fatalf("%v", seen)
	}
	if _, err := time.Parse("2006-01-02T15:04:05.000Z", seen[cy.id]); err != nil {
		t.Fatal(err)
	}
}

func TestEntropyFailures(t *testing.T) {
	b := newBedWithRandom(t, iotest.ErrReader(errors.New("no entropy")))
	conn, _, err := b.dial(nil)
	if err != nil {
		t.Fatal(err)
	}
	if _, _, err := conn.Read(context.Background()); err == nil {
		t.Fatal("a hello without a nonce")
	}
	b = newBed(t)
	ada := b.add("u-ada")
	b.push(domain)
	c := b.open(nil)
	b.iceErr.Store(true)
	c.send(protocol.Connect{DeviceID: ada.id, Sig: ada.sign(c.hello.Nonce, host), Platform: "browser", AppVersion: "1"})
	if _, _, err := c.conn.Read(context.Background()); err == nil {
		t.Fatal("ready without ICE servers")
	}
	if !strings.Contains(b.logs.String(), `"event":"ready_failed"`) {
		t.Fatal("logged")
	}
	// Entropy enough for the nonce and none for the session id.
	b = newBedWithRandom(t, io.MultiReader(bytes.NewReader(make([]byte, devauth.NonceBytes)), iotest.ErrReader(errors.New("no entropy"))))
	ada = b.add("u-ada")
	b.push(domain)
	c = b.open(nil)
	c.send(protocol.Connect{DeviceID: ada.id, Sig: ada.sign(c.hello.Nonce, host), Platform: "browser", AppVersion: "1"})
	if _, _, err := c.conn.Read(context.Background()); err == nil || b.hub.Sessions() != 0 {
		t.Fatal("ready without a session id")
	}
}

func TestARequestThatIsNotAnUpgrade(t *testing.T) {
	b := newBed(t)
	req, _ := http.NewRequest("GET", b.srv.URL+"/v1/device", nil)
	req.Header.Set("Sec-WebSocket-Protocol", protocol.Subprotocol)
	resp, err := http.DefaultClient.Do(req)
	if err != nil || resp.StatusCode == 101 || resp.StatusCode < 400 {
		t.Fatalf("%v %v", err, resp)
	}
}

func TestTimingDefaults(t *testing.T) {
	d := Timings{}.withDefaults()
	if d.Connect != 10*time.Second || d.Ping != 25*time.Second || d.Idle != 60*time.Second || d.Write != 10*time.Second || d.Ack != 10*time.Second ||
		d.DrainPoll != time.Second {
		t.Fatalf("%+v", d)
	}
	if (Timings{Ping: time.Second}).withDefaults().Ping != time.Second {
		t.Fatal("a set timing is kept")
	}
}

func TestOriginPatternsAreEscaped(t *testing.T) {
	h := NewHub(Config{Origins: []string{"http://[fd00::1]:5183"}}, Deps{})
	if h.patterns[0] != `http://\[fd00::1\]:5183` {
		t.Fatal(h.patterns)
	}
}

// TestALineChangeWhileConnectingIsInReady: a push that changes the line between connect's lookup and the session's registration is in
// ready itself, and no line frame goes out before ready (a device takes ready's line as the newest).
func TestALineChangeWhileConnectingIsInReady(t *testing.T) {
	b := newBed(t)
	ada := b.add("u-ada")
	b.push(domain)
	pushed := make(chan struct{})
	hook := func() { ada.name = "Ada Park-Lee"; b.push(domain); close(pushed) }
	b.onICE.Store(&hook)
	c := b.open(nil)
	id := connectFrame(c, ada)
	m := c.recv()
	a, ok := m.Body.(protocol.Ack)
	if !ok || a.Ack != id {
		t.Fatalf("the first frame after connect is %s, not its ack", m.Type)
	}
	if l := a.Result.(protocol.Ready).Line; l.Name != "Ada Park-Lee" {
		t.Fatalf("ready carries the line from before the push: %+v", l)
	}
	<-pushed
	ice := c.send(protocol.ICERequest{})
	if m := c.recv(); m.Type != "ack" || m.Body.(protocol.Ack).Ack != ice {
		t.Fatalf("a %s after ready already carried the line", m.Type)
	}
}

// TestALineChangeJustAfterReadyIsSentOnce: a change recorded while ready is being written is sent once ready is out.
func TestALineChangeJustAfterReadyIsSentOnce(t *testing.T) {
	b := newBed(t)
	ada := b.add("u-ada")
	b.push(domain)
	c := b.open(nil)
	var once atomic.Bool
	b.engine.mu.Lock()
	b.engine.onCalls = func(device string) {
		// ready has taken its line and asks for the device's calls: the push lands here, and its Changed finds the session.
		if once.CompareAndSwap(false, true) {
			ada.name = "Ada Park-Lee"
			b.push(domain)
		}
	}
	b.engine.mu.Unlock()
	id := connectFrame(c, ada)
	a := c.ackFor(id)
	l := c.next("line").Body.(protocol.Line)
	if a.Result.(protocol.Ready).Line.Name != "Ada Park" || l.Name != "Ada Park-Lee" {
		t.Fatalf("ready %+v, then line %+v", a.Result.(protocol.Ready).Line, l)
	}
	ice := c.send(protocol.ICERequest{})
	if m := c.recv(); m.Type != "ack" || m.Body.(protocol.Ack).Ack != ice {
		t.Fatalf("a second %s for one change", m.Type)
	}
}

// TestASessionReplacedBeforeItAttachesNeverAttaches: session A is registered, then replaced by B before A reaches Attach. A must not
// attach after B, or the engine's last word for the device would be a closed session.
func TestASessionReplacedBeforeItAttachesNeverAttaches(t *testing.T) {
	b := newBed(t)
	ada := b.add("u-ada")
	b.push(domain)
	release := make(chan struct{})
	var first atomic.Bool
	b.engine.mu.Lock()
	b.engine.onCalls = func(string) {
		if first.CompareAndSwap(false, true) {
			<-release // A waits between registering and attaching
		}
	}
	b.engine.mu.Unlock()
	older := b.open(nil)
	connectFrame(older, ada)
	eventually(t, "A registered", func() bool { return b.hub.Session(ada.id) != nil })
	a := b.hub.Session(ada.id)
	newer, _ := b.connect(ada)
	eventually(t, "B attached", func() bool { return len(b.engine.snapshot().attached) == 1 })
	close(release)
	if code := older.closed(); code != protocol.CloseReplaced {
		t.Fatalf("%d", code)
	}
	eventually(t, "A's socket ended", func() bool {
		b.hub.mu.Lock()
		defer b.hub.mu.Unlock()
		_, open := b.hub.sockets[a]
		return !open
	})
	e := b.engine.snapshot()
	if len(e.attached) != 1 || e.attachedS[0] != b.hub.Session(ada.id) || e.attachedS[0] == a || len(e.detached) != 0 {
		t.Fatalf("the engine's last attach is not the current session: %d attaches, %d detaches", len(e.attached), len(e.detached))
	}
	if !newer.ackFor(newer.send(protocol.ICERequest{})).OK {
		t.Fatal("the newer session serves")
	}
}

// TestSeenIsNowWhileConnected: a device connected without a break is seen now, not when it connected (P3's sweep signs out browser
// devices unseen for 30 days); a device no longer connected was last seen when its session ended.
func TestSeenIsNowWhileConnected(t *testing.T) {
	b := newBed(t)
	ada, cy := b.add("u-ada"), b.add("u-cy")
	b.push(domain)
	c, _ := b.connect(ada)
	other, _ := b.connect(cy)
	b.clock.advance(time.Hour)
	left := b.clock.now()
	other.conn.Close(websocket.StatusNormalClosure, "")
	eventually(t, "cy disconnected", func() bool { return b.hub.Session(cy.id) == nil })
	b.clock.advance(31 * 24 * time.Hour)
	if !c.ackFor(c.send(protocol.ICERequest{})).OK {
		t.Fatal("ada is still connected")
	}
	seen := b.hub.Seen()
	if want := b.clock.now().UTC().Format(registry.TimeLayout); seen[ada.id] != want {
		t.Fatalf("ada, connected: %q, want %q", seen[ada.id], want)
	}
	if want := left.UTC().Format(registry.TimeLayout); seen[cy.id] != want {
		t.Fatalf("cy, gone an hour after connecting: %q, want %q", seen[cy.id], want)
	}
}

// LineChanged: the engine's word that a line reads differently now reaches the session at once, without waiting for a ping.
func TestLineChangedReachesTheSessionAtOnce(t *testing.T) {
	b := newBed(t)
	ada := b.add("u-ada")
	b.push(domain)
	c, ready := b.connect(ada)
	if ready.Line.State != "ready" {
		t.Fatalf("%+v", ready.Line)
	}
	b.engine.setReason("credential_refused")
	b.hub.LineChanged(ada.id)
	if l := c.next("line").Body.(protocol.Line); l.State != "unavailable" || l.Reason != "credential_refused" {
		t.Fatalf("%+v", l)
	}
	b.hub.LineChanged("00000000-0000-4000-8000-000000000000") // no session: nothing
}
