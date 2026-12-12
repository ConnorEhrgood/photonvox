package calls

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
