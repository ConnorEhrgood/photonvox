// Package calls is vox-gateway's call table (docs/A1-PLAN.md §10.4–10.7): the session.Engine the device hub hands its devices' sessions
// and call messages to, and the sipua.Handler that FreeSWITCH's INVITEs reach. It bridges a device's calls, keyed by (device, call_id), to
// SIP dialogs with FreeSWITCH's `apps` profile, and decides which devices are registered there.
//
// What it guarantees:
//   - a device registers only while it is connected (or within 60 s of its session ending, D12), its line has a credential, rings somewhere
//     other than the desk only (`ring` not desk, D10), and it is not signed out;
//   - an incoming INVITE gets 180 at once and a ring; the device's answer, a CANCEL from FreeSWITCH (answered elsewhere when its Reason is
//     SIP;cause=200), its decline or the gateway's 120 s settle it; INVITEs that would auto-answer (pages, intercom) get 480 (D16);
//   - an outgoing call is built from fixed fields only (sipua), within the call limits (§10.7), an emergency number bypassing every limit
//     but the bound of 16 calls;
//   - a call belongs to one device: any other's request for it is unknown_call;
//   - an emergency call (911 or 933 as FreeSWITCH's emergency route takes them: limits.Emergency.Kept, narrower than the limits' match) is
//     never ended by the gateway: not by revocation (D15), a lost session, a newer session that leaves it out of resume, nor a drain;
//     only by its far end, or by the device's own bye;
//   - a request for a call the device held that ended lately gets call_gone; any other call id, unknown_call (tombstone.go).
package calls

import (
	"context"
	"log/slog"
	"regexp"
	"sync"
	"sync/atomic"
	"time"

	"github.com/ConnorEhrgood/photonvox/gateway/internal/agentclient"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/limits"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/logx"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/protocol"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/push"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/registry"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/sdp"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/session"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/sipua"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/status"
)

// Config is the engine's settings.
type Config struct {
	ParkCode       string // VOX_GATEWAY_PARK_CODE: the valet auto slot (*5900)
	PickupTemplate string // VOX_GATEWAY_PICKUP_TEMPLATE: the retrieve code with {slot} (*{slot})
	SIP            sipua.Config
	Timings        Timings
}

// Timings are the engine's clocks; tests shorten them.
type Timings struct {
	Grace        time.Duration // a call no session holds ends after this, unless a newer session resumes it (30 s); never an emergency call
	Registration time.Duration // a device stays registered this long after its session ends (60 s, D12)
	Ring         time.Duration // the gateway gives up ringing with 408 (120 s; FreeSWITCH's call_timeout normally ends it first)
	ParkWait     time.Duration // how long park looks for its new slot after the REFER's answer (6 s: FusionPBX's valet park enters the lot ~3 s after the transfer, L2 on CT 610)
	ParkPoll     time.Duration // how often it looks (250 ms)
	ParkBudget   time.Duration // a park's ack goes out within this of the request's arrival (9 s, inside the device's 10 s wait)
	Request      time.Duration // a SIP request made for a device's request (8 s, inside the device's 10 s ack)
	Reoffer      time.Duration // how long FreeSWITCH's re-INVITE waits for the device's answer (8 s)
	// TransferBudget: a transfer's ack (its REFER and the wait for its result) goes out within this of the request's arrival (9 s, inside
	// the device's 10 s wait).
	TransferBudget time.Duration
	// TransferAfterBye: once FreeSWITCH has hung up the transferor, its transfer's result is waited for this much longer at most (2 s;
	// FreeSWITCH sends the result first, so it is normally in already).
	TransferAfterBye time.Duration
	// TransferHangup: after an attended transfer's 2xx result, how long FreeSWITCH's own BYE of the transferor is waited for before the
	// gateway sends one (1 s; a blind transfer's transferor is hung up at once, since confirm-blind-transfer keeps it). Also how long an
	// ack waits for a call FreeSWITCH is hanging up to end, so that its bye goes first.
	TransferHangup time.Duration
	// PushTTL: how long the push service keeps a call push for a device it cannot reach (30 s: a ring's usual length, FusionPBX's
	// call_timeout default). A push the phone gets later finds the call gone, and a cancel push has replaced it besides.
	PushTTL time.Duration
}

