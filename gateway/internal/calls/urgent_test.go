package calls_test

// An emergency call never waits behind the device's other requests (docs/A1-PLAN.md P6c; docs/DEV.md, "Security must-haves": nothing PhotonVox does may
// delay 911). The session's worker takes a device's requests one at a time, and some wait on FreeSWITCH or vox-agent for seconds: a
// transfer's result (with confirm-blind-transfer, until the target answers, up to 9 s), a park's look at the lot (up to 6 s), a cold
// presence watch, a pickup's read of the lot. A 911 call, and every later request of it, take the session's urgent lane: each test sends
// one while such a wait is in flight and finds its INVITE at fakefs at once. Before P6c each waited behind it (P6b's caveat). Every other
// request keeps the device's order.

import (
	"context"
	"fmt"
	"strings"
	"testing"
	"time"

	"github.com/ConnorEhrgood/photonvox/gateway/internal/fakedevice"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/presence"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/protocol"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/session"
)

// promptly is how soon a 911 call must reach fakefs, and its acks the device, while another request waits (a loaded runner included).
const promptly = 500 * time.Millisecond

// send sends body from d on its own goroutine and gives the channel its ack comes on; it returns once the request is on the wire's way
// (d.Sent lists it), so requests sent one after another reach the gateway in that order.
func send(t *testing.T, d *fakedevice.Device, body protocol.Body) <-chan protocol.Ack {
	t.Helper()
	n := len(d.Sent())
	ch := make(chan protocol.Ack, 1)
	go func() { ch <- request(d, body) }()
	deadline := time.Now().Add(5 * time.Second)
	for len(d.Sent()) == n {
		if time.Now().After(deadline) {
			t.Fatal("the request was never sent")
		}
		time.Sleep(time.Millisecond)
	}
	time.Sleep(5 * time.Millisecond) // its frame written before the next one's
	return ch
}

// emergencyNow places a 911 call from d while another of its requests waits, asking for ICE servers first as a browser may, and holds
// that the device has the ice ack, and fakefs the INVITE and the device the call's ack, each within promptly; then it hangs the call up,
// which must be as prompt.
func (b *bed) emergencyNow(d *fakedevice.Device, waiting <-chan protocol.Ack) {
	t := b.t
	t.Helper()
	invites := len(b.fs.Invites())
	// The browser asks for fresh TURN servers before it makes its offer when its own are old (packages/calling's iceConfig): that waits on
	// nothing either.
	sent := time.Now()
	if a := request(d, protocol.ICERequest{}); !a.OK || time.Since(sent) > promptly {
		t.Fatalf("ice after %v: %+v", time.Since(sent), a.Error)
	}
	id := newID()
	sent = time.Now()
	a := request(d, protocol.Call{CallID: id, To: "911", SDP: fakedevice.SDP("")})
	if took := time.Since(sent); !a.OK || took > promptly {
		t.Fatalf("the 911 call's ack after %v: %+v", took, a.Error)
	}
	b.eventually("the 911 INVITE at fakefs", func() bool {
		for _, inv := range b.fs.Invites()[invites:] {
			if strings.HasPrefix(inv.RURI, "sip:911@") && inv.Authorized {
				return true
			}
		}
		return false
	})
	if took := time.Since(sent); took > promptly {
		t.Fatalf("the 911 INVITE reached fakefs after %v", took)
	}
	if m := b.next(d, "answered"); m.Body.(protocol.Answered).CallID != id {
		t.Fatal("answered another call")
	}
	select {
	case a := <-waiting:
		t.Fatalf("the other request was answered before the 911 call was up (%+v): it did not wait long enough to tell", a)
	default:
	}
	sent = time.Now()
	if a := request(d, protocol.Bye{CallID: id}); !a.OK || time.Since(sent) > promptly {
		t.Fatalf("the 911 call's bye after %v: %+v", time.Since(sent), a.Error)
	}
}

