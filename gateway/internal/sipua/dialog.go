package sipua

import (
	"context"
	"errors"
	"strings"
	"sync"
	"time"

	"github.com/emiago/sipgo"
	"github.com/emiago/sipgo/sip"
	"github.com/google/uuid"
)

// Errors a dialog operation may end with.
var (
	ErrGone  = errors.New("sipua: the call is gone")
	ErrNoACK = errors.New("sipua: no ACK came for the 200")
)

// allow is what the gateway takes inside a call (in every INVITE and 2xx).
const allow = "INVITE, ACK, CANCEL, BYE, OPTIONS, INFO, NOTIFY, REFER"

// Dialog is one call's SIP dialog with FreeSWITCH, from either side. Its requests go over the gateway's connection (pinned).
type Dialog struct {
	u        *UA
	CallID   string
	local    sip.Uri // the gateway's side (From in its own requests)
	localTag string
	remote   sip.Uri // FreeSWITCH's side
	contact  *sip.ContactHeader

	mu        sync.Mutex
	remoteTag string
	target    sip.Uri // the remote target, pinned
	cseq      uint32  // the last CSeq the gateway used
	remoteSeq uint32  // the last CSeq FreeSWITCH used
	onRequest func(*Request)
	acks      map[uint32]chan struct{} // ACKs awaited, by the CSeq of the INVITE they answer
}

// OnRequest sets what handles FreeSWITCH's requests inside the dialog (BYE, re-INVITE, INFO, NOTIFY, REFER, UPDATE).
func (d *Dialog) OnRequest(f func(*Request)) {
	d.mu.Lock()
	defer d.mu.Unlock()
	d.onRequest = f
}

func (d *Dialog) handler() func(*Request) {
	d.mu.Lock()
	defer d.mu.Unlock()
	return d.onRequest
}

// matches says a request from FreeSWITCH belongs to this dialog: its To tag is the gateway's and its From tag FreeSWITCH's.
func (d *Dialog) matches(req *sip.Request) bool {
	if req.CSeq() == nil || req.From() == nil || req.To() == nil {
		return false
	}
	to, _ := req.To().Params.Get("tag")
	from, _ := req.From().Params.Get("tag")
	d.mu.Lock()
	defer d.mu.Unlock()
	return to == d.localTag && from == d.remoteTag && d.remoteTag != ""
}

// inOrder records FreeSWITCH's CSeq and says whether seq is not older than the newest so far (an older one is not recorded).
func (d *Dialog) inOrder(seq uint32) bool {
	d.mu.Lock()
	defer d.mu.Unlock()
	if seq < d.remoteSeq {
		return false
	}
	d.remoteSeq = seq
	return true
}

func (d *Dialog) awaitACK(seq uint32) chan struct{} {
	d.mu.Lock()
	defer d.mu.Unlock()
	if d.acks == nil {
		d.acks = map[uint32]chan struct{}{}
	}
	ch := make(chan struct{})
	d.acks[seq] = ch
	return ch
}

func (d *Dialog) acked(seq uint32) {
	d.mu.Lock()
	defer d.mu.Unlock()
	if ch, ok := d.acks[seq]; ok {
		close(ch)
		delete(d.acks, seq)
	}
}

// Replaces is the dialog as a Replaces header names it to FreeSWITCH (RFC 3891 §3: the to-tag is matched against the recipient's local tag,
// FreeSWITCH's own, and the from-tag against its remote tag, the gateway's): <Call-ID>;to-tag=<FreeSWITCH's tag>;from-tag=<the gateway's>.
func (d *Dialog) Replaces() string {
	d.mu.Lock()
	defer d.mu.Unlock()
	return d.CallID + ";to-tag=" + d.remoteTag + ";from-tag=" + d.localTag
}

// RemoteUser is the user part of FreeSWITCH's side of the dialog (the number dialed, or the caller).
func (d *Dialog) RemoteUser() string { return d.remote.User }

// The dialog names no domain a caller may use: on a call FreeSWITCH sent to a device, the gateway's side is the device's contact, on
// 127.0.0.1 (Request-URI and To, as FreeSWITCH addresses a registered contact; L2 on CT 610). A call's domain is its line's.

