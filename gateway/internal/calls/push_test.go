package calls_test

// Calls that ring when the app is closed (docs/ARCHITECTURE.md §18a, decision 22; docs/A3-ANDROID.md): a device the registry wakes by push stays
// registered with FreeSWITCH with no session; an INVITE for it is held (180 at once), the push goes out within 200 ms (a fake FCM and token
// endpoint, the real sender), and the call is the app's when it connects and claims it; it is canceled (an FCM cancel) when the caller hangs up or
// another registration answers before the app has it. No token, no push credential, a token FCM no longer knows: the A1 behavior (480).

import (
	"context"
	"crypto/rand"
	"crypto/rsa"
	"crypto/x509"
	"encoding/json"
	"encoding/pem"
	"errors"
	"fmt"
	"io"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/emiago/sipgo/sip"

	"github.com/ConnorEhrgood/photonvox/gateway/internal/calls"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/fakedevice"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/fakefs"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/logx"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/protocol"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/push/fcm"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/turn"
)

const (
	pushCanary   = "TESTONLY-fcm-token" // every token in these tests starts with it: it must never reach a log line or a frame
	accessCanary = "TESTONLY.access.token.canary."
	tokenA       = pushCanary + ":APA91bTESTONLYnotARealRegistrationToken0001"
	tokenB       = pushCanary + ":APA91bTESTONLYnotARealRegistrationToken0002"
)

// ---- a fake FCM and token endpoint ----

type fcmMsg struct {
	at          time.Time
	token, auth string
	data        map[string]string
	priority    string
	ttl         string
	collapse    string
}

type fakeFCM struct {
	logs   *syncBuffer
	t      *testing.T
	srv    *httptest.Server
	mu     sync.Mutex
	msgs   []fcmMsg
	answer func(n int, token string) (status int, body string) // nil: 200
}

func newFakeFCM(t *testing.T) *fakeFCM {
	f := &fakeFCM{t: t, logs: &syncBuffer{}}
	f.srv = httptest.NewServer(http.HandlerFunc(f.serve))
	t.Cleanup(f.srv.Close)
	return f
}

func (f *fakeFCM) serve(w http.ResponseWriter, r *http.Request) {
	body, _ := io.ReadAll(r.Body)
	if r.URL.Path == "/token" {
		json.NewEncoder(w).Encode(map[string]any{"access_token": accessCanary + "1", "expires_in": 3600, "token_type": "Bearer"})
		return
	}
	var m struct {
		Message struct {
			Token   string            `json:"token"`
			Data    map[string]string `json:"data"`
			Android struct {
				Priority    string `json:"priority"`
				TTL         string `json:"ttl"`
				CollapseKey string `json:"collapse_key"`
			} `json:"android"`
		} `json:"message"`
	}
	if r.URL.Path != "/v1/projects/photonvox-test/messages:send" || json.Unmarshal(body, &m) != nil {
		f.t.Errorf("FCM got %s: %s", r.URL.Path, body)
		w.WriteHeader(400)
		return
	}
	f.mu.Lock()
	f.msgs = append(f.msgs, fcmMsg{at: time.Now(), token: m.Message.Token, auth: r.Header.Get("Authorization"), data: m.Message.Data,
		priority: m.Message.Android.Priority, ttl: m.Message.Android.TTL, collapse: m.Message.Android.CollapseKey})
	n := len(f.msgs)
	f.mu.Unlock()
	if f.answer != nil {
		if status, answer := f.answer(n, m.Message.Token); status != 200 {
			w.WriteHeader(status)
			io.WriteString(w, answer)
			return
		}
	}
	io.WriteString(w, `{"name":"projects/photonvox-test/messages/1"}`)
}

func (f *fakeFCM) all() []fcmMsg {
	f.mu.Lock()
	defer f.mu.Unlock()
	return append([]fcmMsg(nil), f.msgs...)
}

// wait waits for n messages (at least) and returns them all.
func (f *fakeFCM) wait(n int) []fcmMsg {
	f.t.Helper()
	deadline := time.Now().Add(8 * time.Second)
	for len(f.all()) < n {
		if time.Now().After(deadline) {
			f.t.Fatalf("FCM got %d messages, not %d: %+v", len(f.all()), n, f.all())
		}
		time.Sleep(2 * time.Millisecond)
	}
	return f.all()
}

// quiet checks that no more than n messages arrive in the next moment.
func (f *fakeFCM) quiet(n int) {
	f.t.Helper()
	time.Sleep(150 * time.Millisecond)
	if got := f.all(); len(got) != n {
		f.t.Fatalf("FCM got %d messages, want %d: %+v", len(got), n, got)
	}
}

