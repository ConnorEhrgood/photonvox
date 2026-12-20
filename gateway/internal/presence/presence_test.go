package presence

import (
	"bytes"
	"context"
	"errors"
	"fmt"
	"log/slog"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/ConnorEhrgood/photonvox/gateway/internal/agentclient"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/protocol"
)

// ---- fakes ----

// agent answers `live` per domain from a function a test changes; it counts calls and how many ran at once.
type agent struct {
	mu      sync.Mutex
	answer  map[string]func() (agentclient.Live, error)
	calls   map[string]int
	running atomic.Int32
	most    atomic.Int32
	hold    chan struct{} // when set, each call waits for it (or its context)
}

func newAgent() *agent {
	return &agent{answer: map[string]func() (agentclient.Live, error){}, calls: map[string]int{}}
}

func (a *agent) set(domain string, f func() (agentclient.Live, error)) {
	a.mu.Lock()
	defer a.mu.Unlock()
	a.answer[domain] = f
}

func (a *agent) live(domain string, l agentclient.Live) {
	a.set(domain, func() (agentclient.Live, error) { return l, nil })
}

func (a *agent) count(domain string) int {
	a.mu.Lock()
	defer a.mu.Unlock()
	return a.calls[domain]
}

func (a *agent) Live(ctx context.Context, domain string) (agentclient.Live, error) {
	n := a.running.Add(1)
	defer a.running.Add(-1)
	for {
		m := a.most.Load()
		if n <= m || a.most.CompareAndSwap(m, n) {
			break
		}
	}
	a.mu.Lock()
	a.calls[domain]++
	f, hold := a.answer[domain], a.hold
	a.mu.Unlock()
	if hold != nil {
		select {
		case <-hold:
		case <-ctx.Done():
			return agentclient.Live{}, ctx.Err()
		}
	}
	if f == nil {
		return agentclient.Live{}, errors.New("no such domain")
	}
	return f()
}

// dev is a device's session: what it was sent, encoded as the gateway would (so a frame the device would refuse fails the test).
type dev struct {
	t        *testing.T
	device   string
	domain   string
	ctx      context.Context
	cancel   context.CancelFunc
	revoked  atomic.Bool
	fail     atomic.Bool
	block    chan struct{} // when set, Send waits for it (set it before the watch, or with hold)
	sending  chan struct{} // told when a Send starts (capacity 1000)
	mu       sync.Mutex
	messages []protocol.Presence
	read     int           // how many of messages next has given
	arrived  chan struct{} // told once for each message, after it is in messages
}

func newDev(t *testing.T, device, domain string) *dev {
	ctx, cancel := context.WithCancel(context.Background())
	t.Cleanup(cancel)
	return &dev{t: t, device: device, domain: domain, ctx: ctx, cancel: cancel, arrived: make(chan struct{}, 1000), sending: make(chan struct{}, 1000)}
}

func (w *dev) Device() string           { return w.device }
func (w *dev) Domain() string           { return w.domain }
func (w *dev) Org() string              { return "0c4d2a9e-7b36-4f8a-a1d5-3e9b7c6f2d40" }
func (w *dev) Context() context.Context { return w.ctx }
func (w *dev) Revoked() bool            { return w.revoked.Load() }

func (w *dev) Send(b protocol.Body) error {
	w.sending <- struct{}{}
	w.mu.Lock()
	block := w.block
	w.mu.Unlock()
	if block != nil {
		<-block
	}
	if w.fail.Load() {
		return errors.New("the socket is gone")
	}
	frame, err := protocol.Encode(protocol.Message{ID: "g-1", TS: protocol.Timestamp(time.Now()), Body: b}, protocol.ToDevice)
	if err != nil || len(frame) > protocol.MaxFrameBytes {
		w.t.Errorf("a presence message the device would refuse (%d bytes): %v", len(frame), err)
	}
	w.mu.Lock()
	w.messages = append(w.messages, b.(protocol.Presence))
	w.mu.Unlock()
	w.arrived <- struct{}{}
	return nil
}

// hold makes each Send from now on wait for the channel it gives (closed by the caller).
func (w *dev) hold() chan struct{} {
	w.mu.Lock()
	defer w.mu.Unlock()
	w.block = make(chan struct{})
	return w.block
}

func (w *dev) sent() []protocol.Presence {
	w.mu.Lock()
	defer w.mu.Unlock()
	return append([]protocol.Presence(nil), w.messages...)
}

// next waits for the next message: the oldest that next has not given yet (P6c review, 2026-12-12: it gave the newest, so a test that read
// two messages sent back to back saw the second one twice, and failed every time with one CPU).
func (w *dev) next() protocol.Presence {
	w.t.Helper()
	select {
	case <-w.arrived:
	case <-time.After(5 * time.Second):
		w.t.Fatal("no presence message")
	}
	w.mu.Lock()
	defer w.mu.Unlock()
	m := w.messages[w.read]
	w.read++
	return m
}

// quiet says no message comes for d.
func (w *dev) quiet(d time.Duration) {
	w.t.Helper()
	select {
	case <-w.arrived:
		w.t.Fatalf("a presence message came: %+v", w.sent())
	case <-time.After(d):
	}
}

type logs struct {
	mu  sync.Mutex
	buf bytes.Buffer
}

func (l *logs) Write(p []byte) (int, error) { l.mu.Lock(); defer l.mu.Unlock(); return l.buf.Write(p) }
func (l *logs) String() string              { l.mu.Lock(); defer l.mu.Unlock(); return l.buf.String() }
func (l *logs) count(event string) int      { return strings.Count(l.String(), `"event":"`+event+`"`) }

// clock is a settable now.
type clock struct {
	mu sync.Mutex
	t  time.Time
}

func (c *clock) now() time.Time { c.mu.Lock(); defer c.mu.Unlock(); return c.t }
func (c *clock) add(d time.Duration) {
	c.mu.Lock()
	defer c.mu.Unlock()
	c.t = c.t.Add(d)
}

func fast() Config {
	return Config{Poll: 5 * time.Millisecond, FirstWait: 2 * time.Second, Linger: 100 * time.Millisecond, Stale: time.Hour,
		RetryAfter: 1500 * time.Millisecond}
}

// newHub's log lines carry no time: a test that looks for a number in them (an extension that must never be logged) would find it in the
// wall clock's digits (P6c review, 2026-12-12: "203" in "...21.020349583Z").
func newHub(t *testing.T, cfg Config, a *agent, now func() time.Time) (*Hub, *logs) {
	l := &logs{}
	noTime := func(groups []string, at slog.Attr) slog.Attr {
		if at.Key == slog.TimeKey && len(groups) == 0 {
			return slog.Attr{}
		}
		return at
	}
	h := New(cfg, Deps{Agent: a, Log: slog.New(slog.NewJSONHandler(l, &slog.HandlerOptions{Level: slog.LevelDebug, ReplaceAttr: noTime})),
		Now: now})
	t.Cleanup(h.Close)
	return h, l
}

