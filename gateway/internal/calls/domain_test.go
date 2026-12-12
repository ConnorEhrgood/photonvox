package calls_test

// A call FreeSWITCH sends to a device is addressed to the device's contact: its Request-URI and To are on 127.0.0.1, so the dialog's local
// URI names no domain (L2 on CT 610). Park and transfer take the domain from the device's line, never the dialog (commit b405461 "park
// and transfer use the line's domain": the park looked at lot park@127.0.0.1 and never found its slot). fakefs addresses its INVITEs as
// FreeSWITCH does (P6b, 2026-12-12); before that it put <ext>@<domain> in To, so no test could see the bug. Each test here fails with the
// dialog's host in place of the line's domain.

import (
	"strings"
	"testing"
	"time"

	"github.com/ConnorEhrgood/photonvox/gateway/internal/fakedevice"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/fakefs"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/protocol"
)

// incoming has fakefs call l's line as FreeSWITCH would, d answers, and it returns the call id and fakefs's leg once the call is up.
func (b *bed) incoming(d *fakedevice.Device, l *line) (string, *fakefs.Leg) {
	b.t.Helper()
	o, ring := b.ring(d, l, fakefs.OriginateOptions{})
	if a := request(d, protocol.Answer{CallID: ring.CallID, SDP: fakedevice.SDP("")}); !a.OK {
		b.t.Fatalf("answer %+v", a.Error)
	}
	var leg *fakefs.Leg
	select {
	case leg = <-o.Answered():
	case <-time.After(5 * time.Second):
		b.t.Fatal("not answered")
	}
	b.eventually("the call is up", func() bool {
		for _, c := range b.engine.Calls(l.id) {
			if c.CallID == ring.CallID {
				return c.State == "active"
			}
		}
		return false
	})
	return ring.CallID, leg
}

// idle waits until the gateway holds none of l's calls (a device takes 3 at once).
func (b *bed) idle(l *line) {
	b.t.Helper()
	b.eventually("no calls", func() bool { return len(b.engine.Calls(l.id)) == 0 })
}

// lastRefer is the last REFER fakefs took.
func (b *bed) lastRefer() fakefs.Refer {
	b.t.Helper()
	refers := b.fs.Refers()
	if len(refers) == 0 {
		b.t.Fatal("no REFER")
	}
	return refers[len(refers)-1]
}

func TestParkAndTransferOfACallFreeSWITCHSentUseTheLinesDomain(t *testing.T) {
	b := newBed(t)
	ada := b.add("u-ada", domainA)
	b.push(domainA)
	d := b.connect(ada)
	b.registered(ada, 1)
	referredBy := "<sip:" + ada.ext + "@" + domainA + ">"

	// Park: the REFER names the line's domain, and the gateway looks at that domain's lot, where fakefs put the call (FreeSWITCH's
	// ${domain_name}, whatever Refer-To's host says).
	id, leg := b.incoming(d, ada)
	slot := slotOf(t, request(d, protocol.Park{CallID: id}))
	if slot != "5901" || b.owner(slot) != leg.CallID {
		t.Fatalf("slot %q holds %q, want 5901 holding %q", slot, b.owner(slot), leg.CallID)
	}
	if r := b.lastRefer(); r.ReferTo != "<sip:*5900@"+domainA+">" || r.Host != domainA || r.ReferredBy != referredBy || r.CallID != leg.CallID {
		t.Fatalf("park REFER %+v", r)
	}
	if got := byes(t, d, id); len(got) != 1 || got[0] != "transferred" {
		t.Fatalf("byes %v", got)
	}

	// Blind transfer.
	b.idle(ada)
	id, leg = b.incoming(d, ada)
	if a := request(d, protocol.Transfer{CallID: id, To: "202"}); !a.OK {
		t.Fatalf("transfer %+v", a.Error)
	}
	if r := b.lastRefer(); r.ReferTo != "<sip:202@"+domainA+">" || r.ReferredBy != referredBy || r.CallID != leg.CallID {
		t.Fatalf("blind REFER %+v", r)
	}

	// Attended, either way round: a call FreeSWITCH sent referred to one the device placed, and the reverse.
	b.idle(ada)
	idA, legA := b.incoming(d, ada)
	idB, _ := b.answered(d, "7100")
	if a := request(d, protocol.Transfer{CallID: idA, Replaces: idB}); !a.OK {
		t.Fatalf("attended transfer %+v", a.Error)
	}
	if r := b.lastRefer(); r.CallID != legA.CallID || r.Host != domainA || r.Target != "7100" || r.ReferredBy != referredBy {
		t.Fatalf("attended REFER %+v", r)
	}
	b.idle(ada)
	idC, _ := b.answered(d, "7100")
	idD, legD := b.incoming(d, ada)
	if a := request(d, protocol.Transfer{CallID: idC, Replaces: idD}); !a.OK {
		t.Fatalf("attended transfer %+v", a.Error)
	}
	r := b.lastRefer()
	if r.Host != domainA || !strings.HasPrefix(r.Replaces, legD.CallID+";") || r.ReferredBy != referredBy {
		t.Fatalf("attended REFER %+v", r)
	}
	if r.Target != "+15551234567" { // the caller FreeSWITCH named in its From, as a caller's number
		t.Fatalf("attended REFER's user %q", r.Target)
	}
}

// FusionPBX's valet park puts the call in the lot about 3 s after the transfer (L2 on CT 610). With the gateway's own timings (it looks
// 6 s for the slot, within a 9 s budget), the park still finds its slot, on a call FreeSWITCH sent as on one the device placed.
func TestParkFindsItsSlotWhenTheLotFillsThreeSecondsLate(t *testing.T) {
	b := newBed(t, func(o *bedOptions) { o.timings.ParkWait, o.timings.ParkPoll = 0, 0 }) // the defaults: 6 s, 250 ms; budget 9 s
	ada := b.add("u-ada", domainA)
	b.push(domainA)
	d := b.connect(ada)
	b.registered(ada, 1)
	b.fs.SetParkDelay(3 * time.Second)
	for i, call := range []func() (string, *fakefs.Leg){
		func() (string, *fakefs.Leg) { return b.incoming(d, ada) },
		func() (string, *fakefs.Leg) { return b.answered(d, "9196") },
	} {
		id, leg := call()
		sent := time.Now()
		slot := slotOf(t, request(d, protocol.Park{CallID: id}))
		took := time.Since(sent)
		want := []string{"5901", "5902"}[i]
		if slot != want || b.owner(slot) != leg.CallID {
			t.Fatalf("park %d: slot %q holds %q after %v", i, slot, b.owner(slot), took)
		}
		if took < 3*time.Second || took > 9*time.Second {
			t.Fatalf("park %d: acked after %v", i, took)
		}
		if got := byes(t, d, id); len(got) != 1 || got[0] != "transferred" {
			t.Fatalf("park %d: byes %v", i, got)
		}
	}
}