var (
	accountOnce sync.Once
	accountJSON []byte
)

// sender is the real FCM sender, pointed at the fake.
func (f *fakeFCM) sender(backoff ...time.Duration) *fcm.Sender {
	accountOnce.Do(func() {
		key, err := rsa.GenerateKey(rand.Reader, 2048)
		if err != nil {
			panic(err)
		}
		der, _ := x509.MarshalPKCS8PrivateKey(key)
		accountJSON, _ = json.Marshal(map[string]string{"type": "service_account", "project_id": "photonvox-test", "private_key_id": "key-id-0001",
			"private_key":  string(pem.EncodeToMemory(&pem.Block{Type: "PRIVATE KEY", Bytes: der})),
			"client_email": "vox-gateway@photonvox-test.iam.gserviceaccount.com", "token_uri": "https://oauth2.example.test/token"})
	})
	account, err := fcm.ParseAccount(accountJSON)
	if err != nil {
		f.t.Fatal(err)
	}
	cfg := fcm.Config{Account: account, Endpoint: f.srv.URL, TokenURL: f.srv.URL + "/token", Log: logx.New(f.logs, slog.LevelDebug)}
	if len(backoff) > 0 {
		cfg.Backoff = backoff
	}
	s, err := fcm.New(cfg)
	if err != nil {
		f.t.Fatal(err)
	}
	return s
}

// withFCM gives the bed the real sender, pointed at f, logging to the bed's own log (so the canary sweep reads its lines too).
func withFCM(f *fakeFCM, backoff ...time.Duration) func(*bedOptions) {
	return func(o *bedOptions) { o.pusher, o.logs = f.sender(backoff...), f.logs }
}

// sleeper makes a line a device the registry wakes by push (an Android app).
func (b *bed) sleeper(user, domain, token string) *line {
	l := b.add(user, domain)
	l.push, l.platform = token, "android"
	return l
}

func ptr(s string) *string { return &s }

// b0Minter is a TURN minter like the bed's, for a test that wraps the bed's ICE.
func b0Minter() *turn.Minter {
	return &turn.Minter{Secret: turnSecret, TTL: 4 * time.Hour, STUN: []string{"stun:10.10.0.60:3478"}, TURN: []string{"turn:10.10.0.60:3478"}, Random: rand.Reader}
}

func (b *bed) originate(l *line) *fakefs.Origination {
	return b.fs.Originate(l.aor(), fakefs.OriginateOptions{FromNumber: "+15551234567", FromName: ptr("Ada Park")})
}

// ---- the call flow ----

func TestACallForASleepingDeviceIsHeldPushedWithinTwoHundredMillisecondsAndClaimedWhenTheAppConnects(t *testing.T) {
	f := newFakeFCM(t)
	b := newBed(t, withFCM(f))
	l := b.sleeper("u-ada", domainA, tokenA)
	b.push(domainA)
	b.registered(l, 1) // registered with FreeSWITCH, though no session holds the device

	start := time.Now()
	o := b.originate(l)
	msgs := f.wait(1)
	if took := msgs[0].at.Sub(start); took > 200*time.Millisecond {
		t.Errorf("the push left %v after the INVITE; the time box is 200 ms", took)
	}
	m := msgs[0]
	callID := m.data["c"]
	if m.token != tokenA || m.priority != "HIGH" || m.ttl != "30s" || m.collapse != callID || m.auth != "Bearer "+accessCanary+"1" ||
		fmt.Sprint(m.data) != fmt.Sprint(map[string]string{"t": "call", "c": callID, "n": "+15551234567", "name": "Ada Park"}) {
		t.Fatalf("the push: %+v", m)
	}
	b.eventually("the caller hears ringing", func() bool { return o.Forks[0].Saw(180) })
	b.eventually("the push is counted", func() bool { st := b.engine.PushStatus(); return st.Enabled && st.Sent == 1 && st.Claimed == 0 })

	d := b.connect(l) // the app is up: it connects and claims the call
	if len(d.Ready.Calls) != 0 {
		t.Fatalf("a call held for a push reaches the device as a ring, not in ready.calls: %+v", d.Ready.Calls)
	}
	r := b.next(d, "ring").Body.(protocol.Ring)
	if r.CallID != callID || r.From.Number != "+15551234567" || r.From.Name != "Ada Park" || !strings.HasPrefix(r.SDP, "v=0") || len(r.ICE.Servers) == 0 {
		t.Fatalf("the ring %+v", r)
	}
	a, err := d.Request(context.Background(), protocol.Answer{CallID: r.CallID, SDP: fakedevice.SDP("")})
	if err != nil || !a.OK {
		t.Fatalf("answer: %v %+v", err, a)
	}
	select {
	case leg := <-o.Answered():
		leg.Bye()
	case <-time.After(5 * time.Second):
		t.Fatal("FreeSWITCH never got the answer")
	}
	m1 := b.next(d, "bye").Body.(protocol.Bye)
	if m1.CallID != callID {
		t.Fatalf("%+v", m1)
	}
	f.quiet(1) // answered: no cancel push
	if st := b.engine.PushStatus(); st.Claimed != 1 || st.Unclaimed != 0 || st.Sent != 1 || st.Canceled != 0 {
		t.Fatalf("%+v", st)
	}
	if !strings.Contains(b.logs.String(), `"event":"call_held"`) {
		t.Fatal("the held call is not in the log")
	}
}

