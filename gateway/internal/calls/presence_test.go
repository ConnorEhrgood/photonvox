package calls_test

// Scenario 22 (P11): presence through the whole gateway. Devices watch their own phone system's colleagues: the desk phones fakefs's
// vox-agent reports, and the gateway's own devices as FreeSWITCH would list them (registrations on apps, a leg for each call), with the
// parked calls of the domain's lot. A watch ends with presence_unwatch, with its session (replaced, closed) and with a sign-out, even while
// a 911 call keeps the session open (D15). The bed's canary sweep runs at the end of each test, over these frames too.

import (
	"context"
	"fmt"
	"strings"
	"testing"
	"time"

	"github.com/ConnorEhrgood/photonvox/gateway/internal/fakedevice"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/fakefs"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/presence"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/protocol"
)

func withPresence(cfg presence.Config) func(*bedOptions) {
	return func(o *bedOptions) { o.presence = &cfg }
}

func fastPresence() presence.Config {
	return presence.Config{Poll: 20 * time.Millisecond, FirstWait: 3 * time.Second, Linger: 300 * time.Millisecond}
}

// watch sends presence_watch and gives its snapshot.
func (b *bed) watch(d *fakedevice.Device) protocol.PresenceSnapshot {
	b.t.Helper()
	a, err := d.Request(context.Background(), protocol.PresenceWatch{})
	if err != nil || !a.OK {
		b.t.Fatalf("presence_watch: %v %+v", err, a.Error)
	}
	return a.Result.(protocol.PresenceSnapshot)
}

// seen is what a device knows of its colleagues: the watch's snapshot, then every presence message it got, in order (a message that came
// before the ack is applied after the snapshot, as packages/calling's PresenceWatcher does).
type seen struct {
	states map[string]string
	parked []protocol.ParkedCall
	n      int // presence messages
}

func seenBy(t *testing.T, d *fakedevice.Device, snap protocol.PresenceSnapshot) seen {
	t.Helper()
	s := seen{states: map[string]string{}, parked: snap.Parked}
	for _, st := range snap.States {
		s.states[st.Extension] = st.State
	}
	for _, f := range d.Frames() {
		m, err := protocol.Decode([]byte(f), protocol.ToDevice)
		if err != nil {
			t.Fatalf("a frame the device refuses: %v", err)
		}
		p, ok := m.Body.(protocol.Presence)
		if !ok {
			continue
		}
		s.n++
		for _, c := range p.Changes {
			s.states[c.Extension] = c.State
		}
		if p.Parked != nil {
			s.parked = p.Parked
		}
	}
	return s
}

func (s seen) String() string {
	var b strings.Builder
	for _, ext := range []string{"201", "202", "203", "204", "205", "301"} {
		if st, ok := s.states[ext]; ok {
			fmt.Fprintf(&b, "%s=%s ", ext, st)
		}
	}
	return strings.TrimSpace(b.String())
}

