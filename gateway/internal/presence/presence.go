// Package presence is vox-gateway's presence (docs/A1-PLAN.md D19, §10.1, P11; contract/calling/v1 presence_watch, presence_unwatch,
// presence): colleagues' states and the parked calls of a device's own phone system, from vox-agent's `live` on the engine itself.
//
//   - A domain is polled only while a device watches it, and for Linger after the last one left (a person who leaves the Calls page and comes
//     back finds it warm): one poller per domain, however many watch, and at most Concurrent polls at once on the engine, so vox-api's
//     monitor keeps its share of vox-agent's 16 slots. The gateway's agent secret reaches `live` alone (vox-agent 0.2.0).
//   - presence_watch is answered with the domain's states and parked calls (a snapshot) once a poll newer than Stale has succeeded. A watch
//     that finds none waits up to FirstWait for one (the device's session worker waits with it), else it is refused engine_unavailable with
//     retry_after_ms, and the domain keeps being polled for the retry.
//   - After the snapshot, each poll's changes go to every watcher of the domain as `presence` messages, from one goroutine per watcher: a
//     device slow to take them gets them merged (each extension's newest state, the newest parked list), never an unbounded queue. A change
//     may reach the device before its watch's ack (the ack goes out after Engine.Handle returns): the device keeps such changes and applies
//     them after the snapshot (packages/calling's PresenceWatcher).
//   - A watch ends with presence_unwatch, with the session (closed, replaced, dropped), when the device is signed out (even while an
//     emergency call keeps its session, D15) and when it detaches. A signed-out device's session may not watch.
//   - A failed poll changes nothing the devices see (the contract has no word for "not known now"): they keep the last states, and the
//     failure is logged at once, then at most once a minute with a count; the status's presence.last_poll_ok shows how old the states are.
//
// Nothing here is a secret: a state names an extension, never a number, a name, an address or a channel. The log names neither.
package presence

import (
	"cmp"
	"context"
	"log/slog"
	"slices"
	"sync"
	"time"

	"github.com/ConnorEhrgood/photonvox/gateway/internal/agentclient"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/logx"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/protocol"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/status"
)

// Bounds from contract/calling/v1 and its 64 KiB frame.
const (
	MaxStates = 2000 // extensions a domain's presence holds (presence_snapshot.states, presence.changes)
	MaxParked = 100  // parked calls (a valet lot holds 99)
	// SnapshotMax is the most states in a presence_watch's ack, and ChunkMax in one presence message: 500 states of at most 77 bytes and
	// 100 parked calls of 51 stay well inside the 65,536-byte frame. A larger domain's other states follow the ack as presence messages.
	SnapshotMax = 500
	ChunkMax    = 500
)

// FailureLogEvery is how often a domain's failing polls are logged after the first failure.
const FailureLogEvery = time.Minute

// Agent is vox-agent's `live` (agentclient.Client).
type Agent interface {
	Live(ctx context.Context, domain string) (agentclient.Live, error)
}

// Watcher is a device's session that may watch its domain (*session.Session).
type Watcher interface {
	Device() string
	Domain() string
	Org() string
	Context() context.Context // ends when the session starts to close
	Send(protocol.Body) error // sends a message the device acks, without waiting for the ack
	Revoked() bool            // signed out while an emergency call keeps the session open (D15)
}

// Config is presence's clocks; zero values take the defaults.
type Config struct {
	Poll       time.Duration // between the end of one poll of a watched domain and the next (2 s: colleagues' states change within 3 s, L3)
	FirstWait  time.Duration // how long a watch waits for a good poll before it is refused (1.5 s)
	Linger     time.Duration // a domain is polled this long after its last watcher left (15 s)
	Stale      time.Duration // a domain whose last good poll is older is not served to a new watcher (30 s)
	Concurrent int           // polls at once, every domain together (4)
	RetryAfter time.Duration // the retry_after_ms of a refused watch (2 s)
}

func (c Config) withDefaults() Config {
	def := func(d *time.Duration, v time.Duration) {
		if *d == 0 {
			*d = v
		}
	}
	def(&c.Poll, 2*time.Second)
	def(&c.FirstWait, 1500*time.Millisecond)
	def(&c.Linger, 15*time.Second)
	def(&c.Stale, 30*time.Second)
	def(&c.RetryAfter, 2*time.Second)
	if c.Concurrent <= 0 {
		c.Concurrent = 4
	}
	return c
}

