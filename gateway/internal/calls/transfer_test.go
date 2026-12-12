package calls_test

// A transfer's ack is its result (P6b, 2026-12-12; docs/A1-PLAN.md §10.6 as built): {} only when the REFER's final NOTIFY reports a 2xx,
// an error with the status otherwise, call_gone when FreeSWITCH had hung up the call, timeout when no result comes within the budget. L2
// on CT 610 found the gateway acking ok on the REFER's 202 for a transfer the engine then refused. FreeSWITCH's BYE of the transferor may
// reach the gateway before the final NOTIFY (sipgo hands each request its own goroutine): the result is still read, and the device's bye
// says transferred only for a transfer that took the call.
//
// fakefs's blind transfer acts as the `apps` profile's confirm-blind-transfer makes FreeSWITCH's act (P6c, engine/apps_profile.py): what
// came of the transfer, a failure, a late result or none at all, the transferor kept. SetConfirmBlindTransfer(false) gives FreeSWITCH's
// default: 200 at once whatever comes of the transfer, then the transferor hung up (§12.8 item 19).

import (
	"fmt"
	"testing"
	"time"

	"github.com/ConnorEhrgood/photonvox/gateway/internal/fakedevice"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/fakefs"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/protocol"
)

// told is what d heard about call id, in order: "bye <reason>[ <sip_status>]", "progress <status>", and "ack ok" or "ack <code>[ <sip
// status>]" for the acks of its transfer requests.
func told(t *testing.T, d *fakedevice.Device, id string) []string {
	t.Helper()
	var out []string
	transfers := map[string]bool{}
	for _, f := range d.Sent() {
		if tr, ok := f.Body.(protocol.Transfer); ok && tr.CallID == id {
			transfers[f.ID] = true
		}
	}
	for _, m := range frames(t, d) {
		switch body := m.Body.(type) {
		case protocol.Bye:
			if body.CallID == id {
				out = append(out, "bye "+body.Reason+sipStatusText(body.SIPStatus))
			}
		case protocol.TransferProgress:
			if body.CallID == id {
				out = append(out, "progress "+body.Status)
			}
		case protocol.Ack:
			if !transfers[body.Ack] {
				continue
			}
			if body.OK {
				out = append(out, "ack ok")
			} else {
				out = append(out, "ack "+body.Error.Code+sipStatusText(body.Error.SIPStatus))
			}
		}
	}
	return out
}

func sipStatusText(n int) string {
	if n == 0 {
		return ""
	}
	return fmt.Sprint(" ", n)
}

// up says fakefs's leg is still up.
func up(leg *fakefs.Leg) bool {
	select {
	case <-leg.Ended():
		return false
	default:
		return true
	}
}

func transferBed(t *testing.T, opts ...func(*bedOptions)) (*bed, *line, *fakedevice.Device) {
	b := newBed(t, opts...)
	ada := b.add("u-ada", domainA)
	b.push(domainA)
	d := b.connect(ada)
	b.registered(ada, 1)
	return b, ada, d
}

// The ack waits for the result: with confirm-blind-transfer, a target that rings 400 ms before it answers is acked ok only then, after
// the progress and after the bye (the gateway hangs up the transferor FreeSWITCH parked), told as transferred. With FreeSWITCH's default,
// the 200 comes at once and FreeSWITCH hangs up the transferor too (its BYE and the gateway's may cross). Every dialog is gone after.
func TestTransferIsAckedOnItsResultNotOnThe202(t *testing.T) {
	b, ada, d := transferBed(t, func(o *bedOptions) { o.timings.TransferHangup = 100 * time.Millisecond })
	b.fs.SetReferFinalDelay(400 * time.Millisecond)
	for _, confirm := range []bool{true, false} {
		b.fs.SetConfirmBlindTransfer(confirm)
		for _, incoming := range []bool{false, true} {
			var id string
			var leg *fakefs.Leg
			if incoming {
				id, leg = b.incoming(d, ada)
			} else {
				id, leg = b.answered(d, "9196")
			}
			sent := time.Now()
			a := request(d, protocol.Transfer{CallID: id, To: "202"})
			if took := time.Since(sent); !a.OK || took < 400*time.Millisecond {
				t.Fatalf("acked %+v after %v", a.Error, took)
			}
			b.eventually("the bye", func() bool { return len(byes(t, d, id)) == 1 })
			// The ack waits for the call's end too (transferred), so the bye always comes before it.
			if got := fmt.Sprint(told(t, d, id)); got != "[progress trying progress done bye transferred ack ok]" {
				t.Fatalf("confirm %v: told %s", confirm, got)
			}
			<-leg.Ended()
			if confirm && !leg.ByGateway() {
				t.Fatal("confirm: not the gateway's BYE")
			}
			b.idle(ada)
		}
	}
	b.eventually("no dialog left", func() bool { return b.engine.UA().Dialogs() == 0 })
}