func eventually(t *testing.T, what string, cond func() bool) {
	t.Helper()
	for deadline := time.Now().Add(5 * time.Second); !cond(); time.Sleep(2 * time.Millisecond) {
		if time.Now().After(deadline) {
			t.Fatalf("never: %s", what)
		}
	}
}

func reg(exts ...string) []agentclient.Registration {
	out := []agentclient.Registration{}
	for _, e := range exts {
		out = append(out, agentclient.Registration{Extension: e, Profile: "internal"})
	}
	return out
}

func leg(presence, direction, state string, created int64) agentclient.Channel {
	c := agentclient.Channel{Direction: direction, CallState: state, Presence: presence}
	if created > 0 {
		c.Created = &created
	}
	return c
}

func states(ss []protocol.PresenceState) string {
	var b strings.Builder
	for _, s := range ss {
		fmt.Fprintf(&b, "%s=%s ", s.Extension, s.State)
	}
	return strings.TrimSpace(b.String())
}

const domainA, domainB = "a1.vox.test", "b1.vox.test"

// ---- deriving states ----

func TestDerive(t *testing.T) {
	for _, c := range []struct {
		name string
		live agentclient.Live
		want string
	}{
		{"registered is available", agentclient.Live{Registrations: reg("201", "202")}, "201=available 202=available"},
		{"anything but an extension is left out", agentclient.Live{Registrations: reg("9", "123456", "0123", "9001", "pv-ab", "201x", "")}, ""},
		{"a call the phone placed is on a call while it rings out", agentclient.Live{Channels: []agentclient.Channel{leg("201", "inbound", "RINGING", 0)}},
			"201=on_call"},
		{"…and before anything rings", agentclient.Live{Channels: []agentclient.Channel{leg("201", "inbound", "DOWN", 0)}}, "201=on_call"},
		{"FreeSWITCH calling the phone rings it", agentclient.Live{Registrations: reg("201"),
			Channels: []agentclient.Channel{leg("201", "outbound", "RINGING", 0)}}, "201=ringing"},
		{"…early media too", agentclient.Live{Channels: []agentclient.Channel{leg("201", "outbound", "EARLY", 0)}}, "201=ringing"},
		{"…before its 180", agentclient.Live{Channels: []agentclient.Channel{leg("201", "Outbound", "DOWN", 0)}}, "201=ringing"},
		{"answered", agentclient.Live{Channels: []agentclient.Channel{leg("201", "outbound", "ACTIVE", 0)}}, "201=on_call"},
		{"held", agentclient.Live{Channels: []agentclient.Channel{leg("201", "outbound", "held", 0), leg("202", "inbound", "UNHELD", 0)}},
			"201=on_call 202=on_call"},
		{"a leg hanging up says nothing", agentclient.Live{Registrations: reg("201"),
			Channels: []agentclient.Channel{leg("201", "outbound", "HANGUP", 0), leg("202", "inbound", "HANGUP", 0)}}, "201=available"},
		{"a trunk leg is the far end's", agentclient.Live{Channels: []agentclient.Channel{{Direction: "inbound", CallState: "ACTIVE", Presence: "201", Gateway: true}}}, ""},
		{"a carrier's leg on its own profile with a short caller ID: its presence_id's host is not the domain", agentclient.Live{Registrations: reg("4410", "201"),
			Channels: []agentclient.Channel{{Direction: "inbound", CallState: "RINGING", Presence: "4410", PresenceElsewhere: true},
				leg("201", "outbound", "RINGING", 0)}}, "201=ringing 4410=available"},
		{"a leg that names no extension", agentclient.Live{Channels: []agentclient.Channel{leg("", "inbound", "ACTIVE", 0), leg("17245550199", "inbound", "ACTIVE", 0)}}, ""},
		{"call waiting reads as on a call", agentclient.Live{Registrations: reg("201"),
			Channels: []agentclient.Channel{leg("201", "outbound", "RINGING", 0), leg("201", "outbound", "ACTIVE", 0), leg("201", "outbound", "RINGING", 0)}},
			"201=on_call"},
	} {
		t.Run(c.name, func(t *testing.T) {
			obs := derive(c.live)
			var got []protocol.PresenceState
			for ext, o := range obs {
				got = append(got, protocol.PresenceState{Extension: ext, State: o.state})
			}
			if s := states(sortStates(got)); s != c.want {
				t.Fatalf("got %q, want %q", s, c.want)
			}
		})
	}
}

func sortStates(ss []protocol.PresenceState) []protocol.PresenceState {
	d := &domain{states: map[string]entry{}}
	for _, s := range ss {
		d.states[s.Extension] = entry{state: s.State}
	}
	return d.list()
}

// The start of the calls that make a state: the earliest leg of the winning state, not a lower state's.
func TestDeriveStarted(t *testing.T) {
	obs := derive(agentclient.Live{Channels: []agentclient.Channel{
		leg("201", "outbound", "RINGING", 50), leg("201", "outbound", "ACTIVE", 300), leg("201", "outbound", "ACTIVE", 0), leg("201", "inbound", "ACTIVE", 200),
		leg("202", "outbound", "RINGING", 0), leg("202", "outbound", "RINGING", 90), leg("202", "outbound", "RINGING", 120),
	}})
	if obs["201"] != (observed{OnCall, 200}) || obs["202"] != (observed{Ringing, 90}) {
		t.Fatalf("%+v", obs)
	}
}

// ---- watching ----