func TestTheCallerHangingUpBeforeTheAppConnectsSendsACancelPushAfterTheCallPush(t *testing.T) {
	f := newFakeFCM(t)
	b := newBed(t, withFCM(f))
	l := b.sleeper("u-ada", domainA, tokenA)
	b.push(domainA)
	b.registered(l, 1)
	o := b.originate(l)
	f.wait(1)
	o.Cancel(false) // the caller hung up
	msgs := f.wait(2)
	call, cancel := msgs[0], msgs[1]
	if call.data["t"] != "call" || cancel.data["t"] != "cancel" || cancel.data["c"] != call.data["c"] || cancel.data["r"] != "gone" ||
		len(cancel.data) != 3 || cancel.collapse != call.collapse || cancel.token != tokenA || cancel.priority != "HIGH" {
		t.Fatalf("%+v", msgs)
	}
	if err := o.Wait(5 * time.Second); err != nil {
		t.Fatal(err)
	}
	// The app comes up afterwards: the call is gone, nothing rings.
	d := b.connect(l)
	if len(d.Ready.Calls) != 0 {
		t.Fatalf("%+v", d.Ready.Calls)
	}
	if m, err := d.Next(shortCtx(t, 200*time.Millisecond), "ring"); err == nil {
		t.Fatalf("a ring for a call that ended: %+v", m)
	}
	if st := b.engine.PushStatus(); st.Claimed != 0 || st.Unclaimed != 1 || st.Sent != 1 || st.Canceled != 1 {
		t.Fatalf("%+v", st)
	}
}

func shortCtx(t *testing.T, d time.Duration) context.Context {
	ctx, cancel := context.WithTimeout(context.Background(), d)
	t.Cleanup(cancel)
	return ctx
}

func TestAnotherRegistrationAnsweringFirstSendsACancelPushToo(t *testing.T) {
	f := newFakeFCM(t)
	b := newBed(t, withFCM(f))
	l := b.sleeper("u-ada", domainA, tokenA)
	b.push(domainA)
	b.registered(l, 1)
	o := b.originate(l)
	f.wait(1)
	o.Cancel(true) // the desk phone answered: Reason SIP;cause=200
	msgs := f.wait(2)
	if msgs[1].data["t"] != "cancel" || msgs[1].data["c"] != msgs[0].data["c"] || msgs[1].data["r"] != "answered" {
		t.Fatalf("%+v", msgs)
	}
	b.eventually("the call ended", func() bool { return b.engine.PushStatus().Unclaimed == 1 })
}

// One person, two phones with the app: taken on the open one, the closed one is told it was answered, never that it was missed.
func TestACallTakenOnAnotherDeviceSaysAnsweredToTheOneThatSleeps(t *testing.T) {
	f := newFakeFCM(t)
	b := newBed(t, withFCM(f))
	open, asleep := b.add("u-ada", domainA), b.sleeper("u-ada", domainA, tokenA)
	b.push(domainA)
	d := b.connect(open)
	b.registered(open, 2)
	o := b.originate(open)
	r := b.next(d, "ring").Body.(protocol.Ring)
	call := f.wait(1)[0]
	if a, err := d.Request(context.Background(), protocol.Answer{CallID: r.CallID, SDP: fakedevice.SDP("")}); err != nil || !a.OK {
		t.Fatalf("%v %+v", err, a)
	}
	<-o.Answered()
	msgs := f.wait(2)
	if c := msgs[1]; c.token != tokenA || c.data["t"] != "cancel" || c.data["c"] != call.data["c"] || c.data["r"] != "answered" {
		t.Fatalf("%+v", msgs)
	}
	b.eventually("the sleeping device's call ended", func() bool { return len(b.engine.Calls(asleep.id)) == 0 })
	f.quiet(2)
}