func (t Timings) withDefaults() Timings {
	def := func(d *time.Duration, v time.Duration) {
		if *d == 0 {
			*d = v
		}
	}
	def(&t.Grace, 30*time.Second)
	def(&t.Registration, 60*time.Second)
	def(&t.Ring, 120*time.Second)
	def(&t.ParkWait, 6*time.Second)
	def(&t.ParkPoll, 250*time.Millisecond)
	def(&t.ParkBudget, 9*time.Second)
	def(&t.Request, 8*time.Second)
	def(&t.Reoffer, 8*time.Second)
	def(&t.TransferBudget, 9*time.Second)
	def(&t.TransferAfterBye, 2*time.Second)
	def(&t.TransferHangup, time.Second)
	def(&t.PushTTL, 30*time.Second)
	return t
}

// Agent is vox-agent's `live` (agentclient.Client).
type Agent interface {
	Live(ctx context.Context, domain string) (agentclient.Live, error)
}

// Deps is what the engine works with.
type Deps struct {
	Store  *registry.Store
	Limits *limits.CallLimits
	ICE    func(time.Time) (protocol.ICEConfig, error)
	Agent  Agent
	Pusher push.Pusher
	Log    *slog.Logger
	Now    func() time.Time
}

// Engine is the call table.
type Engine struct {
	cfg Config
	t   Timings
	d   Deps
	log *slog.Logger
	ua  *sipua.UA
	hub atomic.Pointer[session.Hub]

	started time.Time

	closing atomic.Bool

	mu      sync.Mutex
	devices map[string]*device
	lots    map[string]*lot // by domain (midcall.go park)
	// landing is for tests only (export_test.go): dial runs it once, between its first count of the device's calls and its record of the
	// new one, to stand for another lane's call landing there.
	landing func(*session.Session)
	// pushLanding is for tests only (export_test.go): incomingPushed runs it once, between its checks and its record of the held call, to stand
	// for a device connecting (or being signed out) in that gap.
	pushLanding func()

	answered, failed, canceled atomic.Int64
	claimedCalls, unclaimed    atomic.Int64 // calls held for a push and handed to a connecting session, and held calls that ended with none ever holding them
}

// device is the engine's record of a device. Its id never changes; every other field is guarded by the engine's lock (the domain, user,
// organization and platform are set when the record is made and again by Attach).
type device struct {
	id                          string
	domain, user, org, platform string
	session                     *session.Session // the attached session, or nil
	regUntil                    time.Time        // registered until then after the session ended (D12); zero while connected
	regTimer                    *time.Timer
	revoked                     bool
	push                        push.Target // how to reach it with no session, as the registry last said (SyncPush); empty: it can't be
	calls                       map[string]*call
	ended                       []tombstone // the calls that ended last, newest last: a request for one gets call_gone (tombstone.go)
}

// New makes the engine and its SIP user agent, which starts dialing FreeSWITCH. SetHub must follow before devices connect.
func New(cfg Config, d Deps) (*Engine, error) {
	if d.Log == nil {
		d.Log = slog.New(slog.DiscardHandler)
	}
	if d.Now == nil {
		d.Now = time.Now
	}
	if d.Pusher == nil {
		d.Pusher = push.NoPush{}
	}
	if cfg.SIP.Log == nil {
		cfg.SIP.Log = d.Log
	}
	e := &Engine{cfg: cfg, t: cfg.Timings.withDefaults(), d: d, log: d.Log, devices: map[string]*device{}, lots: map[string]*lot{},
		started: d.Now()}
	ua, err := sipua.New(cfg.SIP, e)
	if err != nil {
		return nil, err
	}
	e.ua = ua
	return e, nil
}

// SetHub names the hub the engine reports to (CallsEnded, LineChanged).
func (e *Engine) SetHub(h *session.Hub) { e.hub.Store(h) }

// UA is the engine's SIP user agent.
func (e *Engine) UA() *sipua.UA { return e.ua }

// Features are what the engine offers devices (hello's features): hold, dtmf, transfer and park. Presence is P11's.
func Features() []string {
	return []string{protocol.FeatureHold, protocol.FeatureDTMF, protocol.FeatureTransfer, protocol.FeaturePark}
}

func (e *Engine) now() time.Time { return e.d.Now() }

func (e *Engine) draining() bool {
	h := e.hub.Load()
	return e.closing.Load() || h != nil && h.Draining()
}

