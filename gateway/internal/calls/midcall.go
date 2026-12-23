package calls

import (
	"context"
	"strconv"
	"time"

	"github.com/emiago/sipgo/sip"

	"github.com/ConnorEhrgood/photonvox/gateway/internal/limits"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/protocol"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/session"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/sipua"
)

// reoffer: the device's new offer in an answered call (hold, resume, an ICE restart, also on a call whose answered it missed) goes to
// FreeSWITCH as a re-INVITE; the 200's SDP is the ack's result.
func (e *Engine) reoffer(ctx context.Context, s *session.Session, b protocol.Reoffer) (protocol.AckResult, *protocol.Error) {
	c, dlg, perrr := e.active(s, b.CallID)
	if perrr != nil {
		return nil, perrr
	}
	offer, perrr := e.deviceSDP(s, b.CallID, b.SDP)
	if perrr != nil {
		return nil, perrr
	}
	rctx, cancel := context.WithTimeout(ctx, e.t.Request)
	defer cancel()
	res, err := dlg.Do(rctx, sip.INVITE, offer, "application/sdp")
	if err != nil || !res.IsSuccess() {
		return nil, sipError(sipStatus(res), err, "change of the call")
	}
	answer, ok := validSDP(res.Body())
	if !ok {
		return nil, perr(protocol.ErrInternal, "FreeSWITCH's answer is not an SDP the device can take.")
	}
	e.mu.Lock()
	c.local = offer
	e.mu.Unlock()
	return protocol.SDPResult{SDP: answer}, nil
}

// dtmf sends each digit as SIP INFO (application/dtmf-relay): the fallback to RFC 4733 in the media.
func (e *Engine) dtmf(ctx context.Context, s *session.Session, b protocol.DTMF) (protocol.AckResult, *protocol.Error) {
	_, dlg, perrr := e.active(s, b.CallID)
	if perrr != nil {
		return nil, perrr
	}
	for _, d := range b.Digits {
		rctx, cancel := context.WithTimeout(ctx, e.t.Request)
		body := "Signal=" + string(d) + "\r\nDuration=" + strconv.Itoa(b.DurationMS) + "\r\n"
		res, err := dlg.Do(rctx, sip.INFO, []byte(body), "application/dtmf-relay")
		cancel()
		if err != nil || !res.IsSuccess() {
			return nil, sipError(sipStatus(res), err, "digits")
		}
	}
	return nil, nil
}

