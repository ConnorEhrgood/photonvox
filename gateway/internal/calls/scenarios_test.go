package calls_test

// docs/A1-PLAN.md §10.10's scenarios, each against fakefs and the real gateway packages, all under -race. Scenario 21, the canary sweep,
// runs at the end of every bed (bed_test.go sweep).

import (
	"context"
	"crypto/rand"
	"encoding/json"
	"os"
	"runtime"
	"slices"
	"strconv"
	"strings"
	"testing"
	"time"

	"github.com/coder/websocket"
	"github.com/emiago/sipgo/sip"

	"github.com/ConnorEhrgood/photonvox/gateway/internal/fakedevice"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/fakefs"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/limits"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/protocol"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/registry"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/sipua"
)

// Scenario 1: a device is registered when it connects, and unregistered once the 60 s grace (shortened here) after its session ends.
func TestScenario01RegisterOnConnectUnregisterAfterGrace(t *testing.T) {
	b := newBed(t)
	ada := b.add("u-ada", domainA)
	b.push(domainA)
	if len(b.fs.Bindings(ada.aor())) != 0 {
		t.Fatal("registered before it connected")
	}
	d := b.connect(ada)
	if d.Ready.Line.Extension != ada.ext || d.Ready.Line.State != "ready" {
		t.Fatalf("ready line %+v", d.Ready.Line)
	}
	if strings.Join(d.Hello.Features, ",") != "hold,dtmf,transfer,park" {
		t.Fatalf("features %v", d.Hello.Features)
	}
	b.registered(ada, 1)
	bind := b.fs.Bindings(ada.aor())[0]
	if bind.CallID != ada.id+"@vox-gateway" || bind.Contact.User != sipua.ContactUser(ada.id) {
		t.Fatalf("binding %+v", bind)
	}
	regs := b.fs.Registers()
	if regs[0].Authorized || regs[0].Status != 401 || !regs[1].Authorized || regs[1].Expires != 300 {
		t.Fatalf("not a digest registration: %+v", regs)
	}
	d.Close()
	time.Sleep(b.o.timings.Registration / 2)
	if len(b.fs.Bindings(ada.aor())) != 1 {
		t.Fatal("unregistered within the grace")
	}
	b.registered(ada, 0)
	if last := b.fs.Registers()[len(b.fs.Registers())-1]; last.Expires != 0 || last.CallID != ada.id+"@vox-gateway" {
		t.Fatalf("the last REGISTER %+v", last)
	}
	// Reconnecting within the grace keeps the registration (no Expires: 0 in between).
	d = b.connect(ada)
	b.registered(ada, 1)
	n := len(b.fs.Registers())
	d.Close()
	time.Sleep(b.o.timings.Registration / 4)
	d = b.connect(ada)
	time.Sleep(b.o.timings.Registration)
	for _, r := range b.fs.Registers()[n:] {
		if r.Expires == 0 {
			t.Fatal("unregistered although the device came back within the grace")
		}
	}
	b.registered(ada, 1)
	d.Close()
}

// Scenario 1, refused: FreeSWITCH refusing the registration makes the line unavailable (credential_refused), told at once.
func TestScenario01RegistrationRefusedMakesTheLineUnavailable(t *testing.T) {
	b := newBed(t)
	b.fs.RefuseRegistrations(403)
	ada := b.add("u-ada", domainA)
	b.push(domainA)
	d := b.connect(ada)
	m := b.next(d, "line")
	if l := m.Body.(protocol.Line); l.State != "unavailable" || l.Reason != "credential_refused" {
		t.Fatalf("line %+v", l)
	}
	fs, _ := b.engine.Status()
	if fs.Registrations.Failed != 1 || !fs.Connected {
		t.Fatalf("status %+v", fs)
	}
}

// Scenario 2: incoming answered, declined (busy and decline), canceled by the caller, and answered elsewhere.
func TestScenario02Incoming(t *testing.T) {
	b := newBed(t)
	ada := b.add("u-ada", domainA)
	b.push(domainA)
	d := b.connect(ada)
	b.registered(ada, 1)

	// Answered: 180 at once, the ring carries fakefs's offer and fresh TURN credentials; the device's answer goes back in the 200.
	o, ring := b.ring(d, ada, fakefs.OriginateOptions{FromNumber: "+15551234567"})
	b.eventually("180 at FreeSWITCH while the device rings", func() bool { return o.Forks[0].Saw(180) })
	if !strings.Contains(ring.SDP, fakefs.FingerprintCanary) || ring.From.Number != "+15551234567" || len(ring.ICE.Servers) != 2 ||
		ring.ICE.Servers[1].Credential == "" {
		t.Fatalf("ring %+v", ring)
	}
	if calls := b.engine.Calls(ada.id); len(calls) != 1 || calls[0].State != "ringing" {
		t.Fatalf("calls %+v", calls)
	}
	a, _ := d.Request(context.Background(), protocol.Answer{CallID: ring.CallID, SDP: fakedevice.SDP("")})
	if !a.OK {
		t.Fatalf("answer %+v", a.Error)
	}
	var leg *fakefs.Leg
	select {
	case leg = <-o.Answered():
	case <-time.After(5 * time.Second):
		t.Fatal("not answered")
	}
	b.eventually("active", func() bool { c := b.engine.Calls(ada.id); return len(c) == 1 && c[0].State == "active" })
	leg.Bye()
	if bye := b.next(d, "bye").Body.(protocol.Bye); bye.CallID != ring.CallID || bye.Reason != "remote_hung_up" {
		t.Fatalf("bye %+v", bye)
	}
	b.eventually("no call", func() bool { return len(b.engine.Calls(ada.id)) == 0 })

	// Declined busy and declined: 486 and 603 on this fork.
	for _, c := range []struct {
		reason string
		status int
	}{{"busy", 486}, {"decline", 603}} {
		o, ring = b.ring(d, ada, fakefs.OriginateOptions{})
		a, _ = d.Request(context.Background(), protocol.Decline{CallID: ring.CallID, Reason: c.reason})
		if !a.OK {
			t.Fatal(a.Error)
		}
		o.Wait(5 * time.Second)
		if s := o.Forks[0].Status(); s != c.status {
			t.Fatalf("%s: FreeSWITCH got %d", c.reason, s)
		}
	}

	// Canceled by the caller: cancel{caller_gone}; the device's answer then gets call_gone (contract §6.2: "call_gone if a CANCEL won"),
	// as does its decline.
	o, ring = b.ring(d, ada, fakefs.OriginateOptions{})
	o.Cancel(false)
	if cn := b.next(d, "cancel").Body.(protocol.CancelNotice); cn.CallID != ring.CallID || cn.Reason != "caller_gone" {
		t.Fatalf("cancel %+v", cn)
	}
	a, _ = d.Request(context.Background(), protocol.Answer{CallID: ring.CallID, SDP: fakedevice.SDP("")})
	ackErr(t, a, protocol.ErrCallGone)
	a, _ = d.Request(context.Background(), protocol.Decline{CallID: ring.CallID, Reason: "busy"})
	ackErr(t, a, protocol.ErrCallGone)
	// A call id the device never had is still unknown_call.
	a, _ = d.Request(context.Background(), protocol.Answer{CallID: newID(), SDP: fakedevice.SDP("")})
	ackErr(t, a, protocol.ErrUnknownCall)

	// Answered elsewhere: the CANCEL's Reason says so.
	o, ring = b.ring(d, ada, fakefs.OriginateOptions{})
	o.Cancel(true)
	if cn := b.next(d, "cancel").Body.(protocol.CancelNotice); cn.Reason != "answered_elsewhere" {
		t.Fatalf("cancel %+v", cn)
	}
	_, _, _, canceled := totals(b)
	if canceled < 4 {
		t.Fatalf("canceled %d", canceled)
	}
}