// deviceFor is the record of s's device, made on first use; e.mu is held. It does not change a record that exists: only Attach does.
func (e *Engine) deviceFor(s *session.Session) *device {
	dev := e.devices[s.Device()]
	if dev == nil {
		dev = &device{id: s.Device(), calls: map[string]*call{}}
		dev.bind(s)
		e.devices[s.Device()] = dev
	}
	return dev
}

// bind takes the device's domain, user, organization and platform from its session; e.mu is held.
func (dev *device) bind(s *session.Session) {
	dev.domain, dev.user, dev.org, dev.platform = s.Domain(), s.User(), s.Org(), s.Platform()
}

// ---- session.Engine ----

// Attach: s is its device's session now. It takes over the calls resume lists; a call it leaves out ends after the grace, unless it is an
// emergency call (or a newer session resumes it). The device is registered if it may be.
func (e *Engine) Attach(s *session.Session, resume []string) {
	e.mu.Lock()
	dev := e.deviceFor(s)
	dev.bind(s)
	dev.session = s
	if dev.regTimer != nil {
		dev.regTimer.Stop()
		dev.regTimer = nil
	}
	dev.regUntil = time.Time{}
	listed := map[string]bool{}
	for _, id := range resume {
		listed[id] = true
	}
	// Calls held for a push are the new session's to answer (push.go); the others are its own only when it lists them.
	var claimed []*call
	if !s.Revoked() {
		claimed = e.claim(dev, s)
	}
	for _, c := range dev.calls {
		if containsCall(claimed, c) {
			continue // just claimed: the session's, and never in grace
		}
		c.controlled = listed[c.id]
		if c.controlled {
			c.stopOrphan()
		} else {
			e.orphan(c)
		}
	}
	// A session that passed connect is active, or signed out with an emergency call kept (D15). A device the engine marked signed out
	// earlier (its domain dropped while it had no session) is active again when it reconnects (its domain pushed back).
	dev.revoked = s.Revoked()
	e.mu.Unlock()
	e.reconcile(s.Device())
	if len(claimed) > 0 {
		go e.offerHeld(s, claimed)
	}
}

func containsCall(cs []*call, c *call) bool {
	for _, x := range cs {
		if x == c {
			return true
		}
	}
	return false
}

// Detach: the device's session ended. Its calls get the grace; it stays registered for Timings.Registration (D12).
func (e *Engine) Detach(id string) {
	e.mu.Lock()
	defer e.mu.Unlock()
	dev := e.devices[id]
	if dev == nil {
		return
	}
	dev.session = nil
	dev.regUntil = e.now().Add(e.t.Registration)
	if dev.regTimer != nil {
		dev.regTimer.Stop()
	}
	dev.regTimer = time.AfterFunc(e.t.Registration, func() {
		e.reconcile(id)
		e.gc(id)
	})
	for _, c := range dev.calls {
		if c.held {
			continue // no session ever held it: a push is waking the device for it
		}
		c.controlled = false
		e.orphan(c)
	}
}

// Calls lists the calls the engine holds for a device (ready.calls).
func (e *Engine) Calls(id string) []protocol.ResumedCall {
	e.mu.Lock()
	defer e.mu.Unlock()
	dev := e.devices[id]
	if dev == nil {
		return nil
	}
	out := make([]protocol.ResumedCall, 0, len(dev.calls))
	for _, c := range dev.calls {
		if !c.held { // a call held for a push reaches the device as a ring, not as one it holds already
			out = append(out, protocol.ResumedCall{CallID: c.id, State: c.state})
		}
	}
	return out
}

// Revoke ends a signed-out device's calls but an emergency call (D15), and unregisters it. It does not wait on the network: the calls end
// in the background. When an emergency call is kept, the device's session stays open (new calls refused), and the other calls' ends are
// told to it as bye{signed_out}.
func (e *Engine) Revoke(id string) bool {
	e.mu.Lock()
	dev := e.devices[id]
	var drop []*call
	kept := false
	if dev != nil {
		dev.revoked = true
		for _, c := range dev.calls {
			if c.emergency {
				kept = true
			} else {
				drop = append(drop, c)
			}
		}
	}
	e.mu.Unlock()
	e.ua.Unregister(id)
	for _, c := range drop {
		go e.hangup(c, "signed_out", kept)
	}
	return kept
}