func TestScenario22Presence(t *testing.T) {
	b := newBed(t, withPresence(fastPresence()))
	ada, ben := b.add("u-ada", domainA), b.add("u-ben", domainA) // 201, 202
	cy := b.add("u-cy", domainB)                                 // 203, in another phone system
	b.push(domainA)
	b.push(domainB)
	b.fs.SetPhones(domainA, []fakefs.Phone{{Extension: "204"}, {Extension: "205", Call: "on_call"}})
	b.fs.SetPhones(domainB, []fakefs.Phone{{Extension: "301"}})
	// An outside caller whose caller ID is 204 rings in on the carrier's own profile: its leg's presence names 204 on the carrier's host,
	// which is not domain A's desk phone 204 (it stays available).
	b.fs.SetCarrierCalls(domainA, []string{"204"})
	da := b.connect(ada)
	if !strings.Contains(fmt.Sprint(da.Hello.Features), protocol.FeaturePresence) {
		t.Fatalf("presence is not announced: %v", da.Hello.Features)
	}
	b.registered(ada, 1)
	snap := b.watch(da)
	// Ada's own device (registered on apps) and the desk phones; Ben has no device connected, so 202 is not listed (offline).
	if s := seenBy(t, da, snap); s.String() != "201=available 204=available 205=on_call" || len(s.parked) != 0 {
		t.Fatalf("snapshot: %s %+v", s, snap)
	}
	if b.pres.Status().Watchers != 1 || b.pres.Status().LastPollOK == nil {
		t.Fatalf("status: %+v", b.pres.Status())
	}
	// Ben's browser connects and registers: available. A call rings it, he answers, the caller hangs up.
	dbn := b.connect(ben)
	b.registered(ben, 1)
	b.eventually("202 available", func() bool { return seenBy(t, da, snap).states["202"] == "available" })
	o, ring := b.ring(dbn, ben, fakefs.OriginateOptions{})
	b.eventually("202 ringing", func() bool { return seenBy(t, da, snap).states["202"] == "ringing" })
	if a, _ := dbn.Request(context.Background(), protocol.Answer{CallID: ring.CallID, SDP: fakedevice.SDP("")}); !a.OK {
		t.Fatal(a.Error)
	}
	leg := <-o.Answered()
	b.eventually("202 on a call", func() bool { return seenBy(t, da, snap).states["202"] == "on_call" })
	// Ben parks the call: the lot's slot reaches Ada.
	if a, _ := dbn.Request(context.Background(), protocol.Park{CallID: ring.CallID}); !a.OK {
		t.Fatal(a.Error)
	}
	b.eventually("the parked call", func() bool {
		p := seenBy(t, da, snap).parked
		return len(p) == 1 && p[0].Slot == "5901"
	})
	b.eventually("202 available after the park", func() bool { return seenBy(t, da, snap).states["202"] == "available" })
	_ = leg
	// Ada picks it up: on a call, and the lot is empty again (parked: [], not left out).
	pid := newID()
	if a, _ := da.Request(context.Background(), protocol.Pickup{CallID: pid, Slot: "5901", SDP: fakedevice.SDP("")}); !a.OK {
		t.Fatal(a.Error)
	}
	b.eventually("201 on a call, the lot empty", func() bool {
		s := seenBy(t, da, snap)
		return s.states["201"] == "on_call" && s.parked != nil && len(s.parked) == 0
	})
	da.Request(context.Background(), protocol.Bye{CallID: pid})
	b.eventually("201 available", func() bool { return seenBy(t, da, snap).states["201"] == "available" })

	// Another phone system's device watches its own: never domain A's extensions, and A's watcher never hears of B.
	dc := b.connect(cy)
	b.registered(cy, 1)
	if s := seenBy(t, dc, b.watch(dc)); s.String() != "203=available 301=available" {
		t.Fatalf("domain B: %s", s)
	}
	if _, leaked := seenBy(t, da, snap).states["301"]; leaked {
		t.Fatal("domain B reached domain A's watcher")
	}

	// Ben stops watching (he never watched: nothing happens), then watches and stops: no more messages to him.
	if a, _ := dbn.Request(context.Background(), protocol.PresenceUnwatch{}); !a.OK {
		t.Fatal(a.Error)
	}
	bs := b.watch(dbn)
	if a, _ := dbn.Request(context.Background(), protocol.PresenceUnwatch{}); !a.OK {
		t.Fatal(a.Error)
	}
	before := seenBy(t, dbn, bs).n
	b.fs.SetPhones(domainA, []fakefs.Phone{{Extension: "204", Call: "ringing"}, {Extension: "205", Call: "on_call"}})
	b.eventually("204 ringing for Ada", func() bool { return seenBy(t, da, snap).states["204"] == "ringing" })
	time.Sleep(100 * time.Millisecond)
	if seenBy(t, dbn, bs).n != before {
		t.Fatal("Ben was sent presence after presence_unwatch")
	}
	if strings.Contains(b.logs.String(), `"204"`) || strings.Contains(b.logs.String(), "=204") {
		t.Fatal("an extension in the log")
	}
}