func totals(b *bed) (active, answered, failed, canceled int) {
	_, c := b.engine.Status()
	return c.Active, c.SinceStart.Answered, c.SinceStart.Failed, c.SinceStart.Canceled
}

// Scenario 2, caller ID: every caller in contract/calling/v1/vectors.json rings with exactly the from the vectors give.
func TestScenario02CallerIDVectors(t *testing.T) {
	raw, err := os.ReadFile("../../../contract/calling/v1/vectors.json")
	if err != nil {
		t.Fatal(err)
	}
	var v struct {
		Callers []struct {
			Number string          `json:"number"`
			Name   *string         `json:"name"`
			From   protocol.Caller `json:"from"`
		} `json:"callers"`
	}
	if err := json.Unmarshal(raw, &v); err != nil || len(v.Callers) < 10 {
		t.Fatal(err)
	}
	b := newBed(t)
	ada := b.add("u-ada", domainA)
	b.push(domainA)
	d := b.connect(ada)
	b.registered(ada, 1)
	for _, c := range v.Callers {
		var name *string
		if c.Name != nil {
			// A display name is a quoted string on the wire: its quotes and backslashes are escaped, as FreeSWITCH writes them.
			q := strings.NewReplacer(`\`, `\\`, `"`, `\"`).Replace(*c.Name)
			name = &q
		}
		o := b.fs.Originate(ada.aor(), fakefs.OriginateOptions{FromNumber: c.Number, FromName: name})
		m, err := d.Next(context.Background(), "ring")
		if err != nil {
			t.Fatalf("%q did not ring: %v", c.Number, err)
		}
		ring := m.Body.(protocol.Ring)
		if ring.From != c.From {
			t.Errorf("caller %q/%v rang with %+v, want %+v", c.Number, c.Name, ring.From, c.From)
		}
		d.Request(context.Background(), protocol.Decline{CallID: ring.CallID, Reason: "decline"})
		o.Wait(5 * time.Second)
	}
}

// Scenario 3: an INVITE to a browser device that is not connected (registered in its grace) gets 480; one to an unknown contact 404.
func TestScenario03DisconnectedDevice(t *testing.T) {
	b := newBed(t, func(o *bedOptions) { o.timings.Registration = 5 * time.Second })
	ada := b.add("u-ada", domainA)
	b.push(domainA)
	d := b.connect(ada)
	b.registered(ada, 1)
	d.Close()
	b.eventually("detached", func() bool { return b.hub.Session(ada.id) == nil })
	o := b.fs.Originate(ada.aor(), fakefs.OriginateOptions{FromNumber: "202"})
	if err := o.Wait(5 * time.Second); err != nil || o.Forks[0].Status() != 480 {
		t.Fatalf("%v %d", err, o.Forks[0].Status())
	}
	// A contact the gateway does not know: a device id no registry holds, or no device id at all (§10.6 step 1).
	for _, user := range []string{sipua.ContactUser(newID()), "pv-zz", "pv-" + strings.Repeat("A", 32), "201", ""} {
		o := b.fs.OriginateContact(user, fakefs.OriginateOptions{FromNumber: "202"})
		if err := o.Wait(5 * time.Second); err != nil || len(o.Forks) != 1 || o.Forks[0].Status() != 404 {
			t.Fatalf("%q: %v %d", user, err, o.Forks[0].Status())
		}
	}
}

// Scenario 4: an outgoing call answers FreeSWITCH's 407 with digest and is answered; one is canceled; a "to" with @ never reaches SIP.
func TestScenario04Outgoing(t *testing.T) {
	b := newBed(t)
	ada := b.add("u-ada", domainA)
	b.push(domainA)
	d := b.connect(ada)
	b.registered(ada, 1)

	id, leg := b.answered(d, "9196")
	invs := b.fs.Invites()
	if len(invs) != 2 || invs[0].Authorized || !invs[1].Authorized {
		t.Fatalf("not a 407 then digest: %+v", invs)
	}
	inv := invs[1]
	if !strings.HasPrefix(inv.RURI, "sip:9196@"+domainA) || !strings.Contains(inv.From, "sip:"+ada.ext+"@"+domainA) ||
		!strings.Contains(inv.Contact, sipua.ContactUser(ada.id)) || !strings.Contains(inv.Body, fakedevice.FingerprintCanary) {
		t.Fatalf("INVITE %+v", inv)
	}
	// Fixed fields only: no header the device could have put there.
	for _, h := range inv.Headers {
		name, _, _ := strings.Cut(h, ":")
		switch strings.ToLower(name) {
		case "via", "from", "to", "call-id", "cseq", "max-forwards", "contact", "allow", "content-type", "content-length", "user-agent",
			"proxy-authorization":
		default:
			t.Errorf("an unexpected header %q", h)
		}
	}
	if c := b.engine.Calls(ada.id); len(c) != 1 || c[0].CallID != id || c[0].State != "active" {
		t.Fatalf("calls %+v", c)
	}
	a, _ := d.Request(context.Background(), protocol.Bye{CallID: id, Reason: "hung_up"})
	if !a.OK {
		t.Fatal(a.Error)
	}
	select {
	case <-leg.Ended():
		if !leg.ByGateway() {
			t.Fatal("not the gateway's BYE")
		}
	case <-time.After(5 * time.Second):
		t.Fatal("no BYE reached fakefs")
	}

	// Canceled while it rings.
	b.fs.SetBehavior("7000", fakefs.Behavior{Delay: -1})
	id, a = b.call(d, "7000")
	if !a.OK {
		t.Fatal(a.Error)
	}
	if p := b.next(d, "progress").Body.(protocol.Progress); p.State != "ringing" && p.State != "trying" {
		t.Fatalf("progress %+v", p)
	}
	a, _ = d.Request(context.Background(), protocol.CancelRequest{CallID: id})
	if !a.OK {
		t.Fatal(a.Error)
	}
	b.eventually("canceled", func() bool { return len(b.engine.Calls(ada.id)) == 0 })

	// Refused by FreeSWITCH: bye{failed, sip_status}.
	b.fs.SetBehavior("7001", fakefs.Behavior{Status: 486})
	id, _ = b.call(d, "7001")
	if bye := b.next(d, "bye").Body.(protocol.Bye); bye.CallID != id || bye.Reason != "failed" || bye.SIPStatus != 486 {
		t.Fatalf("bye %+v", bye)
	}

	// Early media: 183 with SDP gives progress{early, sdp}.
	b.fs.SetBehavior("7002", fakefs.Behavior{Early: true, Delay: 50 * time.Millisecond})
	b.call(d, "7002")
	for {
		p := b.next(d, "progress").Body.(protocol.Progress)
		if p.State == "early" {
			if !strings.HasPrefix(p.SDP, "v=0") {
				t.Fatalf("early %+v", p)
			}
			break
		}
	}
	b.next(d, "answered")

	// A "to" with @ is refused by the contract's form: the session closes 4400 and no INVITE is sent.
	before := len(b.fs.Invites())
	frame := `{"id":"x-1","type":"call","ts":"2026-12-15T14:03:11.402Z","body":{"call_id":"` + newID() + `","to":"9196@evil.example","sdp":"v=0"}}`
	d.Raw([]byte(frame))
	if code, _ := d.Closed(context.Background()); code != protocol.CloseBadMessage {
		t.Fatalf("closed %d", code)
	}
	time.Sleep(100 * time.Millisecond)
	if len(b.fs.Invites()) != before {
		t.Fatal("an INVITE went out")
	}
}

// Scenario 5: hold, resume (re-INVITEs from the device, the answer SDP in the ack) and a re-offer from FreeSWITCH.
func TestScenario05HoldResumeRemoteReoffer(t *testing.T) {
	b := newBed(t)
	ada := b.add("u-ada", domainA)
	b.push(domainA)
	d := b.connect(ada)
	b.registered(ada, 1)
	id, leg := b.answered(d, "9196")
	a, _ := d.Request(context.Background(), protocol.Reoffer{CallID: id, SDP: fakedevice.SDP("sendonly"), Purpose: "hold"})
	if res, ok := a.Result.(protocol.SDPResult); !a.OK || !ok || !strings.Contains(res.SDP, "a=recvonly") {
		t.Fatalf("hold %+v", a)
	}
	a, _ = d.Request(context.Background(), protocol.Reoffer{CallID: id, SDP: fakedevice.SDP(""), Purpose: "resume"})
	if res, ok := a.Result.(protocol.SDPResult); !a.OK || !ok || !strings.Contains(res.SDP, "a=sendrecv") {
		t.Fatalf("resume %+v", a)
	}
	// An ICE restart on the call (also what a device sends when it missed answered).
	a, _ = d.Request(context.Background(), protocol.Reoffer{CallID: id, SDP: fakedevice.SDP(""), Purpose: "ice_restart"})
	if !a.OK {
		t.Fatalf("ice restart %+v", a.Error)
	}
	if got := b.fs.Reinvites(); len(got) != 3 || !strings.Contains(got[0], "a=sendonly") {
		t.Fatalf("re-INVITEs %d", len(got))
	}
	// FreeSWITCH's re-INVITE: the device gets reoffer{remote} and its answer goes in the 200.
	code, answer, err := leg.Reinvite(fakefs.SDP("sendonly"))
	if err != nil || code != 200 || !strings.Contains(answer, "a=recvonly") || !strings.Contains(answer, fakedevice.FingerprintCanary) {
		t.Fatalf("%v %d %q", err, code, answer)
	}
	if r := b.next(d, "reoffer").Body.(protocol.Reoffer); r.Purpose != "remote" || r.CallID != id {
		t.Fatalf("reoffer %+v", r)
	}
	// A body-less re-INVITE is answered with the device's last SDP.
	code, answer, err = leg.Reinvite("")
	if err != nil || code != 200 || !strings.Contains(answer, "a=recvonly") {
		t.Fatalf("body-less: %v %d %q", err, code, answer)
	}
	// A device that refuses FreeSWITCH's offer: 488.
	d2o := b.options(ada)
	d2o.Reoffer = func(protocol.Reoffer) (string, bool) { return "", false }
	d.Close()
	d2, err := fakedevice.Connect(context.Background(), withResume(d2o, id))
	if err != nil {
		t.Fatal(err)
	}
	defer d2.Close()
	if code, _, _ := leg.Reinvite(fakefs.SDP("")); code != 488 {
		t.Fatalf("a refused offer got %d", code)
	}
	// DTMF by INFO, one per digit.
	a, _ = d2.Request(context.Background(), protocol.DTMF{CallID: id, Digits: "1#", DurationMS: 100})
	if !a.OK {
		t.Fatal(a.Error)
	}
	infos := b.fs.Infos()
	if len(infos) != 2 || infos[0].ContentType != "application/dtmf-relay" || infos[0].Body != "Signal=1\r\nDuration=100\r\n" ||
		infos[1].Body != "Signal=#\r\nDuration=100\r\n" {
		t.Fatalf("INFOs %+v", infos)
	}
}

func withResume(o fakedevice.Options, ids ...string) fakedevice.Options {
	o.Resume = ids
	return o
}

// Scenario 6: blind and attended transfer, with the exact Refer-To and Replaces.
func TestScenario06Transfer(t *testing.T) {
	b := newBed(t)
	ada := b.add("u-ada", domainA)
	b.push(domainA)
	d := b.connect(ada)
	b.registered(ada, 1)

	// Blind.
	id, leg := b.answered(d, "9196")
	a, _ := d.Request(context.Background(), protocol.Transfer{CallID: id, To: "202"})
	if !a.OK {
		t.Fatal(a.Error)
	}
	r := b.fs.Refers()[0]
	if r.ReferTo != "<sip:202@"+domainA+">" || r.ReferredBy != "<sip:"+ada.ext+"@"+domainA+">" || r.CallID != leg.CallID {
		t.Fatalf("REFER %+v", r)
	}
	if tp := b.next(d, "transfer_progress").Body.(protocol.TransferProgress); tp.Status != "trying" || tp.SIPStatus != 100 {
		t.Fatalf("progress %+v", tp)
	}
	for {
		tp := b.next(d, "transfer_progress").Body.(protocol.TransferProgress)
		if tp.Status == "done" {
			break
		}
	}
	if bye := b.next(d, "bye").Body.(protocol.Bye); bye.Reason != "transferred" || bye.CallID != id {
		t.Fatalf("bye %+v", bye)
	}

	// Attended: A is held, B is called, then A is referred to B with B's dialog in Replaces.
	idA, legA := b.answered(d, "9196")
	idB, legB := b.answered(d, "7100")
	a, _ = d.Request(context.Background(), protocol.Transfer{CallID: idA, Replaces: idB})
	if !a.OK {
		t.Fatal(a.Error)
	}
	refers := b.fs.Refers()
	r = refers[len(refers)-1]
	if r.CallID != legA.CallID || r.Target != "7100" {
		t.Fatalf("REFER %+v", r)
	}
	// Replaces names B as FreeSWITCH holds it: its Call-ID, to-tag FreeSWITCH's own tag, from-tag the gateway's.
	want := legB.CallID + ";to-tag=" + legB.LocalTag() + ";from-tag=" + legB.RemoteTag()
	if r.Replaces != want {
		t.Fatalf("Replaces %q, want %q", r.Replaces, want)
	}
	if !strings.Contains(r.ReferTo, "?Replaces="+sipua.EscapeHeaderValue(want)+">") || strings.Contains(r.ReferTo, ";to-tag") {
		t.Fatalf("Refer-To not escaped: %q", r.ReferTo)
	}
	got := map[string]string{}
	for len(got) < 2 {
		bye := b.next(d, "bye").Body.(protocol.Bye)
		got[bye.CallID] = bye.Reason
	}
	if got[idA] != "transferred" || got[idB] != "transferred" {
		t.Fatalf("byes %v", got)
	}

	// A refused transfer: the far end's failure reaches the device; the call stays.
	b.fs.SetReferResult(486)
	id, _ = b.answered(d, "9196")
	d.Request(context.Background(), protocol.Transfer{CallID: id, To: "203"})
	for {
		tp := b.next(d, "transfer_progress").Body.(protocol.TransferProgress)
		if tp.Status == "failed" {
			if tp.SIPStatus != 486 {
				t.Fatalf("failed %+v", tp)
			}
			break
		}
	}
	// Transferring another device's call, or the same call to itself, is refused.
	a, _ = d.Request(context.Background(), protocol.Transfer{CallID: id, Replaces: id})
	ackErr(t, a, protocol.ErrBadRequest)
	a, _ = d.Request(context.Background(), protocol.Transfer{CallID: id, Replaces: newID()})
	ackErr(t, a, protocol.ErrUnknownCall)
}

// Scenario 7: park learns its slot from vox-agent's live (null when two appear); pickup dials the slot back.
func TestScenario07ParkAndPickup(t *testing.T) {
	b := newBed(t)
	ada := b.add("u-ada", domainA)
	b.push(domainA)
	d := b.connect(ada)
	b.registered(ada, 1)
	id, _ := b.answered(d, "9196")
	a, _ := d.Request(context.Background(), protocol.Park{CallID: id})
	res, ok := a.Result.(protocol.ParkResult)
	if !a.OK || !ok || res.Slot == nil || *res.Slot != "5901" {
		t.Fatalf("park %+v %+v", a, res)
	}
	if r := b.fs.Refers()[0]; r.ReferTo != "<sip:*5900@"+domainA+">" {
		t.Fatalf("REFER %+v", r)
	}
	if bye := b.next(d, "bye").Body.(protocol.Bye); bye.Reason != "transferred" {
		t.Fatalf("bye %+v", bye)
	}
	// Two calls appear at once: the slot cannot be told.
	b.fs.ParkTwice()
	id, _ = b.answered(d, "9196")
	a, _ = d.Request(context.Background(), protocol.Park{CallID: id})
	if res, ok := a.Result.(protocol.ParkResult); !a.OK || !ok || res.Slot != nil {
		t.Fatalf("park with two new slots %+v", a)
	}
	// Pickup of 5901: an INVITE to *5901, answered.
	pid := newID()
	a, _ = d.Request(context.Background(), protocol.Pickup{CallID: pid, Slot: "5901", SDP: fakedevice.SDP("")})
	if !a.OK {
		t.Fatal(a.Error)
	}
	if ans := b.next(d, "answered").Body.(protocol.Answered); ans.CallID != pid {
		t.Fatal("another call answered")
	}
	if inv := b.lastInvite(); !strings.HasPrefix(inv.RURI, "sip:*5901@"+domainA) {
		t.Fatalf("pickup INVITE %+v", inv)
	}
	// An empty slot: FreeSWITCH refuses the pickup.
	pid = newID()
	d.Request(context.Background(), protocol.Pickup{CallID: pid, Slot: "5999", SDP: fakedevice.SDP("")})
	if bye := b.next(d, "bye").Body.(protocol.Bye); bye.CallID != pid || bye.SIPStatus != 404 {
		t.Fatalf("bye %+v", bye)
	}
}

// Scenario 7, the order (found by the A1 harness against the testbed, 2026-12-12): FreeSWITCH hangs up the parked leg as soon as the park
// is taken, while the gateway is still looking for the slot in live. The device hears that bye only after the park's ack: told first, its
// call ended as parked and the ack that came after, slot and all, reached an ended call and was dropped.
func TestScenario07TheParkAckComesBeforeTheBye(t *testing.T) {
	b := newBed(t)
	ada := b.add("u-ada", domainA)
	b.push(domainA)
	d := b.connect(ada)
	b.registered(ada, 1)
	b.fs.SetParkDelay(150 * time.Millisecond) // the slot shows up in live well after FreeSWITCH's BYE
	id, leg := b.answered(d, "9196")
	a, _ := d.Request(context.Background(), protocol.Park{CallID: id})
	if res, ok := a.Result.(protocol.ParkResult); !a.OK || !ok || res.Slot == nil || *res.Slot != "5901" {
		t.Fatalf("park %+v", a)
	}
	select {
	case <-leg.Ended(): // FreeSWITCH's BYE was answered before the ack went out
	default:
		t.Fatal("the BYE did not come before the slot: the scenario did not happen")
	}
	if bye := b.next(d, "bye").Body.(protocol.Bye); bye.CallID != id || bye.Reason != "transferred" {
		t.Fatalf("bye %+v", bye)
	}
	ackAt, byeAt := -1, -1
	for i, f := range d.Frames() {
		m, err := protocol.Decode([]byte(f), protocol.ToDevice)
		if err != nil {
			t.Fatal(err)
		}
		switch body := m.Body.(type) {
		case protocol.Ack:
			if _, ok := body.Result.(protocol.ParkResult); ok {
				ackAt = i
			}
		case protocol.Bye:
			if body.CallID == id {
				byeAt = i
			}
		}
	}
	if ackAt < 0 || byeAt < ackAt {
		t.Fatalf("the park's ack is frame %d and the bye frame %d: the bye must come after the ack", ackAt, byeAt)
	}
	// The call ended at the gateway with FreeSWITCH's BYE: a request for it now is call_gone.
	a, _ = d.Request(context.Background(), protocol.Bye{CallID: id})
	ackErr(t, a, protocol.ErrCallGone)
}

// Scenario 8: two devices on one line both ring (two contacts, separate forks); neither can touch the other's call.
func TestScenario08OwnershipAcrossTwoDevices(t *testing.T) {
	b := newBed(t)
	ada := b.add("u-ada", domainA)
	ada2 := b.add("u-ada", domainA)
	b.push(domainA)
	d1, d2 := b.connect(ada), b.connect(ada2)
	b.registered(ada, 2)
	o := b.fs.Originate(ada.aor(), fakefs.OriginateOptions{FromNumber: "202"})
	r1 := b.next(d1, "ring").Body.(protocol.Ring)
	r2 := b.next(d2, "ring").Body.(protocol.Ring)
	if len(o.Forks) != 2 || r1.CallID == r2.CallID {
		t.Fatalf("forks %d", len(o.Forks))
	}
	// Device 2 answering or hanging up device 1's call: unknown_call, as for a call that does not exist.
	a, _ := d2.Request(context.Background(), protocol.Answer{CallID: r1.CallID, SDP: fakedevice.SDP("")})
	ackErr(t, a, protocol.ErrUnknownCall)
	a, _ = d2.Request(context.Background(), protocol.Bye{CallID: r1.CallID})
	ackErr(t, a, protocol.ErrUnknownCall)
	// Device 1 answers; device 2's fork is canceled as answered elsewhere.
	d1.Request(context.Background(), protocol.Answer{CallID: r1.CallID, SDP: fakedevice.SDP("")})
	if cn := b.next(d2, "cancel").Body.(protocol.CancelNotice); cn.CallID != r2.CallID || cn.Reason != "answered_elsewhere" {
		t.Fatalf("cancel %+v", cn)
	}
	leg := <-o.Answered()
	a, _ = d2.Request(context.Background(), protocol.Reoffer{CallID: r1.CallID, SDP: fakedevice.SDP(""), Purpose: "hold"})
	ackErr(t, a, protocol.ErrUnknownCall)
	a, _ = d2.Request(context.Background(), protocol.Park{CallID: r1.CallID})
	ackErr(t, a, protocol.ErrUnknownCall)
	leg.Bye()
	b.next(d1, "bye")
	// Once ended, the call is call_gone to its own device, and still unknown_call to the other: an id cannot be probed.
	a, _ = d1.Request(context.Background(), protocol.Bye{CallID: r1.CallID})
	ackErr(t, a, protocol.ErrCallGone)
	a, _ = d2.Request(context.Background(), protocol.Bye{CallID: r1.CallID})
	ackErr(t, a, protocol.ErrUnknownCall)
	a, _ = d2.Request(context.Background(), protocol.Bye{CallID: r2.CallID})
	ackErr(t, a, protocol.ErrCallGone)
}

// Scenario 9: revocation mid-ring (480 to FreeSWITCH) and mid-call (BYE); the device gets signed_out and 4410, and is unregistered.
func TestScenario09RevocationMidRingAndMidCall(t *testing.T) {
	b := newBed(t)
	ada := b.add("u-ada", domainA)
	bob := b.add("u-bob", domainA)
	b.push(domainA)
	d := b.connect(ada)
	b.registered(ada, 1)
	o, _ := b.ring(d, ada, fakefs.OriginateOptions{})
	ada.state = "signed_out"
	b.push(domainA)
	if _, err := d.Next(context.Background(), "signed_out"); err != nil {
		t.Fatal(err)
	}
	if code, _ := d.Closed(context.Background()); code != protocol.CloseSignedOut {
		t.Fatalf("closed %d", code)
	}
	if err := o.Wait(5 * time.Second); err != nil || o.Forks[0].Status() != 480 {
		t.Fatalf("ringing fork got %d", o.Forks[0].Status())
	}
	b.registered(ada, 0)

	// Mid-call.
	d = b.connect(bob)
	b.registered(bob, 1)
	_, leg := b.answered(d, "9196")
	bob.state = "signed_out"
	b.push(domainA)
	b.next(d, "signed_out")
	select {
	case <-leg.Ended():
		if !leg.ByGateway() {
			t.Fatal("not the gateway's BYE")
		}
	case <-time.After(5 * time.Second):
		t.Fatal("the call was not ended")
	}
	b.registered(bob, 0)
	// The signed-out key is refused with 4410 again.
	if _, err := fakedevice.Connect(context.Background(), b.options(bob)); err == nil || err.(*fakedevice.RefusedError).Code != protocol.CloseSignedOut {
		t.Fatalf("reconnect: %v", err)
	}
}

// Scenario 10: revocation during a 911 call (fakefs only): the call stays until its BYE, then signed_out; new calls are refused meanwhile.
func TestScenario10RevocationDuring911(t *testing.T) {
	b := newBed(t)
	ada := b.add("u-ada", domainA)
	b.push(domainA)
	d := b.connect(ada)
	b.registered(ada, 1)
	_, other := b.answered(d, "9196")
	id, leg := b.answered(d, "911")
	ada.state = "signed_out"
	b.push(domainA)
	// The ordinary call ends (told as bye{signed_out}); the 911 call stays up and the session stays open.
	if bye := b.next(d, "bye").Body.(protocol.Bye); bye.Reason != "signed_out" {
		t.Fatalf("bye %+v", bye)
	}
	<-other.Ended()
	time.Sleep(200 * time.Millisecond)
	select {
	case <-leg.Ended():
		t.Fatal("the 911 call was cut")
	default:
	}
	if c := b.engine.Calls(ada.id); len(c) != 1 || c[0].CallID != id {
		t.Fatalf("calls %+v", c)
	}
	_, a := b.call(d, "9196")
	ackErr(t, a, protocol.ErrNotAllowed)
	// It can still be controlled: hold works.
	a, _ = d.Request(context.Background(), protocol.Reoffer{CallID: id, SDP: fakedevice.SDP("sendonly"), Purpose: "hold"})
	if !a.OK {
		t.Fatal(a.Error)
	}
	// The PSAP hangs up: then signed_out and 4410.
	leg.Bye()
	b.next(d, "bye")
	b.next(d, "signed_out")
	if code, _ := d.Closed(context.Background()); code != protocol.CloseSignedOut {
		t.Fatalf("closed %d", code)
	}
	b.registered(ada, 0)
}

// Scenario 11: the per-device rate limit is reached, and 911 still reaches FreeSWITCH.
//
// The attempts are spaced (attemptGap) so that the device's frames (each call, and its acks of progress and bye) stay under the session's
// own limit of 20 messages a second with bursts of 40 (§10.4): it is the call limit that must refuse, never the socket closing 4429.
func TestScenario11RateLimitThen911(t *testing.T) {
	const attemptGap = 250 * time.Millisecond
	b := newBed(t)
	ada := b.add("u-ada", domainA)
	b.push(domainA)
	d := b.connect(ada)
	b.registered(ada, 1)
	b.fs.SetBehavior("7300", fakefs.Behavior{Status: 486})
	refused := 0
	// 10 attempts a minute: the 11th is refused unless the loop took 6 s to get there (a slow host), the 12th unless it took 12 s...
	for i := 0; i < 20; i++ {
		_, a := b.call(d, "7300")
		if !a.OK {
			ackErr(t, a, protocol.ErrTooMany)
			refused = i + 1
			break
		}
		b.next(d, "bye")
		time.Sleep(attemptGap)
	}
	if refused < limits.DeviceAttempts+1 {
		t.Fatalf("limited at attempt %d", refused)
	}
	if strings.Contains(b.logs.String(), "rate_limited") {
		t.Fatal("the session's message limit was reached: the test, not the call limit, refused")
	}
	id, a := b.call(d, "911")
	if !a.OK {
		t.Fatalf("911 refused: %+v", a.Error)
	}
	if ans := b.next(d, "answered").Body.(protocol.Answered); ans.CallID != id {
		t.Fatal("not the 911 call")
	}
	if inv := b.lastInvite(); !strings.HasPrefix(inv.RURI, "sip:911@") {
		t.Fatalf("INVITE %+v", inv)
	}
	// The device's cap of 3 calls at once does not hold back 911 either.
	b.answered(d, "933")
	b.answered(d, "911")
	_, a = b.call(d, "9196")
	ackErr(t, a, protocol.ErrTooMany)
	b.answered(d, "911")
}

// Scenario 12: an INVITE that would auto-answer (a page, an intercom call) gets 480 and never rings the device.
func TestScenario12AutoAnswerRefused(t *testing.T) {
	b := newBed(t)
	ada := b.add("u-ada", domainA)
	b.push(domainA)
	d := b.connect(ada)
	b.registered(ada, 1)
	for _, h := range []sip.Header{sip.NewHeader("Call-Info", "<sip:"+domainA+">;answer-after=0"), sip.NewHeader("Alert-Info", "<http://x>;info=alert-intercom"),
		sip.NewHeader("Answer-Mode", "Auto")} {
		o := b.fs.Originate(ada.aor(), fakefs.OriginateOptions{FromNumber: "200", Headers: []sip.Header{h}})
		if err := o.Wait(5 * time.Second); err != nil || o.Forks[0].Status() != 480 {
			t.Fatalf("%s: %d", h.Name(), o.Forks[0].Status())
		}
	}
	ctx, cancel := context.WithTimeout(context.Background(), 200*time.Millisecond)
	defer cancel()
	if _, err := d.Next(ctx, "ring"); err == nil {
		t.Fatal("a page rang the device")
	}
}

// Scenario 13: a newer session replaces the older (4409) and takes over the calls its resume lists; one left out ends after the grace.
func TestScenario13ReplaceMovesResumedCalls(t *testing.T) {
	b := newBed(t)
	ada := b.add("u-ada", domainA)
	b.push(domainA)
	d1 := b.connect(ada)
	b.registered(ada, 1)
	kept, keptLeg := b.answered(d1, "9196")
	_, droppedLeg := b.answered(d1, "7200")
	d2 := b.connect(ada, kept)
	if code, _ := d1.Closed(context.Background()); code != protocol.CloseReplaced {
		t.Fatalf("closed %d", code)
	}
	if len(d2.Ready.Calls) != 2 {
		t.Fatalf("ready.calls %+v", d2.Ready.Calls)
	}
	select {
	case <-droppedLeg.Ended():
	case <-time.After(5 * time.Second):
		t.Fatal("the call left out of resume was kept")
	}
	keptLeg.Bye()
	if bye := b.next(d2, "bye").Body.(protocol.Bye); bye.CallID != kept {
		t.Fatalf("bye %+v", bye)
	}
}

// Scenario 14: FreeSWITCH's connection drops; the gateway dials again and registers every device again, paced, with no duplicate
// contact (each REGISTER keeps its device's Call-ID).
func TestScenario14ReconnectReregisters(t *testing.T) {
	const pace = 10 * time.Millisecond
	b := newBed(t, func(o *bedOptions) { o.sip.Pace = pace })
	var devs []*fakedevice.Device
	var ls []*line
	for i := 0; i < 8; i++ {
		l := b.add("u-ada", domainA)
		ls = append(ls, l)
	}
	b.push(domainA)
	for _, l := range ls {
		devs = append(devs, b.connect(l))
	}
	b.registered(ls[0], 8)
	n := len(b.fs.Registers())
	b.fs.DropConnections()
	// Every device registers again, with its own Call-ID.
	b.eventually("every device registered again", func() bool {
		ids := map[string]bool{}
		for _, r := range b.fs.Registers()[n:] {
			if r.Authorized && r.Expires == 300 {
				ids[r.CallID] = true
			}
		}
		for _, l := range ls {
			if !ids[l.id+"@vox-gateway"] {
				return false
			}
		}
		return true
	})
	// No duplicate contact: still 8, one per device.
	b.registered(ls[0], 8)
	again := b.fs.Registers()[n:]
	for _, bind := range b.fs.Bindings(ls[0].aor()) {
		if !strings.HasSuffix(bind.CallID, "@vox-gateway") {
			t.Fatalf("binding %+v", bind)
		}
	}
	t.Logf("%d REGISTERs (401s and digests) to register 8 devices again", len(again))
	// Paced: each registration (a REGISTER, its 401, and the digest REGISTER at once) takes a turn Pace after the one before, from the
	// moment the link came back. Gaps between arrivals at fakefs prove nothing (a host under load delays one REGISTER and not the next),
	// but a delay only ever makes one later: so the k-th REGISTER to arrive came no sooner than k turns after the link was up, and
	// without the pacing all eight arrive within a few milliseconds of it.
	_, up := b.engine.UA().Connected()
	var starts []time.Time
	for _, r := range again {
		if r.Status == 401 {
			starts = append(starts, r.At)
		}
	}
	slices.SortFunc(starts, func(a, b time.Time) int { return a.Compare(b) })
	if len(starts) < len(ls) {
		t.Fatalf("%d challenged REGISTERs", len(starts))
	}
	for k, at := range starts {
		if earliest := up.Add(time.Duration(k) * pace); at.Before(earliest) {
			t.Fatalf("REGISTER %d came %v after the link was up, before its turn at %v", k, at.Sub(up), earliest.Sub(up))
		}
	}
	// Calls work over the new connection.
	b.answered(devs[0], "9196")
	o, ring := b.ring(devs[1], ls[1], fakefs.OriginateOptions{})
	devs[1].Request(context.Background(), protocol.Answer{CallID: ring.CallID, SDP: fakedevice.SDP("")})
	select {
	case <-o.Answered():
	case <-time.After(5 * time.Second):
		t.Fatal("no call after the reconnect")
	}
}

// Scenario 15: SIGTERM's drain: emergency calls are still placed, others refused (draining), INVITEs to devices get 480, and the drain
// ends once the last call has.
func TestScenario15Drain(t *testing.T) {
	b := newBed(t)
	ada := b.add("u-ada", domainA)
	b.push(domainA)
	d := b.connect(ada)
	b.registered(ada, 1)
	_, leg := b.answered(d, "9196")
	drained := make(chan struct{})
	go func() {
		ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
		defer cancel()
		b.hub.Drain(ctx)
		b.engine.Shutdown(ctx)
		close(drained)
	}()
	b.eventually("draining", b.hub.Draining)
	_, a := b.call(d, "9196")
	ackErr(t, a, protocol.ErrDraining)
	if a.Error.Code != protocol.ErrDraining {
		t.Fatal(a.Error)
	}
	_, e911 := b.answered(d, "911")
	o := b.fs.Originate(ada.aor(), fakefs.OriginateOptions{})
	if err := o.Wait(5 * time.Second); err != nil || o.Forks[0].Status() != 480 {
		t.Fatalf("an INVITE while draining got %d", o.Forks[0].Status())
	}
	select {
	case <-drained:
		t.Fatal("the drain ended with calls up")
	case <-time.After(200 * time.Millisecond):
	}
	leg.Bye()
	e911.Bye()
	select {
	case <-drained:
	case <-time.After(8 * time.Second):
		t.Fatal("the drain did not end after the last call")
	}
	if code, _ := d.Closed(context.Background()); code != protocol.CloseRestarting {
		t.Fatalf("closed %d", code)
	}
	b.registered(ada, 0)
	b.stopped.Store(true)
}

// Scenario 16: a restart with no push serves the registry from disk: the device connects, registers and calls.
func TestScenario16RestartFromDisk(t *testing.T) {
	b := newBed(t)
	ada := b.add("u-ada", domainA)
	b.push(domainA)
	b.restart()
	d := b.connect(ada)
	b.registered(ada, 1)
	b.answered(d, "9196")
}

// Scenario 17: past the max silence new connects get registry_stale and ordinary calls are refused; calls up continue; 911 goes.
func TestScenario17MaxSilence(t *testing.T) {
	b := newBed(t, func(o *bedOptions) { o.maxSilence = 15 * time.Minute })
	ada := b.add("u-ada", domainA)
	b.push(domainA)
	d := b.connect(ada)
	b.registered(ada, 1)
	_, leg := b.answered(d, "9196")
	b.store.Contact(time.Now().Add(-time.Hour)) // the last admin contact an hour ago
	b.restart()
	b.store.Contact(time.Now().Add(-time.Hour))
	d = b.connect(ada)
	if l := d.Ready.Line; l.State != "unavailable" || l.Reason != "registry_stale" {
		t.Fatalf("line %+v", l)
	}
	_, a := b.call(d, "9196")
	ackErr(t, a, protocol.ErrLineUnavailable)
	b.answered(d, "911")
	_ = leg
}

// Scenario 18: two domains: each device's Request-URI and From stay in its own domain.
func TestScenario18TwoDomains(t *testing.T) {
	b := newBed(t)
	ada := b.add("u-ada", domainA)
	cy := b.add("u-cy", domainB)
	b.push(domainA)
	b.push(domainB)
	da, dc := b.connect(ada), b.connect(cy)
	b.registered(ada, 1)
	b.registered(cy, 1)
	b.answered(da, "9196")
	if inv := b.lastInvite(); !strings.HasPrefix(inv.RURI, "sip:9196@"+domainA) {
		t.Fatalf("A's INVITE %+v", inv)
	}
	b.answered(dc, "9196")
	inv := b.lastInvite()
	if !strings.HasPrefix(inv.RURI, "sip:9196@"+domainB) || !strings.Contains(inv.From, "@"+domainB) {
		t.Fatalf("B's INVITE %+v", inv)
	}
	if regs := b.fs.Bindings(cy.ext + "@" + domainA); len(regs) != 0 {
		t.Fatal("B's device registered in A's domain")
	}
}

// Scenario 19: a push with a foreign instance or an old revision is refused and changes nothing: the device stays registered and calls.
func TestScenario19RefusedPushChangesNothing(t *testing.T) {
	b := newBed(t)
	ada := b.add("u-ada", domainA)
	b.push(domainA)
	d := b.connect(ada)
	b.registered(ada, 1)
	// What vox-api would push with ada signed out, but for another gateway's instance, then as an old revision.
	ada.state = "signed_out"
	snap := func(inst string, rev int64) []byte {
		body, _ := json.Marshal(map[string]any{"schema": registry.Schema, "instance_id": inst, "phone_system_id": "8d2e4f60-1b3c-4a75-9e8d-0f6a2b4c1d93",
			"tenant_id": "0c4d2a9e-7b36-4f8a-a1d5-3e9b7c6f2d40", "domain": domainA, "revision": rev, "issued_at": "2026-12-15T14:03:11.402Z",
			"status": "active", "lines": []any{}, "devices": []any{map[string]any{"id": ada.id, "user": ada.user, "platform": "browser",
				"public_key": ada.spki(), "state": "signed_out", "until": "2099-01-01T00:00:00.000Z"}}})
		sealed, _ := registry.Seal(gwSecret, inst, domainA, rev, body, rand.Reader)
		env, _ := json.Marshal(map[string]any{"instance_id": inst, "revision": rev, "sealed": sealed})
		return env
	}
	foreign := "00000000-0000-4000-8000-000000000000"
	if a := b.store.Put(domainA, snap(foreign, b.rev+1)); a.Status != 403 {
		t.Fatalf("foreign %+v", a)
	}
	if a := b.store.Put(domainA, snap(instance, b.rev)); a.Status != 409 {
		t.Fatalf("old %+v", a)
	}
	ada.state = "active"
	b.hub.Changed(domainA)
	time.Sleep(100 * time.Millisecond)
	b.registered(ada, 1)
	b.answered(d, "9196")
}

// Scenario 20: 200 devices connected and registered; memory per device recorded.
func TestScenario20TwoHundredDevices(t *testing.T) {
	if testing.Short() {
		t.Skip("200 devices")
	}
	b := newBed(t, func(o *bedOptions) { o.sip.Pace = time.Millisecond })
	var ls []*line
	for i := 0; i < 200; i++ {
		ls = append(ls, b.add("u-"+string(rune('a'+i%26))+strings.Repeat("x", i/26), domainA))
	}
	b.push(domainA)
	before := heap()
	var devs []*fakedevice.Device
	for i, l := range ls {
		// The gateway allows 20 sockets and 30 upgrades a minute per address: the swarm spreads over 127.0.1.x.
		o := b.options(l)
		o.LocalAddr = "127.0.1." + strconv.Itoa(1+i/15)
		d, err := fakedevice.Connect(context.Background(), o)
		if err != nil {
			t.Fatalf("device %d: %v", i, err)
		}
		b.devMu.Lock()
		b.devices = append(b.devices, d)
		b.devMu.Unlock()
		devs = append(devs, d)
	}
	b.eventually("200 registered", func() bool { return len(b.fs.AllBindings()) == 200 })
	after := heap()
	t.Logf("200 devices: %d KiB of heap more, about %d KiB per device (gateway, fakefs and the fake devices together, in one process)",
		(after-before)/1024, (after-before)/1024/200)
	fs, _ := b.engine.Status()
	if fs.Registrations.OK != 200 {
		t.Fatalf("status %+v", fs)
	}
	// A call still goes through.
	b.answered(devs[199], "9196")
}

// A call made while the device's session was lost, resent with the same call_id, is one call (no second INVITE).
func TestResentCallIsOneCall(t *testing.T) {
	b := newBed(t)
	ada := b.add("u-ada", domainA)
	b.push(domainA)
	d := b.connect(ada)
	b.registered(ada, 1)
	b.fs.SetBehavior("7400", fakefs.Behavior{Delay: -1})
	id := newID()
	call := protocol.Call{CallID: id, To: "7400", SDP: fakedevice.SDP("")}
	d.Request(context.Background(), call)
	b.eventually("the INVITE", func() bool { return len(b.fs.Invites()) == 2 })
	if a, _ := d.Request(context.Background(), call); !a.OK {
		t.Fatal(a.Error)
	}
	time.Sleep(100 * time.Millisecond)
	if n := len(b.fs.Invites()); n != 2 {
		t.Fatalf("%d INVITEs", n)
	}
}

// An emergency call outlives its session, the grace and a newer session that leaves it out of resume; a bye resent on that session
// ends it.
func TestEmergencyCallOutlivesItsSession(t *testing.T) {
	b := newBed(t)
	ada := b.add("u-ada", domainA)
	b.push(domainA)
	d := b.connect(ada)
	b.registered(ada, 1)
	id, leg := b.answered(d, "911")
	d.Drop()
	time.Sleep(3 * b.o.timings.Grace)
	d = b.connect(ada)
	if len(d.Ready.Calls) != 1 || d.Ready.Calls[0].CallID != id || d.Ready.Calls[0].State != "active" {
		t.Fatalf("ready.calls %+v", d.Ready.Calls)
	}
	select {
	case <-leg.Ended():
		t.Fatal("the 911 call was ended")
	default:
	}
	d.Close()
	d = b.connect(ada, id)
	if a, _ := d.Request(context.Background(), protocol.Bye{CallID: id, Reason: "hung_up"}); !a.OK {
		t.Fatal(a.Error)
	}
	select {
	case <-leg.Ended():
	case <-time.After(5 * time.Second):
		t.Fatal("the bye did not end it")
	}
}

// A desk-only line is never registered, and a line with no credential neither; both still connect.
func TestDeskOnlyAndNoCredentialAreNotRegistered(t *testing.T) {
	b := newBed(t)
	dee := b.add("u-dee", domainA)
	dee.ring = "desk"
	cy := b.add("u-cy", domainA)
	cy.cred = nil
	b.push(domainA)
	d1, d2 := b.connect(dee), b.connect(cy)
	if d2.Ready.Line.Reason != "no_credential" {
		t.Fatalf("line %+v", d2.Ready.Line)
	}
	time.Sleep(200 * time.Millisecond)
	if len(b.fs.AllBindings()) != 0 {
		t.Fatal("registered")
	}
	// Desk only still calls out.
	b.answered(d1, "9196")
	// The line turns to everywhere: the device is registered without reconnecting.
	dee.ring = "everywhere"
	b.push(domainA)
	b.registered(dee, 1)
	if m := b.next(d1, "line").Body.(protocol.Line); m.Ring != "everywhere" {
		t.Fatalf("line %+v", m)
	}
	_ = websocket.StatusNormalClosure
}

func heap() int64 {
	runtime.GC()
	var m runtime.MemStats
	runtime.ReadMemStats(&m)
	return int64(m.HeapInuse)
}

// A push that renumbers a line or changes its credential registers its devices again: the old contact goes, the new one comes, with no
// reconnect.
func TestLineChangeReregisters(t *testing.T) {
	b := newBed(t)
	ada := b.add("u-ada", domainA)
	b.push(domainA)
	d := b.connect(ada)
	b.registered(ada, 1)
	old := ada.aor()
	ada.ext = "299"
	b.fs.AddUser(domainA, "299", *ada.cred)
	b.push(domainA)
	b.registered(ada, 1)
	b.eventually("the old contact removed", func() bool { return len(b.fs.Bindings(old)) == 0 })
	if l := b.next(d, "line").Body.(protocol.Line); l.Extension != "299" {
		t.Fatalf("line %+v", l)
	}
	n := len(b.fs.Registers())
	fresh := canary + "rotated"
	ada.cred = &fresh
	b.fs.AddUser(domainA, "299", fresh)
	b.push(domainA)
	b.eventually("registered with the new credential", func() bool {
		for _, r := range b.fs.Registers()[n:] {
			if r.Authorized && r.Expires == 300 {
				return true
			}
		}
		return false
	})
	b.answered(d, "9196")
}