// LineReason: engine_unavailable while FreeSWITCH is not reachable, credential_refused when FreeSWITCH refused the line's registration.
func (e *Engine) LineReason(domain, user string) string {
	if up, _ := e.ua.Connected(); !up {
		return "engine_unavailable"
	}
	e.mu.Lock()
	var ids []string
	for _, dev := range e.devices {
		if dev.domain == domain && dev.user == user {
			ids = append(ids, dev.id)
		}
	}
	e.mu.Unlock()
	for _, id := range ids {
		if e.ua.RegState(id) == sipua.RegRefused {
			return "credential_refused"
		}
	}
	return ""
}

// Changed: the registry for domain changed. Each of its devices is registered again as its line now reads (or unregistered: signed out,
// desk only, no credential); a device the registry no longer holds that has no session has its calls ended (but an emergency call) here,
// since no session's revocation will.
func (e *Engine) Changed(domain string) {
	e.SyncPush(domain)
	e.mu.Lock()
	var ids []string
	for _, dev := range e.devices {
		if dev.domain == domain {
			ids = append(ids, dev.id)
		}
	}
	e.mu.Unlock()
	now := e.now()
	for _, id := range ids {
		v, st := e.d.Store.Lookup(id, now)
		if st == registry.Active && v.Domain == domain {
			e.reconcile(id)
			e.gc(id) // a device no longer woken by push has nothing to keep it
			continue
		}
		e.mu.Lock()
		dev := e.devices[id]
		var drop []*call
		var to push.Target
		tell := false
		if dev != nil && dev.session == nil {
			if st == registry.SignedOut && !dev.revoked {
				to, tell = dev.push, true
			}
			dev.revoked = true
			for _, c := range dev.calls {
				if c.emergency {
					tell = false // not in the middle of a 911 call: the app comes back by itself, and hears it then
				} else {
					drop = append(drop, c)
				}
			}
		}
		e.mu.Unlock()
		if tell {
			e.tellSignedOut(to)
		}
		e.ua.Unregister(id)
		for _, c := range drop {
			go e.hangup(c, "signed_out", false)
		}
		e.gc(id) // a device woken by push has no registration timer to do it
	}
}

// reconcile registers a device when it may be registered (docs/A1-PLAN.md §10.5 "Registrable"), else unregisters it.
func (e *Engine) reconcile(id string) {
	now := e.now()
	v, st := e.d.Store.Lookup(id, now)
	e.mu.Lock()
	dev := e.devices[id]
	// A device woken by push stays registered with no session at all: its calls are held while the app is woken (push.go).
	want := dev != nil && !dev.revoked && (dev.session != nil || now.Before(dev.regUntil) || e.pushable(v)) && st == registry.Active &&
		v.Domain == dev.domain && !v.Line.Credential.Empty() && v.Line.Ring != "desk" && !e.closing.Load()
	e.mu.Unlock()
	if want {
		e.ua.Register(id, sipua.Binding{Domain: v.Domain, Extension: v.Line.Extension, Credential: v.Line.Credential.Reveal()})
	} else {
		e.ua.Unregister(id)
	}
}

// gc forgets a device with no session, no calls and its registration grace over.
func (e *Engine) gc(id string) {
	e.mu.Lock()
	defer e.mu.Unlock()
	dev := e.devices[id]
	if dev == nil || dev.session != nil || len(dev.calls) != 0 || e.now().Before(dev.regUntil) {
		return
	}
	if v, st := e.d.Store.Lookup(id, e.now()); st == registry.Active && !dev.revoked && e.pushable(v) {
		return // woken by push: its record (and its registration) stay while the registry says so
	}
	delete(e.devices, id)
}

// ---- sipua.Handler (the rest is in incoming.go) ----

// LinkChanged: every connected device's line is checked again (engine_unavailable comes or goes).
func (e *Engine) LinkChanged(bool) {
	e.mu.Lock()
	ids := make([]string, 0, len(e.devices))
	for id := range e.devices {
		ids = append(ids, id)
	}
	e.mu.Unlock()
	e.linesChanged(ids)
}