// Deps is what presence works with.
type Deps struct {
	Agent Agent
	Log   *slog.Logger
	Now   func() time.Time
}

// Hub holds every watched domain and its watchers.
type Hub struct {
	cfg   Config
	agent Agent
	log   *slog.Logger
	now   func() time.Time
	sem   chan struct{}

	ctx    context.Context // ends at Close: every poller stops
	cancel context.CancelFunc
	wg     sync.WaitGroup

	mu       sync.Mutex
	closed   bool
	domains  map[string]*domain
	watchers map[Watcher]*watcher
	okAt     time.Time // the last good poll of any domain
}

// domain is one phone system's presence: what the last good poll found, and who watches it. Guarded by Hub.mu.
type domain struct {
	name      string
	states    map[string]entry
	parked    []protocol.ParkedCall
	firstSeen map[string]time.Time // when each parked slot was first seen (a parked call the agent gives no time for)
	okAt      time.Time            // the last good poll
	ok        chan struct{}        // closed at the next good poll, then replaced
	watchers  map[*watcher]bool
	waiting   int       // watches waiting for a good poll
	wanted    time.Time // the last time anyone watched or waited (the linger counts from it)
	failures  int       // polls failed since the last good one
	unlogged  int       // of them, failures not logged yet
	loggedAt  time.Time
	dropped   bool // more than MaxStates extensions: the rest are left out (logged once)
}

// entry is an extension's state and since when.
type entry struct {
	state string
	since time.Time
}

// New makes presence; Close stops its pollers.
func New(cfg Config, d Deps) *Hub {
	if d.Log == nil {
		d.Log = slog.New(slog.DiscardHandler)
	}
	if d.Now == nil {
		d.Now = time.Now
	}
	cfg = cfg.withDefaults()
	ctx, cancel := context.WithCancel(context.Background())
	return &Hub{cfg: cfg, agent: d.Agent, log: d.Log, now: d.Now, sem: make(chan struct{}, cfg.Concurrent), ctx: ctx, cancel: cancel,
		domains: map[string]*domain{}, watchers: map[Watcher]*watcher{}}
}

// Close stops every poller and ends every watch (the gateway is stopping).
func (h *Hub) Close() {
	h.mu.Lock()
	h.closed = true
	for _, wt := range h.watchers {
		h.removeLocked(wt)
	}
	h.mu.Unlock()
	h.cancel()
	h.wg.Wait()
}

// Status is the status's presence (docs/A1-PLAN.md §10.8): devices watching now, and the last good poll of any domain.
func (h *Hub) Status() status.Presence {
	h.mu.Lock()
	defer h.mu.Unlock()
	return status.Presence{Watchers: len(h.watchers), LastPollOK: status.Time(h.okAt)}
}

func unavailable(retry time.Duration) *protocol.Error {
	return &protocol.Error{Code: protocol.ErrEngineUnavailable, Detail: "Colleagues' status is not available right now.",
		RetryAfterMS: int(retry / time.Millisecond)}
}

// Watch is presence_watch: w watches its own domain from now on, and gets the domain's states and parked calls. A second watch on the
// same session replaces the first (a fresh snapshot; one watcher).
func (h *Hub) Watch(ctx context.Context, w Watcher) (protocol.PresenceSnapshot, *protocol.Error) {
	if w.Revoked() {
		return protocol.PresenceSnapshot{}, &protocol.Error{Code: protocol.ErrNotAllowed, Detail: "This device was signed out."}
	}
	h.mu.Lock()
	if h.closed {
		h.mu.Unlock()
		return protocol.PresenceSnapshot{}, unavailable(h.cfg.RetryAfter)
	}
	if old := h.watchers[w]; old != nil {
		h.removeLocked(old)
	}
	d := h.domainLocked(w.Domain())
	if snap, ok := h.activateLocked(d, w); ok {
		h.mu.Unlock()
		return snap, nil
	}
	d.waiting++
	ok := d.ok
	h.mu.Unlock()
	t := time.NewTimer(h.cfg.FirstWait)
	defer t.Stop()
	select {
	case <-ok:
	case <-t.C:
	case <-ctx.Done():
	case <-w.Context().Done():
	}
	h.mu.Lock()
	defer h.mu.Unlock()
	d.waiting--
	d.wanted = h.now()
	if !h.closed && ctx.Err() == nil && w.Context().Err() == nil && !w.Revoked() {
		if snap, ok := h.activateLocked(d, w); ok {
			return snap, nil
		}
	}
	return protocol.PresenceSnapshot{}, unavailable(h.cfg.RetryAfter)
}