// A watch ends with its session: replaced by a newer one (which must watch again), dropped, or its device signed out, even while a 911
// call keeps the session open (D15: the call goes on; colleagues' states stop).
func TestScenario22PresenceEndsWithTheSession(t *testing.T) {
	b := newBed(t, withPresence(fastPresence()))
	ada, ben := b.add("u-ada", domainA), b.add("u-ben", domainA)
	b.push(domainA)
	d1 := b.connect(ada)
	b.registered(ada, 1)
	b.watch(d1)
	d2 := b.connect(ada) // replaces d1 (4409)
	if code, _ := d1.Closed(context.Background()); code != protocol.CloseReplaced {
		t.Fatalf("closed %d", code)
	}
	b.eventually("the replaced session's watch ends", func() bool { return b.pres.Status().Watchers == 0 })
	snap := b.watch(d2)
	dbn := b.connect(ben)
	b.registered(ben, 1)
	b.eventually("202 available", func() bool { return seenBy(t, d2, snap).states["202"] == "available" })

	// Ada calls 911 (fakefs only), then is signed out: the call stays, the watch ends, and a new watch is refused.
	_, leg := b.answered(d2, "911")
	ada.state = "signed_out"
	b.push(domainA)
	b.eventually("the signed-out device's watch ends", func() bool { return b.pres.Status().Watchers == 0 })
	if a, _ := d2.Request(context.Background(), protocol.PresenceWatch{}); a.OK || a.Error.Code != protocol.ErrNotAllowed {
		t.Fatalf("a signed-out device watched: %+v", a)
	}
	select {
	case <-leg.Ended():
		t.Fatal("the 911 call was cut")
	default:
	}
	leg.Bye()
	b.next(d2, "signed_out")

	// Ben's watch ends when his session drops.
	b.watch(dbn)
	dbn.Drop()
	b.eventually("the dropped session's watch ends", func() bool { return b.pres.Status().Watchers == 0 })
}

// Without presence announced (a gateway that does not offer it), presence_watch is not_supported, as before P11.
func TestScenario22PresenceNotOffered(t *testing.T) {
	b := newBed(t)
	ada := b.add("u-ada", domainA)
	b.push(domainA)
	d := b.connect(ada)
	a, err := d.Request(context.Background(), protocol.PresenceWatch{})
	if err != nil || a.OK || a.Error.Code != protocol.ErrNotSupported {
		t.Fatalf("%+v %v", a, err)
	}
}

// With presence's own clocks (a poll every 2 s), a colleague's change reaches a watcher within 3 s (L3's bar, against fakefs here).
func TestScenario22PresenceWithinThreeSeconds(t *testing.T) {
	b := newBed(t, withPresence(presence.Config{}))
	ada, ben := b.add("u-ada", domainA), b.add("u-ben", domainA)
	b.push(domainA)
	da := b.connect(ada)
	b.registered(ada, 1)
	snap := b.watch(da)
	b.fs.SetPhones(domainA, []fakefs.Phone{{Extension: "204", Call: "ringing"}})
	start := time.Now()
	for seenBy(t, da, snap).states["204"] != "ringing" {
		if time.Since(start) > 3*time.Second {
			t.Fatal("not within 3 s")
		}
		time.Sleep(10 * time.Millisecond)
	}
	_ = ben
}