func TestARingThatRunsOutSaysGone(t *testing.T) {
	f := newFakeFCM(t)
	tm := fast().timings
	tm.Ring = 300 * time.Millisecond
	b := newBed(t, withFCM(f), func(o *bedOptions) { o.timings = tm })
	l := b.sleeper("u-ada", domainA, tokenA)
	b.push(domainA)
	b.registered(l, 1)
	o := b.originate(l)
	if msgs := f.wait(2); msgs[1].data["t"] != "cancel" || msgs[1].data["r"] != "gone" {
		t.Fatalf("%+v", msgs)
	}
	if err := o.Wait(5 * time.Second); err != nil || !o.Forks[0].Saw(408) {
		t.Fatalf("%v %d", err, o.Forks[0].Status())
	}
}

func TestACallTheAppAlreadyHoldsIsToldOverTheSocketAndNeedsNoCancelPush(t *testing.T) {
	f := newFakeFCM(t)
	b := newBed(t, withFCM(f))
	l := b.sleeper("u-ada", domainA, tokenA)
	b.push(domainA)
	b.registered(l, 1)
	o := b.originate(l)
	f.wait(1)
	d := b.connect(l)
	r := b.next(d, "ring").Body.(protocol.Ring)
	o.Cancel(false)
	n := b.next(d, "cancel").Body.(protocol.CancelNotice)
	if n.CallID != r.CallID || n.Reason != "caller_gone" {
		t.Fatalf("%+v", n)
	}
	f.quiet(1)
	if st := b.engine.PushStatus(); st.Claimed != 1 || st.Canceled != 0 {
		t.Fatalf("%+v", st)
	}
}

func TestACallTheAppHeldWhenItsSocketWentIsCanceledByPush(t *testing.T) {
	f := newFakeFCM(t)
	tm := fast().timings
	tm.Grace = 5 * time.Second
	b := newBed(t, withFCM(f), func(o *bedOptions) { o.timings = tm })
	l := b.sleeper("u-ada", domainA, tokenA)
	b.push(domainA)
	b.registered(l, 1)
	o := b.originate(l)
	f.wait(1)
	d := b.connect(l)
	b.next(d, "ring")
	d.Drop() // the socket went with the call ringing
	time.Sleep(100 * time.Millisecond)
	o.Cancel(false)
	msgs := f.wait(2)
	if msgs[1].data["t"] != "cancel" {
		t.Fatalf("%+v", msgs)
	}
}

func TestAConnectedDeviceIsRungDirectlyAndNothingIsPushed(t *testing.T) {
	f := newFakeFCM(t)
	b := newBed(t, withFCM(f))
	l := b.sleeper("u-ada", domainA, tokenA)
	b.push(domainA)
	d := b.connect(l)
	b.registered(l, 1)
	o, r := b.ring(d, l, fakefs.OriginateOptions{})
	o.Cancel(false)
	n := b.next(d, "cancel").Body.(protocol.CancelNotice)
	if n.CallID != r.CallID {
		t.Fatalf("%+v", n)
	}
	f.quiet(0)
}

func TestACallThatRingsOutIsCanceledByPush(t *testing.T) {
	f := newFakeFCM(t)
	tm := fast().timings
	tm.Ring = 300 * time.Millisecond
	b := newBed(t, withFCM(f), func(o *bedOptions) { o.timings = tm })
	l := b.sleeper("u-ada", domainA, tokenA)
	b.push(domainA)
	b.registered(l, 1)
	o := b.originate(l)
	msgs := f.wait(2)
	if msgs[0].data["t"] != "call" || msgs[1].data["t"] != "cancel" {
		t.Fatalf("%+v", msgs)
	}
	if err := o.Wait(5 * time.Second); err != nil || o.Forks[0].Status() != 408 {
		t.Fatalf("%v %d", err, o.Forks[0].Status())
	}
}

func TestADeviceStaysRegisteredWithNoSessionForAsLongAsTheRegistryWakesIt(t *testing.T) {
	f := newFakeFCM(t)
	b := newBed(t, withFCM(f))
	app := b.sleeper("u-ada", domainA, tokenA)
	web := b.add("u-cy", domainA) // a browser: registered while connected and for the grace after (D12), then not
	b.push(domainA)
	b.registered(app, 1)
	d := b.connect(app)
	w := b.connect(web)
	b.registered(web, 1)
	d.Close()
	w.Close()
	b.registered(web, 0) // the grace is 400 ms in the bed
	time.Sleep(2 * time.Second)
	if n := len(b.fs.Bindings(app.aor())); n != 1 {
		t.Fatalf("the app's registration lapsed with its session: %d", n)
	}
	// Restarted, the gateway registers it again before anyone connects (serve calls SyncPush at start).
	b.restart()
	b.registered(app, 1)
}

