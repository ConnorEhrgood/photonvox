package session

import (
	"github.com/ConnorEhrgood/photonvox/gateway/internal/logx"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/protocol"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/registry"
)

// Revocation (docs/A1-PLAN.md §10.3 step 7, §10.4, D15). A device signed out in vox-api reaches the gateway as a push in which it is a
// tombstone, or is gone. The admin API then calls Changed, which checks every open session in the domain at once. A session is checked
// again just after it is registered (a push that landed while it was connecting listed the domain without it), on every request it sends
// (Session.handle) and on every ping (Session.pinger), so revocation applies within seconds even when a Changed missed the session. This
// file is gated at 100% of statements.

// Changed is the admin API's word that domain's registry changed: every open session in it is checked against the registry now, then the
// engine reconciles its registrations and calls.
func (h *Hub) Changed(domain string) {
	h.mu.Lock()
	var in []*Session
	for _, s := range h.sessions {
		if s.domain == domain {
			in = append(in, s)
		}
	}
	h.mu.Unlock()
	for _, s := range in {
		h.recheck(s)
	}
	h.engine.Changed(domain)
}

// recheck signs a session's device out when the registry no longer holds it active in the session's domain, and otherwise sends the
// device its line if the line changed (name, extension, ring, credential held, state).
func (h *Hub) recheck(s *Session) {
	now := h.now()
	v, st := h.store.Lookup(s.device, now)
	if st != registry.Active || v.Domain != s.domain {
		h.revoke(s, reasonFor(st))
		return
	}
	s.updateLine(h.lineOf(v, now))
}

// reasonFor is signed_out's reason: a tombstone was signed out (by its user or an admin: the registry does not say which), anything else
// was removed (its domain dropped, its line or organization gone).
func reasonFor(st registry.State) string {
	if st == registry.SignedOut {
		return "signed_out"
	}
	return "removed"
}

// revoke signs a session's device out, once. The engine ends its calls and unregisters it; an emergency call in progress is kept (D15),
// and so is the session, with new calls refused (Session.Revoked), until CallsEnded says the call is over. Then signed_out and 4410: the
// session proved the key at connect, so the device may wipe it.
func (h *Hub) revoke(s *Session, reason string) {
	mu := h.orderOf(s.device)
	mu.Lock()
	if !s.markRevoked(reason) {
		mu.Unlock()
		return
	}
	emergency := h.engine.Revoke(s.device)
	mu.Unlock()
	h.log.Info("device signed out", "event", "signed_out", "device", logx.Device(s.device), "org_id", s.org, "reason", reason,
		"emergency_call_kept", emergency)
	if !emergency {
		h.signOut(s)
	}
}

// signOut sends signed_out and closes with 4410.
func (h *Hub) signOut(s *Session) {
	if s.sendOnce(protocol.SignedOut{Reason: s.RevokedReason()}) {
		s.close(protocol.CloseSignedOut, "signed out")
	}
}

// CallsEnded is the engine's word that a device's calls changed: a signed-out device's session kept open for an emergency call is closed
// once it holds no call.
func (h *Hub) CallsEnded(device string) {
	s := h.Session(device)
	if s == nil || !s.Revoked() || len(h.engine.Calls(device)) > 0 {
		return
	}
	h.log.Info("emergency call ended; signing out", "event", "signed_out_after_call", "device", logx.Device(device))
	h.signOut(s)
}