// Proof 13 as staging ran it before P6c (FreeSWITCH's default blind transfer, no confirm-blind-transfer): FreeSWITCH reports 200 before
// its dial plan refuses the number, so a transfer to a number the engine refuses is acked ok and the call ends as transferred. The gateway
// cannot know better; the `apps` profile sets confirm-blind-transfer since P6c (docs/A1-PLAN.md §12.8 item 19), and then the transfer is
// refused and the call stays.
func TestTransferToARefusedNumberUnderFreeSWITCHsDefault(t *testing.T) {
	b, ada, d := transferBed(t)
	b.fs.SetConfirmBlindTransfer(false)
	b.fs.SetReferResultFor("9005550100", 403)
	id, leg := b.answered(d, "9196")
	if a := request(d, protocol.Transfer{CallID: id, To: "9005550100"}); !a.OK {
		t.Fatalf("ack %+v", a.Error)
	}
	b.eventually("the bye", func() bool { return len(byes(t, d, id)) == 1 })
	if got := fmt.Sprint(told(t, d, id)); got != "[progress trying progress done bye transferred ack ok]" {
		t.Fatalf("told %s", got)
	}
	<-leg.Ended()
	b.idle(ada)

	// The same transfer under confirm-blind-transfer is refused, and the call stays.
	b.fs.SetConfirmBlindTransfer(true)
	id, leg = b.answered(d, "9196")
	a := request(d, protocol.Transfer{CallID: id, To: "9005550100"})
	ackErr(t, a, protocol.ErrNotAllowed)
	if a.Error.SIPStatus != 403 || !up(leg) {
		t.Fatalf("ack %+v; call up %v", a.Error, up(leg))
	}
}

// A transfer FreeSWITCH reports failed is an error with the status, blind or attended, and the calls stay up: the device goes back to
// them (FreeSWITCH gives a failed confirmed transfer back to the transferor).
func TestTransferThatFailsIsAnErrorAndTheCallStays(t *testing.T) {
	b, ada, d := transferBed(t)
	b.fs.SetConfirmBlindTransfer(true)
	for _, c := range []struct {
		status int
		code   string
	}{{403, protocol.ErrNotAllowed}, {486, protocol.ErrBusy}, {404, protocol.ErrNotAllowed}, {503, protocol.ErrEngineUnavailable}} {
		b.fs.SetReferResult(c.status)
		id, leg := b.answered(d, "9196")
		a := request(d, protocol.Transfer{CallID: id, To: "9005550100"})
		ackErr(t, a, c.code)
		if a.Error.SIPStatus != c.status {
			t.Fatalf("%d: ack %+v", c.status, a.Error)
		}
		if got := fmt.Sprint(told(t, d, id)); got != fmt.Sprintf("[progress trying progress failed ack %s %d]", c.code, c.status) {
			t.Fatalf("%d: told %s", c.status, got)
		}
		time.Sleep(100 * time.Millisecond)
		if !up(leg) || len(byes(t, d, id)) != 0 {
			t.Fatalf("%d: the call ended", c.status)
		}
		if calls := b.engine.Calls(ada.id); len(calls) != 1 || calls[0].State != "active" {
			t.Fatalf("%d: calls %+v", c.status, calls)
		}
		if a := request(d, protocol.Bye{CallID: id}); !a.OK { // the user hangs up the call they kept
			t.Fatalf("bye %+v", a.Error)
		}
		b.idle(ada)
	}

	// Attended: FreeSWITCH refuses the replace (403); both calls stay.
	b.fs.SetReferResult(403)
	idA, legA := b.answered(d, "9196")
	idB, legB := b.answered(d, "7100")
	a := request(d, protocol.Transfer{CallID: idA, Replaces: idB})
	ackErr(t, a, protocol.ErrNotAllowed)
	time.Sleep(100 * time.Millisecond)
	if !up(legA) || !up(legB) || len(byes(t, d, idA)) != 0 || len(byes(t, d, idB)) != 0 {
		t.Fatal("a call of the refused attended transfer ended")
	}
}