func TestWatchGetsTheSnapshotThenEachChange(t *testing.T) {
	a := newAgent()
	five := int64(1765800000)
	a.live(domainA, agentclient.Live{Registrations: reg("201", "202", "1000"), Channels: []agentclient.Channel{leg("202", "inbound", "ACTIVE", five)},
		Parked: []agentclient.Parked{{Slot: "5902", LotKey: "*5902", Since: &five}}})
	c := &clock{t: time.Date(2026, 12, 15, 14, 3, 11, 402e6, time.UTC)}
	h, l := newHub(t, fast(), a, c.now)
	w := newDev(t, "11111111-1111-4000-8000-000000000001", domainA)
	snap, perr := h.Watch(context.Background(), w, false, false)
	if perr != nil {
		t.Fatal(perr)
	}
	if states(snap.States) != "201=available 202=on_call 1000=available" {
		t.Fatalf("snapshot: %+v", snap.States)
	}
	// An extension first seen on a call is so since its call started; the others since the first poll.
	if snap.States[1].Since != "2025-12-15T12:00:00.000Z" || snap.States[0].Since != "2026-12-15T14:03:11.402Z" {
		t.Fatalf("since: %+v", snap.States)
	}
	if len(snap.Parked) != 1 || snap.Parked[0] != (protocol.ParkedCall{Slot: "5902", Since: "2025-12-15T12:00:00.000Z"}) {
		t.Fatalf("parked: %+v", snap.Parked)
	}
	if _, err := protocol.Encode(protocol.Message{ID: "g-1", TS: "2026-12-15T14:03:11.402Z", Body: protocol.Ack{Ack: "d-1", OK: true, Result: snap}},
		protocol.ToDevice); err != nil {
		t.Fatalf("the ack would be refused: %v", err)
	}
	// 202 hangs up, 201's phone unregisters, 203 registers and rings: one message with the three changes, since the poll that saw them.
	c.add(time.Minute)
	a.live(domainA, agentclient.Live{Registrations: reg("202", "203", "1000"), Channels: []agentclient.Channel{leg("203", "outbound", "RINGING", five)},
		Parked: []agentclient.Parked{{Slot: "5902", LotKey: "*5902", Since: &five}}})
	m := w.next()
	if states(m.Changes) != "201=offline 202=available 203=ringing" || m.Parked != nil {
		t.Fatalf("changes: %+v", m)
	}
	if m.Changes[0].Since != "2026-12-15T14:04:11.402Z" || m.Changes[1].Since != "2026-12-15T14:04:11.402Z" {
		t.Fatalf("since: %+v", m.Changes)
	}
	if m.Changes[2].Since != "2025-12-15T12:00:00.000Z" {
		t.Fatalf("a new extension on a call is so since its call: %+v", m.Changes[2])
	}
	// Nothing changes: nothing is sent, however many polls.
	w.quiet(50 * time.Millisecond)
	// 203 answers: on a call since the poll that saw it (its call started earlier, ringing).
	c.add(time.Minute)
	a.live(domainA, agentclient.Live{Registrations: reg("202", "203", "1000"), Channels: []agentclient.Channel{leg("203", "outbound", "ACTIVE", five)},
		Parked: []agentclient.Parked{{Slot: "5902", LotKey: "*5902", Since: &five}}})
	if m := w.next(); states(m.Changes) != "203=on_call" || m.Changes[0].Since != "2026-12-15T14:05:11.402Z" {
		t.Fatalf("%+v", m)
	}
	if l.count("presence_watch") != 1 || strings.Contains(l.String(), "203") {
		t.Fatalf("the log: %s", l)
	}
}

// Parked calls (§12.4 "What the gateway must convert"): one per slot, in slot order, since in RFC 3339 or the gateway's first sight of the
// slot; a change of the list alone is a message with no state changes; an empty lot is [] (not left out).
func TestParkedCalls(t *testing.T) {
	a := newAgent()
	c := &clock{t: time.Date(2026, 12, 15, 14, 0, 0, 0, time.UTC)}
	early, late, ahead := int64(1765806000), int64(1765807000), c.t.Add(time.Hour).Unix()
	a.live(domainA, agentclient.Live{Registrations: reg("201"), Parked: []agentclient.Parked{
		{Slot: "5910", LotKey: "*5910", Since: &late}, {Slot: "5901", LotKey: "5901", Since: &late}, {Slot: "5901", LotKey: "*5901", Since: &early},
		{Slot: "99", LotKey: "*99"}, {Slot: "5905", LotKey: "*5905", Since: &ahead}}})
	h, _ := newHub(t, fast(), a, c.now)
	w := newDev(t, "11111111-1111-4000-8000-000000000001", domainA)
	snap, _ := h.Watch(context.Background(), w, false, false)
	want := []protocol.ParkedCall{{Slot: "99", Since: "2026-12-15T14:00:00.000Z"}, {Slot: "5901", Since: protocol.Timestamp(time.Unix(early, 0))},
		{Slot: "5905", Since: "2026-12-15T14:00:00.000Z"}, {Slot: "5910", Since: protocol.Timestamp(time.Unix(late, 0))}}
	if fmt.Sprint(snap.Parked) != fmt.Sprint(want) {
		t.Fatalf("parked: %+v", snap.Parked)
	}
	// Later polls keep the first sight of a slot the agent gives no time for; one call leaves the lot.
	c.add(time.Minute)
	a.live(domainA, agentclient.Live{Registrations: reg("201"), Parked: []agentclient.Parked{{Slot: "99", LotKey: "*99"}, {Slot: "5910", LotKey: "*5910", Since: &late}}})
	m := w.next()
	if len(m.Changes) != 0 || m.Changes == nil || fmt.Sprint(m.Parked) != fmt.Sprint([]protocol.ParkedCall{want[0], want[3]}) {
		t.Fatalf("%+v", m)
	}
	// The lot empties: parked [] (no call is parked now), which is not the same as leaving it out.
	a.live(domainA, agentclient.Live{Registrations: reg("201")})
	if m := w.next(); m.Parked == nil || len(m.Parked) != 0 {
		t.Fatalf("%+v", m)
	}
	// More than a lot holds: the first MaxParked by slot.
	var lot []agentclient.Parked
	for i := range MaxParked + 5 {
		lot = append(lot, agentclient.Parked{Slot: fmt.Sprint(1000 + i), LotKey: fmt.Sprint(1000 + i), Since: &early})
	}
	a.live(domainA, agentclient.Live{Registrations: reg("201"), Parked: lot})
	if m := w.next(); len(m.Parked) != MaxParked || m.Parked[0].Slot != "1000" || m.Parked[MaxParked-1].Slot != "1099" {
		t.Fatalf("%d parked", len(m.Parked))
	}
}

