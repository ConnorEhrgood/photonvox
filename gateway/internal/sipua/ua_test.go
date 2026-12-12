package sipua

import (
	"bytes"
	"context"
	"io"
	"log/slog"
	"net"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/emiago/sipgo/sip"

	"github.com/ConnorEhrgood/photonvox/gateway/internal/fakefs"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/logx"
)

const (
	domain   = "a1.vox.test"
	password = "TESTONLYsipuaCanaryPassword-0042"
	device   = "6a9e2f14-3b7c-4d18-a5e0-9c4b2d7f1e36"
	device2  = "7b0f3025-4c8d-4e29-b6f1-0d5c3e8a2f47"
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

// handler records what the user agent tells it; incoming calls go to a function the test sets.
type handler struct {
	mu       sync.Mutex
	links    []bool
	changed  []string
	incoming func(*Incoming)
}

func (h *handler) Incoming(in *Incoming) {
	h.mu.Lock()
	f := h.incoming
	h.mu.Unlock()
	if f == nil {
		in.Respond(480, "Temporarily Unavailable")
		return
	}
	f(in)
}
func (h *handler) LinkChanged(up bool) {
	h.mu.Lock()
	defer h.mu.Unlock()
	h.links = append(h.links, up)
}
func (h *handler) RegistrationChanged(d string) {
	h.mu.Lock()
	defer h.mu.Unlock()
	h.changed = append(h.changed, d)
}
func (h *handler) set(f func(*Incoming)) { h.mu.Lock(); defer h.mu.Unlock(); h.incoming = f }

type bed struct {
	t    *testing.T
	fs   *fakefs.FS
	ua   *UA
	h    *handler
	logs *syncBuffer
}

func newBed(t *testing.T, tm Timings) *bed {
	t.Helper()
	fs, err := fakefs.New()
	if err != nil {
		t.Fatal(err)
	}
	fs.AddUser(domain, "201", password)
	b := &bed{t: t, fs: fs, h: &handler{}, logs: &syncBuffer{}}
	tm.Pace = max(tm.Pace, time.Millisecond)
	b.ua, err = New(Config{FSWS: fs.URL, UserAgent: "PhotonVox-gateway/test", Log: logx.New(b.logs, slog.LevelDebug), Timings: tm}, b.h)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		b.ua.Close()
		fs.Close()
		for _, canary := range []string{password, fakefs.FingerprintCanary, fakefs.CandidateCanary, fakefs.IcePwdCanary, "Authorization",
			"response="} {
			if strings.Contains(b.logs.String(), canary) {
				t.Errorf("the log holds %q:\n%s", canary, b.logs.String())
			}
		}
	})
	return b
}

func eventually(t *testing.T, what string, cond func() bool) {
	t.Helper()
	deadline := time.Now().Add(8 * time.Second)
	for !cond() {
		if time.Now().After(deadline) {
			t.Fatalf("never: %s", what)
		}
		time.Sleep(5 * time.Millisecond)
	}
}

func (b *bed) registered(aor string, n int) {
	b.t.Helper()
	eventually(b.t, aor+" registered", func() bool { return len(b.fs.Bindings(aor)) == n })
}

func TestRegisterWithDigestAndUnregister(t *testing.T) {
	b := newBed(t, Timings{})
	b.ua.Register(device, Binding{Domain: domain, Extension: "201", Credential: password})
	b.registered("201@"+domain, 1)
	eventually(t, "ok", func() bool { return b.ua.RegState(device) == RegOK })
	bind := b.fs.Bindings("201@" + domain)[0]
	if bind.CallID != device+"@vox-gateway" || bind.Contact.User != ContactUser(device) || bind.Contact.Host != ContactHost {
		t.Fatalf("binding %+v", bind)
	}
	regs := b.fs.Registers()
	if len(regs) != 2 || regs[0].Status != 401 || !regs[1].Authorized || regs[1].Expires != 300 {
		t.Fatalf("registers %+v", regs)
	}
	if ok, failed, pending := b.ua.Counts(); ok != 1 || failed != 0 || pending != 0 {
		t.Fatal(ok, failed, pending)
	}
	// Asking again for what is held does nothing.
	b.ua.Register(device, Binding{Domain: domain, Extension: "201", Credential: password})
	time.Sleep(50 * time.Millisecond)
	if n := len(b.fs.Registers()); n != 2 {
		t.Fatalf("%d REGISTERs", n)
	}
	b.ua.Unregister(device)
	b.registered("201@"+domain, 0)
	eventually(t, "forgotten", func() bool { return b.ua.RegState(device) == RegNone })
}

