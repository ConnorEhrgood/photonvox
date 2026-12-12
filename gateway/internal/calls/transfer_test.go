package calls_test

// A transfer's ack is its result (P6b, 2026-12-12; docs/A1-PLAN.md §10.6 as built): {} only when the REFER's final NOTIFY reports a 2xx,
// an error with the status otherwise, call_gone when FreeSWITCH had hung up the call, timeout when no result comes within the budget. L2
// on CT 610 found the gateway acking ok on the REFER's 202 for a transfer the engine then refused. FreeSWITCH's BYE of the transferor may
// reach the gateway before the final NOTIFY (sipgo hands each request its own goroutine): the result is still read, and the device's bye
// says transferred only for a transfer that took the call.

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

// The ack waits for the result: a target that rings 400 ms before FreeSWITCH reports 200 is acked ok only then, after the progress,
// and FreeSWITCH's BYE is told as transferred. Every dialog is gone after.
func TestTransferIsAckedOnItsResultNotOnThe202(t *testing.T) {
	b, ada, d := transferBed(t)
	b.fs.SetReferFinalDelay(400 * time.Millisecond)
	for _, incoming := range []bool{false, true} {
		var id string
		if incoming {
			id, _ = b.incoming(d, ada)
		} else {
			id, _ = b.answered(d, "9196")
		}
		sent := time.Now()
		a := request(d, protocol.Transfer{CallID: id, To: "202"})
		if took := time.Since(sent); !a.OK || took < 400*time.Millisecond {
			t.Fatalf("acked %+v after %v", a.Error, took)
		}
		b.eventually("the bye", func() bool { return len(byes(t, d, id)) == 1 })
		got := fmt.Sprint(told(t, d, id))
		if got != "[progress trying progress ringing progress done bye transferred ack ok]" &&
			got != "[progress trying progress ringing progress done ack ok bye transferred]" {
			t.Fatalf("told %s", got)
		}
		b.idle(ada)
	}
	b.eventually("no dialog left", func() bool { return b.engine.UA().Dialogs() == 0 })
}

// A transfer FreeSWITCH reports failed is an error with the status, blind or attended, and the calls stay up: the device goes back to
// them (FreeSWITCH gives a failed confirmed transfer back to the transferor).
func TestTransferThatFailsIsAnErrorAndTheCallStays(t *testing.T) {
	b, ada, d := transferBed(t)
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
// (the dialog outlives the call while the transfer waits, and a NOTIFY is taken out of order). Done: bye transferred, ack ok. Failed: the
// device hears bye remote_hung_up with the status first, then call_gone with it, so it can say the transfer failed and the call is gone.
func TestTransferResultAfterFreeSWITCHsBye(t *testing.T) {
	b, ada, d := transferBed(t)
	b.fs.SetReferByeFirst(true)
	for _, c := range []struct {
		status int
		want   string
	}{
		{200, "[progress trying progress ringing bye transferred progress done ack ok]"},
		{403, "[progress trying bye remote_hung_up 403 progress failed ack call_gone 403]"},
	} {
		b.fs.SetReferResult(c.status)
		id, leg := b.incoming(d, ada)
		request(d, protocol.Transfer{CallID: id, To: "202"})
		if up(leg) {
			t.Fatal("fakefs did not hang up the transferor")
		}
		got := fmt.Sprint(told(t, d, id))
		// The bye is held until the result is known, so it may be told after the result's progress, never after the ack.
		alt := map[int]string{200: "[progress trying progress ringing progress done bye transferred ack ok]",
			403: "[progress trying progress failed bye remote_hung_up 403 ack call_gone 403]"}[c.status]
		if got != c.want && got != alt {
			t.Fatalf("%d: told %s", c.status, got)
		}
		b.idle(ada)
		b.eventually("no dialog left", func() bool { return b.engine.UA().Dialogs() == 0 })
	}
}

// No result at all: the ack is timeout at the budget, and the call stays up, its later BYE told as transferred (FreeSWITCH took the REFER
// and nothing said it failed). Once FreeSWITCH has hung up the call, the result is waited for only TransferAfterBye more.
func TestTransferWithNoResult(t *testing.T) {
	const budget, afterBye = 600 * time.Millisecond, 200 * time.Millisecond
	b, ada, d := transferBed(t, func(o *bedOptions) { o.timings.TransferBudget, o.timings.TransferAfterBye = budget, afterBye })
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
	if got := byes(t, d, id); got[0] != "transferred" {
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

// A FreeSWITCH that reports 200 and keeps the transferor's call (confirm-blind-transfer parks it until the transferor hangs up, RFC 5589
// §6.1) gets the gateway's BYE after TransferHangup, and the device bye{transferred} before the ack; one that hangs up at once (its own
// blind transfer) is never sent a BYE by the gateway.
func TestTransferDoneEndsTheTransferorsCall(t *testing.T) {
	const hangup = 300 * time.Millisecond
	b, ada, d := transferBed(t, func(o *bedOptions) { o.timings.TransferHangup = hangup })
	b.fs.SetReferKeepsTransferor(true)
	id, leg := b.answered(d, "9196")
	sent := time.Now()
	a := request(d, protocol.Transfer{CallID: id, To: "202"})
	took := time.Since(sent)
	if !a.OK || took < hangup {
		t.Fatalf("acked %+v after %v", a.Error, took)
	}
	if got := fmt.Sprint(told(t, d, id)); got != "[progress trying progress ringing progress done bye transferred ack ok]" {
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

	b.fs.SetReferKeepsTransferor(false)
	id, leg = b.answered(d, "9196")
	if a := request(d, protocol.Transfer{CallID: id, To: "202"}); !a.OK {
		t.Fatalf("ack %+v", a.Error)
	}
	<-leg.Ended()
	if leg.ByGateway() {
		t.Fatal("the gateway hung up a call FreeSWITCH was hanging up")
	}
	if got := byes(t, d, id); len(got) != 1 || got[0] != "transferred" {
		t.Fatalf("byes %v", got)
	}
}
