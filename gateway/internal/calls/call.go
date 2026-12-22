package calls

import (
	"context"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"time"

	"github.com/ConnorEhrgood/photonvox/gateway/internal/protocol"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/push"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/session"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/sipua"
)

// A call's states, as ready.calls names them.
const (
	stateSetup   = "setup"   // an outgoing call before its answer
	stateRinging = "ringing" // an incoming call before the device answered
	stateActive  = "active"
)

// call is one of a device's calls. id, dev, org and incoming never change once it is made; the other fields are guarded by the engine's
// lock.
type call struct {
	id       string
	dev      *device
	org      string // the device's organization when the call was made (logs read it without the lock)
	incoming bool
	// emergency: a call D15 never lets the gateway end (limits.Emergency.Kept: 911 or 933 as FreeSWITCH's emergency route takes them), not
	// the broader match that only exempts a call from the limits. Its requests take the session's urgent lane (Engine.Urgent), never
	// waiting behind the device's others.
	emergency bool
	state     string

	// order puts what the device is told of a call's answer before what it is told of the call's end, and makes sure the dialog of an
	// answer that crossed FreeSWITCH's BYE is forgotten: place and ring hold it while they record the answer, the BYE's handler while it
	// ends the call. It is taken before the engine's lock, never inside it.
	order sync.Mutex

	dlg   *sipua.Dialog   // once answered
	out   *sipua.Outgoing // an outgoing call's INVITE
	local []byte          // the device's last SDP (a body-less re-INVITE is answered with it)

	controlled   bool        // the device's current session holds it (made in it, or listed in its resume)
	orphan       *time.Timer // the grace while no session holds it
	transferring bool        // a REFER was accepted (or is out): FreeSWITCH's BYE is the transfer's
	canceled     bool        // the device gave up its outgoing call
	// hungUp: FreeSWITCH's BYE came. It is recorded before the BYE is answered, so a transfer's result that FreeSWITCH sends once it has
	// that 200 always finds it (P6b review, 2026-12-12).
	hungUp bool
	// referring: what came of a REFER of the device's is not known yet: a park's REFER is out, unanswered, or a transfer waits for its
	// result (the final NOTIFY). FreeSWITCH's BYE meanwhile still ends the call at once, but whether it was the transfer's or the far end's
	// is known only from that answer, so the device's bye waits for it (byeHeld; referred tells it). The wait is bounded by the request's
	// own budget (the REFER's request time, or Timings.TransferBudget), so the bye is never held longer.
	referring bool
	byeHeld   bool
	// refer: a transfer waiting for its REFER's result; transferNotify hands it the final NOTIFY. While it is set, the dialog outlives the
	// call (end leaves it to the transfer's unwatch), so a result FreeSWITCH sends after its BYE of the transferor is still read.
	refer *referWatch
	// late: the REFERs (by CSeq, with the calls each names) whose transfer was acked timeout with this call still up. A NOTIFY of one is
	// not the progress of a transfer the device makes after it; a 2xx result of one ends the call as transferred (lateDone).
	late map[uint32][]*call

	decide chan decision // an incoming call while it rings: the device's answer or decline, or the gateway's stop
	done   chan struct{} // closed when the call ends
	ended  bool

	// A call for a device that was not connected and is woken by push (push.go): held, ringing FreeSWITCH's phone side, until a session of the device
	// claims it (Attach) or the call ends. Guarded by the engine's lock, but for the push's own fields, which are set once before the call is shared.
	held     bool            // no session holds it yet: Attach hands it to the device's next session and sends the ring
	pushed   bool            // the device was woken for it (push, pushDone and pushSent are then set)
	push     push.Target     // who was woken
	offer    string          // FreeSWITCH's offer, kept for the ring the claiming session is sent
	from     protocol.Caller // the caller as the ring will say it
	pushDone chan struct{}   // closed when the call push's request has finished (a cancel push waits for it, so it can never overtake the call)
	pushSent atomic.Bool     // the push service accepted the call push

	// ringMu orders a held call's ring (ringSession) against its cancel (tell): once a cancel was told (or tried: no session held the call yet)
	// the ring is never sent, so a caller who hangs up while the ring waits for ICE servers leaves no ring after the cancel.
	ringMu     sync.Mutex
	cancelTold bool // guarded by ringMu
}