// A blind transfer whose target rings 3 s before it answers (confirm-blind-transfer, the `apps` profile's since P6c): its ack waits for
// the answer, and a 911 call meanwhile goes at once.
func TestA911CallNeverWaitsBehindATransfer(t *testing.T) {
	b, ada, d := transferBed(t)
	b.fs.SetReferFinalDelay(3 * time.Second)
	id, _ := b.answered(d, "9196")
	sent := time.Now()
	transferred := send(t, d, protocol.Transfer{CallID: id, To: "202"})
	b.eventually("the REFER is out", func() bool { return len(b.fs.Refers()) == 1 })
	b.emergencyNow(d, transferred)
	if a := <-transferred; !a.OK || time.Since(sent) < 3*time.Second {
		t.Fatalf("the transfer's ack after %v: %+v", time.Since(sent), a.Error)
	}
	if got := fmt.Sprint(told(t, d, id)); got != "[progress trying progress done bye transferred ack ok]" {
		t.Fatalf("told %s", got)
	}
	b.idle(ada)
}

// A park whose call reaches the lot 2 s after its REFER: the park's look waits for it, and a 911 call meanwhile goes at once.
func TestA911CallNeverWaitsBehindAPark(t *testing.T) {
	b := newBed(t, func(o *bedOptions) { o.timings.ParkWait = 4 * time.Second })
	ada := b.add("u-ada", domainA)
	b.push(domainA)
	d := b.connect(ada)
	b.registered(ada, 1)
	b.fs.SetParkDelay(2 * time.Second)
	id, leg := b.answered(d, "9196")
	sent := time.Now()
	parked := send(t, d, protocol.Park{CallID: id})
	b.eventually("the REFER is out", func() bool { return len(b.fs.Refers()) == 1 })
	b.emergencyNow(d, parked)
	a := <-parked
	if slot := slotOf(t, a); slot != "5901" || b.owner(slot) != leg.CallID || time.Since(sent) < 2*time.Second {
		t.Fatalf("slot %q holds %q after %v", slot, b.owner(slot), time.Since(sent))
	}
	b.idle(ada)
}

// vox-agent answers live only after 1.5 s: a first watch of the phone system waits for it (up to FirstWait), and a pickup reads the lot
// first (up to 1 s); a 911 call sent behind either goes at once.
func TestA911CallNeverWaitsBehindASlowAgent(t *testing.T) {
	b := newBed(t, withPresence(presence.Config{FirstWait: 3 * time.Second}))
	ada := b.add("u-ada", domainA)
	b.push(domainA)
	d := b.connect(ada)
	b.registered(ada, 1)
	b.fs.SetAgentDelay(1500 * time.Millisecond)
	sent := time.Now()
	watched := send(t, d, protocol.PresenceWatch{})
	b.emergencyNow(d, watched)
	if a := <-watched; !a.OK || time.Since(sent) < 1500*time.Millisecond {
		t.Fatalf("the watch's ack after %v: %+v", time.Since(sent), a.Error)
	}
	// The lot is empty: the pickup's read gives up at 1 s, it dials the slot's code, and fakefs has no call there (404).
	sent = time.Now()
	pickup := newID()
	picked := send(t, d, protocol.Pickup{CallID: pickup, Slot: "5901", SDP: fakedevice.SDP("")})
	b.emergencyNow(d, picked)
	if a := <-picked; !a.OK || time.Since(sent) < time.Second {
		t.Fatalf("the pickup's ack after %v: %+v", time.Since(sent), a.Error)
	}
	if bye := b.next(d, "bye").Body.(protocol.Bye); bye.CallID != pickup || bye.SIPStatus != 404 {
		t.Fatalf("bye %+v", bye)
	}
}

// Every other request keeps its turn: sent while a transfer waits for its result, they are answered after it, in the order sent, and the
// INVITE of an ordinary call among them leaves only then.
func TestOrdinaryRequestsWaitTheirTurnBehindATransfer(t *testing.T) {
	b, ada, d := transferBed(t)
	b.fs.SetReferFinalDelay(time.Second)
	transferring, _ := b.answered(d, "9196")
	other, _ := b.answered(d, "9196")
	transferred := send(t, d, protocol.Transfer{CallID: transferring, To: "202"})
	b.eventually("the REFER is out", func() bool { return len(b.fs.Refers()) == 1 })
	invites := len(b.fs.Invites())
	hungUp := send(t, d, protocol.Bye{CallID: other})
	placed := send(t, d, protocol.Call{CallID: newID(), To: "9196", SDP: fakedevice.SDP("")})
	held := send(t, d, protocol.DTMF{CallID: transferring, Digits: "1", DurationMS: 100})
	time.Sleep(300 * time.Millisecond)
	if n := len(b.fs.Invites()); n != invites {
		t.Fatalf("%d INVITEs left while the transfer waited", n-invites)
	}
	for _, ch := range []<-chan protocol.Ack{transferred, hungUp, placed} {
		if a := <-ch; !a.OK {
			t.Fatalf("ack %+v", a.Error)
		}
	}
	ackErr(t, <-held, protocol.ErrCallGone) // the transfer took the call before its turn came
	all := d.Sent()
	kind := map[string]string{}
	for _, m := range all[len(all)-4:] {
		kind[m.ID] = m.Type
	}
	var order []string
	for _, m := range frames(t, d) {
		if a, ok := m.Body.(protocol.Ack); ok && kind[a.Ack] != "" {
			order = append(order, kind[a.Ack])
		}
	}
	if got := fmt.Sprint(order); got != "[transfer bye call dtmf]" {
		t.Fatalf("acks in the order %s", got)
	}
	b.eventually("the new call's INVITE", func() bool { return len(b.fs.Invites()) > invites })
	b.eventually("the calls are up or gone", func() bool { return len(b.engine.Calls(ada.id)) == 1 })
}

