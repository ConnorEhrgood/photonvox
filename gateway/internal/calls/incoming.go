package calls

import (
	"context"
	"strings"
	"time"

	"github.com/google/uuid"

	"github.com/ConnorEhrgood/photonvox/gateway/internal/protocol"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/push"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/registry"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/session"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/sipua"
)

// Incoming is an INVITE from FreeSWITCH to a device's contact (docs/A1-PLAN.md §10.6 "Incoming INVITE"): an unknown contact gets 404, an
// INVITE that would auto-answer 480 (D16), a device not connected 480 unless it is woken by push (A3: the call is held and the device woken,
// push.go), a device with 3 calls 486; any other rings the device, with 180 to FreeSWITCH at once.
func (e *Engine) Incoming(in *sipua.Incoming) {
	id := sipua.DeviceOf(in.User())
	if id == "" {
		in.Respond(404, "Not Found")
		return
	}
	if autoAnswer(in) {
		e.log.Info("an auto-answer INVITE is refused", "event", "auto_answer_refused", "device", id[:8])
		in.Respond(480, "Temporarily Unavailable")
		return
	}
	now := e.now()
	view, st := e.d.Store.Lookup(id, now)
	if st != registry.Active {
		in.Respond(404, "Not Found")
		return
	}
	if e.draining() {
		in.Respond(480, "Temporarily Unavailable")
		return
	}
	e.mu.Lock()
	dev := e.devices[id]
	var s *session.Session
	held := 0
	if dev != nil && !dev.revoked {
		s, held = dev.session, len(dev.calls)
	}
	e.mu.Unlock()
	callID := uuid.NewString()
	if s == nil || s.Revoked() {
		// No session holds the device. A device woken by push is rung through its push: the call is held and the app woken (push.go). Any other
		// gets 480, and FreeSWITCH carries on with the desk phone or voicemail (D16).
		if target, ok := e.pushTarget(view); ok && s == nil {
			e.incomingPushed(in, view, target, callID, held)
			return
		}
		in.Respond(480, "Temporarily Unavailable")
		return
	}
	if held >= protocol.MaxCalls {
		in.Respond(486, "Busy Here")
		return
	}
	offer, ok := validSDP(in.Body())
	if !ok {
		in.Respond(488, "Not Acceptable Here")
		return
	}
	ice, err := e.d.ICE(now)
	if err != nil {
		in.Respond(480, "Temporarily Unavailable")
		return
	}
	in.Respond(100, "Trying")
	in.Respond(180, "Ringing")
	c := newCall(callID, dev, s.Org(), true)
	c.state = stateRinging
	e.mu.Lock()
	if dev.session != s || dev.revoked || len(dev.calls) >= protocol.MaxCalls {
		e.mu.Unlock()
		in.Respond(480, "Temporarily Unavailable")
		return
	}
	dev.calls[c.id] = c
	e.mu.Unlock()
	number, name := in.Caller()
	from := protocol.NormalizeCaller(number, name)
	e.logCall("ringing", "ring", c, "from", from.Number)
	s.Send(protocol.Ring{CallID: c.id, From: from, SDP: offer, ICE: ice})
	e.ring(c, in)
}