// referWatch is a transfer's wait for its REFER's result.
type referWatch struct{ final chan referFinal }

// referFinal is what a NOTIFY said of a REFER's end: id is its Event's id (the REFER's CSeq; 0 when it names none), status the sipfrag's
// final status (200 to 699), or 0 when the subscription ended without one.
type referFinal struct {
	id     uint32
	status int
}

// referOutcome is what came of a REFER of the device's, as referred settles it for each call the REFER names.
type referOutcome int

const (
	referFailed  referOutcome = iota // the REFER was refused or the transfer failed: the call is still the device's
	referTook                        // a park's REFER accepted, or a transfer done: the call is gone to its target
	referUnknown                     // no result: taken only when FreeSWITCH has hung the call up (its blind transfer does)
)

// maxLate bounds call.late: a REFER acked timeout beyond it is forgotten (its late result is then told as progress, as before P6b).
const maxLate = 4

// decision settles a ringing incoming call: answer with sdp, or refuse with code (486, 603, or 480 when the gateway stops it).
type decision struct {
	answer bool
	sdp    []byte
	code   int
	reason string
	reply  chan *protocol.Error // nil: nobody waits
}

func newCall(id string, dev *device, org string, incoming bool) *call {
	return &call{id: id, dev: dev, org: org, incoming: incoming, controlled: true, done: make(chan struct{}), decide: make(chan decision, 1)}
}

func (c *call) stopOrphan() {
	if c.orphan != nil {
		c.orphan.Stop()
		c.orphan = nil
	}
}

// orphan starts the grace for a call no session holds; an emergency call has none (D15). e.mu is held.
func (e *Engine) orphan(c *call) {
	if c.emergency || c.orphan != nil || c.ended {
		return
	}
	c.orphan = time.AfterFunc(e.t.Grace, func() {
		e.mu.Lock()
		gone := c.controlled || c.ended
		c.orphan = nil
		e.mu.Unlock()
		if !gone {
			e.logCall("a call no session holds is ended", "call_orphaned", c)
			e.hangup(c, "lost", false)
		}
	})
}

// own is device s's call callID, or nil: another device's call is never found (unknown_call).
func (e *Engine) own(s *session.Session, callID string) *call {
	e.mu.Lock()
	defer e.mu.Unlock()
	if dev := e.devices[s.Device()]; dev != nil {
		return dev.calls[callID]
	}
	return nil
}

// tell sends the device a message about c, through the session that holds the call; nothing when none does. It says whether a session took it.
func (e *Engine) tell(c *call, body protocol.Body) bool {
	if _, cancel := body.(protocol.CancelNotice); cancel {
		c.ringMu.Lock() // a ring being sent finishes first; one not yet sent is dropped (ringSession)
		defer c.ringMu.Unlock()
		c.cancelTold = true
	}
	e.mu.Lock()
	var s *session.Session
	if c.controlled {
		s = c.dev.session
	}
	e.mu.Unlock()
	return s != nil && s.Send(body) == nil
}

// end forgets a call (once): its dialog, its place in the device's table. A signed-out device's session closes once its last call ended.
func (e *Engine) end(c *call) {
	e.mu.Lock()
	if c.ended {
		e.mu.Unlock()
		return
	}
	c.ended = true
	c.stopOrphan()
	if c.dev.calls[c.id] == c {
		delete(c.dev.calls, c.id)
		e.bury(c.dev, c.id)
	}
	close(c.done)
	dlg, revoked, id := c.dlg, c.dev.revoked, c.dev.id
	keep := c.refer != nil // a transfer still reads its result in the dialog: its unwatch ends the dialog
	e.mu.Unlock()
	if dlg != nil && !keep {
		dlg.End()
	}
	if h := e.hub.Load(); h != nil && revoked {
		go h.CallsEnded(id)
	}
	e.gc(id)
}