// Only a call FreeSWITCH's emergency route takes is put on the urgent lane (limits.Emergency.Kept), never one the limits' broad match lets
// through (P6c review, 2026-12-12): 112, 1911 to 7911, 1933 to 7933 and *NN before one of them may be colleagues' extensions (vox-api
// numbers new extensions from 100, so an organization's 13th is 112), and such a call can be transferred, parked and held. Each wait of
// one ran on the urgent lane, and a real 911 call sent meanwhile waited behind it, as before P6c (the review's probe: 4.0 s behind a
// transfer of a call to 112, 2.0 s behind a park, 3.0 s behind a hold, which @photonvox/calling sends before every dial).
func TestA911CallNeverWaitsBehindACallToAColleaguesExtension(t *testing.T) {
	const slow = 1500 * time.Millisecond
	b := newBed(t, func(o *bedOptions) { o.timings.ParkWait = 3 * time.Second })
	ada := b.add("u-ada", domainA)
	b.push(domainA)
	d := b.connect(ada)
	b.registered(ada, 1)

	// A blind transfer of a call to 112 whose target answers after 1.5 s.
	b.fs.SetReferFinalDelay(slow)
	id, _ := b.answered(d, "112")
	sent := time.Now()
	transferred := send(t, d, protocol.Transfer{CallID: id, To: "202"})
	b.eventually("the REFER is out", func() bool { return len(b.fs.Refers()) == 1 })
	b.emergencyNow(d, transferred)
	if a := <-transferred; !a.OK || time.Since(sent) < slow {
		t.Fatalf("the transfer's ack after %v: %+v", time.Since(sent), a.Error)
	}
	b.idle(ada)

	// A park of a call to 1911 that reaches the lot after 1.5 s.
	b.fs.SetParkDelay(slow)
	id, _ = b.answered(d, "1911")
	sent = time.Now()
	parked := send(t, d, protocol.Park{CallID: id})
	b.eventually("the REFER is out", func() bool { return len(b.fs.Refers()) == 2 })
	b.emergencyNow(d, parked)
	if a := <-parked; slotOf(t, a) == "" || time.Since(sent) < slow {
		t.Fatalf("the park's ack after %v: %+v", time.Since(sent), a.Result)
	}
	b.idle(ada)

	// A hold of a call to *67112 whose re-INVITE FreeSWITCH answers after 1.5 s.
	id, leg := b.answered(d, "*67112")
	b.fs.SetReinviteDelay(slow)
	sent = time.Now()
	held := send(t, d, protocol.Reoffer{CallID: id, SDP: fakedevice.SDP("sendonly"), Purpose: "hold"})
	b.emergencyNow(d, held)
	if a := <-held; !a.OK || time.Since(sent) < slow {
		t.Fatalf("the hold's ack after %v: %+v", time.Since(sent), a.Error)
	}
	b.fs.SetReinviteDelay(0)
	if a := request(d, protocol.Bye{CallID: id}); !a.OK {
		t.Fatalf("bye %+v", a.Error)
	}
	<-leg.Ended()
	b.idle(ada)
}

