package presence

import (
	"context"

	"github.com/ConnorEhrgood/photonvox/gateway/internal/protocol"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/session"
)

// Engine is the device hub's session.Engine with presence: presence_watch and presence_unwatch are answered by Presence, everything else
// by the SIP side it wraps (internal/calls). A device's watch also ends when its session detaches and when it is signed out: an
// emergency call keeps a signed-out device's session open (D15), and colleagues' states are not that call's business. The hub sends these
// two messages here only while the gateway announces the presence feature (session.Config.Features).
type Engine struct {
	session.Engine
	Presence *Hub
}

// Handle answers presence_watch with the domain's snapshot and presence_unwatch with {} (once nothing more of the watch can be sent), and
// hands every other message on.
func (e Engine) Handle(ctx context.Context, s *session.Session, m protocol.Message) (protocol.AckResult, *protocol.Error) {
	switch m.Body.(type) {
	case protocol.PresenceWatch:
		b := m.Body.(protocol.PresenceWatch)
		snap, perr := e.Presence.Watch(ctx, s, b.Stale != nil && *b.Stale, b.Parties != nil && *b.Parties)
		if perr != nil {
			return nil, perr
		}
		return snap, nil
	case protocol.PresenceUnwatch:
		e.Presence.Unwatch(ctx, s)
		return protocol.Empty{}, nil
	}
	return e.Engine.Handle(ctx, s, m)
}

// Detach ends the device's watch, then tells the SIP side.
func (e Engine) Detach(device string) {
	e.Presence.Drop(device)
	e.Engine.Detach(device)
}

// Revoke ends the device's watch, then has the SIP side end its calls (but an emergency call, D15).
func (e Engine) Revoke(device string) bool {
	e.Presence.Drop(device)
	return e.Engine.Revoke(device)
}
