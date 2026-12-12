package calls

import (
	"time"

	"github.com/ConnorEhrgood/photonvox/gateway/internal/protocol"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/session"
)

// A device's calls that ended lately are remembered for a while, so a request for one gets call_gone ("the call ended before the
// request", contract/calling/v1 §6.2: an answer gets call_gone when FreeSWITCH's CANCEL won), not unknown_call. Only the device's own
// calls are remembered: another device's call id is still unknown_call, so call ids cannot be probed.
const (
	tombstones   = 16              // kept per device, the newest
	tombstoneAge = 2 * time.Minute // each for this long (a ring lasts at most 120 s)
)

type tombstone struct {
	id string
	at time.Time
}

// bury remembers that dev's call id ended; e.mu is held.
func (e *Engine) bury(dev *device, id string) {
	now := e.now()
	kept := make([]tombstone, 0, tombstones)
	for _, t := range dev.ended {
		if now.Sub(t.at) < tombstoneAge {
			kept = append(kept, t)
		}
	}
	if len(kept) == tombstones {
		kept = kept[1:]
	}
	dev.ended = append(kept, tombstone{id: id, at: now})
}

// missing is the error for a request that names a call device s does not hold: call_gone when it was the device's own call and ended
// lately, else unknown_call.
func (e *Engine) missing(s *session.Session, callID string) *protocol.Error {
	e.mu.Lock()
	defer e.mu.Unlock()
	if dev := e.devices[s.Device()]; dev != nil {
		now := e.now()
		for _, t := range dev.ended {
			if t.id == callID && now.Sub(t.at) < tombstoneAge {
				return perr(protocol.ErrCallGone, "The call ended before the request.")
			}
		}
	}
	return perr(protocol.ErrUnknownCall, "There is no such call on this device.")
}