func TestAGatewayWithNoPushCredentialLeavesAWakeDeviceAsA1Did(t *testing.T) {
	b := newBed(t) // NoPush
	l := b.sleeper("u-ada", domainA, tokenA)
	b.push(domainA)
	time.Sleep(300 * time.Millisecond)
	if n := len(b.fs.Bindings(l.aor())); n != 0 {
		t.Fatalf("registered with no way to wake it: %d", n)
	}
	d := b.connect(l)
	b.registered(l, 1)
	d.Close()
	b.registered(l, 0)
	if st := b.engine.PushStatus(); st.Enabled {
		t.Fatalf("%+v", st)
	}
}

func TestADeviceWithNoTokenIsNotWokenWhateverTheGatewayCanDo(t *testing.T) {
	f := newFakeFCM(t)
	b := newBed(t, withFCM(f))
	l := b.add("u-ada", domainA)
	l.platform = "android" // an app with no push registered: wake none
	b.push(domainA)
	d := b.connect(l)
	b.registered(l, 1)
	d.Close()
	b.registered(l, 0)
	f.quiet(0)
}

func TestAnAutoAnswerInviteToASleepingDeviceIsRefusedAndNothingIsPushed(t *testing.T) {
	f := newFakeFCM(t)
	b := newBed(t, withFCM(f))
	l := b.sleeper("u-ada", domainA, tokenA)
	b.push(domainA)
	b.registered(l, 1)
	o := b.fs.Originate(l.aor(), fakefs.OriginateOptions{FromNumber: "202",
		Headers: []sip.Header{sip.NewHeader("Call-Info", "<sip:"+domainA+">;answer-after=0")}})
	if err := o.Wait(5 * time.Second); err != nil || !o.Forks[0].Saw(480) {
		t.Fatalf("%v %d", err, o.Forks[0].Status())
	}
	f.quiet(0)
}

func TestAnOfferTheContractRefusesIsAnswered488AndNothingIsPushed(t *testing.T) {
	f := newFakeFCM(t)
	b := newBed(t, withFCM(f))
	l := b.sleeper("u-ada", domainA, tokenA)
	b.push(domainA)
	b.registered(l, 1)
	o := b.fs.Originate(l.aor(), fakefs.OriginateOptions{FromNumber: "202", NoSDP: true})
	if err := o.Wait(5 * time.Second); err != nil || !o.Forks[0].Saw(488) {
		t.Fatalf("%v %d", err, o.Forks[0].Status())
	}
	f.quiet(0)
}

func TestAFourthCallForASleepingDeviceIsBusyAndTheThreeHeldAreAllClaimed(t *testing.T) {
	f := newFakeFCM(t)
	b := newBed(t, withFCM(f))
	l := b.sleeper("u-ada", domainA, tokenA)
	b.push(domainA)
	b.registered(l, 1)
	var held []*fakefs.Origination
	for i := 0; i < protocol.MaxCalls; i++ {
		held = append(held, b.originate(l))
		f.wait(i + 1)
	}
	fourth := b.originate(l)
	if err := fourth.Wait(5 * time.Second); err != nil || !fourth.Forks[0].Saw(486) {
		t.Fatalf("%v %d", err, fourth.Forks[0].Status())
	}
	f.quiet(protocol.MaxCalls)
	d := b.connect(l)
	seen := map[string]bool{}
	for range held {
		seen[b.next(d, "ring").Body.(protocol.Ring).CallID] = true
	}
	if len(seen) != protocol.MaxCalls {
		t.Fatalf("%d rings for %d held calls", len(seen), protocol.MaxCalls)
	}
	for _, m := range f.all() {
		if !seen[m.data["c"]] {
			t.Errorf("a push names a call that was not rung: %v", m.data)
		}
	}
}

// ---- when the push does not work ----

func TestACallStaysHeldAndClaimableWhenFCMKeepsFailing(t *testing.T) {
	f := newFakeFCM(t)
	f.answer = func(int, string) (int, string) { return 503, `{"error":{"code":503,"status":"UNAVAILABLE"}}` }
	b := newBed(t, withFCM(f, time.Millisecond, time.Millisecond))
	l := b.sleeper("u-ada", domainA, tokenA)
	b.push(domainA)
	b.registered(l, 1)
	o := b.originate(l)
	f.wait(3) // the push and its two retries
	b.eventually("the failure is counted", func() bool { return b.engine.PushStatus().Failed == 1 })
	d := b.connect(l) // the app got there some other way
	r := b.next(d, "ring").Body.(protocol.Ring)
	o.Cancel(false)
	b.next(d, "cancel")
	f.quiet(3) // the cancel was told over the socket, and no cancel push is sent for a call push that never went
	if r.CallID == "" {
		t.Fatal("no call id")
	}
}