// transfer is a REFER on the call: blind, Refer-To <sip:<to>@<domain>>; attended, Refer-To <sip:<user>@<domain>?Replaces=...> naming the
// device's other call by the gateway's own dialog with FreeSWITCH (each user part escaped: # is %23). The domain is the line's, never the
// dialog's. The target is checked like a dialed number; FreeSWITCH applies the transferor's call class. An emergency call is never
// transferred, either way: the gateway never lets one go (D15), and a transfer would hand the PSAP to another phone.
//
// The ack is the transfer's result, not the REFER's 202 (P6b, 2026-12-12): {} only when the REFER's implicit subscription reports a 2xx
// in its final NOTIFY's sipfrag; a failure is an error with that status (sipError: not_allowed, busy and so on), or call_gone when
// FreeSWITCH had hung up the call meanwhile; no result within the budget is timeout. NOTIFYs give transfer_progress on the way. The REFER
// and the wait together end within Timings.TransferBudget of the request's arrival (counting its time behind the device's other requests),
// inside the device's 10 s wait. FreeSWITCH's BYE meanwhile ends the call at once, but its bye is held until the result is known
// (referred), so it says transferred only for a transfer that took the call, and the dialog stays open for a NOTIFY that comes after the
// BYE (sipgo may hand the two over in either order). After a timeout with the call still up, the call is the device's again; a 2xx
// result that comes later still ends it as transferred (lateDone), and the REFER's other NOTIFYs are no later transfer's.
//
// The wait holds the lane the request came on, as a park's look does: with FreeSWITCH's default blind transfer the result comes at once,
// but with confirm-blind-transfer (the `apps` profile's since P6c) a ringing target holds it up to the budget. That lane is the worker's,
// which takes the device's ordinary requests one at a time: an emergency call is never transferred, and its requests take the session's
// urgent lane, so they never wait behind a transfer (P6c; Urgent).
//
// What FreeSWITCH reports: its own blind transfer says 200 the moment it hands the transferee to the dial plan (sofia.c,
// sofia_handle_sip_i_refer), so a target its dial plan then refuses still reads as done; it reports the dial plan's outcome only with the
// profile's confirm-blind-transfer (docs/A1-PLAN.md P6b). An attended transfer's result is FreeSWITCH's own (200, or 403 when refused).
func (e *Engine) transfer(ctx context.Context, s *session.Session, b protocol.Transfer) (protocol.AckResult, *protocol.Error) {
	c, dlg, perrr := e.active(s, b.CallID)
	if perrr != nil {
		return nil, perrr
	}
	if c.emergency {
		return nil, errEmergency("transferred")
	}
	domain := s.Domain() // the line's domain (the registry's), never the dialog's: on a call FreeSWITCH sent to the device, the local URI is its contact on 127.0.0.1 (L2 on CT 610)
	var referTo string
	var other *call
	switch {
	case b.To != "":
		if !reTo.MatchString(b.To) {
			return nil, perr(protocol.ErrBadRequest, "The transfer target is not one the gateway dials.")
		}
		// A blind transfer dials an arbitrary number on the line's behalf, so it counts against the same per-device, per-extension and
		// per-organization attempt rates as a direct dial; an emergency target is exempt, as in dial. Without this, a stolen or hostile
		// device could place calls without limit by transferring instead of dialling (toll fraud, flooding). The call being transferred is
		// handed off, not added, so the cap of 3 at once does not apply here (held is 0).
		now := e.now()
		v, _ := e.d.Store.Lookup(s.Device(), now)
		key := limits.CallKey{Device: s.Device(), Extension: v.Domain + "/" + v.Line.Extension, Org: v.TenantID}
		if code := e.d.Limits.Admit(key, b.To, 0, e.draining(), now); code != "" {
			detail := "Too many calls; try again shortly."
			if code == protocol.ErrDraining {
				detail = "The gateway is restarting; try again in a few seconds."
			}
			return nil, perr(code, detail)
		}
		referTo = "<sip:" + sipua.EscapeUser(b.To) + "@" + domain + ">"
	case b.Replaces == b.CallID:
		return nil, perr(protocol.ErrBadRequest, "An attended transfer needs the device's other call.")
	default:
		o, odlg, operr := e.active(s, b.Replaces)
		if operr != nil {
			return nil, operr
		}
		if o.emergency {
			return nil, errEmergency("transferred")
		}
		other = o
		user := sipua.EscapeUser(protocol.NormalizeCaller(odlg.RemoteUser(), "").Number)
		referTo = "<sip:" + user + "@" + domain + "?Replaces=" + sipua.EscapeHeaderValue(odlg.Replaces()) + ">"
	}
	ctx, cancel := context.WithTimeout(ctx, e.t.TransferBudget-session.Queued(ctx))
	defer cancel()
	if ctx.Err() != nil {
		return nil, perr(protocol.ErrTimeout, "The transfer could not start in time; try again.")
	}
	legs := []*call{c}
	if other != nil {
		legs = append(legs, other)
	}
	w := &referWatch{final: make(chan referFinal, 8)}
	e.mu.Lock()
	for _, x := range legs {
		x.transferring, x.referring = true, true
	}
	c.refer = w
	e.mu.Unlock()
	defer e.unwatch(c, w)
	rctx, rcancel := context.WithTimeout(ctx, e.t.Request)
	defer rcancel()
	res, err := dlg.Do(rctx, sip.REFER, nil, "", sip.NewHeader("Refer-To", referTo), e.referredBy(s, domain))
	if err != nil || !res.IsSuccess() {
		e.referred(referFailed, 0, legs...)
		return nil, sipError(sipStatus(res), err, "transfer")
	}
	var seq uint32
	if cs := res.CSeq(); cs != nil {
		seq = cs.SeqNo
	}
	status, known := e.referResult(ctx, c, w, seq)
	done := known && status < 300
	// FreeSWITCH's BYE, held meanwhile: transferred when the transfer is done, or when nothing said it failed and FreeSWITCH hung up the
	// call (its blind transfer does); remote_hung_up with the result's status when it failed. A call still up with no result is the
	// device's again: its REFER is kept as late, so a 2xx that comes after the ack still ends it as transferred (lateDone).
	outcome := referFailed
	switch {
	case done:
		outcome = referTook
	case !known:
		outcome = referUnknown
	}
	toldBye := e.referred(outcome, status, legs...)
	e.mu.Lock()
	gone := c.ended || c.hungUp
	if !known && !gone && seq != 0 && len(c.late) < maxLate {
		if c.late == nil {
			c.late = map[uint32][]*call{}
		}
		c.late[seq] = legs
	}
	e.mu.Unlock()
	if gone && !toldBye {
		e.byeBeforeAck(c)
	}
	switch {
	case done:
		e.logCall("transferred", "call_transfer", c, "attended", other != nil)
		e.transferred(ctx, c, other != nil) // the call ends (its bye told) before the ack
		return nil, nil
	case known:
		e.logCall("the transfer failed", "call_transfer_failed", c, "attended", other != nil, "sip_status", status, "call_ended", gone)
		if gone {
			return nil, &protocol.Error{Code: protocol.ErrCallGone, Detail: "The transfer failed, and the call has ended.", SIPStatus: status}
		}
		return nil, sipError(status, nil, "transfer")
	}
	e.logCall("the transfer's result did not come", "call_transfer_unknown", c, "attended", other != nil, "call_ended", gone)
	if gone {
		return nil, perr(protocol.ErrTimeout, "FreeSWITCH ended the call without saying whether the transfer went through.")
	}
	return nil, perr(protocol.ErrTimeout, "FreeSWITCH has not said in time whether the transfer went through; the call is still up.")
}

