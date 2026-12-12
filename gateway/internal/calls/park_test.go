package calls_test

// Park beyond scenario 7's basics (docs/A1-PLAN.md §10.6 as built): the order of the parked leg's bye and the park's ack, parks at once in
// one domain, a park's budget, emergency calls, and FreeSWITCH's BYE while the REFER is out. The review of branch a1/park (2026-12-12)
// found each of these; every test here failed on the branch before its fix.

import (
	"context"
	"fmt"
	"sync"
	"testing"
	"time"

	"github.com/ConnorEhrgood/photonvox/gateway/internal/fakedevice"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/protocol"
)

// request sends body from d and gives its ack (no t.Fatal: tests run it on their own goroutines).
func request(d *fakedevice.Device, body protocol.Body) protocol.Ack {
	a, err := d.Request(context.Background(), body)
	if err != nil {
		return protocol.Ack{Error: &protocol.Error{Code: "test: " + err.Error()}}
	}
	return a
}

// slotOf is a park's ack's slot ("" for null); an ack that is not a park's result fails the test.
func slotOf(t *testing.T, a protocol.Ack) string {
	t.Helper()
	res, ok := a.Result.(protocol.ParkResult)
	if !a.OK || !ok {
		t.Fatalf("park acked %+v %+v", a, a.Error)
	}
	if res.Slot == nil {
		return ""
	}
	return *res.Slot
}

// owner is the Call-ID of the gateway's leg whose far end fakefs parked in slot ("" for a call parked from elsewhere, or none).
func (b *bed) owner(slot string) string {
	for _, p := range b.fs.Lot(domainA) {
		if p.Slot == slot {
			return p.Owner
		}
	}
	return ""
}

// frames is what d received, decoded, in order.
func frames(t *testing.T, d *fakedevice.Device) []protocol.Message {
	t.Helper()
	var out []protocol.Message
	for _, f := range d.Frames() {
		m, err := protocol.Decode([]byte(f), protocol.ToDevice)
		if err != nil {
			t.Fatal(err)
		}
		out = append(out, m)
	}
	return out
}

// byes is the reasons of every bye d heard for call id, in order.
func byes(t *testing.T, d *fakedevice.Device, id string) []string {
	t.Helper()
	var out []string
	for _, m := range frames(t, d) {
		if bye, ok := m.Body.(protocol.Bye); ok && bye.CallID == id {
			out = append(out, bye.Reason)
		}
	}
	return out
}

// FreeSWITCH hangs up the parked leg as soon as it takes the park, before the slot shows up in live (the A1 harness, 2026-12-12). The
// device hears that bye at once, as FreeSWITCH says it, and the ack with the slot after it: @photonvox/calling waits for the ack in ending,
// its media stopped (§11.6). The branch first held the bye until the ack, up to the whole look at the lot: the device's call stayed up and
// silent meanwhile, and a session that dropped then never heard the bye at all (review, 2026-12-12).
func TestParkTheByeComesAtOnceThenTheSlot(t *testing.T) {
	b := newBed(t)
	ada := b.add("u-ada", domainA)
	b.push(domainA)
	d := b.connect(ada)
	b.registered(ada, 1)
	b.fs.SetParkDelay(300 * time.Millisecond) // the slot shows up in live well after FreeSWITCH's BYE
	id, leg := b.answered(d, "9196")
	acked := make(chan protocol.Ack, 1)
	go func() { acked <- request(d, protocol.Park{CallID: id}) }()
	if bye := b.next(d, "bye").Body.(protocol.Bye); bye.CallID != id || bye.Reason != "transferred" {
		t.Fatalf("bye %+v", bye)
	}
	select {
	case a := <-acked:
		t.Fatalf("the ack came before the bye: %+v", a)
	default:
	}
	if slot := slotOf(t, <-acked); slot != "5901" || b.owner(slot) != leg.CallID {
		t.Fatalf("slot %q holds %q, not the parked leg %q", slot, b.owner(slot), leg.CallID)
	}
	if got := byes(t, d, id); len(got) != 1 {
		t.Fatalf("byes %v", got)
	}
	// The call ended at the gateway with FreeSWITCH's BYE: a request for it now is call_gone.
	ackErr(t, request(d, protocol.Bye{CallID: id}), protocol.ErrCallGone)
}