// Unwatch is presence_unwatch: w's watch ends (none: nothing happens).
func (h *Hub) Unwatch(w Watcher) {
	h.mu.Lock()
	defer h.mu.Unlock()
	if wt := h.watchers[w]; wt != nil {
		h.removeLocked(wt)
	}
}

// Drop ends every watch of a device (it was signed out, or its session detached).
func (h *Hub) Drop(device string) {
	h.mu.Lock()
	defer h.mu.Unlock()
	for w, wt := range h.watchers {
		if w.Device() == device {
			h.removeLocked(wt)
		}
	}
}

// domainLocked is the domain's record, made (and its poller started) on first use. h.mu is held.
func (h *Hub) domainLocked(name string) *domain {
	d := h.domains[name]
	if d == nil {
		d = &domain{name: name, states: map[string]entry{}, parked: []protocol.ParkedCall{}, firstSeen: map[string]time.Time{},
			ok: make(chan struct{}), watchers: map[*watcher]bool{}}
		h.domains[name] = d
		h.wg.Add(1)
		go h.run(d)
	}
	d.wanted = h.now()
	return d
}

// activateLocked makes w a watcher of d and gives its snapshot, if d's last good poll is fresh. h.mu is held.
func (h *Hub) activateLocked(d *domain, w Watcher) (protocol.PresenceSnapshot, bool) {
	if d.okAt.IsZero() || h.now().Sub(d.okAt) > h.cfg.Stale {
		return protocol.PresenceSnapshot{}, false
	}
	wt := &watcher{w: w, d: d, changes: map[string]protocol.PresenceState{}, wake: make(chan struct{}, 1), done: make(chan struct{})}
	d.watchers[wt] = true
	h.watchers[w] = wt
	states := d.list()
	snap := protocol.PresenceSnapshot{States: states[:min(len(states), SnapshotMax)], Parked: slices.Clone(d.parked)}
	if len(states) > SnapshotMax {
		wt.queue(states[SnapshotMax:], nil, false)
	}
	go h.send(wt)
	h.log.Info("presence watched", "event", "presence_watch", "device", logx.Device(w.Device()), "org_id", w.Org(), "states", len(states),
		"parked", len(d.parked))
	return snap, true
}

// removeLocked ends a watch. h.mu is held.
func (h *Hub) removeLocked(wt *watcher) {
	if h.watchers[wt.w] != wt {
		return
	}
	delete(h.watchers, wt.w)
	delete(wt.d.watchers, wt)
	wt.d.wanted = h.now()
	close(wt.done)
	h.log.Debug("presence unwatched", "event", "presence_unwatch", "device", logx.Device(wt.w.Device()))
}

func (h *Hub) remove(wt *watcher) {
	h.mu.Lock()
	defer h.mu.Unlock()
	h.removeLocked(wt)
}

// ---- polling ----

// run polls d until nobody has watched it for Linger, or the hub closes.
func (h *Hub) run(d *domain) {
	defer h.wg.Done()
	for {
		h.poll(d)
		h.mu.Lock()
		now := h.now()
		if len(d.watchers) > 0 || d.waiting > 0 {
			d.wanted = now
		}
		if h.closed || now.Sub(d.wanted) >= h.cfg.Linger {
			delete(h.domains, d.name)
			h.mu.Unlock()
			return
		}
		h.mu.Unlock()
		select {
		case <-h.ctx.Done():
			h.mu.Lock()
			delete(h.domains, d.name)
			h.mu.Unlock()
			return
		case <-time.After(h.cfg.Poll):
		}
	}
}