// hangup ends a call from the gateway's side, whatever its state: a ringing incoming call is refused with 480, an outgoing setup is
// canceled, an answered call gets BYE. With tell, the device hears bye{reason}.
func (e *Engine) hangup(c *call, reason string, tell bool) {
	e.mu.Lock()
	if c.ended {
		e.mu.Unlock()
		return
	}
	state, dlg, out := c.state, c.dlg, c.out
	if !c.incoming && state == stateSetup {
		c.canceled = true
	}
	e.mu.Unlock()
	switch {
	case c.incoming && state == stateRinging:
		select {
		case c.decide <- decision{code: 480, reason: "Temporarily Unavailable"}:
		default:
		}
		if tell {
			e.tell(c, protocol.CancelNotice{CallID: c.id, Reason: "caller_gone"})
		}
		return // the ring ends the call
	case state == stateSetup:
		if out != nil {
			out.Cancel()
		}
		if tell {
			e.tell(c, protocol.Bye{CallID: c.id, Reason: reason})
		}
		return // the INVITE's end ends the call
	}
	if tell {
		e.tell(c, protocol.Bye{CallID: c.id, Reason: reason})
	}
	e.end(c)
	if dlg != nil {
		ctx, cancel := context.WithTimeout(context.Background(), e.t.Request)
		defer cancel()
		dlg.Bye(ctx)
	}
}

// inDialog handles FreeSWITCH's requests inside a call's dialog. Once the call ended, the dialog is kept only while a transfer waits for
// its result: then a NOTIFY is still read and a BYE answered, and anything else is 481.
func (e *Engine) inDialog(c *call) func(*sipua.Request) {
	return func(r *sipua.Request) {
		e.mu.Lock()
		ended := c.ended
		e.mu.Unlock()
		if ended && r.Method != "BYE" && r.Method != "NOTIFY" {
			r.Respond(481, "Call/Transaction Does Not Exist")
			return
		}
		switch r.Method {
		case "BYE":
			// Recorded before the 200 (P6b review, 2026-12-12): FreeSWITCH, or fakefs, may send a transfer's final NOTIFY once it has the
			// 200, and sipgo hands that NOTIFY its own goroutine. Recorded only after the 200 (and the order lock), a failure read in that
			// gap found the call up: the ack said not_allowed, and the bye came after it as an ordinary hang-up, without the status.
			e.mu.Lock()
			first := !c.ended && !c.hungUp
			c.hungUp = true
			// A REFER's outcome still unknown: the call ends now, as FreeSWITCH says, but its bye is told once the outcome is known
			// (referred), which says whether this BYE was the transfer's or the far end's.
			held := first && c.referring
			if held {
				c.byeHeld = true
			}
			bye := protocol.Bye{CallID: c.id, Reason: byeReason(c)}
			e.mu.Unlock()
			r.Respond(200, "OK")
			if !first {
				return
			}
			// After the answer is recorded and told (place, ring), or before it: then the answer finds the call ended and is never told.
			c.order.Lock()
			defer c.order.Unlock()
			e.mu.Lock()
			ended := c.ended
			e.mu.Unlock()
			if ended {
				return
			}
			if !held {
				e.logCall("the far end hung up", "call_ended", c, "reason", bye.Reason)
				e.tell(c, bye)
			}
			e.end(c)
		case "INVITE":
			e.remoteReoffer(c, r)
		case "NOTIFY":
			e.transferNotify(c, r) // told before the 200, so the next NOTIFY's progress never overtakes it
			r.Respond(200, "OK")
		case "INFO", "OPTIONS":
			r.Respond(200, "OK")
		default:
			r.Respond(501, "Not Implemented")
		}
	}
}

