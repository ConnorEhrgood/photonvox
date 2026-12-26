package calls

import (
	"context"
	"errors"
	"time"

	"github.com/ConnorEhrgood/photonvox/gateway/internal/logx"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/protocol"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/push"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/registry"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/session"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/sipua"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/status"
)

// Calls that ring when the app is closed (docs/ARCHITECTURE.md §18a, decision 22; docs/A3-ANDROID.md "The push message"). A device the registry
// wakes by push (wake fcm, with a token the push service still knows) has no standing connection: the gateway keeps its registration with
// FreeSWITCH alive for it (reconcile, SyncPush), and when an INVITE reaches it with no session:
//
//  1. FreeSWITCH gets 100 and 180 at once, so the caller hears ringing (and the desk phone rings in parallel);
//  2. the call is held in the device's call table, ringing and held (call.held), with FreeSWITCH's offer;
//  3. the push goes out in its own goroutine (within a few milliseconds of the INVITE): a high-priority data message with the call's id and the
//     caller's number and name, nothing else;
//  4. the gateway waits, as for any ringing call, for the device to connect and claim it (Attach: the call is then the session's, and a ring
//     with the offer and fresh ICE servers goes to it, after ready), for FreeSWITCH's CANCEL (the caller hung up, or another registration
//     answered: Reason SIP;cause=200), or for the ring to run out (Timings.Ring, which FreeSWITCH's own call_timeout normally beats);
//  5. a call that ends before the device answered it sends the device a cancel push when no session was told (a device that had not connected
//     yet, or whose socket had gone), so the app can dismiss what the push showed. The cancel waits for the call push's request, so it can never
//     overtake it, and it replaces the call push in the push service (the same collapse key) when that was not delivered yet. It says why: gone,
//     or answered on another phone or app.
//
// A device without a token, or whose token the push service no longer knows, or a gateway with no push credential, keeps the A1 behavior: 480 to
// FreeSWITCH when the device is not connected (D16).

// pushTarget is the push target for a device's registry entry when the gateway can wake it now.
func (e *Engine) pushTarget(v registry.View) (push.Target, bool) {
	if v.Device.Wake != "fcm" {
		return push.Target{}, false
	}
	t := push.Target{Device: v.Device.ID, Push: v.Device.Push}
	return t, e.d.Pusher.Can(t)
}

// pushable says the device with this view may be woken now; the registration with FreeSWITCH is kept for it.
func (e *Engine) pushable(v registry.View) bool {
	_, ok := e.pushTarget(v)
	return ok
}

// incomingPushed holds an INVITE for a device with no session and wakes it. held is how many calls the device holds.
func (e *Engine) incomingPushed(in *sipua.Incoming, v registry.View, target push.Target, callID string, held int) {
	if held >= protocol.MaxCalls {
		in.Respond(486, "Busy Here")
		return
	}
	offer, ok := validSDP(in.Body())
	if !ok {
		in.Respond(488, "Not Acceptable Here")
		return
	}
	in.Respond(100, "Trying")
	in.Respond(180, "Ringing")
	number, name := in.Caller()
	from := protocol.NormalizeCaller(number, name)
	e.mu.Lock()
	land := e.pushLanding
	e.pushLanding = nil
	e.mu.Unlock()
	if land != nil {
		land()
	}
	e.mu.Lock()
	dev := e.devices[v.Device.ID]
	if dev == nil {
		dev = &device{id: v.Device.ID, calls: map[string]*call{}}
		e.devices[dev.id] = dev
	}
	if dev.session == nil {
		dev.bindView(v)
	}
	c := newCall(callID, dev, v.TenantID, true)
	c.state = stateRinging
	var s *session.Session
	switch {
	case dev.revoked || len(dev.calls) >= protocol.MaxCalls:
		e.mu.Unlock()
		in.Respond(480, "Temporarily Unavailable")
		return
	case dev.session != nil && !dev.session.Revoked():
		s = dev.session // a session came while the INVITE was being read: as for a connected device, with no push
	default:
		c.held, c.pushed, c.controlled = true, true, false
		c.push, c.offer, c.from, c.pushDone = target, offer, from, make(chan struct{})
	}
	dev.calls[c.id] = c
	e.mu.Unlock()
	if s != nil {
		e.ringSession(s, c, offer, from)
	} else {
		e.logCall("held for a push", "call_held", c, "from", from.Number, "push_ref", target.Push.Token.Hash())
		go e.pushRing(c)
	}
	e.ring(c, in)
	e.mu.Lock()
	unclaimed := c.held
	e.mu.Unlock()
	if unclaimed {
		e.unclaimed.Add(1) // ended with no session ever holding it
	}
}

// ringSession sends s the ring for c: FreeSWITCH's offer, the caller, and ICE servers made now.
func (e *Engine) ringSession(s *session.Session, c *call, offer string, from protocol.Caller) {
	ice, err := e.d.ICE(e.now())
	if err != nil {
		e.log.Error("a held call could not be rung: no ICE servers", "event", "ring_failed", "call", c.id, "device", logx.Device(c.dev.id), "err", err)
		go e.hangup(c, "lost", false)
		return
	}
	c.ringMu.Lock()
	defer c.ringMu.Unlock()
	if c.cancelTold {
		return // the call ended while the ICE servers were made: the cancel is told, and a ring after it would be a phantom
	}
	e.logCall("ringing", "ring", c, "from", from.Number)
	s.Send(protocol.Ring{CallID: c.id, From: from, SDP: offer, ICE: ice})
}

// pushTimeout bounds one call push or cancel push, retries included.
const pushTimeout = 10 * time.Second