// A 911 call a newer session resumed: the new session's lane has never seen it, so the engine says it is an emergency call's (Urgent, a
// call it holds as one), and its reoffer and its bye go at once while that session's transfer of another call waits for its result.
func TestAResumedEmergencyCallsRequestsNeverWait(t *testing.T) {
	b, ada, d := transferBed(t)
	other, _ := b.answered(d, "9196")
	emergency, leg := b.answered(d, "911")
	d.Drop()
	d2 := b.connect(ada, other, emergency)
	if len(d2.Ready.Calls) != 2 {
		t.Fatalf("ready.calls %+v", d2.Ready.Calls)
	}
	b.fs.SetReferFinalDelay(1500 * time.Millisecond)
	transferred := send(t, d2, protocol.Transfer{CallID: other, To: "202"})
	b.eventually("the REFER is out", func() bool { return len(b.fs.Refers()) == 1 })
	sent := time.Now()
	if a := request(d2, protocol.Reoffer{CallID: emergency, SDP: fakedevice.SDP(""), Purpose: "ice_restart"}); !a.OK ||
		time.Since(sent) > promptly {
		t.Fatalf("the 911 call's reoffer after %v: %+v", time.Since(sent), a.Error)
	}
	sent = time.Now()
	if a := request(d2, protocol.Bye{CallID: emergency}); !a.OK || time.Since(sent) > promptly {
		t.Fatalf("the 911 call's bye after %v: %+v", time.Since(sent), a.Error)
	}
	select {
	case a := <-transferred:
		t.Fatalf("the transfer was answered before the 911 call's requests (%+v): it did not wait long enough to tell", a)
	default:
	}
	<-leg.Ended()
	if a := <-transferred; !a.OK {
		t.Fatalf("the transfer's ack: %+v", a.Error)
	}
	b.idle(ada)
}

// dial counts the device's calls again under the engine's lock before it records a new one (P6c): the urgent lane places an emergency
// call beside the worker's requests, so a call may land between dial's first count and its record. Then the cap of 3 holds for an
// ordinary call, and the bound of 16 for every call; neither INVITE leaves.
func TestDialCountsTheCallsAgainBeforeItRecordsOne(t *testing.T) {
	b, ada, d := transferBed(t)
	b.answered(d, "9196")
	b.answered(d, "9196")
	// The cap: a third ordinary call passes the first count (2 calls), and a 911 call on the urgent lane lands meanwhile.
	emergency := newID()
	b.engine.WhileDialing(func(*session.Session) {
		if a := request(d, protocol.Call{CallID: emergency, To: "911", SDP: fakedevice.SDP("")}); !a.OK {
			t.Errorf("the 911 call: %+v", a.Error)
		}
	})
	invites := len(b.fs.Invites())
	_, a := b.call(d, "9196")
	ackErr(t, a, protocol.ErrTooMany)
	b.eventually("the 911 INVITE", func() bool {
		for _, inv := range b.fs.Invites()[invites:] {
			if strings.HasPrefix(inv.RURI, "sip:911@") && inv.Authorized {
				return true
			}
		}
		return false
	})
	for _, inv := range b.fs.Invites()[invites:] {
		if !strings.HasPrefix(inv.RURI, "sip:911@") {
			t.Fatalf("an INVITE to %s", inv.RURI)
		}
	}
	// The bound: with 15 calls held, a 911 call passes the first count, and another lands meanwhile (an older session's, still at work).
	for len(b.engine.Calls(ada.id)) < protocol.MaxListedCalls-1 {
		if _, a := b.call(d, "911"); !a.OK {
			t.Fatalf("911 call %d: %+v", len(b.engine.Calls(ada.id))+1, a.Error)
		}
		time.Sleep(150 * time.Millisecond) // within the session's 20 messages a second: the device acks each call's progress and answered
	}
	landed := newID()
	b.engine.WhileDialing(func(s *session.Session) {
		m := protocol.Message{Type: "call", ID: newID(), Body: protocol.Call{CallID: landed, To: "911", SDP: fakedevice.SDP("")}}
		if _, err := b.engine.Handle(context.Background(), s, m); err != nil {
			t.Errorf("the call that landed: %+v", err)
		}
	})
	_, a = b.call(d, "911")
	ackErr(t, a, protocol.ErrTooMany)
	if n := len(b.engine.Calls(ada.id)); n != protocol.MaxListedCalls {
		t.Fatalf("%d calls held", n)
	}
	for _, c := range b.engine.Calls(ada.id) { // hung up, so the engine's shutdown does not wait for them
		request(d, protocol.Bye{CallID: c.CallID})
		time.Sleep(60 * time.Millisecond)
	}
	b.idle(ada)
}
