package sipua

import (
	"context"
	"math/rand/v2"
	"strconv"
	"time"

	"github.com/emiago/sipgo"
	"github.com/emiago/sipgo/sip"
)

// Binding is what a device registers as: its line's extension in its domain, with the line's credential (docs/A1-PLAN.md §10.5).
type Binding struct {
	Domain     string
	Extension  string
	Credential string
}

func (b Binding) aor() string { return b.Extension + "@" + b.Domain }

// RegState is a device's registration at FreeSWITCH.
type RegState int

const (
	RegNone    RegState = iota // not registered, and none wanted
	RegPending                 // wanted, not (yet) taken: waiting for its turn or for the connection
	RegOK                      // FreeSWITCH holds it
	RegRefused                 // refused with 403 (or the credential was challenged again): the line is unavailable, credential_refused
	RegFailed                  // no answer, or another failure: tried again after Timings.Retry
)

type reg struct {
	device string
	tag    string // the From tag, the same for every REGISTER of the device
	cseq   uint32
	want   *Binding // nil: the device must not be registered
	have   *Binding // what FreeSWITCH holds, as far as the gateway knows
	state  RegState
	queued bool
	busy   bool
	again  bool // asked for while busy: queued once the work in hand ends
	timer  *time.Timer
}

// Register asks for device to be registered as b (docs/A1-PLAN.md §10.5): at once (paced) if it is not, again if its binding changed (the
// old one is removed first when its extension or domain changed). Asking for what is already held does nothing.
func (u *UA) Register(device string, b Binding) {
	u.regMu.Lock()
	defer u.regMu.Unlock()
	r := u.regs[device]
	if r == nil {
		r = &reg{device: device, tag: newTag()}
		u.regs[device] = r
	}
	if r.want != nil && *r.want == b && r.state != RegNone {
		return
	}
	r.want = &b
	if r.state == RegNone || r.state == RegOK {
		r.state = RegPending
	}
	u.enqueue(r)
}

// Unregister asks for device's registration to end (Expires: 0), paced.
func (u *UA) Unregister(device string) {
	u.regMu.Lock()
	defer u.regMu.Unlock()
	r := u.regs[device]
	if r == nil || r.want == nil && r.have == nil {
		return
	}
	r.want = nil
	u.enqueue(r)
}

// RegState is device's registration state now.
func (u *UA) RegState(device string) RegState {
	u.regMu.Lock()
	defer u.regMu.Unlock()
	if r := u.regs[device]; r != nil && r.want != nil {
		return r.state
	}
	return RegNone
}

// Counts are the status's registrations: taken, refused or failed, and waiting.
func (u *UA) Counts() (ok, failed, pending int) {
	u.regMu.Lock()
	defer u.regMu.Unlock()
	for _, r := range u.regs {
		if r.want == nil {
			continue
		}
		switch r.state {
		case RegOK:
			ok++
		case RegRefused, RegFailed:
			failed++
		default:
			pending++
		}
	}
	return ok, failed, pending
}

// Shutdown ends every registration (paced) and waits until they are done or ctx ends (docs/A1-PLAN.md §10.9 step 6).
func (u *UA) Shutdown(ctx context.Context) {
	u.regMu.Lock()
	u.closing = true
	for _, r := range u.regs {
		r.want = nil
		u.enqueue(r)
	}
	u.regMu.Unlock()
	for {
		u.regMu.Lock()
		left := len(u.regs)
		u.regMu.Unlock()
		if left == 0 {
			return
		}
		select {
		case <-ctx.Done():
			return
		case <-time.After(10 * time.Millisecond):
		}
	}
}

// enqueue puts r in line for work; regMu is held.
func (u *UA) enqueue(r *reg) {
	if r.timer != nil {
		r.timer.Stop()
		r.timer = nil
	}
	if r.busy {
		r.again = true
		return
	}
	if r.queued {
		return
	}
	r.queued = true
	u.queue = append(u.queue, r.device)
	select {
	case u.work <- struct{}{}:
	default:
	}
}