func TestACancelPushIsNotSentForACallPushThatNeverWent(t *testing.T) {
	f := newFakeFCM(t)
	f.answer = func(int, string) (int, string) { return 400, `{"error":{"code":400,"status":"INVALID_ARGUMENT"}}` }
	b := newBed(t, withFCM(f))
	l := b.sleeper("u-ada", domainA, tokenA)
	b.push(domainA)
	b.registered(l, 1)
	o := b.originate(l)
	f.wait(1)
	b.eventually("the failure is counted", func() bool { return b.engine.PushStatus().Failed == 1 })
	o.Cancel(false)
	if err := o.Wait(5 * time.Second); err != nil {
		t.Fatal(err)
	}
	b.eventually("the call ended unclaimed", func() bool { return b.engine.PushStatus().Unclaimed == 1 })
	f.quiet(1)
}

func TestATokenFCMNoLongerKnowsEndsTheDevicesRegistrationUntilANewTokenComes(t *testing.T) {
	f := newFakeFCM(t)
	f.answer = func(_ int, token string) (int, string) {
		if token == tokenA {
			return 404, `{"error":{"code":404,"status":"NOT_FOUND","details":[{"errorCode":"UNREGISTERED"}]}}`
		}
		return 200, ""
	}
	b := newBed(t, withFCM(f))
	l := b.sleeper("u-ada", domainA, tokenA)
	b.push(domainA)
	b.registered(l, 1)
	o := b.originate(l)
	f.wait(1)
	b.registered(l, 0) // the app was uninstalled: nothing more is sent to it, and it is no longer registered
	if st := b.engine.PushStatus(); st.InvalidTokens != 1 {
		t.Fatalf("%+v", st)
	}
	if ids := b.engine.Unwakeable(); len(ids) != 1 || ids[0] != l.id { // vox-api can say so (VOX-B-14)
		t.Fatalf("unwakeable %v", ids)
	}
	o.Cancel(false)
	f.quiet(1)
	// The same token in the next snapshot changes nothing; a new one (the app re-registered) brings the registration back.
	b.push(domainA)
	time.Sleep(200 * time.Millisecond)
	if n := len(b.fs.Bindings(l.aor())); n != 0 {
		t.Fatalf("registered again on the token FCM refused: %d", n)
	}
	l.push = tokenB
	b.push(domainA)
	b.registered(l, 1)
	if ids := b.engine.Unwakeable(); ids == nil || len(ids) != 0 {
		t.Fatalf("unwakeable %v", ids)
	}
	o2 := b.originate(l)
	msgs := f.wait(2)
	if msgs[1].token != tokenB {
		t.Fatalf("%+v", msgs[1])
	}
	o2.Cancel(false)
}

// ---- the registry changes under a held call ----

func TestSigningADeviceOutEndsItsHeldCallAndItsRegistration(t *testing.T) {
	f := newFakeFCM(t)
	b := newBed(t, withFCM(f))
	l := b.sleeper("u-ada", domainA, tokenA)
	b.push(domainA)
	b.registered(l, 1)
	o := b.originate(l)
	f.wait(1)
	l.state = "signed_out"
	b.push(domainA)
	b.registered(l, 0)
	msgs := f.wait(3)[1:] // the held call ended: the app is told by push, with no reason (the caller may still ring other phones); and that it was signed out
	if msgs[0].data["t"] != "cancel" {
		msgs[0], msgs[1] = msgs[1], msgs[0]
	}
	if r, said := msgs[0].data["r"]; msgs[0].data["t"] != "cancel" || said || msgs[1].data["t"] != "signed_out" {
		t.Fatalf("%q %+v", r, msgs)
	}
	if err := o.Wait(5 * time.Second); err != nil || !o.Forks[0].Saw(480) {
		t.Fatalf("%v %d", err, o.Forks[0].Status())
	}
	if _, st := b.store.Lookup(l.id, time.Now()); st == 0 {
		t.Fatal("not a tombstone")
	}
	b.eventually("the device's record is gone", func() bool { return b.engine.Devices() == 0 })
}