// With vox-agent unreachable, presence_watch is refused at once, so it never holds the device's session worker: a 911 call sent right
// behind it is answered as fast as without it, however often the device asks again (presence's own clocks; §13.3: an emergency call is
// never delayed).
func TestScenario22ARefusedWatchHoldsNothing(t *testing.T) {
	b := newBed(t, withPresence(presence.Config{}))
	ada := b.add("u-ada", domainA)
	b.push(domainA)
	d := b.connect(ada)
	b.registered(ada, 1)
	b.agent.Close() // vox-agent unreachable
	for round := range 3 {
		watched := make(chan protocol.Ack, 1)
		go func() {
			a, _ := d.Request(context.Background(), protocol.PresenceWatch{})
			watched <- a
		}()
		time.Sleep(50 * time.Millisecond)
		start, id := time.Now(), newID()
		a, err := d.Request(context.Background(), protocol.Call{CallID: id, To: "911", SDP: fakedevice.SDP("")})
		took := time.Since(start)
		if err != nil || !a.OK || took > 300*time.Millisecond {
			t.Fatalf("round %d: the 911 call's ack after %v: %v %+v", round, took, err, a.Error)
		}
		if w := <-watched; w.OK || w.Error.Code != protocol.ErrEngineUnavailable || w.Error.RetryAfterMS != 2000 {
			t.Fatalf("round %d: the watch: %+v", round, w)
		}
		d.Request(context.Background(), protocol.Bye{CallID: id})
	}
}

// Stale states through the whole gateway (P6c): vox-agent stops answering for longer than presence's Stale, so a watch that asked
// (presence_watch {stale: true}, feature presence_stale) is told its states are the last known; a desk phone rings meanwhile, and when the
// agent answers again the watch hears the change with stale false. A device that watches without asking hears only the change, as before.
// Every frame passes the device's strict decoder (fakedevice), so the field is the contract's.
func TestScenario22StaleStates(t *testing.T) {
	cfg := fastPresence()
	cfg.Stale = 300 * time.Millisecond
	b := newBed(t, withPresence(cfg))
	ada, ben := b.add("u-ada", domainA), b.add("u-ben", domainA)
	b.push(domainA)
	b.fs.SetPhones(domainA, []fakefs.Phone{{Extension: "204"}})
	da, dbn := b.connect(ada), b.connect(ben)
	if !strings.Contains(fmt.Sprint(da.Hello.Features), protocol.FeaturePresenceStale) {
		t.Fatalf("presence_stale is not announced: %v", da.Hello.Features)
	}
	b.registered(ada, 1)
	b.registered(ben, 1)
	yes := true
	a, err := da.Request(context.Background(), protocol.PresenceWatch{Stale: &yes})
	if err != nil || !a.OK {
		t.Fatalf("presence_watch {stale: true}: %v %+v", err, a.Error)
	}
	snapA := a.Result.(protocol.PresenceSnapshot)
	snapB := b.watch(dbn)
	b.fs.SetAgentDown(true)
	m, err := da.Next(context.Background(), "presence")
	if p := m.Body.(protocol.Presence); err != nil || p.Stale == nil || !*p.Stale || len(p.Changes) != 0 {
		t.Fatalf("stale: %v %+v", err, m.Body)
	}
	b.fs.SetPhones(domainA, []fakefs.Phone{{Extension: "204", Call: "ringing"}})
	time.Sleep(100 * time.Millisecond)
	if s := seenBy(t, da, snapA); s.states["204"] != "available" {
		t.Fatalf("a change while the agent was down: %s", s)
	}
	b.fs.SetAgentDown(false)
	m, err = da.Next(context.Background(), "presence")
	if p := m.Body.(protocol.Presence); err != nil || p.Stale == nil || *p.Stale || states(p.Changes) != "204=ringing" {
		t.Fatalf("current again: %v %+v", err, m.Body)
	}
	b.eventually("204 ringing for the device that did not ask", func() bool { return seenBy(t, dbn, snapB).states["204"] == "ringing" })
	for _, f := range dbn.Frames() {
		if strings.Contains(f, `"stale"`) {
			t.Fatalf("a device that did not ask was told: %s", f)
		}
	}
}

func states(ss []protocol.PresenceState) string {
	var out []string
	for _, s := range ss {
		out = append(out, s.Extension+"="+s.State)
	}
	return strings.Join(out, " ")
}
