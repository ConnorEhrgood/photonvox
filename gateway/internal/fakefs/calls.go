package fakefs

import (
	"context"
	"errors"
	"net/url"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"time"

	"github.com/emiago/sipgo"
	"github.com/emiago/sipgo/sip"
)

// ---- INVITEs from the gateway ----

func (fs *FS) onInvite(req *sip.Request, tx sip.ServerTransaction) {
	if req.To() == nil || req.From() == nil || req.CallID() == nil || req.CSeq() == nil {
		reply(tx, req, 400, "Bad Request")
		return
	}
	if _, ok := req.To().Params.Get("tag"); ok {
		fs.onReinvite(req, tx)
		return
	}
	fs.wait()
	from := req.From()
	ext, domain := from.Address.User, from.Address.Host
	inv := Invite{CallID: req.CallID().Value(), RURI: req.Recipient.String(), From: from.Value(), To: req.To().Value(), Body: string(req.Body()),
		At: time.Now()}
	if c := req.Contact(); c != nil {
		inv.Contact = c.Address.String()
	}
	for _, h := range req.Headers() {
		inv.Headers = append(inv.Headers, h.Name()+": "+h.Value())
	}
	inv.Authorized = fs.authorized(req, "Proxy-Authorization", ext, domain)
	fs.mu.Lock()
	fs.invites = append(fs.invites, inv)
	fs.mu.Unlock()
	if !inv.Authorized {
		if header(req, "Proxy-Authorization") != "" {
			reply(tx, req, 403, "Forbidden")
			return
		}
		reply(tx, req, 407, "Proxy Authentication Required", sip.NewHeader("Proxy-Authenticate", fs.challenge(domain).String()))
		return
	}
	number := req.Recipient.User
	tag := random(8)
	inviteReq := req.Clone()
	inviteReq.To().Params.Add("tag", tag)
	respond := func(code int, reason, sdp string) error {
		res := sip.NewResponseFromRequest(inviteReq, code, reason, nil)
		if code > 100 {
			res.AppendHeader(udpContact())
		}
		if sdp != "" {
			res.AppendHeader(sip.NewHeader("Content-Type", "application/sdp"))
		}
		res.SetBody([]byte(sdp))
		return tx.Respond(res)
	}
	fs.mu.Lock()
	b, set := fs.numbers[number]
	fs.mu.Unlock()
	if slot, ok := pickupSlot(number); ok && !set {
		if !fs.unpark(domain, slot) {
			respond(404, "Not Found", "")
			return
		}
	}
	respond(180, "Ringing", "")
	if b.Early {
		respond(183, "Session Progress", SDP(""))
	}
	switch {
	case b.Delay < 0:
		<-tx.Done()
		return
	case b.Delay > 0:
		select {
		case <-tx.Done():
			return
		case <-time.After(b.Delay):
		}
	}
	if b.Status != 0 && b.Status != 200 {
		respond(b.Status, "Refused", "")
		return
	}
	leg := fs.newLeg(inv.CallID, domain, true, number, *req.To().Address.Clone(), *from.Address.Clone(), req.Source())
	leg.localTag = tag
	leg.remoteTag, _ = from.Params.Get("tag")
	if c := req.Contact(); c != nil {
		leg.target = *c.Address.Clone()
	}
	leg.cseq, leg.inviteSeq = req.CSeq().SeqNo, req.CSeq().SeqNo
	fs.addLeg(leg)
	if err := respond(200, "OK", SDP("")); err != nil {
		leg.end(false)
		return
	}
	// The 200 goes again until the gateway's ACK comes, over the gateway's connection (it must never follow the UDP Contact).
	res := sip.NewResponseFromRequest(inviteReq, 200, "OK", nil)
	res.AppendHeader(udpContact())
	res.AppendHeader(sip.NewHeader("Content-Type", "application/sdp"))
	res.SetBody([]byte(SDP("")))
	wait := sip.T1
	give := time.After(8 * time.Second)
	for {
		select {
		case <-leg.acked:
			if b.ByeOnAck {
				leg.Bye()
			}
			return
		case <-give:
			go leg.Bye()
			return
		case <-time.After(wait):
			_ = tx.Respond(res)
			wait = min(2*wait, sip.T2)
		}
	}
}