// The other party of a parked call goes only to a watch that asked for it (parties, feature parked_party): the snapshot and the changes
// of a watch that did not are what they were before the field existed. Of two calls for one slot the earlier's party is kept, and a
// change of party is a change of the list.
func TestParkedParties(t *testing.T) {
	a := newAgent()
	c := &clock{t: time.Date(2026, 12, 15, 14, 0, 0, 0, time.UTC)}
	early, late := int64(1765806000), int64(1765807000)
	a.live(domainA, agentclient.Live{Registrations: reg("201"), Parked: []agentclient.Parked{
		{Slot: "5901", LotKey: "*5901", Since: &late, Number: "9999", Name: "Later"},
		{Slot: "5901", LotKey: "5901", Since: &early, Number: "5551234", Name: "Ada Park"},
		{Slot: "5902", LotKey: "*5902", Since: &late, Number: "202"}}})
	h, _ := newHub(t, fast(), a, c.now)
	plain := newDev(t, "11111111-1111-4000-8000-000000000001", domainA)
	asking := newDev(t, "11111111-1111-4000-8000-000000000002", domainA)
	snap, _ := h.Watch(context.Background(), plain, false, false)
	if snap.Parked[0].From != (protocol.Caller{}) || snap.Parked[1].From != (protocol.Caller{}) {
		t.Fatalf("a watch that did not ask is told who is parked: %+v", snap.Parked)
	}
	snap, _ = h.Watch(context.Background(), asking, false, true)
	if len(snap.Parked) != 2 || snap.Parked[0].From != (protocol.Caller{Number: "5551234", Name: "Ada Park"}) ||
		snap.Parked[1].From != (protocol.Caller{Number: "202"}) {
		t.Fatalf("parked: %+v", snap.Parked)
	}
	// A party that arrives later (the agent could not tell at first) is a change; each watch gets its own form of it.
	a.live(domainA, agentclient.Live{Registrations: reg("201"), Parked: []agentclient.Parked{
		{Slot: "5901", LotKey: "*5901", Since: &early, Number: "5551234", Name: "Ada Park"}, {Slot: "5902", LotKey: "*5902", Since: &late}}})
	if m := plain.next(); len(m.Parked) != 2 || m.Parked[0].From != (protocol.Caller{}) {
		t.Fatalf("plain: %+v", m)
	}
	if m := asking.next(); len(m.Parked) != 2 || m.Parked[0].From.Number != "5551234" || m.Parked[1].From != (protocol.Caller{}) {
		t.Fatalf("asking: %+v", m)
	}
}

// A watch that finds no poll waits for the first; one that finds the agent failing is refused with a retry, and the domain is still
// polled for the retry.
func TestWatchBeforeAndWithoutAGoodPoll(t *testing.T) {
	a := newAgent()
	a.hold = make(chan struct{})
	a.live(domainA, agentclient.Live{Registrations: reg("201")})
	h, l := newHub(t, fast(), a, nil)
	w := newDev(t, "11111111-1111-4000-8000-000000000001", domainA)
	got := make(chan protocol.PresenceSnapshot)
	go func() {
		snap, perr := h.Watch(context.Background(), w, false, false)
		if perr != nil {
			t.Error(perr)
		}
		got <- snap
	}()
	eventually(t, "the first poll", func() bool { return a.count(domainA) == 1 })
	if st := h.Status(); st.Watchers != 0 || st.LastPollOK != nil {
		t.Fatalf("status before a poll: %+v", st)
	}
	a.mu.Lock()
	close(a.hold)
	a.hold = nil
	a.mu.Unlock()
	if snap := <-got; states(snap.States) != "201=available" {
		t.Fatalf("%+v", snap)
	}
	if st := h.Status(); st.Watchers != 1 || st.LastPollOK == nil {
		t.Fatalf("status: %+v", st)
	}

	// Domain B's agent fails: refused, engine_unavailable with retry_after_ms, as soon as the cold domain's first poll fails (not after
	// FirstWait: the device's session worker waits with the watch).
	cfg := fast()
	cfg.FirstWait = 5 * time.Second
	h2, l2 := newHub(t, cfg, a, nil)
	wb := newDev(t, "22222222-1111-4000-8000-000000000002", domainB)
	start := time.Now()
	if _, perr := h2.Watch(context.Background(), wb, false, false); perr == nil || perr.Code != protocol.ErrEngineUnavailable || perr.RetryAfterMS != 1500 ||
		time.Since(start) > time.Second {
		t.Fatalf("%+v after %v", perr, time.Since(start))
	}
	if h2.Status().Watchers != 0 {
		t.Fatal("a refused watch is no watcher")
	}
	// A domain that has been polled is never waited for: with its next poll stuck on the engine, a watch is refused at once.
	h.Close() // domain A's poller: only domain B's polls reach the engine now
	a.mu.Lock()
	a.hold = make(chan struct{})
	a.mu.Unlock()
	eventually(t, "a poll stuck on the engine", func() bool { return a.running.Load() == 1 })
	start = time.Now()
	if _, perr := h2.Watch(context.Background(), wb, false, false); perr == nil || perr.Code != protocol.ErrEngineUnavailable || time.Since(start) > time.Second {
		t.Fatalf("%+v after %v", perr, time.Since(start))
	}
	a.mu.Lock()
	close(a.hold)
	a.hold = nil
	a.mu.Unlock()
	polls := a.count(domainB)
	eventually(t, "polled on for the retry", func() bool { return a.count(domainB) > polls+2 })
	a.live(domainB, agentclient.Live{Registrations: reg("301")})
	eventually(t, "a good poll", func() bool { return h2.Status().LastPollOK != nil })
	if snap, perr := h2.Watch(context.Background(), wb, false, false); perr != nil || states(snap.States) != "301=available" {
		t.Fatalf("the retry: %+v %+v", snap, perr)
	}
	// The failures were logged once, then the recovery.
	if l2.count("presence_poll_failed") != 1 || l2.count("presence_poll_ok") != 1 || l.count("presence_poll_failed") != 0 {
		t.Fatalf("the log: %s", l2)
	}
}

// A watch that gives up waiting: its context ended, or its session closed meanwhile.
func TestWatchGivesUp(t *testing.T) {
	a := newAgent()
	a.hold = make(chan struct{})
	h, _ := newHub(t, fast(), a, nil)
	w := newDev(t, "11111111-1111-4000-8000-000000000001", domainA)
	ctx, cancel := context.WithCancel(context.Background())
	go func() {
		time.Sleep(20 * time.Millisecond)
		cancel()
	}()
	if _, perr := h.Watch(ctx, w, false, false); perr == nil || perr.Code != protocol.ErrEngineUnavailable {
		t.Fatalf("%+v", perr)
	}
	go func() {
		time.Sleep(20 * time.Millisecond)
		w.cancel()
	}()
	if _, perr := h.Watch(context.Background(), w, false, false); perr == nil {
		t.Fatal("a closed session's watch")
	}
	// A cold domain whose first poll does not finish within FirstWait: refused after it, no later.
	cfg := fast()
	cfg.FirstWait = 30 * time.Millisecond
	h2, _ := newHub(t, cfg, a, nil)
	start := time.Now()
	if _, perr := h2.Watch(context.Background(), newDev(t, "d2", domainB), false, false); perr == nil || perr.Code != protocol.ErrEngineUnavailable ||
		time.Since(start) < cfg.FirstWait || time.Since(start) > time.Second {
		t.Fatalf("%+v after %v", perr, time.Since(start))
	}
	a.mu.Lock()
	close(a.hold)
	a.hold = nil
	a.mu.Unlock()
}