// End forgets the dialog: later requests in it get 481.
func (d *Dialog) End() { d.u.forget(d) }

// request builds a request inside the dialog from its fixed fields. An ACK takes the CSeq given; every other request the next one.
func (d *Dialog) request(method sip.RequestMethod, ackSeq uint32) *sip.Request {
	d.mu.Lock()
	target, remoteTag := d.target, d.remoteTag
	seq := ackSeq
	if method != sip.ACK {
		d.cseq++
		seq = d.cseq
	}
	d.mu.Unlock()
	req := d.u.newRequest(method, *target.Clone())
	req.AppendHeader(&sip.FromHeader{Address: *d.local.Clone(), Params: tagParams(d.localTag)})
	to := &sip.ToHeader{Address: *d.remote.Clone(), Params: sip.NewParams()}
	if remoteTag != "" {
		to.Params.Add("tag", remoteTag)
	}
	req.AppendHeader(to)
	cid := sip.CallIDHeader(d.CallID)
	req.AppendHeader(&cid)
	req.AppendHeader(&sip.CSeqHeader{SeqNo: seq, MethodName: method})
	mf := sip.MaxForwardsHeader(70)
	req.AppendHeader(&mf)
	req.AppendHeader(d.contact.Clone())
	return req
}

// Do sends a request inside the dialog and waits for its final answer, for as long as ctx and Timings.Request allow.
//
// A re-INVITE's transaction is the user agent's, not the caller's: when the caller stops waiting (its device's session closed, or its
// time is up), the transaction still runs to its end and a 2xx that comes later is ACKed. Left without its ACK, FreeSWITCH would end the
// call (RFC 3261 §13.3.1.4), an emergency call too.
func (d *Dialog) Do(ctx context.Context, method sip.RequestMethod, body []byte, contentType string, headers ...sip.Header) (*sip.Response, error) {
	req := d.request(method, 0)
	for _, h := range headers {
		req.AppendHeader(h)
	}
	if method == sip.INVITE {
		req.AppendHeader(sip.NewHeader("Allow", allow))
	}
	setBody(req, body, contentType)
	ctx, cancel := context.WithTimeout(ctx, d.u.t.Request)
	defer cancel()
	if method != sip.INVITE {
		return d.u.final(ctx, req)
	}
	type answer struct {
		res *sip.Response
		err error
	}
	done := make(chan answer, 1)
	go func() {
		tctx, tcancel := context.WithTimeout(d.u.ctx, max(d.u.t.Request, d.u.t.ACK))
		defer tcancel()
		res, err := d.u.final(tctx, req)
		if err == nil && res.IsSuccess() {
			ack := d.request(sip.ACK, req.CSeq().SeqNo)
			ack.SetBody(nil)
			err = d.u.cli.WriteRequest(ack, sipgo.ClientRequestAddVia)
		}
		done <- answer{res, err}
	}()
	select {
	case a := <-done:
		return a.res, a.err
	case <-ctx.Done():
		return nil, ctx.Err()
	}
}

// Bye ends the dialog with BYE (its answer is not waited for beyond the request time) and forgets it.
func (d *Dialog) Bye(ctx context.Context) error {
	defer d.End()
	_, err := d.Do(ctx, sip.BYE, nil, "")
	return err
}

// final sends a request and waits for its final response.
func (u *UA) final(ctx context.Context, req *sip.Request) (*sip.Response, error) {
	tx, err := u.cli.TransactionRequest(ctx, req, sipgo.ClientRequestAddVia)
	if err != nil {
		return nil, err
	}
	defer tx.Terminate()
	for {
		select {
		case res := <-tx.Responses():
			if !res.IsProvisional() {
				return res, nil
			}
		case <-tx.Done():
			if err := tx.Err(); err != nil {
				return nil, err
			}
			return nil, ErrGone
		case <-ctx.Done():
			return nil, ctx.Err()
		}
	}
}

func setBody(m sip.Message, body []byte, contentType string) {
	if len(body) > 0 && contentType != "" {
		m.AppendHeader(sip.NewHeader("Content-Type", contentType))
	}
	m.SetBody(body)
}

// ---- requests from FreeSWITCH inside a dialog ----