func pickupSlot(number string) (string, bool) {
	if len(number) != 5 || !strings.HasPrefix(number, "*59") {
		return "", false
	}
	if _, err := strconv.Atoi(number[1:]); err != nil {
		return "", false
	}
	return number[1:], true
}

// onReinvite answers a re-INVITE from the gateway (hold, resume, an ICE restart) with fakefs's SDP, the direction mirrored.
func (fs *FS) onReinvite(req *sip.Request, tx sip.ServerTransaction) {
	leg := fs.Leg(req.CallID().Value())
	if leg == nil {
		reply(tx, req, 481, "Call/Transaction Does Not Exist")
		return
	}
	offer := string(req.Body())
	fs.mu.Lock()
	fs.reinvites = append(fs.reinvites, offer)
	delay := fs.reDelay
	fs.mu.Unlock()
	if delay > 0 {
		time.Sleep(delay)
	}
	dir := "sendrecv"
	switch {
	case strings.Contains(offer, "a=sendonly"):
		dir = "recvonly"
	case strings.Contains(offer, "a=inactive"):
		dir = "inactive"
	}
	ack := leg.awaitACK(req.CSeq().SeqNo)
	res := sip.NewResponseFromRequest(req, 200, "OK", nil)
	res.AppendHeader(udpContact())
	res.AppendHeader(sip.NewHeader("Content-Type", "application/sdp"))
	res.SetBody([]byte(SDP(dir)))
	_ = tx.Respond(res)
	select {
	case <-ack:
		fs.mu.Lock()
		fs.reAcked++
		fs.mu.Unlock()
	case <-time.After(8 * time.Second):
	}
}

func (l *Leg) awaitACK(seq uint32) chan struct{} {
	l.mu.Lock()
	defer l.mu.Unlock()
	if l.acks == nil {
		l.acks = map[uint32]chan struct{}{}
	}
	ch := make(chan struct{})
	l.acks[seq] = ch
	return ch
}

// onAck matches an ACK to what it acknowledges by CSeq and the To tag fakefs gave, never by Call-ID alone: the ACK of a 407 (CSeq 1) shares
// the Call-ID of the INVITE fakefs answers with 200 (CSeq 2), and may arrive after that INVITE made the leg.
func (fs *FS) onAck(req *sip.Request, _ sip.ServerTransaction) {
	if req.CallID() == nil || req.CSeq() == nil || req.To() == nil {
		return
	}
	leg := fs.Leg(req.CallID().Value())
	if leg == nil {
		return
	}
	seq := req.CSeq().SeqNo
	tag, _ := req.To().Params.Get("tag")
	leg.mu.Lock()
	if ch, ok := leg.acks[seq]; ok {
		close(ch)
		delete(leg.acks, seq)
	}
	first := leg.FromGW && seq == leg.inviteSeq && tag == leg.localTag
	leg.mu.Unlock()
	if first {
		leg.ackOnce.Do(func() { close(leg.acked) })
	}
}

func (fs *FS) onBye(req *sip.Request, tx sip.ServerTransaction) {
	leg := fs.Leg(req.CallID().Value())
	if leg == nil {
		reply(tx, req, 481, "Call/Transaction Does Not Exist")
		return
	}
	reply(tx, req, 200, "OK")
	leg.end(true)
}

func (fs *FS) onInfo(req *sip.Request, tx sip.ServerTransaction) {
	if fs.Leg(req.CallID().Value()) == nil {
		reply(tx, req, 481, "Call/Transaction Does Not Exist")
		return
	}
	fs.mu.Lock()
	fs.infos = append(fs.infos, Info{CallID: req.CallID().Value(), ContentType: header(req, "Content-Type"), Body: string(req.Body())})
	fs.mu.Unlock()
	reply(tx, req, 200, "OK")
}

// ---- REFER: transfers and park ----