// FreeSWITCH's BYE of the transferor comes before the final NOTIFY, the NOTIFY's CSeq the older: the gateway still reads the result
// (the dialog outlives the call while the transfer waits, and a NOTIFY is taken out of order). Done: bye transferred, ack ok. Failed (a
// confirmed transfer): the device hears bye remote_hung_up with the status first, then call_gone with it, so it can say the transfer
// failed and the call is gone.
//
// fakefs sends the NOTIFY once it has the BYE's 200, so the BYE must be recorded before that 200 (P6b review, 2026-12-12): its handler
// answered first and recorded the BYE after the call's order lock, and a result read in between was acked not_allowed, the bye after it
// without the status (1 run in 3 of the whole suite under load). Holding the order lock while the transfer runs stands for that gap.
func TestTransferResultAfterFreeSWITCHsBye(t *testing.T) {
	b, ada, d := transferBed(t)
	b.fs.SetReferByeFirst(true)
	// The bye is held until the result is known, so it comes after the result's progress and before the ack.
	for _, c := range []struct {
		status int
		want   string
	}{
		{200, "[progress trying progress done bye transferred ack ok]"},
		{403, "[progress trying progress failed bye remote_hung_up 403 ack call_gone 403]"},
	} {
		b.fs.SetConfirmBlindTransfer(c.status != 200)
		b.fs.SetReferResult(c.status)
		for _, hold := range []bool{false, true} {
			id, leg := b.incoming(d, ada)
			release := func() {}
			if hold {
				release = b.engine.HoldOrder(ada.id, id)
			}
			request(d, protocol.Transfer{CallID: id, To: "202"})
			release()
			if up(leg) {
				t.Fatal("fakefs did not hang up the transferor")
			}
			if got := fmt.Sprint(told(t, d, id)); got != c.want {
				t.Fatalf("%d (order held %v): told %s", c.status, hold, got)
			}
			b.idle(ada)
			b.eventually("no dialog left", func() bool { return b.engine.UA().Dialogs() == 0 })
		}
	}
}

// No result at all (confirm-blind-transfer and a dial plan that ends in hangup): the ack is timeout at the budget, and the call stays up
// and is the device's again: its later BYE is the far end's, remote_hung_up (P6b review, 2026-12-12: it was told transferred, so a
// refused transfer ended as "Transferred." when FreeSWITCH let the parked transferor go). Once FreeSWITCH has hung up the call, the result
// is waited for only TransferAfterBye more, and nothing said the transfer failed: transferred.
func TestTransferWithNoResult(t *testing.T) {
	const budget, afterBye = 600 * time.Millisecond, 200 * time.Millisecond
	b, ada, d := transferBed(t, func(o *bedOptions) { o.timings.TransferBudget, o.timings.TransferAfterBye = budget, afterBye })
	b.fs.SetConfirmBlindTransfer(true)
	b.fs.SetReferResult(0)
	id, leg := b.answered(d, "9196")
	sent := time.Now()
	a := request(d, protocol.Transfer{CallID: id, To: "202"})
	took := time.Since(sent)
	ackErr(t, a, protocol.ErrTimeout)
	if took < budget-100*time.Millisecond || took > budget+300*time.Millisecond {
		t.Fatalf("acked after %v (budget %v)", took, budget)
	}
	if !up(leg) || len(byes(t, d, id)) != 0 {
		t.Fatal("the call ended")
	}
	leg.Bye()
	b.eventually("the bye", func() bool { return len(byes(t, d, id)) == 1 })
	if got := byes(t, d, id); got[0] != "remote_hung_up" {
		t.Fatalf("byes %v", got)
	}
	b.idle(ada)

	b.fs.SetReferByeFirst(true)
	id, _ = b.answered(d, "9196")
	sent = time.Now()
	a = request(d, protocol.Transfer{CallID: id, To: "202"})
	took = time.Since(sent)
	ackErr(t, a, protocol.ErrTimeout)
	if took > budget-100*time.Millisecond {
		t.Fatalf("waited %v after the BYE", took)
	}
	if got := fmt.Sprint(told(t, d, id)); got != "[progress trying bye transferred ack timeout]" {
		t.Fatalf("told %s", got)
	}
	b.eventually("no dialog left", func() bool { return b.engine.UA().Dialogs() == 0 })
}