// Request is a request FreeSWITCH sent inside a dialog. The dialog's handler must answer it (Respond, or RespondSDP for a re-INVITE).
type Request struct {
	Method    string
	d         *Dialog
	req       *sip.Request
	tx        sip.ServerTransaction
	responded bool
}

// Body is the request's body.
func (r *Request) Body() []byte { return r.req.Body() }

// Header is the first value of a header, or "".
func (r *Request) Header(name string) string { return header(r.req, name) }

func header(m sip.Message, name string) string {
	if hs := m.GetHeaders(name); len(hs) > 0 {
		return hs[0].Value()
	}
	return ""
}

// Respond answers the request without a body.
func (r *Request) Respond(code int, reason string) error {
	r.responded = true
	return r.tx.Respond(sip.NewResponseFromRequest(r.req, code, reason, nil))
}

// RespondSDP answers a re-INVITE with 200 and an SDP, then waits for its ACK (sending the 200 again meanwhile, as RFC 3261 §13.3.1.4 has
// it). It returns ErrNoACK when none came.
func (r *Request) RespondSDP(sdp []byte) error {
	r.responded = true
	res := sip.NewResponseFromRequest(r.req, 200, "OK", nil)
	res.AppendHeader(r.d.contact.Clone())
	res.AppendHeader(sip.NewHeader("Allow", allow))
	setBody(res, sdp, "application/sdp")
	return r.d.u.sendUntilACK(r.d, r.tx, res, r.req.CSeq().SeqNo)
}

// sendUntilACK sends a 2xx to an INVITE and sends it again (T1, doubling to T2) until its ACK comes or Timings.ACK passes.
func (u *UA) sendUntilACK(d *Dialog, tx sip.ServerTransaction, res *sip.Response, seq uint32) error {
	acked := d.awaitACK(seq)
	if err := tx.Respond(res); err != nil {
		d.acked(seq)
		return ErrGone
	}
	wait, give := sip.T1, time.NewTimer(u.t.ACK)
	defer give.Stop()
	for {
		select {
		case <-acked:
			return nil
		case <-give.C:
			d.acked(seq)
			return ErrNoACK
		case <-u.ctx.Done():
			d.acked(seq)
			return ErrNoACK
		case <-time.After(wait):
			_ = tx.Respond(res)
			wait = min(2*wait, sip.T2)
		}
	}
}

// ---- an INVITE from FreeSWITCH ----

// Incoming is an INVITE FreeSWITCH sent to one of the gateway's contacts (a device's fork of a call).
type Incoming struct {
	u        *UA
	req      *sip.Request // the INVITE, with the gateway's To tag
	tx       sip.ServerTransaction
	d        *Dialog
	canceled chan string // the CANCEL's Reason header, or "" when the transaction ended otherwise
	once     sync.Once
}

func newIncoming(u *UA, req *sip.Request, tx sip.ServerTransaction) *Incoming {
	clone := req.Clone()
	tag := newTag()
	clone.To().Params.Add("tag", tag)
	from := clone.From()
	remoteTag, _ := from.Params.Get("tag")
	d := &Dialog{u: u, CallID: clone.CallID().Value(), local: *clone.To().Address.Clone(), localTag: tag, remote: *from.Address.Clone(),
		contact: contact(clone.Recipient.User), remoteTag: remoteTag, target: u.pin(clone.Contact()), cseq: clone.CSeq().SeqNo,
		remoteSeq: clone.CSeq().SeqNo}
	in := &Incoming{u: u, req: clone, tx: tx, d: d, canceled: make(chan string, 1)}
	gone := func(reason string) {
		in.once.Do(func() { in.canceled <- reason })
	}
	if !tx.OnCancel(func(c *sip.Request) { gone(header(c, "Reason")) }) {
		respond(tx, req, 487, "Request Terminated")
		return nil
	}
	tx.OnTerminate(func(string, error) { gone("") })
	return in
}

// User is the Request-URI's user: the contact the INVITE is for (pv-<device id hex>).
func (in *Incoming) User() string { return in.req.Recipient.User }

// Caller is the From header's user part and display name, as received (protocol.NormalizeCaller makes a ring's from of them). The
// display name's quoted pairs are read (\" is "), which sipgo leaves as they came.
func (in *Incoming) Caller() (number, name string) {
	f := in.req.From()
	return f.Address.User, unquote(f.DisplayName)
}