// pushRing sends the call push for a held call, once, in its own goroutine. Whatever comes of it, the call stays held: FreeSWITCH's own
// timeout ends it, and the desk phone rings meanwhile.
func (e *Engine) pushRing(c *call) {
	defer close(c.pushDone)
	ctx, cancel := context.WithTimeout(context.Background(), pushTimeout)
	defer cancel()
	err := e.d.Pusher.Ring(ctx, c.push, push.Call{ID: c.id, Number: c.from.Number, Name: c.from.Name, TTL: e.t.PushTTL})
	if err == nil {
		c.pushSent.Store(true)
		return
	}
	// The sender has logged why. A token the push service no longer knows is dropped there; the device is registered no more until vox-api
	// sends a token that works, and Unwakeable names it (GET /v1/devices/unwakeable).
	if errors.Is(err, push.ErrTokenInvalid) {
		e.reconcile(c.dev.id)
	}
}

// cancelPush tells the device a ringing call it was woken for ended before it answered, and why ("" when that is not known). told: a session
// already heard it. The cancel waits for the call push's request to finish, and is sent only if that push was accepted.
func (e *Engine) cancelPush(c *call, told bool, why push.Reason) {
	if told || !c.pushed {
		return
	}
	go func() {
		<-c.pushDone
		if !c.pushSent.Load() {
			return
		}
		ctx, cancel := context.WithTimeout(context.Background(), pushTimeout)
		defer cancel()
		if err := e.d.Pusher.Cancel(ctx, c.push, c.id, why); err != nil && !errors.Is(err, push.ErrNoPush) {
			return // the sender has logged it
		}
	}()
}

// claim hands every held call of a device to its new session s (Attach holds e.mu): they are the session's now, and its ring follows ready.
func (e *Engine) claim(dev *device, s *session.Session) []*call {
	var claimed []*call
	for _, c := range dev.calls {
		if c.held {
			c.held, c.controlled = false, true
			claimed = append(claimed, c)
		}
	}
	e.claimedCalls.Add(int64(len(claimed)))
	return claimed
}

// offerHeld sends the claimed calls' rings, after the engine's lock is released (a write to the device may take a moment).
func (e *Engine) offerHeld(s *session.Session, claimed []*call) {
	for _, c := range claimed {
		e.mu.Lock()
		offer, from, ended := c.offer, c.from, c.ended
		e.mu.Unlock()
		if !ended {
			e.ringSession(s, c, offer, from)
		}
	}
}

// bindView takes the device's domain, user, organization and platform from the registry (a device with no session yet); e.mu is held.
func (dev *device) bindView(v registry.View) {
	dev.domain, dev.user, dev.org, dev.platform = v.Domain, v.Line.User, v.TenantID, v.Device.Platform
}

// SyncPush makes sure every device the registry wakes by push (in domain, or every domain when it is "") has a record and a registration with
// FreeSWITCH, though it has no session: a call for it can only come to a registered device. It is called at the start and when a domain's
// registry changes (Changed).
func (e *Engine) SyncPush(domain string) {
	for _, v := range e.d.Store.PushDevices() {
		if domain != "" && v.Domain != domain {
			continue
		}
		e.mu.Lock()
		dev := e.devices[v.Device.ID]
		if dev == nil {
			dev = &device{id: v.Device.ID, calls: map[string]*call{}}
			e.devices[dev.id] = dev
		}
		if dev.session == nil {
			dev.bindView(v)
			dev.revoked = false // the registry holds it active (a domain dropped and pushed back, say): a mark from before is out of date
		}
		dev.push = push.Target{Device: v.Device.ID, Push: v.Device.Push}
		e.mu.Unlock()
		e.reconcile(v.Device.ID)
	}
}

// tellSignedOut is the last push to a device that was signed out while it was not connected (by its user from elsewhere, an admin, or "Sign out everywhere"). It used to go
// quiet without a word: its owner went on counting on a phone that neither rings nor calls 911. One that is connected hears it over its session (session.Hub.revoke). The
// registry's tombstone has no token: it is the one from the push before.
func (e *Engine) tellSignedOut(t push.Target) {
	for _, v := range e.d.Store.PushDevices() {
		if v.Device.Push.Token.Reveal() == t.Push.Token.Reveal() {
			return // the phone has been set up again since, and is this device now: it does ring
		}
	}
	go func() {
		ctx, cancel := context.WithTimeout(context.Background(), pushTimeout)
		defer cancel()
		_ = e.d.Pusher.SignedOut(ctx, t) // (none to tell: no token, no credential. A failure: the sender has logged it)
	}()
}

// Unwakeable are the active devices the registry says are woken by push that this gateway cannot wake now: the push service no longer knows
// their token, or the gateway has no push credential (December audit, VOX-B-14: such an app stopped ringing while it was closed, and
// nobody learned of it). Such a device still rings while the app is open. A dead token is learned from the first push to it, and learned
// again after a restart. Sorted by id, never nil.
func (e *Engine) Unwakeable() []string {
	out := []string{}
	for _, v := range e.d.Store.PushDevices() {
		if !e.pushable(v) {
			out = append(out, v.Device.ID)
		}
	}
	return out
}

// PushStatus is the status's push counters.
func (e *Engine) PushStatus() status.Push {
	st := e.d.Pusher.Stats()
	return status.Push{Enabled: st.Enabled, Sent: int(st.Sent), Canceled: int(st.Canceled), Failed: int(st.Failed), Retried: int(st.Retried),
		InvalidTokens: int(st.InvalidTokens), Claimed: int(e.claimedCalls.Load()), Unclaimed: int(e.unclaimed.Load())}
}