// registerAll sends every wanted registration again: a new connection holds none of them.
func (u *UA) registerAll() {
	u.regMu.Lock()
	defer u.regMu.Unlock()
	for _, r := range u.regs {
		r.have = nil
		if r.want != nil {
			r.state = RegPending
		}
		u.enqueue(r)
	}
}

// regsLost marks every registration pending when the connection is lost.
func (u *UA) regsLost() {
	u.regMu.Lock()
	changed := []string{}
	for _, r := range u.regs {
		if r.want != nil && r.state != RegPending {
			r.state = RegPending
			changed = append(changed, r.device)
		}
		if r.timer != nil {
			r.timer.Stop()
			r.timer = nil
		}
	}
	u.regMu.Unlock()
	for _, d := range changed {
		u.h.RegistrationChanged(d)
	}
}

// registrations takes devices off the queue and starts their work, while the connection is up. Each registration waits for its turn in
// the pacing (pace), so the instance starts at most 50 a second however many devices come back at once.
func (u *UA) registrations() {
	defer u.wg.Done()
	for {
		select {
		case <-u.ctx.Done():
			return
		case <-u.work:
		}
		for {
			u.regMu.Lock()
			if len(u.queue) == 0 {
				u.regMu.Unlock()
				break
			}
			device := u.queue[0]
			u.queue = u.queue[1:]
			r := u.regs[device]
			if r == nil {
				u.regMu.Unlock()
				continue
			}
			r.queued = false
			u.regMu.Unlock()
			if up, _ := u.Connected(); !up {
				u.regMu.Lock()
				if r.want == nil && !r.busy { // nothing to remove from a FreeSWITCH that cannot be reached; a new connection holds nothing
					delete(u.regs, r.device)
				}
				u.regMu.Unlock()
				continue // registerAll sends the wanted ones once the connection is back
			}
			u.regMu.Lock()
			r.busy = true
			u.regMu.Unlock()
			go u.serve(r)
		}
	}
}

// pace waits for the next registration's turn: Timings.Pace after the turn before it, across the instance. A turn is one REGISTER and,
// when FreeSWITCH challenges it with 401, the digest REGISTER sent at once after it, so FreeSWITCH sees up to two REGISTER requests a
// turn (100 a second at 20 ms). The digest does not wait for a turn of its own: every device's first REGISTER takes its turn as soon as
// it is queued, so after a reconnect of 5,000 devices a digest's own turn would come up to 100 s after its challenge, past the nonce's
// life (sofia's nonce-ttl).
func (u *UA) pace() bool {
	u.paceMu.Lock()
	now, at := time.Now(), u.paceAt
	if at.Before(now) {
		at = now
	}
	u.paceAt = at.Add(u.t.Pace)
	u.paceMu.Unlock()
	select {
	case <-u.ctx.Done():
		return false
	case <-time.After(at.Sub(now)):
		return true
	}
}

// serve brings r's registration to what is wanted: the old binding removed when it changed (or none is wanted), the wanted one taken.
func (u *UA) serve(r *reg) {
	u.regMu.Lock()
	want, have := r.want, r.have
	u.regMu.Unlock()
	if have != nil && (want == nil || want.aor() != have.aor()) {
		if u.pace() {
			u.register(r, *have, 0)
		}
		u.regMu.Lock()
		r.have = nil
		u.regMu.Unlock()
	}
	state, wait := RegNone, time.Duration(0)
	if want != nil && u.pace() {
		state, wait = u.register(r, *want, u.t.Expires)
	}
	u.regMu.Lock()
	r.busy = false
	before := r.state
	if state == RegOK {
		r.have = want
	}
	current := want != nil && r.want == want // not changed meanwhile
	switch {
	case r.want == nil:
		r.state = RegNone
	case current:
		r.state = state
		if up, _ := u.Connected(); !up {
			r.state = RegPending
		}
	}
	switch {
	case r.again:
		r.again = false
		u.enqueue(r)
	case current && wait > 0 && !u.closing:
		r.timer = time.AfterFunc(wait, func() {
			u.regMu.Lock()
			defer u.regMu.Unlock()
			r.timer = nil
			u.enqueue(r)
		})
	}
	if r.want == nil && r.have == nil && !r.queued {
		delete(u.regs, r.device)
	}
	changed := r.state != before
	u.regMu.Unlock()
	if changed {
		u.h.RegistrationChanged(r.device)
	}
}