func (fs *FS) onRefer(req *sip.Request, tx sip.ServerTransaction) {
	fs.mu.Lock()
	wait := fs.referDelay
	fs.mu.Unlock()
	if wait > 0 { // a slow answer: a BYE meanwhile leaves the REFER no dialog (481)
		fs.referHeld.Add(1)
		time.Sleep(wait)
	}
	leg := fs.Leg(req.CallID().Value())
	if leg == nil {
		reply(tx, req, 481, "Call/Transaction Does Not Exist")
		return
	}
	raw := header(req, "Refer-To")
	r := Refer{CallID: leg.CallID, ReferTo: raw, ReferredBy: header(req, "Referred-By")}
	// As FreeSWITCH (sofia.c, sofia_handle_sip_i_refer): only Refer-To's user is the extension; the transfer, or the park, runs in the
	// call's own domain (leg.Domain, FreeSWITCH's ${domain_name}), never Refer-To's host, which FreeSWITCH only logs ("Process REFER to
	// [*5900@127.0.0.1]" on CT 610). Tests read the host from the record.
	inner := strings.TrimSuffix(strings.TrimPrefix(strings.TrimSpace(raw), "<"), ">")
	uri, headers, _ := strings.Cut(inner, "?")
	if user, host, ok := strings.Cut(strings.TrimPrefix(uri, "sip:"), "@"); ok {
		r.Target, r.Host = user, host
	}
	for _, h := range strings.Split(headers, "&") {
		if v, ok := strings.CutPrefix(h, "Replaces="); ok {
			r.Replaces, _ = url.PathUnescape(v)
		}
	}
	fs.mu.Lock()
	fs.refers = append(fs.refers, r)
	outcome, finalDelay, byeFirst, confirm := fs.referStatus, fs.referFinal, fs.referBye, fs.confirm
	if s, ok := fs.referFor[r.Target]; ok {
		outcome = s
	}
	fs.mu.Unlock()
	if r.Target == "" {
		reply(tx, req, 400, "Bad Request")
		return
	}
	reply(tx, req, 202, "Accepted")
	id := req.CSeq().SeqNo // the implicit subscription's id: FreeSWITCH's NOTIFYs say Event: refer;id=<the REFER's CSeq>
	// What FreeSWITCH reports, and whether it then hangs up the transferor (sofia.c sofia_handle_sip_i_refer; mod_sofia.c's
	// BLIND_TRANSFER_RESPONSE): an attended transfer, its own result (200, or 403 refused), the transferor hung up after a 200; a blind
	// transfer by default, 200 at once, before the dial plan runs, whatever the target then does, and the transferor hung up; with
	// confirm-blind-transfer, the target's outcome (none for a dial plan that ends in hangup), and the transferor parked, never hung up.
	report, hangup := outcome, outcome == 200
	switch {
	case r.Replaces != "":
	case !confirm:
		report, hangup = 200, true
	default:
		hangup = false
	}
	go func() {
		// sofia-sip's own NOTIFY once the 202 is sent (not read on CT 610: docs/A1-PLAN.md §12.8 item 19 reads them). FreeSWITCH sends no
		// 180 sipfrag for a target that rings.
		leg.notify(id, 100, "Trying", false)
		if r.Target == fs.ParkCode {
			// FreeSWITCH's default: the transferor is hung up once the transfer is taken, and the transferee reaches valet_park (the lot)
			// after. With confirm-blind-transfer the transferor is parked and hears nothing more until the call is picked up (unpark).
			if !confirm {
				leg.notify(id, 200, "OK", true)
				leg.Bye()
			}
			fs.mu.Lock()
			wait := fs.parkDelay
			fs.mu.Unlock()
			time.Sleep(wait)
			fs.park(leg.Domain, leg.CallID, confirmed{leg: leg, id: id, on: confirm})
			return
		}
		time.Sleep(finalDelay)
		var final *sip.Request
		if report != 0 {
			reason := "OK"
			if report != 200 {
				reason = "Failed"
			}
			final = leg.notifyRequest(id, report, reason, true)
		}
		if byeFirst {
			leg.Bye()
		}
		if final != nil {
			leg.do(context.Background(), final)
		}
		if report != 200 {
			return
		}
		if !byeFirst && hangup {
			leg.Bye()
		}
		if r.Replaces != "" {
			callID, _, _ := strings.Cut(r.Replaces, ";")
			if other := fs.Leg(callID); other != nil {
				other.Bye()
			}
		}
	}()
}