// poll reads d's `live` once and tells d's watchers what changed.
func (h *Hub) poll(d *domain) {
	select {
	case h.sem <- struct{}{}:
	case <-h.ctx.Done():
		return
	}
	live, err := h.agent.Live(h.ctx, d.name)
	<-h.sem
	now := h.now()
	h.mu.Lock()
	if err != nil {
		d.failures++
		d.unlogged++
		first, due := d.failures == 1, now.Sub(d.loggedAt) >= FailureLogEvery
		n := d.unlogged
		if first || due {
			d.unlogged, d.loggedAt = 0, now
		}
		h.mu.Unlock()
		switch {
		case h.ctx.Err() != nil: // stopping: not the agent's failure
		case first:
			h.log.Warn("presence: vox-agent's live failed", "event", "presence_poll_failed", "domain", d.name, "failures", n, "err", err)
		case due:
			h.log.Warn("presence: vox-agent's live is still failing", "event", "presence_poll_failed", "domain", d.name, "failures", n,
				"err", err)
		}
		return
	}
	recovered := d.failures
	d.failures, d.unlogged = 0, 0
	changes, dropped := d.apply(derive(live), now)
	parked, moved := d.park(live.Parked, now)
	d.okAt, h.okAt = now, now
	close(d.ok)
	d.ok = make(chan struct{})
	targets := make([]*watcher, 0, len(d.watchers))
	for wt := range d.watchers {
		targets = append(targets, wt)
	}
	warn := dropped && !d.dropped
	d.dropped = d.dropped || dropped
	h.mu.Unlock()
	if recovered > 0 {
		h.log.Info("presence: vox-agent's live answers again", "event", "presence_poll_ok", "domain", d.name, "failures", recovered)
	}
	if warn {
		h.log.Warn("presence: more extensions than presence holds; the rest are left out", "event", "presence_too_many", "domain", d.name,
			"max", MaxStates)
	}
	if len(changes) == 0 && !moved {
		return
	}
	for _, wt := range targets {
		wt.queue(changes, parked, moved)
	}
}

// apply takes one poll's observations: each extension whose state changed (a new one, one gone offline) is a change, since now; an
// extension seen for the first time ringing or on a call is so since its calls' start. It reports whether extensions were left out for
// MaxStates.
func (d *domain) apply(obs map[string]observed, now time.Time) ([]protocol.PresenceState, bool) {
	var changes []protocol.PresenceState
	dropped := false
	for ext, o := range obs {
		e, known := d.states[ext]
		switch {
		case known && e.state == o.state:
			continue
		case !known && len(d.states) >= MaxStates:
			dropped = true
			continue
		}
		since := now
		if t := time.Unix(o.started, 0); !known && o.started > 0 && !t.After(now) {
			since = t
		}
		d.states[ext] = entry{state: o.state, since: since}
		changes = append(changes, stateOf(ext, d.states[ext]))
	}
	for ext, e := range d.states {
		if _, seen := obs[ext]; !seen && e.state != Offline {
			d.states[ext] = entry{state: Offline, since: now}
			changes = append(changes, stateOf(ext, d.states[ext]))
		}
	}
	slices.SortFunc(changes, func(a, b protocol.PresenceState) int { return byNumber(a.Extension, b.Extension) })
	return changes, dropped
}

// park takes one poll's parked calls as the contract lists them (§12.4 "What the gateway must convert"): one entry per slot (two lot keys
// for one slot are one call to pick up: the earlier is kept), `since` in RFC 3339 (the gateway's first sight of the slot when the agent
// could not tell), in slot order, at most MaxParked. It reports whether the list changed.
func (d *domain) park(lot []agentclient.Parked, now time.Time) ([]protocol.ParkedCall, bool) {
	since := map[string]time.Time{}
	for _, p := range lot {
		first, ok := d.firstSeen[p.Slot]
		if !ok {
			first = now
		}
		t := first
		if p.Since != nil && !time.Unix(*p.Since, 0).After(now) { // a time ahead of the gateway's clock is not believed
			t = time.Unix(*p.Since, 0)
		}
		if cur, ok := since[p.Slot]; !ok || t.Before(cur) {
			since[p.Slot] = t
		}
	}
	firstSeen := map[string]time.Time{}
	slots := make([]string, 0, len(since))
	for slot := range since {
		first, ok := d.firstSeen[slot]
		if !ok {
			first = now
		}
		firstSeen[slot] = first
		slots = append(slots, slot)
	}
	d.firstSeen = firstSeen
	slices.SortFunc(slots, byNumber)
	list := make([]protocol.ParkedCall, 0, min(len(slots), MaxParked))
	for _, slot := range slots[:min(len(slots), MaxParked)] {
		list = append(list, protocol.ParkedCall{Slot: slot, Since: protocol.Timestamp(since[slot])})
	}
	moved := !slices.Equal(list, d.parked)
	d.parked = list
	return slices.Clone(list), moved
}