// byeReason is why FreeSWITCH's BYE ended c, as the device's bye says it: transferred while a transfer or park of the device's is accepted
// (or still out), else remote_hung_up. e.mu is held.
func byeReason(c *call) string {
	if c.transferring {
		return "transferred"
	}
	return "remote_hung_up"
}

// referred: what came of the device's REFER on cs (a transfer or a park; an attended transfer names both its calls) is known. A BYE that
// came meanwhile is told now, with the reason it settles: transferred when the REFER took the call (a park's REFER accepted, a transfer
// done, or one with no result whose call FreeSWITCH hung up), else remote_hung_up (the far end hung up as the transfer or park began, and
// the REFER failed with it, 481; or the transfer failed, status its result, and FreeSWITCH had hung up the call). A call that stays up
// counts as transferring only when the REFER took it, so a later BYE of FreeSWITCH's is the far end's (P6b review, 2026-12-12: a transfer
// with no result left it set, and an ordinary hang-up much later was told transferred). It says whether it told the first call's bye.
func (e *Engine) referred(o referOutcome, status int, cs ...*call) (toldFirst bool) {
	for i, c := range cs {
		e.mu.Lock()
		c.referring = false
		c.transferring = o == referTook || (o == referUnknown && c.hungUp)
		held := c.byeHeld
		c.byeHeld = false
		bye := protocol.Bye{CallID: c.id, Reason: byeReason(c)}
		if o == referFailed && status >= 300 && status <= 699 {
			bye.SIPStatus = status
		}
		e.mu.Unlock()
		if held {
			e.logCall("the far end hung up", "call_ended", c, "reason", bye.Reason)
			e.tell(c, bye)
		}
		if i == 0 {
			toldFirst = held
		}
	}
	return toldFirst
}

// remoteReoffer: FreeSWITCH's re-INVITE. Its offer goes to the device as reoffer{remote}, and the device's answer back in the 200. A
// body-less re-INVITE is answered with the device's last SDP.
func (e *Engine) remoteReoffer(c *call, r *sipua.Request) {
	e.mu.Lock()
	local := c.local
	var s *session.Session
	if c.controlled {
		s = c.dev.session
	}
	e.mu.Unlock()
	if len(r.Body()) == 0 {
		r.RespondSDP(local)
		return
	}
	offer, ok := validSDP(r.Body())
	if !ok || s == nil {
		r.Respond(488, "Not Acceptable Here")
		return
	}
	ctx, cancel := context.WithTimeout(context.Background(), e.t.Reoffer)
	defer cancel()
	ack, err := s.Request(ctx, protocol.Reoffer{CallID: c.id, SDP: offer, Purpose: "remote"})
	res, isSDP := ack.Result.(protocol.SDPResult)
	if err != nil || !ack.OK || !isSDP {
		r.Respond(488, "Not Acceptable Here")
		return
	}
	answer, perrr := e.deviceSDP(s, c.id, res.SDP)
	if perrr != nil {
		r.Respond(488, "Not Acceptable Here")
		return
	}
	e.mu.Lock()
	c.local = answer
	e.mu.Unlock()
	r.RespondSDP(answer)
}