// Two parks in one domain at once (review, 2026-12-12): each took the one key that appeared while it looked, which could be the other's
// call, so a device was shown, and could pick up, another device's caller. Parks in a domain now take turns, so each finds its own.
func TestParkTwoAtOnceEachGetsItsOwnSlot(t *testing.T) {
	for _, delay := range []time.Duration{0, 150 * time.Millisecond} {
		t.Run(fmt.Sprint("park delay ", delay), func(t *testing.T) {
			b := newBed(t)
			one, two := b.add("u-ada", domainA), b.add("u-ada", domainA)
			b.push(domainA)
			devices := []*fakedevice.Device{b.connect(one), b.connect(two)}
			b.registered(one, 2)
			b.fs.SetParkDelay(delay)
			for round := range 3 {
				ids, legs := make([]string, 2), make([]string, 2)
				for i, d := range devices {
					id, leg := b.answered(d, "9196")
					ids[i], legs[i] = id, leg.CallID
				}
				acks := make([]protocol.Ack, 2)
				var wg sync.WaitGroup
				for i, d := range devices {
					wg.Go(func() {
						time.Sleep(time.Duration(i) * 5 * time.Millisecond)
						acks[i] = request(d, protocol.Park{CallID: ids[i]})
					})
				}
				wg.Wait()
				for i := range devices {
					// Null would keep to the contract; taking turns, each park sees its own call alone, so neither is null.
					if slot := slotOf(t, acks[i]); slot == "" || b.owner(slot) != legs[i] {
						t.Fatalf("round %d: device %d was told slot %q, which holds %q, not its call %q", round, i+1, slot, b.owner(slot), legs[i])
					}
				}
			}
		})
	}
}

// A park that gave up before its call reached the lot (review, 2026-12-12): its call may still arrive while the next park looks, and must
// not be taken for that park's. The next park's answer is null; once that call can no longer come, parks learn their slots again.
func TestParkAfterOneThatGaveUpIsNull(t *testing.T) {
	b := newBed(t) // ParkWait 1 s
	ada := b.add("u-ada", domainA)
	b.push(domainA)
	d := b.connect(ada)
	b.registered(ada, 1)
	id1, leg1 := b.answered(d, "9196")
	id2, leg2 := b.answered(d, "9196")
	b.fs.SetParkDelay(1300 * time.Millisecond) // past ParkWait: the first park gives up before its call reaches the lot
	if slot := slotOf(t, request(d, protocol.Park{CallID: id1})); slot != "" {
		t.Fatalf("the first park found %q", slot)
	}
	// The second park looks while the first's call arrives (its own comes 1.3 s after its BYE, after its look).
	if slot := slotOf(t, request(d, protocol.Park{CallID: id2})); slot != "" {
		t.Fatalf("the second park was told %q, which holds %q (its own call is %q)", slot, b.owner(slot), leg2.CallID)
	}
	b.eventually("both calls in the lot", func() bool { return b.owner("5901") == leg1.CallID && b.owner("5902") == leg2.CallID })
	// Past the second's horizon (ParkWait from its answer), a park finds its slot again.
	time.Sleep(time.Second)
	b.fs.SetParkDelay(0)
	id3, leg3 := b.answered(d, "9196")
	if slot := slotOf(t, request(d, protocol.Park{CallID: id3})); slot != "5903" || b.owner(slot) != leg3.CallID {
		t.Fatalf("the third park: %q holds %q", slot, b.owner(slot))
	}
}

// An emergency call is never parked nor transferred, either way (review, 2026-12-12: the gateway parked a 911 call, and only the web page
// hid the button). D15: the gateway never lets one go; a park or transfer would hand the PSAP to the lot or another phone.
func TestParkNeverAnEmergencyCallNorTransferOne(t *testing.T) {
	b := newBed(t)
	ada := b.add("u-ada", domainA)
	b.push(domainA)
	d := b.connect(ada)
	b.registered(ada, 1)
	id, leg := b.answered(d, "911")
	other, _ := b.answered(d, "9196")
	for _, body := range []protocol.Body{
		protocol.Park{CallID: id},
		protocol.Transfer{CallID: id, To: "202"},
		protocol.Transfer{CallID: id, Replaces: other},
		protocol.Transfer{CallID: other, Replaces: id},
	} {
		ackErr(t, request(d, body), protocol.ErrNotAllowed)
	}
	if refers := b.fs.Refers(); len(refers) != 0 {
		t.Fatalf("REFERs %+v", refers)
	}
	select {
	case <-leg.Ended():
		t.Fatal("the emergency call ended")
	default:
	}
	if got := byes(t, d, id); len(got) != 0 {
		t.Fatalf("byes %v", got)
	}
	// The ordinary call still parks, and the emergency call ends when the device hangs it up.
	if slot := slotOf(t, request(d, protocol.Park{CallID: other})); slot != "5901" {
		t.Fatalf("slot %q", slot)
	}
	if a := request(d, protocol.Bye{CallID: id}); !a.OK {
		t.Fatalf("bye %+v", a.Error)
	}
}