// register sends one REGISTER (Expires 0 removes the binding) and answers its outcome and when to send the next.
func (u *UA) register(r *reg, b Binding, expires time.Duration) (RegState, time.Duration) {
	ctx, cancel := context.WithTimeout(u.linkCtx(), u.t.Request)
	defer cancel()
	aor := sip.Uri{Scheme: "sip", User: b.Extension, Host: b.Domain}
	req := u.newRequest(sip.REGISTER, sip.Uri{Scheme: "sip", Host: b.Domain})
	req.AppendHeader(&sip.FromHeader{Address: aor, Params: tagParams(r.tag)})
	req.AppendHeader(&sip.ToHeader{Address: *aor.Clone()})
	cid := sip.CallIDHeader(r.device + "@vox-gateway") // stable: a re-register replaces the binding instead of adding one
	req.AppendHeader(&cid)
	u.regMu.Lock()
	r.cseq++
	seq := r.cseq
	u.regMu.Unlock()
	req.AppendHeader(&sip.CSeqHeader{SeqNo: seq, MethodName: sip.REGISTER})
	req.AppendHeader(contact(ContactUser(r.device)))
	req.AppendHeader(sip.NewHeader("Expires", strconv.Itoa(int(expires/time.Second))))
	req.SetBody(nil)
	res, err := u.cli.Do(ctx, req)
	if err == nil && (res.StatusCode == 401 || res.StatusCode == 407) {
		res, err = u.cli.DoDigestAuth(ctx, req, res, sipgo.DigestAuth{Username: b.Extension, Password: b.Credential})
		u.regMu.Lock()
		r.cseq = max(r.cseq, req.CSeq().SeqNo)
		u.regMu.Unlock()
	}
	device := r.device[:8]
	switch {
	case err != nil:
		u.log.Warn("a registration got no answer", "event", "register_failed", "device", device)
		return RegFailed, u.t.Retry
	case expires == 0:
		return RegNone, 0
	case res.IsSuccess():
		return RegOK, u.refreshIn(res, expires)
	case res.StatusCode == 403 || res.StatusCode == 401 || res.StatusCode == 407:
		u.log.Warn("FreeSWITCH refused a registration", "event", "register_refused", "device", device, "sip_status", res.StatusCode)
		return RegRefused, u.t.Refused
	default:
		u.log.Warn("a registration failed", "event", "register_failed", "device", device, "sip_status", res.StatusCode)
		return RegFailed, u.t.Retry
	}
}

// refreshIn is when to register again: Timings.Refresh ±10%, sooner when FreeSWITCH granted less than was asked.
func (u *UA) refreshIn(res *sip.Response, asked time.Duration) time.Duration {
	refresh := u.t.Refresh
	granted := asked
	if c := res.Contact(); c != nil {
		if v, ok := c.Params.Get("expires"); ok {
			if n, err := strconv.Atoi(v); err == nil && n > 0 {
				granted = time.Duration(n) * time.Second
			}
		}
	}
	if granted < asked {
		refresh = min(refresh, granted*4/5)
	}
	jitter := time.Duration((rand.Float64()*0.2 - 0.1) * float64(refresh))
	return max(10*time.Millisecond, refresh+jitter)
}