// transferNotify reports a REFER's NOTIFY sipfrag as transfer_progress, and hands a final one (or the end of the subscription without one)
// to the transfer waiting for it. A NOTIFY of a REFER whose transfer was acked timeout (call.late) is neither: it is not the progress of a
// transfer the device made since (P6b review, 2026-12-12: a late failure told the next transfer failed, and its BYE then said
// remote_hung_up), and only its 2xx result counts, which ends the call as transferred (lateDone).
func (e *Engine) transferNotify(c *call, r *sipua.Request) {
	event, params, _ := strings.Cut(r.Header("Event"), ";")
	if !strings.EqualFold(strings.TrimSpace(event), "refer") {
		return
	}
	code := sipfrag(r.Body())
	terminated := strings.HasPrefix(strings.ToLower(strings.TrimSpace(r.Header("Subscription-State"))), "terminated")
	id := eventID(params)
	e.mu.Lock()
	legs, late := c.late[id]
	if late && (code >= 200 || terminated) {
		delete(c.late, id)
	}
	e.mu.Unlock()
	if late {
		if code >= 200 && code < 300 {
			e.lateDone(c, legs)
		}
		return
	}
	if code != 0 {
		e.progress(c, code)
	}
	if code < 200 && !terminated {
		return
	}
	final := referFinal{id: id}
	if code >= 200 {
		final.status = code
	}
	e.mu.Lock()
	w := c.refer
	e.mu.Unlock()
	if w != nil {
		select {
		case w.final <- final:
		default: // more results than any REFER has: nothing waits for these
		}
	}
}

// sipfrag is a NOTIFY body's status (message/sipfrag: "SIP/2.0 200 OK"), or 0.
func sipfrag(body []byte) int {
	line, _, _ := strings.Cut(string(body), "\n")
	parts := strings.Fields(line)
	if len(parts) < 2 || parts[0] != "SIP/2.0" {
		return 0
	}
	code, err := strconv.Atoi(parts[1])
	if err != nil || code < 100 || code > 699 {
		return 0
	}
	return code
}

// eventID is the id parameter of an Event header's parameters ("id=7" of "refer;id=7"): the CSeq of the REFER a NOTIFY reports on
// (RFC 3515 §2.4.6), or 0 when there is none.
func eventID(params string) uint32 {
	for _, p := range strings.Split(params, ";") {
		k, v, _ := strings.Cut(p, "=")
		if strings.EqualFold(strings.TrimSpace(k), "id") {
			if n, err := strconv.ParseUint(strings.TrimSpace(v), 10, 32); err == nil {
				return uint32(n)
			}
		}
	}
	return 0
}

// progress tells the device a transfer's progress, a NOTIFY's sipfrag status. A failure means FreeSWITCH's BYE, if one comes, is not the
// transfer's.
func (e *Engine) progress(c *call, code int) {
	tp := protocol.TransferProgress{CallID: c.id, SIPStatus: code}
	switch {
	case code < 180:
		tp.Status = "trying"
	case code < 200:
		tp.Status = "ringing"
	case code < 300:
		tp.Status = "done"
	default:
		tp.Status = "failed"
		e.mu.Lock()
		c.transferring = false
		e.mu.Unlock()
	}
	e.tell(c, tp)
}

// sipError is a device's error for a SIP failure: status (or none, when err said no answer came).
func sipError(status int, err error, what string) *protocol.Error {
	if status == 0 {
		if err == context.DeadlineExceeded {
			return perr(protocol.ErrTimeout, "FreeSWITCH did not answer the "+what+" in time.")
		}
		return perr(protocol.ErrEngineUnavailable, "FreeSWITCH could not be reached for the "+what+".")
	}
	e := &protocol.Error{SIPStatus: status}
	switch {
	case status == 481:
		e.Code, e.Detail = protocol.ErrCallGone, "The call ended before the "+what+"."
	case status == 491 || status == 486 || status == 600:
		e.Code, e.Detail = protocol.ErrBusy, "The call is busy with another change; try again."
	case status == 408:
		e.Code, e.Detail = protocol.ErrTimeout, "The "+what+" timed out."
	case status >= 500 && status < 600:
		e.Code, e.Detail = protocol.ErrEngineUnavailable, "FreeSWITCH could not do the "+what+"."
	default:
		e.Code, e.Detail = protocol.ErrNotAllowed, "FreeSWITCH refused the "+what+"."
	}
	if status < 300 || status > 699 {
		e.SIPStatus = 0
	}
	return e
}

func sleep(d time.Duration) <-chan time.Time { return time.After(d) }