// A domain whose polls fail keeps its watchers' states (they hear nothing), is not served to a new watcher once its last good poll is
// stale, and logs the failure at once, then once a minute with the count.
func TestFailingPolls(t *testing.T) {
	a := newAgent()
	a.live(domainA, agentclient.Live{Registrations: reg("201")})
	c := &clock{t: time.Date(2026, 12, 15, 14, 0, 0, 0, time.UTC)}
	cfg := fast()
	cfg.Stale, cfg.FirstWait = 30*time.Second, 20*time.Millisecond
	h, l := newHub(t, cfg, a, c.now)
	w := newDev(t, "11111111-1111-4000-8000-000000000001", domainA)
	if _, perr := h.Watch(context.Background(), w, false, false); perr != nil {
		t.Fatal(perr)
	}
	ok := h.Status().LastPollOK
	a.set(domainA, func() (agentclient.Live, error) { return agentclient.Live{}, agentclient.ErrRefused })
	eventually(t, "the first failure", func() bool { return l.count("presence_poll_failed") == 1 })
	n := a.count(domainA)
	eventually(t, "more failures", func() bool { return a.count(domainA) > n+5 })
	if l.count("presence_poll_failed") != 1 {
		t.Fatalf("logged more than once within a minute: %s", l)
	}
	c.add(FailureLogEvery)
	eventually(t, "the minute's line", func() bool { return l.count("presence_poll_failed") == 2 })
	if !strings.Contains(l.String(), `"event":"presence_poll_failed","domain":"a1.vox.test","failures":`) {
		t.Fatalf("%s", l)
	}
	w.quiet(20 * time.Millisecond)
	if *h.Status().LastPollOK != *ok {
		t.Fatal("last_poll_ok moved without a good poll")
	}
	// Stale: a new watcher is refused; the one watching stays.
	w2 := newDev(t, "22222222-1111-4000-8000-000000000002", domainA)
	if _, perr := h.Watch(context.Background(), w2, false, false); perr == nil {
		t.Fatal("a stale domain was served")
	}
	if h.Status().Watchers != 1 {
		t.Fatal("the watcher was dropped")
	}
	a.live(domainA, agentclient.Live{Registrations: reg("201", "202")})
	if m := w.next(); states(m.Changes) != "202=available" {
		t.Fatalf("%+v", m)
	}
	eventually(t, "the recovery", func() bool { return l.count("presence_poll_ok") == 1 })
}

// A watch ends with presence_unwatch, Drop (signed out, detached), the session's end, a signed-out session (D15) and a send that fails.
func TestWatchEnds(t *testing.T) {
	a := newAgent()
	a.live(domainA, agentclient.Live{Registrations: reg("201")})
	h, _ := newHub(t, fast(), a, nil)
	watch := func(device string) *dev {
		w := newDev(t, device, domainA)
		if _, perr := h.Watch(context.Background(), w, false, false); perr != nil {
			t.Fatal(perr)
		}
		return w
	}
	unwatched, dropped, closed, revoked, broken, other := watch("d1"), watch("d2"), watch("d3"), watch("d4"), watch("d5"), watch("d6")
	if h.Status().Watchers != 6 {
		t.Fatal(h.Status())
	}
	h.Unwatch(context.Background(), unwatched)
	h.Unwatch(context.Background(), unwatched) // twice: nothing
	h.Drop("d2")
	closed.cancel()
	revoked.revoked.Store(true)
	broken.fail.Store(true)
	eventually(t, "the closed session's watch ends", func() bool { return h.Status().Watchers == 3 })
	a.live(domainA, agentclient.Live{Registrations: reg("201", "202")})
	if m := other.next(); states(m.Changes) != "202=available" {
		t.Fatalf("%+v", m)
	}
	eventually(t, "the signed-out and broken sessions' watches end", func() bool { return h.Status().Watchers == 1 })
	for _, w := range []*dev{unwatched, dropped, closed, revoked, broken} {
		if len(w.sent()) != 0 {
			t.Fatalf("%s was sent %+v", w.device, w.sent())
		}
	}
	_ = dropped
	// A signed-out session may not watch.
	w := newDev(t, "d7", domainA)
	w.revoked.Store(true)
	if _, perr := h.Watch(context.Background(), w, false, false); perr == nil || perr.Code != protocol.ErrNotAllowed {
		t.Fatalf("%+v", perr)
	}
}

// A second watch on one session replaces the first: one watcher, one copy of each change.
func TestWatchAgain(t *testing.T) {
	a := newAgent()
	a.live(domainA, agentclient.Live{Registrations: reg("201")})
	h, _ := newHub(t, fast(), a, nil)
	w := newDev(t, "d1", domainA)
	for range 2 {
		if _, perr := h.Watch(context.Background(), w, false, false); perr != nil {
			t.Fatal(perr)
		}
	}
	if h.Status().Watchers != 1 {
		t.Fatal(h.Status())
	}
	a.live(domainA, agentclient.Live{Registrations: reg("201", "202")})
	w.next()
	w.quiet(30 * time.Millisecond)
	if len(w.sent()) != 1 {
		t.Fatalf("%+v", w.sent())
	}
}

// One poller per domain however many watch; a domain is polled for Linger after its last watcher leaves, then not at all; a watch
// starts it again.
func TestPollingFollowsWatchers(t *testing.T) {
	a := newAgent()
	a.live(domainA, agentclient.Live{Registrations: reg("201")})
	cfg := fast()
	cfg.Poll = 20 * time.Millisecond
	h, _ := newHub(t, cfg, a, nil)
	var ws []*dev
	for i := range 20 {
		w := newDev(t, fmt.Sprint("d", i), domainA)
		if _, perr := h.Watch(context.Background(), w, false, false); perr != nil {
			t.Fatal(perr)
		}
		ws = append(ws, w)
	}
	before, start := a.count(domainA), time.Now()
	time.Sleep(200 * time.Millisecond)
	if polls := a.count(domainA) - before; polls > int(time.Since(start)/cfg.Poll)+1 {
		t.Fatalf("%d polls in %v for 20 watchers", polls, time.Since(start))
	}
	for _, w := range ws {
		h.Unwatch(context.Background(), w)
	}
	eventually(t, "the poller stops after the linger", func() bool {
		h.mu.Lock()
		defer h.mu.Unlock()
		return len(h.domains) == 0
	})
	n := a.count(domainA)
	time.Sleep(60 * time.Millisecond)
	if a.count(domainA) != n {
		t.Fatal("polled with nobody watching")
	}
	if _, perr := h.Watch(context.Background(), ws[0], false, false); perr != nil {
		t.Fatal(perr)
	}
	if a.count(domainA) == n {
		t.Fatal("not polled again")
	}
}