// byeBeforeAck: the call ended without its bye going out with the transfer's result (FreeSWITCH's BYE came just after the result was
// read, or the gateway ended the call). The BYE's handler tells the bye as it ends the call, so the ack waits for the call's end, for
// Timings.TransferHangup at most: the device hears the bye first, as the contract says.
func (e *Engine) byeBeforeAck(c *call) {
	t := time.NewTimer(e.t.TransferHangup)
	defer t.Stop()
	select {
	case <-c.done:
	case <-t.C:
	}
}

// transferred: a transfer's 2xx result ends the transferor's call, and the device hears bye{transferred} before the ack.
//   - Blind: the gateway hangs it up at once (endTransferor). Under the `apps` profile's confirm-blind-transfer (P6c) FreeSWITCH parks
//     the transferor after its 200 and never sends a BYE (sofia.c sofia_handle_sip_i_refer; mod_sofia.c's BLIND_TRANSFER_RESPONSE only
//     sends the NOTIFY), so the transferor hangs up, as RFC 5589 §6.1 has it do (P6c review, 2026-12-12: waiting Timings.TransferHangup for
//     a BYE that never came held every blind transfer's ack, and the device's other requests, 1 s longer). Under FreeSWITCH's default its
//     own BYE follows the 200 at once, and the two BYEs may cross: each side answers the other's, and the device hears one bye.
//   - Attended: FreeSWITCH hangs up the transferor once it has replaced the call, so its BYE is waited for, Timings.TransferHangup at most
//     (and while ctx lasts), before the gateway sends one.
//
// Either way, a BYE of FreeSWITCH's that came first is told by its handler as it ends the call, and that is waited for too (byeBeforeAck).
func (e *Engine) transferred(ctx context.Context, c *call, attended bool) {
	if attended {
		t := time.NewTimer(e.t.TransferHangup)
		defer t.Stop()
		select {
		case <-c.done:
			return
		case <-t.C:
		case <-ctx.Done():
		}
	}
	e.endTransferor(c)
	e.byeBeforeAck(c)
}

// endTransferor hangs up a call the device's REFER took, unless FreeSWITCH has: the device hears bye{transferred} as the call ends, and
// the BYE goes out in the background.
func (e *Engine) endTransferor(c *call) {
	e.mu.Lock()
	gone := c.ended || c.hungUp // hungUp: FreeSWITCH's BYE came, and its handler ends the call (it may be waiting for the order lock)
	e.mu.Unlock()
	if gone {
		return
	}
	c.order.Lock() // as FreeSWITCH's BYE handler: whichever ends the call first tells the device
	e.mu.Lock()
	ended, dlg := c.ended || c.hungUp, c.dlg
	e.mu.Unlock()
	if ended {
		c.order.Unlock()
		return
	}
	e.logCall("the transferor is hung up", "call_ended", c, "reason", "transferred")
	e.tell(c, protocol.Bye{CallID: c.id, Reason: "transferred"})
	e.end(c)
	c.order.Unlock()
	go func() {
		bctx, cancel := context.WithTimeout(context.Background(), e.t.Request)
		defer cancel()
		dlg.Bye(bctx)
	}()
}

// lateDone: a transfer the device was told had no result (its ack was timeout, the call still up) reports a 2xx after all. FreeSWITCH
// with confirm-blind-transfer reports a target that rings once it answers, often after the gateway's budget, and keeps the transferor
// parked until its park_timeout (600 s; sofia.c sofia_handle_sip_i_refer): the gateway hangs the transferor up as transferred() does in
// time, and the device hears bye{transferred} (P6b review, 2026-12-12: the call was left up, silent, for up to 600 s). The REFER's calls
// count as transferring again, so a BYE of FreeSWITCH's meanwhile is told transferred too.
func (e *Engine) lateDone(c *call, legs []*call) {
	e.mu.Lock()
	for _, x := range legs {
		x.transferring = true
	}
	e.mu.Unlock()
	e.logCall("a transfer went through after its ack", "call_transfer_late", c)
	go e.transferred(context.Background(), c, len(legs) > 1)
}