// A park's ack goes out within its budget of the request's arrival, inside the device's 10 s wait (review, 2026-12-12: a park queued
// behind a hold FreeSWITCH answered after 7 s was acked after 10 s, so the device had given up on it and took the bye that followed as a
// plain transfer). With too little of the budget left, the park is refused without a REFER (behind the device's own requests, or another
// device's park in the domain); a look at the lot is cut short to fit.
func TestParkIsAnsweredWithinItsBudget(t *testing.T) {
	const budget = 600 * time.Millisecond
	b := newBed(t, func(o *bedOptions) { o.timings.ParkBudget = budget }) // ParkWait 1 s
	ada := b.add("u-ada", domainA)
	b.push(domainA)
	d := b.connect(ada)
	b.registered(ada, 1)
	idA, legA := b.answered(d, "9196")
	idB, _ := b.answered(d, "9196")

	// Queued behind a hold that FreeSWITCH answers after 900 ms: the budget is gone when the park's turn comes.
	b.fs.SetReinviteDelay(900 * time.Millisecond)
	held := make(chan protocol.Ack, 1)
	go func() {
		held <- request(d, protocol.Reoffer{CallID: idB, SDP: fakedevice.SDP("sendonly"), Purpose: "hold"})
	}()
	time.Sleep(20 * time.Millisecond)
	sent := time.Now()
	a := request(d, protocol.Park{CallID: idA})
	took := time.Since(sent)
	ackErr(t, a, protocol.ErrTimeout)
	if took > 900*time.Millisecond+budget/2 {
		t.Fatalf("the refusal took %v", took)
	}
	if h := <-held; !h.OK {
		t.Fatalf("hold %+v", h)
	}
	if len(b.fs.Refers()) != 0 {
		t.Fatal("a REFER went out")
	}
	select {
	case <-legA.Ended():
		t.Fatal("the call ended")
	default:
	}
	b.fs.SetReinviteDelay(0)

	// The call reaches the lot only after the budget: the look stops at it (before ParkWait), with a null slot, after the bye.
	b.fs.SetParkDelay(2 * time.Second)
	sent = time.Now()
	slot := slotOf(t, request(d, protocol.Park{CallID: idA}))
	took = time.Since(sent)
	if slot != "" || took < budget/2 || took > budget+200*time.Millisecond {
		t.Fatalf("slot %q after %v (budget %v)", slot, took, budget)
	}
	if got := byes(t, d, idA); len(got) != 1 || got[0] != "transferred" {
		t.Fatalf("byes %v", got)
	}

	// Another device's park looks at the lot for its whole budget: this one cannot have its turn while a third of its own is left.
	bob := b.add("u-ada", domainA)
	b.push(domainA)
	d2 := b.connect(bob)
	b.registered(ada, 2)
	idC, _ := b.answered(d, "9196")
	idD, legD := b.answered(d2, "9196")
	refers := len(b.fs.Refers())
	looking := make(chan protocol.Ack, 1)
	go func() { looking <- request(d, protocol.Park{CallID: idC}) }()
	b.eventually("the first park's REFER", func() bool { return len(b.fs.Refers()) == refers+1 })
	ackErr(t, request(d2, protocol.Park{CallID: idD}), protocol.ErrTimeout)
	if slot := slotOf(t, <-looking); slot != "" {
		t.Fatalf("slot %q", slot)
	}
	if len(b.fs.Refers()) != refers+1 {
		t.Fatal("the refused park's REFER went out")
	}
	select {
	case <-legD.Ended():
		t.Fatal("the refused park's call ended")
	default:
	}
}