// Domains are apart: a watcher hears its own domain only, and the agent is asked for each domain by name. Concurrent bounds the polls in
// flight on the engine, every domain together.
func TestDomainsApart(t *testing.T) {
	a := newAgent()
	a.live(domainA, agentclient.Live{Registrations: reg("201")})
	a.live(domainB, agentclient.Live{Registrations: reg("201", "202")})
	a.live("c1.vox.test", agentclient.Live{Registrations: reg("401")})
	cfg := fast()
	cfg.Concurrent = 1
	h, _ := newHub(t, cfg, a, nil)
	wa, wb, wc := newDev(t, "da", domainA), newDev(t, "db", domainB), newDev(t, "dc", "c1.vox.test")
	sa, _ := h.Watch(context.Background(), wa, false, false)
	sb, _ := h.Watch(context.Background(), wb, false, false)
	h.Watch(context.Background(), wc, false, false)
	if states(sa.States) != "201=available" || states(sb.States) != "201=available 202=available" {
		t.Fatalf("%+v %+v", sa, sb)
	}
	a.live(domainB, agentclient.Live{Registrations: reg("202")})
	if m := wb.next(); states(m.Changes) != "201=offline" {
		t.Fatalf("%+v", m)
	}
	wa.quiet(50 * time.Millisecond)
	if a.most.Load() != 1 {
		t.Fatalf("%d polls at once", a.most.Load())
	}
}

// A large domain: the ack holds SnapshotMax states and the rest follow as presence messages of at most ChunkMax, each inside the frame;
// more than MaxStates extensions are cut there, logged once.
func TestLargeDomain(t *testing.T) {
	a := newAgent()
	var exts []string
	for i := range MaxStates + 100 {
		exts = append(exts, fmt.Sprint(10000+i))
	}
	a.live(domainA, agentclient.Live{Registrations: reg(exts...)})
	h, l := newHub(t, fast(), a, nil)
	w := newDev(t, "d1", domainA)
	snap, perr := h.Watch(context.Background(), w, false, false)
	if perr != nil || len(snap.States) != SnapshotMax || snap.States[0].Extension != "10000" {
		t.Fatalf("%d states, %+v", len(snap.States), perr)
	}
	frame, err := protocol.Encode(protocol.Message{ID: "g-1", TS: "2026-12-15T14:03:11.402Z", Body: protocol.Ack{Ack: "d-1", OK: true, Result: snap}}, protocol.ToDevice)
	if err != nil || len(frame) > protocol.MaxFrameBytes {
		t.Fatalf("the ack: %d bytes, %v", len(frame), err)
	}
	got := len(snap.States)
	for got < MaxStates {
		m := w.next()
		if len(m.Changes) > ChunkMax {
			t.Fatalf("%d changes in one message", len(m.Changes))
		}
		got += len(m.Changes)
	}
	if got != MaxStates {
		t.Fatalf("%d states", got)
	}
	if l.count("presence_too_many") != 1 {
		t.Fatalf("%s", l)
	}
}

// A device slow to take its messages gets each extension's newest state, merged, not every step.
func TestSlowWatcherGetsMergedChanges(t *testing.T) {
	a := newAgent()
	a.live(domainA, agentclient.Live{Registrations: reg("201", "202")})
	h, _ := newHub(t, fast(), a, nil)
	w := newDev(t, "d1", domainA)
	w.block = make(chan struct{})
	if _, perr := h.Watch(context.Background(), w, false, false); perr != nil {
		t.Fatal(perr)
	}
	a.live(domainA, agentclient.Live{Registrations: reg("201")})
	time.Sleep(30 * time.Millisecond) // the sender is stuck sending 202=offline
	a.live(domainA, agentclient.Live{Registrations: reg("201", "202"), Channels: []agentclient.Channel{leg("201", "outbound", "RINGING", 0)}})
	time.Sleep(30 * time.Millisecond)
	a.live(domainA, agentclient.Live{Registrations: reg("201", "202"), Channels: []agentclient.Channel{leg("201", "outbound", "ACTIVE", 0)}})
	time.Sleep(30 * time.Millisecond)
	close(w.block)
	eventually(t, "both messages", func() bool { return len(w.sent()) == 2 })
	m := w.sent()
	if states(m[0].Changes) != "202=offline" || states(m[1].Changes) != "201=on_call 202=available" {
		t.Fatalf("%+v", m)
	}
}

// Close ends every watch and stops every poller; a watch after it is refused.
func TestClose(t *testing.T) {
	a := newAgent()
	a.live(domainA, agentclient.Live{Registrations: reg("201")})
	h := New(Config{Poll: 5 * time.Millisecond}, Deps{Agent: a})
	w := newDev(t, "d1", domainA)
	if _, perr := h.Watch(context.Background(), w, false, false); perr != nil {
		t.Fatal(perr)
	}
	h.Close()
	if h.Status().Watchers != 0 || len(h.domains) != 0 {
		t.Fatal("left over")
	}
	n := a.count(domainA)
	time.Sleep(30 * time.Millisecond)
	if a.count(domainA) != n {
		t.Fatal("polled after Close")
	}
	if _, perr := h.Watch(context.Background(), w, false, false); perr == nil || perr.Code != protocol.ErrEngineUnavailable {
		t.Fatalf("%+v", perr)
	}
}

func TestDefaults(t *testing.T) {
	c := Config{}.withDefaults()
	if c.Poll != 2*time.Second || c.FirstWait != 500*time.Millisecond || c.Linger != 15*time.Second || c.Stale != 30*time.Second ||
		c.Concurrent != 4 || c.RetryAfter != 2*time.Second {
		t.Fatalf("%+v", c)
	}
}

// Close while polls wait: one waits on the engine, another for its turn (Concurrent 1); both stop, and the one cut short is not logged
// as the agent's failure.
func TestCloseWhilePolling(t *testing.T) {
	a := newAgent()
	a.hold = make(chan struct{})
	a.live(domainA, agentclient.Live{Registrations: reg("201")})
	a.live(domainB, agentclient.Live{Registrations: reg("201")})
	cfg := fast()
	cfg.Concurrent = 1
	l := &logs{}
	h := New(cfg, Deps{Agent: a, Log: slog.New(slog.NewJSONHandler(l, nil))})
	done := make(chan struct{})
	for _, d := range []string{domainA, domainB} {
		go func() {
			h.Watch(context.Background(), newDev(t, "d-"+d, d), false, false)
			done <- struct{}{}
		}()
	}
	eventually(t, "one poll on the engine", func() bool { return a.running.Load() == 1 })
	time.Sleep(20 * time.Millisecond) // the other waits for its turn
	h.Close()
	<-done
	<-done
	if a.most.Load() != 1 || l.count("presence_poll_failed") != 0 {
		t.Fatalf("%d at once; %s", a.most.Load(), l)
	}
}