func TestRegisterRefused(t *testing.T) {
	b := newBed(t, Timings{Refused: 100 * time.Millisecond})
	b.fs.RefuseRegistrations(403)
	b.ua.Register(device, Binding{Domain: domain, Extension: "201", Credential: password})
	eventually(t, "refused", func() bool { return b.ua.RegState(device) == RegRefused })
	b.fs.RefuseRegistrations(0)
	eventually(t, "taken after the retry", func() bool { return b.ua.RegState(device) == RegOK })
	// A wrong password is refused the same way.
	b.ua.Register(device2, Binding{Domain: domain, Extension: "201", Credential: "TESTONLYwrongPassword-000000000"})
	eventually(t, "wrong password refused", func() bool { return b.ua.RegState(device2) == RegRefused })
}

func TestOutgoingWithProxyAuthAnsweredAndHungUp(t *testing.T) {
	b := newBed(t, Timings{})
	eventually(t, "link", func() bool { up, _ := b.ua.Connected(); return up })
	got := make(chan *Request, 4)
	o, err := b.ua.Invite(InviteParams{Domain: domain, Extension: "201", Password: password, To: "9196", Contact: ContactUser(device),
		SDP: []byte("v=0\r\n")}, func(r *Request) { got <- r; r.Respond(200, "OK") })
	if err != nil {
		t.Fatal(err)
	}
	var answered *Dialog
	for ev := range o.Events() {
		if ev.Dialog != nil {
			answered = ev.Dialog
		}
	}
	if answered == nil {
		t.Fatal("not answered")
	}
	invs := b.fs.Invites()
	if len(invs) != 2 || invs[0].Authorized || !invs[1].Authorized || !strings.HasPrefix(invs[1].RURI, "sip:9196@"+domain) {
		t.Fatalf("invites %+v", invs)
	}
	leg := b.fs.Leg(answered.CallID)
	select {
	case <-leg.Acked():
	case <-time.After(5 * time.Second):
		t.Fatal("the 200 was never ACKed (pinning)")
	}
	// A re-INVITE from the gateway (hold), then FreeSWITCH hangs up.
	res, err := answered.Do(context.Background(), sip.INVITE, []byte("v=0\r\na=sendonly\r\n"), "application/sdp")
	if err != nil || res.StatusCode != 200 || !strings.Contains(string(res.Body()), "a=recvonly") {
		t.Fatalf("%v %v", err, res)
	}
	if err := leg.Bye(); err != nil {
		t.Fatal(err)
	}
	r := <-got
	if r.Method != "BYE" {
		t.Fatal(r.Method)
	}
}

func TestIncomingAnswered(t *testing.T) {
	b := newBed(t, Timings{})
	b.ua.Register(device, Binding{Domain: domain, Extension: "201", Credential: password})
	b.registered("201@"+domain, 1)
	confirmedCh := make(chan error, 1)
	b.h.set(func(in *Incoming) {
		if DeviceOf(in.User()) != device {
			in.Respond(404, "Not Found")
			return
		}
		// FreeSWITCH addresses a registered contact: the Request-URI and To are both the contact, on 127.0.0.1, never the domain.
		if in.req.Recipient.Host != ContactHost || in.req.To().Address.Host != ContactHost || in.req.To().Address.User != in.User() {
			t.Errorf("INVITE to %s, To %s", in.req.Recipient.String(), in.req.To().Address.String())
		}
		in.Respond(180, "Ringing")
		_, confirmed, err := in.Answer([]byte("v=0\r\n"), func(r *Request) { r.Respond(200, "OK") })
		if err != nil {
			confirmedCh <- err
			return
		}
		confirmedCh <- <-confirmed
	})
	name := "Ada Park"
	o := b.fs.Originate("201@"+domain, fakefs.OriginateOptions{FromNumber: "202", FromName: &name})
	select {
	case leg := <-o.Answered():
		if err := <-confirmedCh; err != nil {
			t.Fatal(err)
		}
		if err := leg.Bye(); err != nil {
			t.Fatal(err)
		}
	case <-time.After(5 * time.Second):
		t.Fatal("not answered")
	}
}

func TestReconnectReregistersWithoutDuplicates(t *testing.T) {
	b := newBed(t, Timings{BackoffMin: 20 * time.Millisecond})
	b.ua.Register(device, Binding{Domain: domain, Extension: "201", Credential: password})
	b.ua.Register(device2, Binding{Domain: domain, Extension: "201", Credential: password})
	b.registered("201@"+domain, 2)
	before := len(b.fs.Registers())
	b.fs.DropConnections()
	eventually(t, "re-registered", func() bool { return len(b.fs.Registers()) >= before+4 })
	b.registered("201@"+domain, 2)
	b.h.mu.Lock()
	links := append([]bool(nil), b.h.links...)
	b.h.mu.Unlock()
	if len(links) < 2 || links[len(links)-2] {
		t.Fatalf("links %v: the loss was not seen", links)
	}
}

