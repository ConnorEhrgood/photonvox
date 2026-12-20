package calls

import "github.com/ConnorEhrgood/photonvox/gateway/internal/session"

// HoldOrder takes the order lock of device's call callID, as place, ring and FreeSWITCH's BYE handler take it, and returns its release.
// A test holds it to stand for the BYE's handler held up between its 200 and its record of the BYE (P6b review, 2026-12-12: a transfer's
// failure read in that gap was acked not_allowed, with the bye after it).
func (e *Engine) HoldOrder(device, callID string) (release func()) {
	e.mu.Lock()
	c := e.devices[device].calls[callID]
	e.mu.Unlock()
	c.order.Lock()
	return c.order.Unlock
}

// WhileDialing has the next dial run f between its first count of the device's calls and its record of the new one, once: f stands for
// another lane's call (P6c: the urgent lane's, or an older session's still at work) landing in that gap.
func (e *Engine) WhileDialing(f func(s *session.Session)) {
	e.mu.Lock()
	defer e.mu.Unlock()
	e.landing = f
}

// WhileHolding has the next INVITE for a device woken by push run f between its checks and its record of the held call, once: f stands for the
// device connecting, or being signed out, in that gap.
func (e *Engine) WhileHolding(f func()) {
	e.mu.Lock()
	defer e.mu.Unlock()
	e.pushLanding = f
}

// Devices is how many device records the engine keeps.
func (e *Engine) Devices() int {
	e.mu.Lock()
	defer e.mu.Unlock()
	return len(e.devices)
}
