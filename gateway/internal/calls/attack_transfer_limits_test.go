package calls_test

import (
	"context"
	"testing"
	"time"

	"github.com/ConnorEhrgood/photonvox/gateway/internal/limits"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/protocol"
)

// spend uses up the line's call attempts, as a run of dials would.
func spend(b *bed, l *line) {
	v, _ := b.store.Lookup(l.id, time.Now())
	key := limits.CallKey{Device: l.id, Extension: v.Domain + "/" + v.Line.Extension, Org: v.TenantID}
	for i := 0; i <= limits.DeviceAttempts; i++ {
		b.limits.Admit(key, "15551230000", 0, false, time.Now())
	}
}

// A blind transfer spends a call attempt like a dial (attack test VOX-ATK-1): with none left it is refused and the call stays. Every form of an
// emergency number still goes through, and an attended transfer, which dials nothing new, is not counted.
func TestBlindTransferObeysTheCallRateLimits(t *testing.T) {
	b, ada, d := transferBed(t)
	id, leg := b.answered(d, "9196")
	idA, legA := b.answered(d, "7100")
	spend(b, ada)
	ackErr(t, request(d, protocol.Transfer{CallID: id, To: "15551230000"}), protocol.ErrTooMany)
	if !up(leg) || len(byes(t, d, id)) != 0 {
		t.Fatal("the call of the refused transfer ended")
	}
	if a := request(d, protocol.Transfer{CallID: id, Replaces: idA}); !a.OK {
		t.Fatalf("attended, with no attempts left: %+v", a.Error)
	}
	<-leg.Ended()
	<-legA.Ended()
	b.idle(ada)
}

func TestBlindTransferToAnEmergencyNumberIsNeverCounted(t *testing.T) {
	for _, to := range []string{"911", "9911", "8911", "933", "9933", "112", "*67911", "+911"} {
		t.Run(to, func(t *testing.T) {
			b, ada, d := transferBed(t)
			id, leg := b.incoming(d, ada)
			spend(b, ada)
			if a := request(d, protocol.Transfer{CallID: id, To: to}); !a.OK {
				t.Fatalf("ack %+v", a.Error)
			}
			<-leg.Ended()
		})
	}
}

// During a drain the user can still hand a call over: it leaves the gateway, which is what the drain waits for.
func TestBlindTransferDuringADrain(t *testing.T) {
	b, _, d := transferBed(t)
	id, leg := b.answered(d, "9196")
	drained := make(chan struct{})
	go func() {
		ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
		defer cancel()
		b.hub.Drain(ctx)
		b.engine.Shutdown(ctx)
		close(drained)
	}()
	b.eventually("draining", b.hub.Draining)
	if a := request(d, protocol.Transfer{CallID: id, To: "202"}); !a.OK {
		t.Fatalf("ack %+v", a.Error)
	}
	<-leg.Ended()
	<-drained
	b.stopped.Store(true)
}