// Parked is a call in a domain's lot, as vox-agent's `live` reports it (Owner is fakefs's alone, never reported).
type Parked struct {
	Slot   string    `json:"slot"`
	LotKey string    `json:"lot_key"`
	Since  *int64    `json:"since"`
	Number string    `json:"number,omitempty"` // the parked leg's caller ID, as vox-agent reports it when it can tell
	Name   string    `json:"name,omitempty"`
	Owner  string    `json:"-"` // the Call-ID of the gateway's leg whose far end is parked here; "" for a call parked from elsewhere
	result confirmed // under confirm-blind-transfer: the park's REFER, told 200 when the call is picked up
}

// confirmed is a park's REFER under confirm-blind-transfer (on): FreeSWITCH reports 200 to the transferor once the transferee is bridged,
// which a pickup does (switch_core_session.c: SWITCH_MESSAGE_INDICATE_BRIDGE on a channel with CF_CONFIRM_BLIND_TRANSFER), if the
// transferor is still there.
type confirmed struct {
	leg *Leg
	id  uint32
	on  bool
}

// park puts owner's far end in the domain's lot, on the next free slot (and a call from elsewhere after it, when ParkTwice was set).
func (fs *FS) park(domain, owner string, result confirmed) {
	fs.mu.Lock()
	defer fs.mu.Unlock()
	fs.parkLocked(domain, owner, result)
	if fs.parkTwice {
		fs.parkTwice = false
		fs.parkLocked(domain, "", confirmed{})
	}
}

func (fs *FS) parkLocked(domain, owner string, result confirmed) {
	slot := strconv.Itoa(fs.nextSlot)
	fs.nextSlot++
	now := time.Now().Unix()
	fs.lots[domain] = append(fs.lots[domain], Parked{Slot: slot, LotKey: "*" + slot, Since: &now, Owner: owner, result: result})
}

// unpark takes the call on slot out of the domain's lot; false when none is there. A call parked under confirm-blind-transfer whose
// transferor is still up has its REFER told 200 now, as FreeSWITCH does when the pickup bridges it.
func (fs *FS) unpark(domain, slot string) bool {
	fs.mu.Lock()
	lot := fs.lots[domain]
	var picked *Parked
	for i, p := range lot {
		if p.Slot == slot {
			fs.lots[domain] = append(lot[:i:i], lot[i+1:]...)
			picked = &p
			break
		}
	}
	fs.mu.Unlock()
	if picked == nil {
		return false
	}
	if r := picked.result; r.on && r.leg != nil {
		select {
		case <-r.leg.Ended():
		default:
			go r.leg.notify(r.id, 200, "OK", true)
		}
	}
	return true
}

// Lot is the domain's parked calls now.
func (fs *FS) Lot(domain string) []Parked {
	fs.mu.Lock()
	defer fs.mu.Unlock()
	return append([]Parked(nil), fs.lots[domain]...)
}

// ---- calls to the gateway's contacts ----

// OriginateOptions is who calls, and how.
type OriginateOptions struct {
	FromNumber string       // the From header's user part, as sent (any characters: a test of the gateway's caller ID handling)
	FromName   *string      // its display name; nil sends none
	Headers    []sip.Header // more headers (a page's Call-Info: answer-after)
	SDP        string       // the offer; "" sends fakefs's SDP
	NoSDP      bool         // send no offer at all
}

// Fork is one contact's INVITE of an origination.
type Fork struct {
	fs       *FS
	Contact  string
	CallID   string
	mu       sync.Mutex
	status   int   // the last status the contact answered
	statuses []int // every status, in order
	leg      *Leg
	inviteR  *sip.Request
	tx       sip.ClientTransaction
	sent     chan struct{} // closed once the INVITE went out (or could not): its Via, which a CANCEL copies, is set then
}

func newFork(fs *FS, contact sip.Uri) *Fork {
	return &Fork{fs: fs, Contact: contact.String(), CallID: random(12) + "@fakefs", sent: make(chan struct{})}
}

// Status is the last status the fork's contact answered (180, 200, 486, 480, 487...), or 0.
func (f *Fork) Status() int {
	f.mu.Lock()
	defer f.mu.Unlock()
	return f.status
}