// A phone that was signed out while its app was closed used to go quiet without a word, 911 included.
func TestAPhoneWhoseAppIsClosedIsToldOnceThatItWasSignedOut(t *testing.T) {
	f := newFakeFCM(t)
	b := newBed(t, withFCM(f))
	l, other, open := b.sleeper("u-ada", domainA, tokenA), b.add("u-ben", domainA), b.sleeper("u-cy", domainA, tokenB)
	b.push(domainA)
	b.registered(l, 1)
	b.connect(open) // its app is open: it hears it over its session (session/revoke_test.go), and gets no push as well
	l.state, other.state, open.state = "signed_out", "signed_out", "signed_out"
	b.push(domainA)
	m := f.wait(1)[0]
	if m.token != tokenA || fmt.Sprint(m.data) != "map[t:signed_out]" || m.priority != "HIGH" || m.ttl != "2419200s" {
		t.Fatalf("%+v", m)
	}
	b.push(domainA) // the same tombstone again: said once
	f.quiet(1)
}

// The phone was paired again before its old device was signed out (one push address, two devices): it rings, and is not told that it doesn't.
func TestAPhoneThatWasSetUpAgainIsNotToldThatItsOldDeviceIsGone(t *testing.T) {
	f := newFakeFCM(t)
	b := newBed(t, withFCM(f))
	old := b.sleeper("u-ada", domainA, tokenA)
	b.push(domainA)
	b.registered(old, 1)
	b.sleeper("u-ben", domainA, tokenA)
	old.state = "signed_out"
	b.push(domainA)
	b.registered(old, 0)
	f.quiet(0)
}

// The gateway loses a domain and gets it back (a restore, a move): nobody was signed out, and nobody is told so.
func TestADomainThatIsDroppedSignsNobodyOut(t *testing.T) {
	f := newFakeFCM(t)
	b := newBed(t, withFCM(f))
	l := b.sleeper("u-ada", domainA, tokenA)
	b.push(domainA)
	b.registered(l, 1)
	b.rev++
	body, _ := json.Marshal(map[string]any{"instance_id": instance, "revision": b.rev})
	if a := b.store.Delete(domainA, body); a.Status != 200 {
		t.Fatalf("%+v", a)
	}
	b.hub.Changed(domainA)
	b.registered(l, 0)
	f.quiet(0)
}

// A 911 call whose app has lost its connection goes on, and nobody is told in the middle of it that this phone can't call 911.
func TestNobodyIsToldInTheMiddleOfA911Call(t *testing.T) {
	f := newFakeFCM(t)
	b := newBed(t, withFCM(f))
	l := b.sleeper("u-ada", domainA, tokenA)
	b.push(domainA)
	d := b.connect(l)
	_, leg := b.answered(d, "911")
	d.Drop()
	b.eventually("the session is gone", func() bool { return b.hub.Session(l.id) == nil })
	l.state = "signed_out"
	b.push(domainA)
	f.quiet(0)
	select {
	case <-leg.Ended():
		t.Fatal("the 911 call was ended")
	default:
	}
}

func TestADeviceNoLongerWokenByPushIsNoLongerHeldRegistered(t *testing.T) {
	f := newFakeFCM(t)
	b := newBed(t, withFCM(f))
	l := b.sleeper("u-ada", domainA, tokenA)
	b.push(domainA)
	b.registered(l, 1)
	l.push = "" // the app turned push off: the next snapshot says wake none
	b.push(domainA)
	b.registered(l, 0)
	b.eventually("the device's record is gone", func() bool { return b.engine.Devices() == 0 })
}

func TestAHeldCallThatCannotBeRungForWantOfICEServersEndsWith480(t *testing.T) {
	f := newFakeFCM(t)
	var broken atomic.Bool
	b := newBed(t, withFCM(f), func(o *bedOptions) {
		minter := b0Minter()
		o.ice = func(now time.Time) (protocol.ICEConfig, error) {
			if broken.Load() {
				return protocol.ICEConfig{}, errors.New("no servers")
			}
			return minter.ICE(now)
		}
	})
	l := b.sleeper("u-ada", domainA, tokenA)
	b.push(domainA)
	b.registered(l, 1)
	o := b.originate(l)
	f.wait(1)
	broken.Store(true)
	b.connect(l)
	if err := o.Wait(5 * time.Second); err != nil || !o.Forks[0].Saw(480) {
		t.Fatalf("%v %d", err, o.Forks[0].Status())
	}
}

// ---- gaps in the INVITE's own checks ----