// A FreeSWITCH that answers slowly: within the request time the registration is taken; past it, it fails and is tried again later.
func TestSlowAnswers(t *testing.T) {
	b := newBed(t, Timings{Request: 300 * time.Millisecond, Retry: 50 * time.Millisecond})
	b.fs.SetDelay(100 * time.Millisecond)
	b.ua.Register(device, Binding{Domain: domain, Extension: "201", Credential: password})
	eventually(t, "taken slowly", func() bool { return b.ua.RegState(device) == RegOK })
	b.fs.SetDelay(time.Second)
	b.ua.Register(device, Binding{Domain: domain, Extension: "201", Credential: password + "x"})
	eventually(t, "failed", func() bool { return b.ua.RegState(device) == RegFailed })
	if _, failed, _ := b.ua.Counts(); failed != 1 {
		t.Fatal(failed)
	}
	b.fs.SetDelay(0)
	b.fs.AddUser(domain, "201", password+"x")
	eventually(t, "taken on the retry", func() bool { return b.ua.RegState(device) == RegOK })
}

// Shutdown ends every registration (Expires: 0) before it returns.
func TestShutdownUnregisters(t *testing.T) {
	b := newBed(t, Timings{})
	b.ua.Register(device, Binding{Domain: domain, Extension: "201", Credential: password})
	b.ua.Register(device2, Binding{Domain: domain, Extension: "201", Credential: password})
	b.registered("201@"+domain, 2)
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	b.ua.Shutdown(ctx)
	if n := len(b.fs.Bindings("201@" + domain)); n != 0 {
		t.Fatalf("%d left", n)
	}
}

// A FreeSWITCH that takes the TCP connect but never answers (a hung sofia, the wrong port) is never connected: no LinkChanged, Connected
// false throughout (review 2026-12-12: the link was marked up at the TCP connect, so every line flapped ready and unavailable).
func TestALinkThatNeverAnswersIsNeverUp(t *testing.T) {
	ln, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	defer ln.Close()
	accepted := make(chan struct{}, 64)
	go func() {
		for {
			c, err := ln.Accept()
			if err != nil {
				return
			}
			accepted <- struct{}{}
			go io.Copy(io.Discard, c) // reads what comes, answers nothing
		}
	}()
	h := &handler{}
	tm := Timings{BackoffMin: 10 * time.Millisecond, BackoffMax: 50 * time.Millisecond, Ping: 200 * time.Millisecond}
	logs := &syncBuffer{}
	ua, err := New(Config{FSWS: "ws://" + ln.Addr().String(), Timings: tm, Log: logx.New(logs, slog.LevelDebug)}, h)
	if err != nil {
		t.Fatal(err)
	}
	defer ua.Close()
	select {
	case <-accepted:
	case <-time.After(5 * time.Second):
		t.Fatal("never dialed")
	}
	for end := time.Now().Add(time.Second); time.Now().Before(end); time.Sleep(5 * time.Millisecond) {
		if up, _ := ua.Connected(); up {
			t.Fatal("connected to a FreeSWITCH that never answered")
		}
	}
	ua.Register(device, Binding{Domain: domain, Extension: "201", Credential: password})
	if st := ua.RegState(device); st != RegPending {
		t.Fatalf("registration %v", st)
	}
	h.mu.Lock()
	defer h.mu.Unlock()
	if len(h.links) != 0 {
		t.Fatalf("LinkChanged %v", h.links)
	}
	// The supervisor says so (P6b): FreeSWITCH did not answer in time.
	if !strings.Contains(logs.String(), `"event":"fs_unreachable"`) || !strings.Contains(logs.String(), `"reason":"timeout"`) {
		t.Fatalf("logs:\n%s", logs.String())
	}
}

// A REGISTER in flight when the connection drops (its answer lost with it) fails at once, and the device registers again as soon as the
// connection is back, not after the request time (10 s): review 2026-12-12, which found the reconnect tests failing now and then when
// the drop came between fakefs's binding and its 200 reaching the gateway.
func TestARegisterCutByTheDropIsSentAgainAtOnce(t *testing.T) {
	b := newBed(t, Timings{BackoffMin: 20 * time.Millisecond})
	b.ua.Register(device, Binding{Domain: domain, Extension: "201", Credential: password})
	b.registered("201@"+domain, 1)
	b.ua.Unregister(device)
	b.registered("201@"+domain, 0)
	b.fs.SetDelay(500 * time.Millisecond)
	n := len(b.fs.Registers())
	b.ua.Register(device2, Binding{Domain: domain, Extension: "201", Credential: password})
	time.Sleep(150 * time.Millisecond) // the REGISTER is at fakefs, waiting
	b.fs.DropConnections()
	b.fs.SetDelay(0)
	start := time.Now()
	b.registered("201@"+domain, 1)
	if took := time.Since(start); took > 3*time.Second {
		t.Fatalf("registered again after %v", took)
	}
	if len(b.fs.Registers()) <= n {
		t.Fatal("no REGISTER")
	}
}