// unquote reads a quoted-string's quoted pairs (RFC 3261 §25.1: a backslash and the character it escapes).
func unquote(s string) string {
	if !strings.Contains(s, `\`) {
		return s
	}
	var b strings.Builder
	for i := 0; i < len(s); i++ {
		if s[i] == '\\' && i+1 < len(s) {
			i++
		}
		b.WriteByte(s[i])
	}
	return b.String()
}

// Header is the first value of a header, or "".
func (in *Incoming) Header(name string) string { return header(in.req, name) }

// Headers is every value of a header.
func (in *Incoming) Headers(name string) []string {
	var out []string
	for _, h := range in.req.GetHeaders(name) {
		out = append(out, h.Value())
	}
	return out
}

// Body is the INVITE's body: FreeSWITCH's offer.
func (in *Incoming) Body() []byte { return in.req.Body() }

// Respond answers the INVITE without a body: 100, 180, or a final refusal.
func (in *Incoming) Respond(code int, reason string) error {
	res := sip.NewResponseFromRequest(in.req, code, reason, nil)
	if code > 100 && code < 200 {
		res.AppendHeader(in.d.contact.Clone())
	}
	return in.tx.Respond(res)
}

// Canceled receives the CANCEL's Reason header when FreeSWITCH cancels the INVITE (SIP;cause=200 when another fork answered), or "" when
// the transaction ended for another reason.
func (in *Incoming) Canceled() <-chan string { return in.canceled }

// Answer sends 200 with the device's SDP and returns the dialog at once; confirmed then gets nil when the ACK came, or ErrNoACK (the
// dialog is then forgotten, and the caller ends the call with BYE). The INVITE's handler must wait for confirmed before it returns.
// ErrGone: FreeSWITCH canceled the INVITE first.
func (in *Incoming) Answer(sdp []byte, onRequest func(*Request)) (*Dialog, <-chan error, error) {
	select {
	case r := <-in.canceled:
		in.canceled <- r // still canceled for whoever reads it next
		return nil, nil, ErrGone
	default:
	}
	in.d.OnRequest(onRequest)
	in.u.keep(in.d)
	res := sip.NewResponseFromRequest(in.req, 200, "OK", nil)
	res.AppendHeader(in.d.contact.Clone())
	res.AppendHeader(sip.NewHeader("Allow", allow))
	setBody(res, sdp, "application/sdp")
	acked := in.d.awaitACK(in.req.CSeq().SeqNo)
	if err := in.tx.Respond(res); err != nil {
		in.d.acked(in.req.CSeq().SeqNo)
		in.u.forget(in.d)
		return nil, nil, ErrGone
	}
	confirmed := make(chan error, 1)
	go func() {
		wait, give := sip.T1, time.NewTimer(in.u.t.ACK)
		defer give.Stop()
		for {
			select {
			case <-acked:
				confirmed <- nil
				return
			case <-give.C:
			case <-in.u.ctx.Done():
			case <-time.After(wait):
				_ = in.tx.Respond(res)
				wait = min(2*wait, sip.T2)
				continue
			}
			in.d.acked(in.req.CSeq().SeqNo)
			confirmed <- ErrNoACK
			return
		}
	}()
	return in.d, confirmed, nil
}

// ---- an INVITE to FreeSWITCH ----

// InviteParams is an outgoing call, from fixed fields only (docs/A1-PLAN.md §10.5): the Request-URI is sip:<To>@<Domain>, From is the
// line, Contact the device. Caller ID, toll_allow, call classes and 911 routing are FreeSWITCH's own rules for the extension.
type InviteParams struct {
	Domain    string // the device's own domain
	Extension string // the line's extension: From, and the digest's username
	Password  string // the line's credential, for a 401 or 407
	To        string // the digits dialed (already checked against the contract's pattern); escaped here (EscapeUser)
	Contact   string // the device's contact user (ContactUser)
	SDP       []byte // the device's offer
}

// Event is what an outgoing INVITE got: a provisional response (Status 1xx), the answer (2xx, Dialog set), or its end (Status ≥ 300, or
// 0 with Err when no final response came).
type Event struct {
	Status int
	SDP    []byte
	Dialog *Dialog
	Err    error
}

// Outgoing is an INVITE the gateway sent for a device.
type Outgoing struct {
	u      *UA
	p      InviteParams
	d      *Dialog
	events chan Event

	mu         sync.Mutex
	req        *sip.Request // the last INVITE sent (a digest re-send has its own Via branch and CSeq)
	proceeded  bool         // a provisional response to it came: a CANCEL may be sent
	canceling  bool
	cancelSent bool
}

// Invite sends an INVITE for a device and returns at once; Events reports what happens to it.
func (u *UA) Invite(p InviteParams, onRequest func(*Request)) (*Outgoing, error) {
	if ok, _ := u.Connected(); !ok {
		return nil, ErrNoLink
	}
	callID := uuid.NewString()
	local := sip.Uri{Scheme: "sip", User: p.Extension, Host: p.Domain}
	remote := sip.Uri{Scheme: "sip", User: EscapeUser(p.To), Host: p.Domain}
	d := &Dialog{u: u, CallID: callID, local: local, localTag: newTag(), remote: remote, contact: contact(p.Contact), cseq: 1,
		onRequest: onRequest}
	req := u.newRequest(sip.INVITE, *remote.Clone())
	req.AppendHeader(&sip.FromHeader{Address: *local.Clone(), Params: tagParams(d.localTag)})
	req.AppendHeader(&sip.ToHeader{Address: *remote.Clone()})
	cid := sip.CallIDHeader(callID)
	req.AppendHeader(&cid)
	req.AppendHeader(&sip.CSeqHeader{SeqNo: 1, MethodName: sip.INVITE})
	mf := sip.MaxForwardsHeader(70)
	req.AppendHeader(&mf)
	req.AppendHeader(d.contact.Clone())
	req.AppendHeader(sip.NewHeader("Allow", allow))
	setBody(req, p.SDP, "application/sdp")
	o := &Outgoing{u: u, p: p, d: d, events: make(chan Event, 16), req: req}
	tx, err := u.cli.TransactionRequest(u.ctx, req, sipgo.ClientRequestAddVia)
	if err != nil {
		return nil, err
	}
	go o.run(tx)
	return o, nil
}

// Events is what the INVITE got, in order; it is closed after the last (an answer or an end).
func (o *Outgoing) Events() <-chan Event { return o.events }

// Dialog is the call's dialog (established once Events gave its 2xx).
func (o *Outgoing) Dialog() *Dialog { return o.d }

// Cancel gives up the INVITE: CANCEL now if a provisional response came, else as soon as one comes. An answer that crosses it is ACKed and
// ended with BYE.
func (o *Outgoing) Cancel() {
	o.mu.Lock()
	o.canceling = true
	o.mu.Unlock()
	o.cancelIfDue()
}

// cancelIfDue sends the CANCEL once the device gave up and the INVITE now pending got a provisional response.
func (o *Outgoing) cancelIfDue() {
	o.mu.Lock()
	send := o.canceling && o.proceeded && !o.cancelSent
	if send {
		o.cancelSent = true
	}
	o.mu.Unlock()
	if send {
		go o.sendCancel()
	}
}

func (o *Outgoing) run(tx sip.ClientTransaction) {
	defer close(o.events)
	attempts := 0
	for {
		select {
		case res := <-tx.Responses():
			switch {
			case res.IsProvisional():
				o.mu.Lock()
				o.proceeded = true
				o.mu.Unlock()
				o.cancelIfDue()
				o.events <- Event{Status: res.StatusCode, SDP: res.Body()}
			case res.IsSuccess():
				o.established(tx, res)
				return
			case (res.StatusCode == 401 || res.StatusCode == 407) && attempts < 2 && o.p.Password != "" && !o.isCanceling():
				attempts++
				o.mu.Lock()
				req := o.req.Clone() // a CANCEL may be reading the one sent
				o.mu.Unlock()
				tx.Terminate()
				ntx, err := o.u.cli.TransactionDigestAuth(o.u.ctx, req, res, sipgo.DigestAuth{Username: o.p.Extension, Password: o.p.Password})
				if err != nil {
					o.events <- Event{Err: err}
					return
				}
				o.mu.Lock()
				o.req, o.proceeded = req, false
				o.mu.Unlock()
				tx = ntx
			default:
				tx.Terminate()
				o.events <- Event{Status: res.StatusCode}
				return
			}
		case <-tx.Done():
			err := tx.Err()
			if err == nil {
				err = ErrGone
			}
			o.events <- Event{Err: err}
			return
		}
	}
}

func (o *Outgoing) isCanceling() bool {
	o.mu.Lock()
	defer o.mu.Unlock()
	return o.canceling
}

// established ACKs the answer and keeps the dialog; an answer to an INVITE the device gave up is ended with BYE.
func (o *Outgoing) established(tx sip.ClientTransaction, res *sip.Response) {
	d := o.d
	tag, _ := res.To().Params.Get("tag")
	o.mu.Lock()
	seq := o.req.CSeq().SeqNo
	o.mu.Unlock()
	d.mu.Lock()
	d.remoteTag, d.target = tag, o.u.pin(res.Contact())
	d.cseq = seq
	d.mu.Unlock()
	o.u.keep(d)
	ack := d.request(sip.ACK, seq)
	ack.SetBody(nil)
	_ = o.u.cli.WriteRequest(ack.Clone(), sipgo.ClientRequestAddVia)
	tx.OnRetransmission(func(*sip.Response) { _ = o.u.cli.WriteRequest(ack.Clone(), sipgo.ClientRequestAddVia) })
	if o.isCanceling() {
		go d.Bye(context.Background())
		o.events <- Event{Status: 487}
		return
	}
	o.events <- Event{Status: res.StatusCode, SDP: res.Body(), Dialog: d}
}

// sendCancel sends CANCEL for the last INVITE: its top Via, Call-ID, From, To and CSeq number.
func (o *Outgoing) sendCancel() {
	o.mu.Lock()
	inv := o.req
	o.mu.Unlock()
	c := o.u.newRequest(sip.CANCEL, *inv.Recipient.Clone())
	c.AppendHeader(sip.HeaderClone(inv.Via()))
	c.AppendHeader(sip.HeaderClone(inv.From()))
	c.AppendHeader(sip.HeaderClone(inv.To()))
	c.AppendHeader(sip.HeaderClone(inv.CallID()))
	c.AppendHeader(&sip.CSeqHeader{SeqNo: inv.CSeq().SeqNo, MethodName: sip.CANCEL})
	mf := sip.MaxForwardsHeader(70)
	c.AppendHeader(&mf)
	c.SetBody(nil)
	ctx, cancel := context.WithTimeout(o.u.ctx, o.u.t.Request)
	defer cancel()
	tx, err := o.u.cli.TransactionRequest(ctx, c, func(*sipgo.Client, *sip.Request) error { return nil })
	if err != nil {
		return
	}
	defer tx.Terminate()
	select {
	case <-tx.Responses():
	case <-tx.Done():
	case <-ctx.Done():
	}
}

// EscapeHeaderValue escapes a URI header's value (RFC 3261 hvalue), as a Replaces inside a Refer-To needs: ; = @ and the like become %XX.
func EscapeHeaderValue(v string) string { return escape(v, "-_.!~*'()[]/?:+$") }

// EscapeUser escapes a SIP URI's user part (RFC 3261 §25.1 user), as the number dialed in a Request-URI, a To or a Refer-To needs: any
// character but a letter, a digit or -_.!~*'()+ becomes %XX, so '#' (which the contract allows in a number) is %23. sipgo writes a user
// part as it is given.
func EscapeUser(v string) string { return escape(v, "-_.!~*'()+") }

// escape writes v with every byte but a letter, a digit or one of keep as %XX.
func escape(v, keep string) string {
	const hex = "0123456789ABCDEF"
	var b strings.Builder
	for i := 0; i < len(v); i++ {
		c := v[i]
		if c >= 'a' && c <= 'z' || c >= 'A' && c <= 'Z' || c >= '0' && c <= '9' || strings.IndexByte(keep, c) >= 0 {
			b.WriteByte(c)
			continue
		}
		b.WriteByte('%')
		b.WriteByte(hex[c>>4])
		b.WriteByte(hex[c&15])
	}
	return b.String()
}