func TestADeviceThatConnectsWhileTheInviteIsBeingReadIsRungDirectlyWithNoPush(t *testing.T) {
	f := newFakeFCM(t)
	b := newBed(t, withFCM(f))
	l := b.sleeper("u-ada", domainA, tokenA)
	b.push(domainA)
	b.registered(l, 1)
	connected := make(chan *fakedevice.Device, 1)
	b.engine.WhileHolding(func() { connected <- b.connect(l) })
	o := b.originate(l)
	d := <-connected
	r := b.next(d, "ring").Body.(protocol.Ring)
	o.Cancel(false)
	if n := b.next(d, "cancel").Body.(protocol.CancelNotice); n.CallID != r.CallID {
		t.Fatalf("%+v", n)
	}
	f.quiet(0)
}

func TestADeviceSignedOutWhileTheInviteIsBeingReadGets480(t *testing.T) {
	f := newFakeFCM(t)
	b := newBed(t, withFCM(f))
	l := b.sleeper("u-ada", domainA, tokenA)
	b.push(domainA)
	b.registered(l, 1)
	b.engine.WhileHolding(func() { b.engine.Revoke(l.id) })
	o := b.originate(l)
	if err := o.Wait(5 * time.Second); err != nil || !o.Forks[0].Saw(480) {
		t.Fatalf("%v %d", err, o.Forks[0].Status())
	}
	f.quiet(0)
}

func TestNoTokenOrCanaryEverReachesALogLineOrAFrame(t *testing.T) {
	// The bed's sweep (bed_test.go) checks every log line and device frame for pushCanary and accessCanary at the end of each test; this one
	// runs a whole call through it with the debug level on.
	f := newFakeFCM(t)
	b := newBed(t, withFCM(f))
	l := b.sleeper("u-ada", domainA, tokenA)
	b.push(domainA)
	b.registered(l, 1)
	o := b.originate(l)
	f.wait(1)
	d := b.connect(l)
	b.next(d, "ring")
	o.Cancel(false)
	b.next(d, "cancel")
	logs := b.logs.String()
	for _, want := range []string{`"event":"push_sent"`, `"event":"call_held"`, `"push_ref"`} {
		if !strings.Contains(logs, want) {
			t.Errorf("no %s in the log", want)
		}
	}
	if strings.Contains(logs, tokenA) || strings.Contains(logs, "APA91b") {
		t.Errorf("a token is in the log")
	}
}

// ---- the registry the engine reads ----

func TestTheEngineReadsThePushRegistrationOfEachDeviceItHolds(t *testing.T) {
	f := newFakeFCM(t)
	b := newBed(t, withFCM(f))
	l := b.sleeper("u-ada", domainA, tokenA)
	b.push(domainA)
	v, st := b.store.Lookup(l.id, time.Now())
	if st == 0 || v.Device.Wake != "fcm" || v.Device.Push.Kind != "fcm" || v.Device.Push.Token.Reveal() != tokenA || v.Device.Platform != "android" {
		t.Fatalf("%v %+v", st, v)
	}
	if got := b.store.PushDevices(); len(got) != 1 || got[0].Device.ID != l.id {
		t.Fatalf("%+v", got)
	}
}

var _ = calls.Features

// A caller who hangs up after the app claimed the call but while the ring waits for ICE servers: the app is told the cancel, and the ring that
// follows is never sent (a ring after a cancel would be a ring screen for a call the gateway no longer holds).
func TestACallerHangingUpWhileTheClaimedRingWaitsForICEIsNeverRungAfterTheCancel(t *testing.T) {
	f := newFakeFCM(t)
	var reached atomic.Int32
	gate := make(chan struct{})
	b := newBed(t, withFCM(f), func(o *bedOptions) {
		minter := b0Minter()
		o.ice = func(now time.Time) (protocol.ICEConfig, error) {
			reached.Add(1)
			<-gate
			return minter.ICE(now)
		}
	})
	l := b.sleeper("u-ada", domainA, tokenA)
	b.push(domainA)
	b.registered(l, 1)
	o := b.originate(l)
	f.wait(1)
	d := b.connect(l)
	b.eventually("the ring waits for ICE servers", func() bool { return reached.Load() >= 1 })
	o.Cancel(false)
	b.eventually("the cancel reached the app", func() bool { return countFrames(d, `"type":"cancel"`) == 1 })
	close(gate)
	time.Sleep(300 * time.Millisecond) // the ring, if it were going to be sent, is sent now
	if n := countFrames(d, `"type":"ring"`); n != 0 {
		t.Fatalf("a ring followed the cancel (%d)", n)
	}
	if n := countFrames(d, `"type":"cancel"`); n != 1 {
		t.Fatalf("cancels: %d", n)
	}
}

func countFrames(d *fakedevice.Device, marker string) int {
	n := 0
	for _, fr := range d.Frames() {
		if strings.Contains(fr, marker) {
			n++
		}
	}
	return n
}