// ring waits for whatever settles a ringing call: the device's answer or decline, a stop from the gateway, FreeSWITCH's CANCEL, or 120 s.
func (e *Engine) ring(c *call, in *sipua.Incoming) {
	timer := time.NewTimer(e.t.Ring)
	defer timer.Stop()
	select {
	case d := <-c.decide:
		if !d.answer {
			in.Respond(d.code, d.reason)
			d.settled(nil)
			e.logCall("not answered", "call_ended", c, "sip_status", d.code)
			e.canceled.Add(1)
			if d.reply == nil { // the gateway's stop, not the device's own decline: a device woken for it is told it ended
				e.cancelPush(c, false, "") // no reason: the caller may still be ringing other phones
			}
			e.end(c)
			return
		}
		// The order lock is held from the 200 until the dialog is recorded: FreeSWITCH's BYE, which may follow its ACK at once, then always
		// finds c.dlg.
		c.order.Lock()
		dlg, confirmed, err := in.Answer(d.sdp, e.inDialog(c))
		if err != nil {
			c.order.Unlock()
			d.settled(perr(protocol.ErrCallGone, "The call ended before it was answered."))
			e.canceled.Add(1)
			e.end(c)
			return
		}
		e.mu.Lock()
		c.dlg, c.state, c.local = dlg, stateActive, d.sdp
		e.mu.Unlock()
		c.order.Unlock()
		d.settled(nil)
		e.answered.Add(1)
		e.logCall("answered", "call_answered", c)
		if err := <-confirmed; err != nil { // FreeSWITCH never ACKed the 200
			e.failed.Add(1)
			e.tell(c, protocol.Bye{CallID: c.id, Reason: "failed"})
			e.end(c)
			ctx, cancel := context.WithTimeout(context.Background(), e.t.Request)
			defer cancel()
			dlg.Bye(ctx)
		}
	case reason := <-in.Canceled():
		why, pushed := "caller_gone", push.Gone
		if causeIs200(reason) {
			why, pushed = "answered_elsewhere", push.Answered
		}
		e.logCall("canceled", "call_ended", c, "reason", why)
		e.cancelPush(c, e.tell(c, protocol.CancelNotice{CallID: c.id, Reason: why}), pushed)
		e.canceled.Add(1)
		e.end(c)
	case <-timer.C:
		in.Respond(408, "Request Timeout")
		e.cancelPush(c, e.tell(c, protocol.CancelNotice{CallID: c.id, Reason: "timeout"}), push.Gone)
		e.canceled.Add(1)
		e.end(c)
	}
}

// causeIs200 says a CANCEL's Reason header says another fork answered (Reason: SIP;cause=200;text="Call completed elsewhere").
func causeIs200(reason string) bool {
	for _, part := range strings.Split(reason, ";") {
		k, v, _ := strings.Cut(strings.TrimSpace(part), "=")
		if strings.EqualFold(k, "cause") && strings.Trim(v, `" `) == "200" {
			return true
		}
	}
	return false
}

// autoAnswer says an INVITE asks to be answered without the user (a page or an intercom call): Call-Info with answer-after, an Alert-Info
// naming intercom or auto-answer, or Answer-Mode/Priv-Answer-Mode Auto (RFC 5373).
func autoAnswer(in *sipua.Incoming) bool {
	for _, v := range in.Headers("Call-Info") {
		if strings.Contains(strings.ToLower(v), "answer-after") {
			return true
		}
	}
	for _, v := range in.Headers("Alert-Info") {
		l := strings.ToLower(v)
		for _, w := range []string{"intercom", "auto-answer", "autoanswer", "auto_answer", "answer-after"} {
			if strings.Contains(l, w) {
				return true
			}
		}
	}
	for _, name := range []string{"Answer-Mode", "Priv-Answer-Mode"} {
		for _, v := range in.Headers(name) {
			if strings.HasPrefix(strings.ToLower(strings.TrimSpace(v)), "auto") {
				return true
			}
		}
	}
	return false
}

func (d decision) settled(err *protocol.Error) {
	if d.reply != nil {
		d.reply <- err
	}
}

// settle hands the device's answer or decline to the ringing call and waits for what came of it.
func (e *Engine) settle(s *session.Session, callID string, d decision) (protocol.AckResult, *protocol.Error) {
	c := e.own(s, callID)
	if c == nil {
		return nil, e.missing(s, callID)
	}
	e.mu.Lock()
	state, incoming := c.state, c.incoming
	e.mu.Unlock()
	switch {
	case !incoming:
		return nil, perr(protocol.ErrBadRequest, "Only an incoming call is answered or declined.")
	case state == stateActive && d.answer:
		return nil, nil // answered already: the same answer again
	case state != stateRinging:
		return nil, perr(protocol.ErrCallGone, "The call is no longer ringing.")
	}
	d.reply = make(chan *protocol.Error, 1)
	select {
	case c.decide <- d:
	case <-c.done:
		return nil, perr(protocol.ErrCallGone, "The call ended before it was answered.")
	default:
		return nil, perr(protocol.ErrCallGone, "The call is already being settled.")
	}
	timer := time.NewTimer(e.t.Request)
	defer timer.Stop()
	select {
	case err := <-d.reply:
		return nil, err
	case <-c.done:
		select {
		case err := <-d.reply:
			return nil, err
		default:
			return nil, perr(protocol.ErrCallGone, "The call ended before it was answered.")
		}
	case <-timer.C:
		return nil, perr(protocol.ErrTimeout, "FreeSWITCH did not take the answer in time.")
	}
}