// Saw says the fork's contact answered status at some point. A provisional status may be followed by another: sipgo sends its own 100
// Trying when the gateway's handler has not answered within 200 ms, and it can land after the gateway's 180.
func (f *Fork) Saw(status int) bool {
	f.mu.Lock()
	defer f.mu.Unlock()
	for _, s := range f.statuses {
		if s == status {
			return true
		}
	}
	return false
}

// Origination is a call fakefs places to every contact of a user, as FusionPBX's dial string does.
type Origination struct {
	fs       *FS
	Forks    []*Fork
	answered chan *Leg
	won      atomic.Bool
	done     chan struct{}
	wg       sync.WaitGroup
}

// Answered gets the leg of the first contact to answer.
func (o *Origination) Answered() <-chan *Leg { return o.answered }

// Done is closed when every fork has its final status.
func (o *Origination) Done() <-chan struct{} { return o.done }

// Originate calls every contact of aor (ext@domain). With no contact, it returns an origination already done with no forks.
func (fs *FS) Originate(aor string, opt OriginateOptions) *Origination {
	o := &Origination{fs: fs, answered: make(chan *Leg, 1), done: make(chan struct{})}
	ext, domain, _ := strings.Cut(aor, "@")
	for _, b := range fs.Bindings(aor) {
		f := newFork(fs, b.Contact)
		o.Forks = append(o.Forks, f)
		o.wg.Add(1)
		go o.fork(f, b, ext, domain, opt)
	}
	go func() {
		o.wg.Wait()
		close(o.done)
	}()
	return o
}

// OriginateContact sends one INVITE to contact user (pv-<device id hex>, or anything) over the connection a registration came on, as if
// FreeSWITCH held that contact: a test of what the gateway answers a contact it does not know. With no registration, the origination is
// done with no forks.
func (fs *FS) OriginateContact(user string, opt OriginateOptions) *Origination {
	o := &Origination{fs: fs, answered: make(chan *Leg, 1), done: make(chan struct{})}
	if all := fs.AllBindings(); len(all) > 0 {
		b := all[0]
		b.Contact = sip.Uri{Scheme: "sip", User: user, Host: "127.0.0.1", UriParams: params("transport", "ws")}
		ext, domain, _ := strings.Cut(b.AOR, "@")
		f := newFork(fs, b.Contact)
		o.Forks = append(o.Forks, f)
		o.wg.Add(1)
		go o.fork(f, b, ext, domain, opt)
	}
	go func() {
		o.wg.Wait()
		close(o.done)
	}()
	return o
}