// referResult waits for the result of the REFER whose CSeq is seq (FreeSWITCH's NOTIFYs name it: Event: refer;id=<seq>): the final
// sipfrag's status and true; or false when none comes while ctx lasts, when the subscription ends without one, or within
// Timings.TransferAfterBye of the call's end (FreeSWITCH sends the result before its BYE of the transferor, so it is not waited for long
// after).
func (e *Engine) referResult(ctx context.Context, c *call, w *referWatch, seq uint32) (int, bool) {
	var after <-chan time.Time
	ended := c.done
	for {
		select {
		case f := <-w.final:
			if f.id != 0 && seq != 0 && f.id != seq {
				continue // an earlier REFER's
			}
			return f.status, f.status >= 200
		case <-ended:
			ended, after = nil, time.After(e.t.TransferAfterBye)
		case <-after:
			return 0, false
		case <-ctx.Done():
			return 0, false
		}
	}
}

// unwatch: a transfer stopped waiting for its REFER's result. When the call ended meanwhile, its dialog (which end left open for the
// result) is ended now.
func (e *Engine) unwatch(c *call, w *referWatch) {
	e.mu.Lock()
	if c.refer == w {
		c.refer = nil
	}
	ended, dlg := c.ended, c.dlg
	e.mu.Unlock()
	if ended && dlg != nil {
		dlg.End()
	}
}

// errEmergency refuses to park or transfer an emergency call (D15: only the far end or the device's own bye ends one).
func errEmergency(what string) *protocol.Error {
	return perr(protocol.ErrNotAllowed, "An emergency call is never "+what+".")
}

// lot is the gateway's view of one domain's valet lot. vox-agent's live lists the lot's keys and nothing that ties a key to the call that
// went there, so a park learns its slot as the one key that appeared while it looked: parks in a domain take turns, and a key that a park
// of the gateway's that gave up may still bring makes the next answer null.
type lot struct {
	turn  chan struct{} // held by the park that is looking (one at a time)
	stray time.Time     // until then, the call of a park that never saw its key may still reach the lot (guarded by e.mu)
}

func (e *Engine) lotOf(domain string) *lot {
	e.mu.Lock()
	defer e.mu.Unlock()
	l := e.lots[domain]
	if l == nil {
		l = &lot{turn: make(chan struct{}, 1)}
		e.lots[domain] = l
	}
	return l
}

