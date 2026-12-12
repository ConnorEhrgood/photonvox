package calls

import (
	"context"
	"strconv"

	"github.com/emiago/sipgo/sip"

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
	rctx, cancel := context.WithTimeout(ctx, e.t.Request)
	defer cancel()
	res, err := dlg.Do(rctx, sip.INVITE, []byte(b.SDP), "application/sdp")
	if err != nil || !res.IsSuccess() {
		return nil, sipError(sipStatus(res), err, "change of the call")
	}
	answer, ok := validSDP(res.Body())
	if !ok {
		return nil, perr(protocol.ErrInternal, "FreeSWITCH's answer is not an SDP the device can take.")
	}
	e.mu.Lock()
	c.local = []byte(b.SDP)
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
// device's other call by the gateway's own dialog with FreeSWITCH (each user part escaped: # is %23). The ack waits for the 202; NOTIFYs
// give transfer_progress, and FreeSWITCH's BYE gives bye{transferred}. The target is checked like a dialed number; FreeSWITCH applies the
// transferor's call class.
func (e *Engine) transfer(ctx context.Context, s *session.Session, b protocol.Transfer) (protocol.AckResult, *protocol.Error) {
	c, dlg, perrr := e.active(s, b.CallID)
	if perrr != nil {
		return nil, perrr
	}
	domain := dlg.Domain()
	var referTo string
	var other *call
	switch {
	case b.To != "":
		if !reTo.MatchString(b.To) {
			return nil, perr(protocol.ErrBadRequest, "The transfer target is not one the gateway dials.")
		}
		referTo = "<sip:" + sipua.EscapeUser(b.To) + "@" + domain + ">"
	case b.Replaces == b.CallID:
		return nil, perr(protocol.ErrBadRequest, "An attended transfer needs the device's other call.")
	default:
		o, odlg, operr := e.active(s, b.Replaces)
		if operr != nil {
			return nil, operr
		}
		other = o
		user := sipua.EscapeUser(protocol.NormalizeCaller(odlg.RemoteUser(), "").Number)
		referTo = "<sip:" + user + "@" + domain + "?Replaces=" + sipua.EscapeHeaderValue(odlg.Replaces()) + ">"
	}
	e.mu.Lock()
	c.transferring = true
	if other != nil {
		other.transferring = true
	}
	e.mu.Unlock()
	rctx, cancel := context.WithTimeout(ctx, e.t.Request)
	defer cancel()
	res, err := dlg.Do(rctx, sip.REFER, nil, "", sip.NewHeader("Refer-To", referTo), e.referredBy(s, domain))
	if err != nil || !res.IsSuccess() {
		e.mu.Lock()
		c.transferring = false
		if other != nil {
			other.transferring = false
		}
		e.mu.Unlock()
		return nil, sipError(sipStatus(res), err, "transfer")
	}
	e.logCall("transferred", "call_transfer", c, "attended", other != nil)
	return nil, nil
}

// park is a blind transfer to the park code (valet's next free slot). The slot is learned by comparing vox-agent's parked list before
// and after, for up to Timings.ParkWait: exactly one new call is the answer; none, or more than one, is null. It never transfers to a
// named slot: a valet code that names an occupied slot retrieves that call.
//
// FreeSWITCH hangs up the parked leg as soon as it takes the transfer, before the slot shows up in live. The call ends then, but the
// device hears its bye only after this ack (inDialog holds it, parkAcked sends it), so the slot reaches a call still parking: told
// first, the device's call would have ended as parked and dropped the ack, slot and all (found by the A1 harness, 2026-12-12).
func (e *Engine) park(ctx context.Context, s *session.Session, callID string) (protocol.AckResult, *protocol.Error) {
	c, dlg, perrr := e.active(s, callID)
	if perrr != nil {
		return nil, perrr
	}
	domain := dlg.Domain()
	known, before := e.parkedKeys(ctx, domain)
	e.mu.Lock()
	c.transferring, c.parking = true, true
	e.mu.Unlock()
	s.AfterAck(func() { e.parkAcked(c) })
	rctx, cancel := context.WithTimeout(ctx, e.t.Request)
	defer cancel()
	referTo := sip.NewHeader("Refer-To", "<sip:"+sipua.EscapeUser(e.cfg.ParkCode)+"@"+domain+">")
	res, err := dlg.Do(rctx, sip.REFER, nil, "", referTo, e.referredBy(s, domain))
	if err != nil || !res.IsSuccess() {
		e.mu.Lock()
		c.transferring = false
		e.mu.Unlock()
		return nil, sipError(sipStatus(res), err, "park")
	}
	result := protocol.ParkResult{}
	if !known {
		return result, nil
	}
	deadline := e.now().Add(e.t.ParkWait)
	for e.now().Before(deadline) {
		if ok, after := e.parkedKeys(ctx, domain); ok {
			var fresh []string
			for key, slot := range after {
				if _, was := before[key]; !was {
					fresh = append(fresh, slot)
				}
			}
			if len(fresh) == 1 {
				result.Slot = &fresh[0]
				break
			}
			if len(fresh) > 1 {
				break
			}
		}
		select {
		case <-ctx.Done():
			return result, nil
		case <-sleep(e.t.ParkPoll):
		}
	}
	slot := "none"
	if result.Slot != nil {
		slot = *result.Slot
	}
	e.logCall("parked", "call_parked", c, "slot", slot)
	return result, nil
}

// parkAcked: the park's ack is out (or could not go). A bye that FreeSWITCH's BYE left held meanwhile goes to the device now, after it.
func (e *Engine) parkAcked(c *call) {
	e.mu.Lock()
	bye := c.heldBye
	c.parking, c.heldBye = false, nil
	e.mu.Unlock()
	if bye != nil {
		e.tell(c, *bye)
	}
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
