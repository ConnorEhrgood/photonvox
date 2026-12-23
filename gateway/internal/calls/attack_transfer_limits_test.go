package calls_test

// ATTACK (Dec audit, local security test): a blind transfer must obey the same
// per-device / per-extension / per-organization call-rate limits as a direct
// dial. Admit() was called only from dial(), so a stolen or hostile device could
// place outbound calls without limit by transferring instead of dialling
// (toll fraud, flooding). An emergency target stays exempt.

import (
	"testing"
	"time"

	"github.com/ConnorEhrgood/photonvox/gateway/internal/limits"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/protocol"
)

func TestBlindTransferObeysTheCallRateLimits(t *testing.T) {
	b, ada, d := transferBed(t)
	b.fs.SetConfirmBlindTransfer(false) // FreeSWITCH answers the REFER at once, so the ack is prompt

	// A call is up (this spent one of the device's attempts for the minute).
	id, _ := b.answered(d, "9196")

	// Drain the rest of this device's attempt rate, the way a run of dials would.
	now := time.Now()
	v, _ := b.store.Lookup(ada.id, now)
	key := limits.CallKey{Device: ada.id, Extension: v.Domain + "/" + v.Line.Extension, Org: v.TenantID}
	for i := 0; i < limits.DeviceAttempts+1; i++ {
		if b.limits.Admit(key, "15551230000", 0, false, time.Now()) != "" {
			break
		}
	}

	// A blind transfer to an ordinary number must now be refused, not placed.
	a := request(d, protocol.Transfer{CallID: id, To: "15551230000"})
	ackErr(t, a, protocol.ErrTooMany)

	// The call it would have transferred is untouched, and an emergency target is still allowed.
	a911 := request(d, protocol.Transfer{CallID: id, To: "911"})
	if !a911.OK && a911.Error != nil && a911.Error.Code == protocol.ErrTooMany {
		t.Fatalf("a transfer to 911 was refused by the rate limit: %+v", a911.Error)
	}
}