// presence_unwatch returns only once the watch's sender has stopped: the message it is writing goes out before the ack, and nothing after.
func TestUnwatchWaitsForTheMessageUnderWay(t *testing.T) {
	a := newAgent()
	var exts []string
	for i := range SnapshotMax + 2*ChunkMax {
		exts = append(exts, fmt.Sprint(10000+i))
	}
	a.live(domainA, agentclient.Live{Registrations: reg(exts...)})
	h, _ := newHub(t, fast(), a, nil)
	w := newDev(t, "d1", domainA)
	w.block = make(chan struct{})
	if _, perr := h.Watch(context.Background(), w, false, false); perr != nil {
		t.Fatal(perr)
	}
	<-w.sending // the sender waits in its first Send
	unwatched := make(chan int)
	go func() {
		h.Unwatch(context.Background(), w)
		unwatched <- len(w.sent())
	}()
	select {
	case <-unwatched:
		t.Fatal("presence_unwatch returned with a message of the watch under way")
	case <-time.After(50 * time.Millisecond):
	}
	close(w.block)
	if n := <-unwatched; n != 1 {
		t.Fatalf("%d messages before the unwatch returned", n)
	}
	time.Sleep(50 * time.Millisecond)
	if len(w.sent()) != 1 {
		t.Fatalf("%d messages after the watch ended", len(w.sent()))
	}
	// A session that ends meanwhile does not wait for the sender.
	w2 := newDev(t, "d2", domainA)
	w2.block = make(chan struct{})
	defer close(w2.block)
	if _, perr := h.Watch(context.Background(), w2, false, false); perr != nil {
		t.Fatal(perr)
	}
	<-w2.sending
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	h.Unwatch(ctx, w2)
}

// The same session watching again (the Calls page left and opened again) while its old watch's sender writes an older change: the new
// snapshot is taken once that message is out, so the old change goes before the ack, never after it.
func TestWatchAgainWaitsForTheOldWatchsMessage(t *testing.T) {
	a := newAgent()
	a.live(domainA, agentclient.Live{Registrations: reg("201", "202")})
	h, _ := newHub(t, fast(), a, nil)
	w := newDev(t, "d1", domainA)
	w.block = make(chan struct{})
	if _, perr := h.Watch(context.Background(), w, false, false); perr != nil {
		t.Fatal(perr)
	}
	a.live(domainA, agentclient.Live{Registrations: reg("201", "202"), Channels: []agentclient.Channel{leg("202", "outbound", "RINGING", 0)}})
	<-w.sending // the old watch's sender is writing 202=ringing
	a.live(domainA, agentclient.Live{Registrations: reg("201", "202"), Channels: []agentclient.Channel{leg("202", "outbound", "ACTIVE", 0)}})
	eventually(t, "202 on a call in the hub", func() bool {
		h.mu.Lock()
		defer h.mu.Unlock()
		return h.domains[domainA].states["202"].state == OnCall
	})
	type watched struct {
		snap protocol.PresenceSnapshot
		sent int
	}
	got := make(chan watched)
	go func() {
		snap, perr := h.Watch(context.Background(), w, false, false)
		if perr != nil {
			t.Error(perr)
		}
		got <- watched{snap, len(w.sent())}
	}()
	select {
	case <-got:
		t.Fatal("the new watch was answered with the old watch's message under way")
	case <-time.After(50 * time.Millisecond):
	}
	close(w.block)
	r := <-got
	if r.sent != 1 || states(w.sent()[0].Changes) != "202=ringing" || states(r.snap.States) != "201=available 202=on_call" {
		t.Fatalf("before the ack %+v; the snapshot %+v", w.sent(), r.snap)
	}
	if h.Status().Watchers != 1 {
		t.Fatal(h.Status())
	}
	// A watch again whose session ends while the old message is under way is refused.
	defer close(w.hold())
	a.live(domainA, agentclient.Live{Registrations: reg("201")})
	eventually(t, "the next message under way", func() bool { return len(w.sending) > 0 })
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	if _, perr := h.Watch(ctx, w, false, false); perr == nil || perr.Code != protocol.ErrEngineUnavailable {
		t.Fatalf("%+v", perr)
	}
}

// revokingDev is signed out just after Watch's first look at Revoked(): the sign-out's Drop runs at once unless the hub's lock holds it
// off, as the admin API's push may run beside the session's worker (session.Hub.revoke: markRevoked, then Engine.Revoke, then Drop).
type revokingDev struct {
	*dev
	h      *Hub
	looked atomic.Bool
}

func (r *revokingDev) Revoked() bool {
	if r.looked.Swap(true) {
		return r.dev.revoked.Load()
	}
	r.dev.revoked.Store(true)
	dropped := make(chan struct{})
	go func() {
		r.h.Drop(r.dev.device)
		close(dropped)
	}()
	select {
	case <-dropped:
	case <-time.After(50 * time.Millisecond): // held off by the hub's lock: it runs once Watch lets go
	}
	return false
}

// A sign-out that lands while a watch is being set up never leaves a watcher on the signed-out session.
func TestSignOutDuringAWatchLeavesNoWatcher(t *testing.T) {
	a := newAgent()
	a.live(domainA, agentclient.Live{Registrations: reg("201", "202")})
	h, _ := newHub(t, fast(), a, nil)
	warm := newDev(t, "d0", domainA)
	if _, perr := h.Watch(context.Background(), warm, false, false); perr != nil {
		t.Fatal(perr)
	}
	h.Unwatch(context.Background(), warm)
	w := &revokingDev{dev: newDev(t, "d1", domainA), h: h}
	h.Watch(context.Background(), w, false, false)
	eventually(t, "no watcher left", func() bool { return h.Status().Watchers == 0 })
	time.Sleep(30 * time.Millisecond)
	if h.Status().Watchers != 0 {
		t.Fatal("a watcher on the signed-out session")
	}
}