// park is a blind transfer to the park code (valet's next free slot). It never transfers to a named slot: a valet code that names an
// occupied slot retrieves that call. The ack is the slot the call went to, or null when the gateway cannot tell (docs/A1-PLAN.md §10.6):
//   - The slot is the one key that appears in vox-agent's live (compared by lot key with a look before the REFER) within Timings.ParkWait
//     of the REFER's answer. None, more than one, or one while another park's call may still arrive (lot.stray), and the answer is null.
//   - Parks in a domain take turns, so two of the gateway's never look at once: each would take the other's call for its own (review,
//     2026-12-12). A desk phone's park in the same moment can still be taken for this one: live names no call (open for L1, §12.8).
//   - The whole park, counted from the request's arrival (it may have waited behind the device's other requests), takes at most
//     Timings.ParkBudget, inside the device's 10 s wait for the ack: the look is cut short to stay inside it, and a park that cannot start
//     with a third of it left is refused (timeout) without a REFER.
//
// Once the REFER is accepted the parked leg is hung up at once, before the slot shows up in live: the device hears that bye (transferred)
// at once, then the ack with the slot (@photonvox/calling waits for it, §11.6). FreeSWITCH's default blind transfer hangs it up itself;
// with the `apps` profile's confirm-blind-transfer (P6c) FreeSWITCH parks the transferor instead and reports nothing until the parked
// call is picked up (valet_park never bridges it), so the gateway hangs it up (endTransferor), as transferred() does after a transfer's
// 200. The transferee is in the dial plan by then (sofia.c hands it over before the REFER's handler returns), so it reaches the lot all
// the same. A BYE before the REFER's answer is told once it is answered (referred): transferred if it was accepted, else
// remote_hung_up.
func (e *Engine) park(ctx context.Context, s *session.Session, callID string) (protocol.AckResult, *protocol.Error) {
	c, dlg, perrr := e.active(s, callID)
	if perrr != nil {
		return nil, perrr
	}
	if c.emergency {
		return nil, errEmergency("parked")
	}
	ctx, cancel := context.WithTimeout(ctx, e.t.ParkBudget-session.Queued(ctx))
	defer cancel()
	// The turn and the look before the REFER leave a third of the budget for the REFER and the look after it.
	deadline, _ := ctx.Deadline()
	start, cancelStart := context.WithDeadline(ctx, deadline.Add(-e.t.ParkBudget/3))
	defer cancelStart()
	domain := s.Domain() // the line's domain (the registry's), never the dialog's: on a call FreeSWITCH sent to the device, the local URI is its contact on 127.0.0.1 (L2 on CT 610)
	l := e.lotOf(domain)
	late := perr(protocol.ErrTimeout, "The park could not start in time; try again.")
	if start.Err() != nil {
		return nil, late
	}
	select {
	case l.turn <- struct{}{}:
	case <-start.Done():
		return nil, late
	}
	defer func() { <-l.turn }()
	known, before := e.parkedKeys(start, domain)
	e.mu.Lock()
	c.transferring, c.referring = true, true
	e.mu.Unlock()
	rctx, rcancel := context.WithTimeout(ctx, e.t.Request)
	defer rcancel()
	referTo := sip.NewHeader("Refer-To", "<sip:"+sipua.EscapeUser(e.cfg.ParkCode)+"@"+domain+">")
	res, err := dlg.Do(rctx, sip.REFER, nil, "", referTo, e.referredBy(s, domain))
	accepted := err == nil && res.IsSuccess()
	outcome := referFailed
	if accepted {
		outcome = referTook
	}
	e.referred(outcome, 0, c)
	if !accepted {
		if res == nil {
			e.strayIn(l) // no answer: FreeSWITCH may have taken the park all the same
		}
		return nil, sipError(sipStatus(res), err, "park")
	}
	e.endTransferor(c)
	result := protocol.ParkResult{}
	if known {
		result.Slot = e.lookForSlot(ctx, l, domain, before)
	}
	slot := "none"
	if result.Slot != nil {
		slot = *result.Slot
	} else {
		e.strayIn(l) // its call may reach the lot after this look
	}
	e.logCall("parked", "call_parked", c, "slot", slot)
	return result, nil
}

// lookForSlot looks at live until one key appears that was not there before, for Timings.ParkWait (and while ctx lasts). It is that key's
// slot when no other call of the gateway's may still reach the lot; nil otherwise, or when none or more than one appear.
func (e *Engine) lookForSlot(ctx context.Context, l *lot, domain string, before map[string]string) *string {
	until := e.now().Add(e.t.ParkWait)
	for {
		if ok, after := e.parkedKeys(ctx, domain); ok {
			var fresh []string
			for key, slot := range after {
				if _, was := before[key]; !was {
					fresh = append(fresh, slot)
				}
			}
			e.mu.Lock()
			alone := !e.now().Before(l.stray)
			e.mu.Unlock()
			switch {
			case len(fresh) == 1 && alone:
				return &fresh[0]
			case len(fresh) > 0:
				return nil
			}
		}
		if !e.now().Before(until) {
			return nil
		}
		select {
		case <-ctx.Done():
			return nil
		case <-sleep(e.t.ParkPoll):
		}
	}
}

// strayIn: a call of the gateway's may reach l without the gateway seeing its key, for up to Timings.ParkWait from now.
func (e *Engine) strayIn(l *lot) {
	e.mu.Lock()
	defer e.mu.Unlock()
	l.stray = e.now().Add(e.t.ParkWait)
}

// parkedKeys is the domain's parked calls by lot key (each with its slot), and whether the agent could be read.
func (e *Engine) parkedKeys(ctx context.Context, domain string) (bool, map[string]string) {
	if e.d.Agent == nil {
		return false, nil
	}
	live, err := e.d.Agent.Live(ctx, domain)
	if err != nil {
		return false, nil
	}
	out := map[string]string{}
	for _, p := range live.Parked {
		out[p.LotKey] = p.Slot
	}
	return true, out
}

// referredBy names the transferring line: <sip:<extension>@<domain>>.
func (e *Engine) referredBy(s *session.Session, domain string) sip.Header {
	v, _ := e.d.Store.Lookup(s.Device(), e.now())
	return sip.NewHeader("Referred-By", "<sip:"+v.Line.Extension+"@"+domain+">")
}

func sipStatus(res *sip.Response) int {
	if res == nil {
		return 0
	}
	return res.StatusCode
}
