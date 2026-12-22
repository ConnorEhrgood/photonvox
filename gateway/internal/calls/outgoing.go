package calls

import (
	"context"
	"strings"
	"time"

	"github.com/ConnorEhrgood/photonvox/gateway/internal/limits"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/protocol"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/registry"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/session"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/sipua"
)

// Handle answers one of a device's call messages (session.Engine). It runs on one of the session's two lanes, each of which takes its
// requests one at a time, in order (docs/A1-PLAN.md P6c): an emergency call's requests on the urgent lane (Urgent), every other on the
// worker's. So it may run beside another request of the same device (dial counts the device's calls again under the lock for that). It may
// wait on FreeSWITCH (a re-INVITE's answer, a transfer's result, park's slot), never on the device.
func (e *Engine) Handle(ctx context.Context, s *session.Session, m protocol.Message) (protocol.AckResult, *protocol.Error) {
	switch b := m.Body.(type) {
	case protocol.Call:
		return e.dial(s, b.CallID, b.To, b.SDP)
	case protocol.Pickup:
		return e.pickup(ctx, s, b)
	case protocol.Answer:
		answer, perrr := e.deviceSDP(s, b.CallID, b.SDP)
		if perrr != nil {
			return nil, perrr
		}
		return e.settle(s, b.CallID, decision{answer: true, sdp: answer})
	case protocol.Decline:
		code, reason := 603, "Decline"
		if b.Reason == "busy" {
			code, reason = 486, "Busy Here"
		}
		return e.settle(s, b.CallID, decision{code: code, reason: reason})
	case protocol.CancelRequest:
		return e.cancel(s, b.CallID)
	case protocol.Bye:
		return e.bye(s, b.CallID)
	case protocol.Reoffer:
		return e.reoffer(ctx, s, b)
	case protocol.DTMF:
		return e.dtmf(ctx, s, b)
	case protocol.Transfer:
		return e.transfer(ctx, s, b)
	case protocol.Park:
		return e.park(ctx, s, b.CallID)
	}
	return nil, perr(protocol.ErrNotSupported, "This gateway does not offer that yet.")
}

// Urgent: m is an emergency call's request (session.Engine; docs/A1-PLAN.md P6c), handled on the session's urgent lane, never behind the
// device's other requests (a transfer's wait for its result, a park's look at the lot, a re-INVITE, a read of vox-agent): a call to a
// number FreeSWITCH's emergency route takes (limits.Emergency.Kept, as for D15), or a request naming a call the device holds that was made
// so (one a newer session resumed: the session that made it knew already). A pickup is never one.
//
// The narrow match, never the limits' broad one (P6c review, 2026-12-12): 112, 1911 to 7911 and 1933 to 7933 may be colleagues'
// extensions, and a call to one can be held, transferred and parked. On the urgent lane those waits would hold up a real 911 call sent
// meanwhile. A Kept call is never transferred or parked, so the only wait on the lane is an emergency call's own re-INVITE.
func (e *Engine) Urgent(s *session.Session, m protocol.Message) bool {
	switch b := m.Body.(type) {
	case protocol.Call:
		return e.d.Limits.Emergency().Kept(b.To)
	case protocol.Pickup:
		return false
	}
	c := e.own(s, protocol.CallOf(m.Body))
	if c == nil {
		return false
	}
	e.mu.Lock()
	defer e.mu.Unlock()
	return c.emergency
}