// Past MaxStates, the extensions a domain holds do not depend on Go's map order: the lowest-numbered are kept, then those it held already.
func TestTooManyKeepsTheLowest(t *testing.T) {
	obs := map[string]observed{}
	for i := range MaxStates + 100 {
		obs[fmt.Sprint(10000+i)] = observed{state: Available}
	}
	d := &domain{states: map[string]entry{}}
	changes, dropped := d.apply(obs, time.Now())
	if !dropped || len(changes) != MaxStates || changes[0].Extension != "10000" || changes[MaxStates-1].Extension != fmt.Sprint(10000+MaxStates-1) {
		t.Fatalf("%v %d changes", dropped, len(changes))
	}
	for i := range MaxStates + 100 {
		if _, held := d.states[fmt.Sprint(10000+i)]; held != (i < MaxStates) {
			t.Fatalf("%d held: %v", 10000+i, held)
		}
	}
	// A lower extension that appears later is left out: the domain keeps those it holds.
	obs["9999"] = observed{state: Available}
	if changes, dropped := d.apply(obs, time.Now()); !dropped || len(changes) != 0 {
		t.Fatalf("%v %+v", dropped, changes)
	}
}

// ---- stale states (P6c) ----

// staleOf is a message's stale as text: "-" when it is left out.
func staleOf(m protocol.Presence) string {
	if m.Stale == nil {
		return "-"
	}
	return fmt.Sprint(*m.Stale)
}

// A watch that asked (presence_watch's stale, feature presence_stale) is told once when vox-agent's live has failed for longer than Stale
// (its states are the last known), and told again, with the changes since, when a poll succeeds. A watch that did not ask hears only the
// changes, as before P6c. Polls that fail within Stale tell nobody anything (P11's "Failures change nothing").
func TestStaleStatesAreToldToAWatchThatAsked(t *testing.T) {
	a := newAgent()
	a.live(domainA, agentclient.Live{Registrations: reg("201", "202")})
	c := &clock{t: time.Date(2026, 12, 15, 14, 0, 0, 0, time.UTC)}
	cfg := fast()
	cfg.Stale = 30 * time.Second
	h, l := newHub(t, cfg, a, c.now)
	asked, plain := newDev(t, "11111111-1111-4000-8000-000000000001", domainA), newDev(t, "22222222-1111-4000-8000-000000000002", domainA)
	if _, perr := h.Watch(context.Background(), asked, true, false); perr != nil {
		t.Fatal(perr)
	}
	if _, perr := h.Watch(context.Background(), plain, false, false); perr != nil {
		t.Fatal(perr)
	}
	failing := func() {
		n := a.count(domainA)
		a.set(domainA, func() (agentclient.Live, error) { return agentclient.Live{}, agentclient.ErrRefused })
		eventually(t, "failed polls", func() bool { return a.count(domainA) > n+3 })
	}
	failing()
	asked.quiet(30 * time.Millisecond) // failing, but within Stale
	c.add(31 * time.Second)
	if m := asked.next(); states(m.Changes) != "" || staleOf(m) != "true" || m.Parked != nil {
		t.Fatalf("stale: %+v", m)
	}
	n := a.count(domainA)
	eventually(t, "more failed polls", func() bool { return a.count(domainA) > n+3 })
	asked.quiet(20 * time.Millisecond) // told once
	plain.quiet(time.Millisecond)
	if l.count("presence_stale") != 1 || !strings.Contains(l.String(), `"event":"presence_stale","domain":"a1.vox.test","watchers":2,"last_ok_s":3`) {
		t.Fatalf("%s", l)
	}
	if h.Status().Watchers != 2 {
		t.Fatal("a watcher was dropped")
	}

	// The agent answers again, one desk phone gone meanwhile: the changes since, current again.
	a.live(domainA, agentclient.Live{Registrations: reg("201")})
	if m := asked.next(); states(m.Changes) != "202=offline" || staleOf(m) != "false" {
		t.Fatalf("current again: %+v", m)
	}
	if m := plain.next(); states(m.Changes) != "202=offline" || staleOf(m) != "-" {
		t.Fatalf("the plain watch: %+v", m)
	}

	// Stale again, then current with nothing changed: the watch that asked still hears it is current; the other hears nothing.
	failing()
	c.add(31 * time.Second)
	if m := asked.next(); staleOf(m) != "true" {
		t.Fatalf("stale again: %+v", m)
	}
	a.live(domainA, agentclient.Live{Registrations: reg("201")})
	if m := asked.next(); states(m.Changes) != "" || staleOf(m) != "false" || m.Parked != nil {
		t.Fatalf("current again, nothing changed: %+v", m)
	}
	plain.quiet(30 * time.Millisecond)
	// A new watch is served again, and asking changes nothing for a domain that is current.
	late := newDev(t, "33333333-1111-4000-8000-000000000003", domainA)
	if snap, perr := h.Watch(context.Background(), late, true, false); perr != nil || states(snap.States) != "201=available 202=offline" {
		t.Fatalf("%+v %+v", snap, perr)
	}
	late.quiet(30 * time.Millisecond)
}

// A watch slow to take its messages that went stale and current again before its sender woke is told only the changes: it never heard
// the states were stale, so it is not told they are current.
func TestStaleAndCurrentAgainBeforeTheSenderWokeIsOnlyTheChanges(t *testing.T) {
	a := newAgent()
	a.live(domainA, agentclient.Live{Registrations: reg("201")})
	c := &clock{t: time.Date(2026, 12, 15, 14, 0, 0, 0, time.UTC)}
	cfg := fast()
	cfg.Stale = 30 * time.Second
	h, l := newHub(t, cfg, a, c.now)
	w := newDev(t, "11111111-1111-4000-8000-000000000001", domainA)
	if _, perr := h.Watch(context.Background(), w, true, false); perr != nil {
		t.Fatal(perr)
	}
	release := w.hold()
	a.live(domainA, agentclient.Live{Registrations: reg("201", "202")})
	<-w.sending // the sender is writing 202's change, held
	a.set(domainA, func() (agentclient.Live, error) { return agentclient.Live{}, agentclient.ErrRefused })
	c.add(31 * time.Second)
	eventually(t, "stale", func() bool { return l.count("presence_stale") == 1 })
	a.live(domainA, agentclient.Live{Registrations: reg("201", "202", "203")})
	eventually(t, "current again", func() bool { return l.count("presence_poll_ok") == 1 })
	close(release)
	if m := w.next(); states(m.Changes) != "202=available" || staleOf(m) != "-" {
		t.Fatalf("first %+v", m)
	}
	if m := w.next(); states(m.Changes) != "203=available" || staleOf(m) != "-" {
		t.Fatalf("then %+v", w.sent())
	}
	w.quiet(30 * time.Millisecond)
}

func TestFeatures(t *testing.T) {
	if got := fmt.Sprint(Features()); got != "[presence presence_stale parked_party]" {
		t.Fatal(got)
	}
}