// The far end hangs up as a park or transfer begins: FreeSWITCH's BYE comes while the REFER is out, and the REFER then fails (481). The
// device is told remote_hung_up, once the REFER's answer says which it was (review, 2026-12-12: the branch told it transferred, so a call
// whose caller hung up ended as parked or transferred).
func TestParkOrTransferWhileTheFarEndHangsUp(t *testing.T) {
	b := newBed(t)
	ada := b.add("u-ada", domainA)
	b.push(domainA)
	d := b.connect(ada)
	b.registered(ada, 1)
	b.fs.SetReferDelay(300 * time.Millisecond)
	for i, of := range []func(string) protocol.Body{
		func(id string) protocol.Body { return protocol.Park{CallID: id} },
		func(id string) protocol.Body { return protocol.Transfer{CallID: id, To: "202"} },
	} {
		id, leg := b.answered(d, "9196")
		acked := make(chan protocol.Ack, 1)
		go func() { acked <- request(d, of(id)) }()
		b.eventually("the REFER is out", func() bool { return b.fs.ReferHeld() == i+1 })
		if err := leg.Bye(); err != nil { // the far end hangs up: FreeSWITCH's BYE while the REFER waits
			t.Fatal(err)
		}
		a := <-acked
		ackErr(t, a, protocol.ErrCallGone)
		if a.Error.SIPStatus != 481 {
			t.Fatalf("ack %+v", a.Error)
		}
		if got := byes(t, d, id); len(got) != 1 || got[0] != "remote_hung_up" {
			t.Fatalf("%T: byes %v", of(id), got)
		}
	}
}

// While a park's REFER is out (review, 2026-12-12, for a held bye):
//   - A device that hangs up at once waits behind the park: it hears bye{transferred} as FreeSWITCH hangs up, then the park's ack with the
//     slot, then call_gone for its own bye. Every fact reaches it, in that order.
//   - A session that drops after FreeSWITCH's BYE (the far end hung up): the bye is told to no one, the call is over at the gateway, and a
//     new session neither lists it nor hears of it later.
func TestParkAHangupOrADropWhileTheReferIsOut(t *testing.T) {
	b := newBed(t)
	ada := b.add("u-ada", domainA)
	b.push(domainA)
	d := b.connect(ada)
	b.registered(ada, 1)
	b.fs.SetReferDelay(200 * time.Millisecond)

	id, leg := b.answered(d, "9196")
	parked := make(chan protocol.Ack, 1)
	go func() { parked <- request(d, protocol.Park{CallID: id}) }()
	b.eventually("the REFER is out", func() bool { return b.fs.ReferHeld() == 1 })
	hungUp := request(d, protocol.Bye{CallID: id}) // handled after the park
	if slot := slotOf(t, <-parked); slot != "5901" || b.owner(slot) != leg.CallID {
		t.Fatalf("slot %q holds %q", slot, b.owner(slot))
	}
	ackErr(t, hungUp, protocol.ErrCallGone)
	order := []string{}
	for _, m := range frames(t, d) {
		switch body := m.Body.(type) {
		case protocol.Bye:
			if body.CallID == id {
				order = append(order, "bye "+body.Reason)
			}
		case protocol.Ack:
			if _, ok := body.Result.(protocol.ParkResult); ok {
				order = append(order, "park ack")
			} else if body.Error != nil && body.Error.Code == protocol.ErrCallGone {
				order = append(order, "bye ack")
			}
		}
	}
	if fmt.Sprint(order) != "[bye transferred park ack bye ack]" {
		t.Fatalf("order %v", order)
	}

	id2, leg2 := b.answered(d, "9196")
	go request(d, protocol.Park{CallID: id2})
	b.eventually("the REFER is out", func() bool { return b.fs.ReferHeld() == 2 })
	if err := leg2.Bye(); err != nil {
		t.Fatal(err)
	}
	d.Drop()
	d2 := b.connect(ada, id2)
	if len(d2.Ready.Calls) != 0 {
		t.Fatalf("ready.calls %+v", d2.Ready.Calls)
	}
	time.Sleep(400 * time.Millisecond) // past the REFER's answer
	if got := byes(t, d2, id2); len(got) != 0 {
		t.Fatalf("the new session heard byes %v", got)
	}
	ackErr(t, request(d2, protocol.Park{CallID: id2}), protocol.ErrCallGone)
}