func (o *Origination) fork(f *Fork, b Binding, ext, domain string, opt OriginateOptions) {
	defer o.wg.Done()
	fs := o.fs
	req := sip.NewRequest(sip.INVITE, *b.Contact.Clone())
	req.SetTransport("WS")
	req.SetDestination(b.Source)
	tag := random(8)
	from := `<sip:` + opt.FromNumber + `@` + domain + `>;tag=` + tag
	if opt.FromNumber == "" {
		from = `<sip:` + domain + `>;tag=` + tag
	}
	if opt.FromName != nil {
		from = `"` + *opt.FromName + `" ` + from
	}
	req.AppendHeader(sip.NewHeader("From", from))
	// As FreeSWITCH sends a call to a registered contact (the dial string's sofia_contact): the Request-URI and To are both the contact, on
	// its host, which for the gateway's contacts is 127.0.0.1, never <ext>@<domain> (L2 on CT 610). So the dialog's local URI names no
	// domain, and the gateway must take a call's domain from its line (park and transfer did not, before commit b405461).
	to := *b.Contact.Clone()
	req.AppendHeader(&sip.ToHeader{Address: to})
	cid := sip.CallIDHeader(f.CallID)
	req.AppendHeader(&cid)
	req.AppendHeader(&sip.CSeqHeader{SeqNo: 1, MethodName: sip.INVITE})
	mf := sip.MaxForwardsHeader(70)
	req.AppendHeader(&mf)
	req.AppendHeader(udpContact())
	for _, h := range opt.Headers {
		req.AppendHeader(h)
	}
	sdp := opt.SDP
	if sdp == "" && !opt.NoSDP {
		sdp = SDP("")
	}
	if sdp != "" {
		req.AppendHeader(sip.NewHeader("Content-Type", "application/sdp"))
	}
	req.SetBody([]byte(sdp))
	tx, err := fs.cli.TransactionRequest(context.Background(), req, sipgo.ClientRequestAddVia)
	if err != nil {
		f.mu.Lock()
		f.status = 503
		f.mu.Unlock()
		close(f.sent)
		return
	}
	f.mu.Lock()
	f.inviteR, f.tx = req, tx
	f.mu.Unlock()
	fs.mu.Lock()
	fs.ringing[f] = [2]string{domain, ext}
	fs.mu.Unlock()
	defer func() {
		fs.mu.Lock()
		delete(fs.ringing, f)
		fs.mu.Unlock()
	}()
	close(f.sent)
	defer tx.Terminate()
	for {
		select {
		case res := <-tx.Responses():
			f.mu.Lock()
			f.status = res.StatusCode
			f.statuses = append(f.statuses, res.StatusCode)
			f.mu.Unlock()
			if res.IsProvisional() {
				continue
			}
			if !res.IsSuccess() {
				return
			}
			gwTag, _ := res.To().Params.Get("tag")
			// In the leg's own requests From names a plain caller: the tags are what match the dialog.
			leg := fs.newLeg(f.CallID, domain, false, ext, sip.Uri{Scheme: "sip", User: "caller", Host: domain}, to, b.Source)
			leg.localTag, leg.remoteTag = tag, gwTag
			if c := res.Contact(); c != nil {
				leg.target = *c.Address.Clone()
			}
			leg.cseq = 1
			fs.addLeg(leg)
			ack := leg.request(sip.ACK, "")
			ack.CSeq().SeqNo = 1
			_ = fs.cli.WriteRequest(ack, sipgo.ClientRequestAddVia)
			f.mu.Lock()
			f.leg = leg
			f.mu.Unlock()
			if o.won.CompareAndSwap(false, true) {
				o.answered <- leg
				for _, other := range o.Forks {
					if other != f {
						go other.cancel(`SIP;cause=200;text="Call completed elsewhere"`)
					}
				}
			} else {
				go leg.Bye() // two answered at once: the later is hung up
			}
			return
		case <-tx.Done():
			return
		}
	}
}

// cancel sends CANCEL for the fork's INVITE, with reason as its Reason header ("" for none). It waits for the INVITE to have gone out: the
// gateway may ring the device before this fork's goroutine has recorded it, and a CANCEL dropped then left the call ringing to its end.
func (f *Fork) cancel(reason string) {
	select {
	case <-f.sent:
	case <-time.After(5 * time.Second):
		return
	}
	f.mu.Lock()
	inv, status := f.inviteR, f.status
	f.mu.Unlock()
	if inv == nil || status >= 200 {
		return
	}
	fs := f.fs
	c := sip.NewRequest(sip.CANCEL, *inv.Recipient.Clone())
	c.SetTransport("WS")
	c.SetDestination(inv.Destination())
	c.AppendHeader(sip.HeaderClone(inv.Via()))
	for _, name := range []string{"From", "To", "Call-ID"} {
		for _, h := range inv.GetHeaders(name) {
			c.AppendHeader(sip.NewHeader(h.Name(), h.Value()))
		}
	}
	c.AppendHeader(&sip.CSeqHeader{SeqNo: 1, MethodName: sip.CANCEL})
	mf := sip.MaxForwardsHeader(70)
	c.AppendHeader(&mf)
	if reason != "" {
		c.AppendHeader(sip.NewHeader("Reason", reason))
	}
	c.SetBody(nil)
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	tx, err := fs.cli.TransactionRequest(ctx, c, func(*sipgo.Client, *sip.Request) error { return nil })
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

// Cancel gives up the call: the caller hung up (no Reason), or, with elsewhere, another phone answered (Reason: SIP;cause=200).
func (o *Origination) Cancel(elsewhere bool) {
	reason := ""
	if elsewhere {
		reason = `SIP;cause=200;text="Call completed elsewhere"`
	}
	for _, f := range o.Forks {
		go f.cancel(reason)
	}
}

// Wait waits for the origination to end (every fork final) or d to pass.
func (o *Origination) Wait(d time.Duration) error {
	select {
	case <-o.done:
		return nil
	case <-time.After(d):
		return errors.New("fakefs: the origination did not end")
	}
}