// The budget counts the time the transfer waited behind the device's earlier requests: with none left, the transfer is refused
// (timeout) without a REFER, and the call stays.
func TestTransferIsAnsweredWithinItsBudget(t *testing.T) {
	const budget = 600 * time.Millisecond
	b, _, d := transferBed(t, func(o *bedOptions) { o.timings.TransferBudget = budget })
	idA, legA := b.answered(d, "9196")
	idB, _ := b.answered(d, "9196")
	b.fs.SetReinviteDelay(900 * time.Millisecond)
	held := make(chan protocol.Ack, 1)
	go func() {
		held <- request(d, protocol.Reoffer{CallID: idB, SDP: fakedevice.SDP("sendonly"), Purpose: "hold"})
	}()
	time.Sleep(20 * time.Millisecond)
	ackErr(t, request(d, protocol.Transfer{CallID: idA, To: "202"}), protocol.ErrTimeout)
	if h := <-held; !h.OK {
		t.Fatalf("hold %+v", h)
	}
	if len(b.fs.Refers()) != 0 || !up(legA) {
		t.Fatal("a REFER went out, or the call ended")
	}
}

// A blind transfer's 200 ends the transferor's call at once: under confirm-blind-transfer FreeSWITCH parks the transferor and never sends
// a BYE (it waits for the transferor to hang up, RFC 5589 §6.1), so the gateway sends one, and the device hears bye{transferred} before
// the ack (P6c review, 2026-12-12: the gateway waited TransferHangup, 1 s, for a BYE that never came, before every blind transfer's ack).
// Under FreeSWITCH's default its own BYE follows the 200 and may cross the gateway's: the device hears one bye. An attended transfer's
// transferor is hung up by FreeSWITCH once it has replaced the call, so the gateway waits for that BYE and sends none.
func TestTransferDoneEndsTheTransferorsCall(t *testing.T) {
	const hangup = 2 * time.Second
	b, ada, d := transferBed(t, func(o *bedOptions) { o.timings.TransferHangup = hangup })
	b.fs.SetConfirmBlindTransfer(true)
	id, leg := b.answered(d, "9196")
	sent := time.Now()
	a := request(d, protocol.Transfer{CallID: id, To: "202"})
	took := time.Since(sent)
	if !a.OK || took > hangup/2 {
		t.Fatalf("acked %+v after %v", a.Error, took)
	}
	if got := fmt.Sprint(told(t, d, id)); got != "[progress trying progress done bye transferred ack ok]" {
		t.Fatalf("told %s", got)
	}
	select {
	case <-leg.Ended():
	case <-time.After(5 * time.Second):
		t.Fatal("the transferor's call was left up")
	}
	if !leg.ByGateway() {
		t.Fatal("not the gateway's BYE")
	}
	b.idle(ada)

	b.fs.SetConfirmBlindTransfer(false)
	id, leg = b.answered(d, "9196")
	sent = time.Now()
	if a := request(d, protocol.Transfer{CallID: id, To: "202"}); !a.OK || time.Since(sent) > hangup/2 {
		t.Fatalf("acked %+v after %v", a.Error, time.Since(sent))
	}
	<-leg.Ended()
	if got := fmt.Sprint(told(t, d, id)); got != "[progress trying progress done bye transferred ack ok]" {
		t.Fatalf("told %s", got)
	}
	b.idle(ada)

	idA, legA := b.answered(d, "9196")
	idB, legB := b.answered(d, "7100")
	if a := request(d, protocol.Transfer{CallID: idA, Replaces: idB}); !a.OK {
		t.Fatalf("attended: ack %+v", a.Error)
	}
	for _, leg := range []*fakefs.Leg{legA, legB} {
		<-leg.Ended()
		if leg.ByGateway() {
			t.Fatal("attended: the gateway hung up a call FreeSWITCH was hanging up")
		}
	}
	if got := byes(t, d, idA); len(got) != 1 || got[0] != "transferred" {
		t.Fatalf("attended: byes %v", got)
	}
	b.idle(ada)
}