// dial places a device's outgoing call (docs/A1-PLAN.md §10.6 "Outgoing call"): the ack is {} once the INVITE is on its way; progress,
// answered or bye follow. A call_id the device already holds is acked again without a second INVITE (a resent call).
func (e *Engine) dial(s *session.Session, callID, to string, text string) (protocol.AckResult, *protocol.Error) {
	if s.Revoked() {
		return nil, perr(protocol.ErrNotAllowed, "This device was signed out; only its emergency call goes on.")
	}
	if !reTo.MatchString(to) {
		return nil, perr(protocol.ErrBadRequest, "The number is not one the gateway dials.")
	}
	offer, perrr := e.deviceSDP(s, callID, text)
	if perrr != nil {
		return nil, perrr
	}
	now := e.now()
	e.mu.Lock()
	dev := e.deviceFor(s)
	if dev.calls[callID] != nil {
		e.mu.Unlock()
		return nil, nil
	}
	held := len(dev.calls)
	landing := e.landing
	e.landing = nil
	e.mu.Unlock()
	if landing != nil {
		landing(s)
	}
	v, st := e.d.Store.Lookup(s.Device(), now)
	// The broad match (§10.7) only lets a call through: past the limits, the drain and a stale registry. Whether the gateway may ever end
	// the call (D15), and whether its requests take the session's urgent lane (Urgent), is the narrow one, Kept: an internal extension
	// such as 1911 or 112 is no reason to outlive a revocation, nor to put its transfer's wait in a 911 call's way.
	emergency := e.d.Limits.Emergency().Is(to)
	switch {
	case st != registry.Active:
		return nil, perr(protocol.ErrLineUnavailable, "This device's line is not available.")
	case v.Line.Credential.Empty():
		return nil, perr(protocol.ErrLineUnavailable, "PhotonVox holds no credential for this line.")
	case e.d.Store.Stale(now) && !emergency:
		return nil, perr(protocol.ErrLineUnavailable, "The gateway has not heard from PhotonVox for too long.")
	}
	if up, _ := e.ua.Connected(); !up {
		return nil, perr(protocol.ErrEngineUnavailable, "FreeSWITCH cannot be reached now.")
	}
	key := limits.CallKey{Device: s.Device(), Extension: v.Domain + "/" + v.Line.Extension, Org: v.TenantID}
	if code := e.d.Limits.Admit(key, to, held, e.draining(), now); code != "" {
		detail := "Too many calls; try again shortly."
		if code == protocol.ErrDraining {
			detail = "The gateway is restarting; try again in a few seconds."
		}
		return nil, perr(code, detail)
	}
	c := newCall(callID, dev, s.Org(), false)
	c.state, c.emergency, c.local = stateSetup, e.d.Limits.Emergency().Kept(to), offer
	e.mu.Lock()
	if dev.calls[callID] != nil {
		e.mu.Unlock()
		return nil, nil
	}
	// The count again, under the lock: an emergency call is placed on the session's urgent lane, beside the device's other requests
	// (P6c), so another call may have been made since held was read. The bound of 16 holds for every call, the cap for the others (the
	// limits' broad match, as Admit has it).
	if n := len(dev.calls); n >= protocol.MaxListedCalls || !emergency && n >= protocol.MaxCalls {
		e.mu.Unlock()
		return nil, perr(protocol.ErrTooMany, "Too many calls; try again shortly.")
	}
	dev.calls[callID] = c
	e.mu.Unlock()
	e.logCall("calling", "call_started", c, "to", to, "emergency", c.emergency)
	go e.place(c, sipua.InviteParams{Domain: v.Domain, Extension: v.Line.Extension, Password: v.Line.Credential.Reveal(), To: to,
		Contact: sipua.ContactUser(s.Device()), SDP: offer})
	return nil, nil
}

// place sends the INVITE and reports what comes of it.
func (e *Engine) place(c *call, p sipua.InviteParams) {
	out, err := e.ua.Invite(p, e.inDialog(c))
	if err != nil {
		e.failed.Add(1)
		e.logCall("the call could not be placed", "call_failed", c)
		e.tell(c, protocol.Bye{CallID: c.id, Reason: "failed"})
		e.end(c)
		return
	}
	e.mu.Lock()
	c.out = out
	canceled := c.canceled
	e.mu.Unlock()
	if canceled {
		out.Cancel()
	}
	for ev := range out.Events() {
		switch {
		case ev.Dialog != nil:
			e.established(c, ev)
			return
		case ev.Status >= 100 && ev.Status < 200:
			p := protocol.Progress{CallID: c.id, State: "ringing"}
			if sdp, ok := validSDP(ev.SDP); ok && len(ev.SDP) > 0 {
				p.State, p.SDP = "early", sdp
			} else if ev.Status == 100 {
				p.State = "trying"
			}
			e.tell(c, p)
		default:
			e.mu.Lock()
			canceled = c.canceled
			e.mu.Unlock()
			if canceled {
				e.canceled.Add(1)
				e.logCall("canceled", "call_ended", c, "reason", "canceled")
			} else {
				e.failed.Add(1)
				bye := protocol.Bye{CallID: c.id, Reason: "failed"}
				if ev.Status >= 300 && ev.Status <= 699 {
					bye.SIPStatus = ev.Status
				}
				e.logCall("the call failed", "call_failed", c, "sip_status", ev.Status)
				e.tell(c, bye)
			}
			e.end(c)
		}
	}
}

