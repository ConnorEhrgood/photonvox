package session

import (
	"context"

	"github.com/ConnorEhrgood/photonvox/gateway/internal/protocol"
)

// Engine is the SIP side of the devices' sessions: P6's internal/sipua (registrations towards FreeSWITCH's apps profile) and
// internal/calls (each device's call table). The hub tells it what happens to sessions and hands it the call messages; it tells the hub
// when a device's calls end (Hub.CallsEnded). Its methods are called from many goroutines.
//
// Attach, Detach and Revoke for one device never run at once, and arrive in the order the hub's sessions changed: Attach only for the
// device's current, open session (a session replaced or closed before it got there is never attached), Detach only for a session that was
// attached. They must not block on the network, and must not call Hub.Changed.
type Engine interface {
	// Attach: a device's session is ready (the ready ack went out) and is still the device's session. The engine registers the device if
	// it is registrable and takes over the calls resume lists. It is also called for a newer session that replaced an older one (§10.4
	// step 4); the older one gets no Detach. When s.Revoked() (signed out while an emergency call is kept, D15), the engine takes over the
	// calls but registers nothing.
	Attach(s *Session, resume []string)
	// Detach: a device's attached session ended with no newer one. Its calls get the 30 s grace for a resume (an emergency call stays up
	// until the far end hangs up), and a browser stays registered for 60 s (D12). It may follow a Revoke for the same device.
	Detach(device string)
	// Calls lists the calls the engine holds for a device, for ready.calls: never more than protocol.MaxListedCalls.
	Calls(device string) []protocol.ResumedCall
	// Handle answers one call message: call, answer, decline, cancel, bye, reoffer, dtmf, transfer, park, pickup, and presence_watch and
	// presence_unwatch once P11 announces presence. It must not wait on the device (the session reads its acks meanwhile, so
	// Session.Request is safe from here). While s.Revoked(), it refuses new calls and serves only the calls the device holds (D15).
	// Queued(ctx) says how long m waited behind the device's earlier messages. It is called from two workers of a session at once: the
	// urgent lane's (Urgent) and the other's; each lane's requests come one at a time, in order.
	Handle(ctx context.Context, s *Session, m protocol.Message) (protocol.AckResult, *protocol.Error)
	// Urgent says whether m, which names a call, is an emergency call's request: a call to a number FreeSWITCH's emergency route takes
	// (only that: never a number that may be a colleague's extension, such as 112 or 1911, whose transfer, park or hold would then wait on
	// the lane), or a request naming a call the engine holds as one (one a newer session resumed). Such requests are handled on a lane of
	// their own, never behind the device's other requests (docs/A1-PLAN.md P6c). Called by the session's read loop, so it must not block.
	Urgent(s *Session, m protocol.Message) bool
	// Revoke ends a signed-out device's calls except an emergency call in progress (D15), and unregisters it. It reports whether an
	// emergency call is still up; the engine then calls Hub.CallsEnded when it ends.
	Revoke(device string) (emergency bool)
	// LineReason is why the engine cannot serve a line now (credential_refused, engine_unavailable), or "" when it can.
	LineReason(domain, user string) string
	// Changed: the registry for domain changed. The engine re-registers lines whose extension or credential changed, unregisters lines
	// now desk-only, and ends the calls of devices no longer in the registry that have no session.
	Changed(domain string)
}

// NoEngine is the engine until P6: it holds no calls and reaches no FreeSWITCH, so every line is unavailable (engine_unavailable) and
// every call message is refused the same way.
type NoEngine struct{}

func (NoEngine) Attach(*Session, []string)              {}
func (NoEngine) Detach(string)                          {}
func (NoEngine) Calls(string) []protocol.ResumedCall    { return nil }
func (NoEngine) Revoke(string) bool                     { return false }
func (NoEngine) LineReason(string, string) string       { return "engine_unavailable" }
func (NoEngine) Changed(string)                         {}
func (NoEngine) Urgent(*Session, protocol.Message) bool { return false }
func (NoEngine) Handle(context.Context, *Session, protocol.Message) (protocol.AckResult, *protocol.Error) {
	return nil, &protocol.Error{Code: protocol.ErrEngineUnavailable, Detail: "Calling is not available on this gateway yet."}
}