// A result that comes after the ack (confirm-blind-transfer: a target that rings past the budget, then answers). The device was told
// timeout and has the call back; a late 200 means the transfer went through after all, and FreeSWITCH keeps the transferor parked (up to
// its park_timeout of 600 s): the gateway hangs it up and tells bye{transferred} (P6b review, 2026-12-12: the call was left up, silent).
// A late failure changes nothing: the call stays the device's, and a later BYE is the far end's.
func TestTransferResultAfterItsAck(t *testing.T) {
	const budget, late = 600 * time.Millisecond, 1200 * time.Millisecond
	b, ada, d := transferBed(t, func(o *bedOptions) {
		o.timings.TransferBudget, o.timings.TransferHangup = budget, 200*time.Millisecond
	})
	b.fs.SetConfirmBlindTransfer(true)
	b.fs.SetReferFinalDelay(late)
	id, leg := b.answered(d, "9196")
	ackErr(t, request(d, protocol.Transfer{CallID: id, To: "202"}), protocol.ErrTimeout)
	if !up(leg) {
		t.Fatal("the call ended at the ack")
	}
	select {
	case <-leg.Ended():
	case <-time.After(5 * time.Second):
		t.Fatal("the transferor was left up after the late 200")
	}
	if !leg.ByGateway() {
		t.Fatal("not the gateway's BYE")
	}
	b.eventually("the bye", func() bool { return len(byes(t, d, id)) == 1 })
	if got := fmt.Sprint(told(t, d, id)); got != "[progress trying ack timeout bye transferred]" {
		t.Fatalf("told %s", got)
	}
	b.idle(ada)

	b.fs.SetReferResult(403)
	id, leg = b.answered(d, "9196")
	sent := time.Now()
	ackErr(t, request(d, protocol.Transfer{CallID: id, To: "202"}), protocol.ErrTimeout)
	time.Sleep(late + 300*time.Millisecond - time.Since(sent)) // the late 403 has come
	if !up(leg) || len(byes(t, d, id)) != 0 {
		t.Fatal("the late failure ended the call")
	}
	leg.Bye()
	b.eventually("the bye", func() bool { return len(byes(t, d, id)) == 1 })
	if got := fmt.Sprint(told(t, d, id)); got != "[progress trying ack timeout bye remote_hung_up]" {
		t.Fatalf("told %s", got)
	}
}

// A late result of an earlier REFER is not the next transfer's (P6b review, 2026-12-12): its failure was told as the next transfer's
// progress and cleared the call's transferring, so the next transfer, done, ended with bye{remote_hung_up}, which the device shows as a
// failed transfer of a call that had ended. Here the first transfer is acked timeout, its 486 comes while the second waits, and the
// second's 200 follows FreeSWITCH's BYE of the transferor.
func TestTransferIgnoresAnEarlierREFERsLateResult(t *testing.T) {
	const budget = time.Second
	b, ada, d := transferBed(t, func(o *bedOptions) { o.timings.TransferBudget = budget })
	b.fs.SetConfirmBlindTransfer(true)
	b.fs.SetReferResult(486)
	b.fs.SetReferFinalDelay(budget + 400*time.Millisecond) // 400 ms into the second transfer's wait
	id, _ := b.answered(d, "9196")
	ackErr(t, request(d, protocol.Transfer{CallID: id, To: "202"}), protocol.ErrTimeout)
	b.fs.SetReferResult(200)
	b.fs.SetReferFinalDelay(600 * time.Millisecond)
	b.fs.SetReferByeFirst(true)
	if a := request(d, protocol.Transfer{CallID: id, To: "203"}); !a.OK {
		t.Fatalf("second transfer: %+v", a.Error)
	}
	if got := fmt.Sprint(told(t, d, id)); got != "[progress trying ack timeout progress trying progress done bye transferred ack ok]" {
		t.Fatalf("told %s", got)
	}
	b.idle(ada)
}