// established records an outgoing call's answer and tells the device. FreeSWITCH's BYE may come as soon as sipua has ACKed the 200, before
// this runs: the call is then ended already (the device was told bye), so the dialog is only forgotten and answered never follows the bye.
func (e *Engine) established(c *call, ev sipua.Event) {
	c.order.Lock()
	defer c.order.Unlock()
	sdp, ok := validSDP(ev.SDP)
	e.mu.Lock()
	ended, canceled := c.ended, c.canceled
	if !ended {
		c.dlg, c.state = ev.Dialog, stateActive
	}
	e.mu.Unlock()
	switch {
	case ended:
		ev.Dialog.End()
	case canceled: // the device gave up as the answer came: hang it up
		e.end(c)
		go ev.Dialog.Bye(context.Background())
	case !ok:
		e.failed.Add(1)
		e.tell(c, protocol.Bye{CallID: c.id, Reason: "failed"})
		e.end(c)
		go ev.Dialog.Bye(context.Background())
	default:
		e.answered.Add(1)
		e.logCall("answered", "call_answered", c)
		e.tell(c, protocol.Answered{CallID: c.id, SDP: sdp})
	}
}

// pickup takes a parked call: an INVITE to the retrieve code, as a call. The code is the slot's own lot key when the agent lists one that
// a valet retrieve dials (*5901), else the pickup template with the slot (§12.4: the lot key's form is L1's to settle).
func (e *Engine) pickup(ctx context.Context, s *session.Session, b protocol.Pickup) (protocol.AckResult, *protocol.Error) {
	number := strings.ReplaceAll(e.cfg.PickupTemplate, "{slot}", b.Slot)
	if e.d.Agent != nil {
		lctx, cancel := context.WithTimeout(ctx, time.Second)
		live, err := e.d.Agent.Live(lctx, s.Domain())
		cancel()
		if err == nil {
			for _, p := range live.Parked {
				if p.Slot == b.Slot && strings.HasPrefix(p.LotKey, "*") && reTo.MatchString(p.LotKey) {
					number = p.LotKey
					break
				}
			}
		}
	}
	return e.dial(s, b.CallID, number, b.SDP)
}

// cancel: the device gives up its outgoing call. One answered meanwhile is hung up.
func (e *Engine) cancel(s *session.Session, callID string) (protocol.AckResult, *protocol.Error) {
	c := e.own(s, callID)
	if c == nil {
		return nil, e.missing(s, callID)
	}
	e.mu.Lock()
	incoming, state, out, dlg := c.incoming, c.state, c.out, c.dlg
	if !incoming {
		c.canceled = true
	}
	e.mu.Unlock()
	switch {
	case incoming && state == stateRinging:
		return e.settle(s, callID, decision{code: 603, reason: "Decline"})
	case state == stateActive:
		e.logCall("hung up", "call_ended", c, "reason", "hung_up")
		e.end(c)
		go dlg.Bye(context.Background())
	case out != nil:
		out.Cancel()
	}
	return nil, nil
}

// bye: the device hangs up. A ringing incoming call is declined, an outgoing setup canceled.
func (e *Engine) bye(s *session.Session, callID string) (protocol.AckResult, *protocol.Error) {
	c := e.own(s, callID)
	if c == nil {
		return nil, e.missing(s, callID)
	}
	e.mu.Lock()
	incoming, state, dlg := c.incoming, c.state, c.dlg
	e.mu.Unlock()
	switch {
	case incoming && state == stateRinging:
		return e.settle(s, callID, decision{code: 603, reason: "Decline"})
	case state == stateSetup:
		return e.cancel(s, callID)
	}
	e.logCall("hung up", "call_ended", c, "reason", "hung_up")
	e.end(c)
	go func() {
		ctx, cancel := context.WithTimeout(context.Background(), e.t.Request)
		defer cancel()
		dlg.Bye(ctx)
	}()
	return nil, nil
}

// active is device s's answered call callID, or the error to give.
func (e *Engine) active(s *session.Session, callID string) (*call, *sipua.Dialog, *protocol.Error) {
	c := e.own(s, callID)
	if c == nil {
		return nil, nil, e.missing(s, callID)
	}
	e.mu.Lock()
	defer e.mu.Unlock()
	if c.state != stateActive || c.dlg == nil {
		return nil, nil, perr(protocol.ErrCallGone, "The call is not answered.")
	}
	return c, c.dlg, nil
}