// RegistrationChanged: the devices on the same line are checked again (credential_refused comes or goes).
func (e *Engine) RegistrationChanged(id string) {
	e.mu.Lock()
	var ids []string
	if dev := e.devices[id]; dev != nil {
		for _, o := range e.devices {
			if o.domain == dev.domain && o.user == dev.user {
				ids = append(ids, o.id)
			}
		}
	}
	e.mu.Unlock()
	e.linesChanged(ids)
}

func (e *Engine) linesChanged(ids []string) {
	h := e.hub.Load()
	if h == nil {
		return
	}
	go func() {
		for _, id := range ids {
			h.LineChanged(id)
		}
	}()
}

// ---- drain and status ----

// Shutdown is the end of a drain (docs/A1-PLAN.md §10.9 steps 5–6): it waits for calls to end until ctx does, ends what is left but an
// emergency call, unregisters every device (paced) and closes the user agent.
func (e *Engine) Shutdown(ctx context.Context) {
	e.closing.Store(true)
	for e.activeCalls() > 0 {
		select {
		case <-ctx.Done():
		case <-time.After(100 * time.Millisecond):
			continue
		}
		break
	}
	e.mu.Lock()
	var drop []*call
	for _, dev := range e.devices {
		for _, c := range dev.calls {
			if !c.emergency {
				drop = append(drop, c)
			}
		}
	}
	e.mu.Unlock()
	for _, c := range drop {
		e.hangup(c, "shutdown", true)
	}
	unreg, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()
	e.ua.Shutdown(unreg)
	e.ua.Close()
}

func (e *Engine) activeCalls() int {
	e.mu.Lock()
	defer e.mu.Unlock()
	n := 0
	for _, dev := range e.devices {
		n += len(dev.calls)
	}
	return n
}

// Status is the status's fs and calls (docs/A1-PLAN.md §10.8).
func (e *Engine) Status() (status.FS, status.Calls) {
	up, since := e.ua.Connected()
	if since.IsZero() {
		since = e.started // never connected yet: down since the start
	}
	ok, failed, pending := e.ua.Counts()
	fs := status.FS{Connected: up, Since: since.UTC().Format(status.TimeLayout),
		Registrations: status.Registrations{OK: ok, Failed: failed, Pending: pending}}
	calls := status.Calls{SinceStart: status.CallTotals{Answered: int(e.answered.Load()), Failed: int(e.failed.Load()),
		Canceled: int(e.canceled.Load())}}
	e.mu.Lock()
	for _, dev := range e.devices {
		for _, c := range dev.calls {
			if c.state == stateActive {
				calls.Active++
			} else {
				calls.Setup++
			}
		}
	}
	e.mu.Unlock()
	return fs, calls
}

// ---- small helpers ----

var reTo = regexp.MustCompile(`^\+?[0-9*#]{1,32}$`)

func perr(code, detail string) *protocol.Error { return &protocol.Error{Code: code, Detail: detail} }

// validSDP is an SDP of FreeSWITCH's that the contract lets a frame carry (starts with v=0, at most 16,384 characters). A device's SDP
// goes through deviceSDP instead.
func validSDP(b []byte) (string, bool) {
	s := string(b)
	return s, len(s) >= 3 && s[:3] == "v=0" && len([]rune(s)) <= protocol.MaxSDP
}

// deviceSDP is a device's offer or answer as FreeSWITCH gets it: checked and rebuilt (package sdp; VOX-B-7), never the device's own text.
// A refusal is logged with its fixed reason only.
func (e *Engine) deviceSDP(s *session.Session, callID, text string) ([]byte, *protocol.Error) {
	clean, err := sdp.Clean(text)
	if err != nil {
		e.log.Warn("a device's audio description is refused", "event", "sdp_refused", "call", callID, "device", logx.Device(s.Device()),
			"org_id", s.Org(), "reason", sdp.Reason(err))
		return nil, perr(protocol.ErrBadRequest, "The audio description is not one the phone system takes ("+sdp.Reason(err)+").")
	}
	return []byte(clean), nil
}

// logCall logs about a call from any goroutine, without the engine's lock: it reads only what the call kept when it was made (its id, its
// device's id and organization), never the device record, which Attach changes under the lock.
func (e *Engine) logCall(msg, event string, c *call, attrs ...any) {
	e.log.Info(msg, append([]any{"event", event, "call", c.id, "device", logx.Device(c.dev.id), "org_id", c.org}, attrs...)...)
}