// list is every state the domain holds, in extension order.
func (d *domain) list() []protocol.PresenceState {
	out := make([]protocol.PresenceState, 0, len(d.states))
	for ext, e := range d.states {
		out = append(out, stateOf(ext, e))
	}
	slices.SortFunc(out, func(a, b protocol.PresenceState) int { return byNumber(a.Extension, b.Extension) })
	return out
}

func stateOf(ext string, e entry) protocol.PresenceState {
	return protocol.PresenceState{Extension: ext, State: e.state, Since: protocol.Timestamp(e.since)}
}

// byNumber orders digit strings as numbers (shorter first), so 99 comes before 100.
func byNumber(a, b string) int {
	return cmp.Or(cmp.Compare(len(a), len(b)), cmp.Compare(a, b))
}

// ---- one watcher ----

// watcher is one session's watch: the changes it has not been sent yet, merged, and the goroutine that sends them.
type watcher struct {
	w    Watcher
	d    *domain
	wake chan struct{} // a change is waiting (capacity 1)
	done chan struct{} // closed when the watch ends

	mu        sync.Mutex
	changes   map[string]protocol.PresenceState // the newest state of each extension not sent yet
	parked    []protocol.ParkedCall
	parkedSet bool
}

// queue merges changes (and the parked list, when withParked) into what wt has not sent yet, and wakes its sender.
func (wt *watcher) queue(changes []protocol.PresenceState, parked []protocol.ParkedCall, withParked bool) {
	wt.mu.Lock()
	for _, c := range changes {
		wt.changes[c.Extension] = c
	}
	if withParked {
		wt.parked, wt.parkedSet = parked, true
	}
	wt.mu.Unlock()
	select {
	case wt.wake <- struct{}{}:
	default:
	}
}

// take is what wt has not sent yet, as messages of at most ChunkMax changes, the parked list with the last; it empties the queue.
func (wt *watcher) take() []protocol.Presence {
	wt.mu.Lock()
	changes := make([]protocol.PresenceState, 0, len(wt.changes))
	for _, c := range wt.changes {
		changes = append(changes, c)
	}
	parked, withParked := wt.parked, wt.parkedSet
	wt.changes, wt.parked, wt.parkedSet = map[string]protocol.PresenceState{}, nil, false
	wt.mu.Unlock()
	slices.SortFunc(changes, func(a, b protocol.PresenceState) int { return byNumber(a.Extension, b.Extension) })
	var out []protocol.Presence
	for len(changes) > ChunkMax {
		out = append(out, protocol.Presence{Changes: changes[:ChunkMax]})
		changes = changes[ChunkMax:]
	}
	if len(changes) > 0 || withParked {
		last := protocol.Presence{Changes: changes}
		if withParked {
			last.Parked = parked
		}
		out = append(out, last)
	}
	return out
}

// send sends wt's changes until its watch ends. A session that is closing, signed out, or cannot be written to ends the watch.
func (h *Hub) send(wt *watcher) {
	for {
		select {
		case <-wt.done:
			return
		case <-wt.w.Context().Done():
			h.remove(wt)
			return
		case <-wt.wake:
		}
		if wt.w.Revoked() {
			h.remove(wt)
			return
		}
		for _, m := range wt.take() {
			select {
			case <-wt.done:
				return
			default:
			}
			if wt.w.Send(m) != nil {
				h.remove(wt)
				return
			}
		}
	}
}
