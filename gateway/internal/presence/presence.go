// Package presence is vox-gateway's presence (docs/A1-PLAN.md D19, §10.1, P11; contract/calling/v1 presence_watch, presence_unwatch,
// presence): colleagues' states and the parked calls of a device's own phone system, from vox-agent's `live` on the engine itself.
//
//   - A domain is polled only while a device watches it, and for Linger after the last one left (a person who leaves the Calls page and comes
//     back finds it warm): one poller per domain, however many watch, and at most Concurrent polls at once on the engine, so vox-api's
//     monitor keeps its share of vox-agent's 16 slots. The gateway's agent secret reaches `live` alone (vox-agent 0.2.0).
//   - presence_watch is answered with the domain's states and parked calls (a snapshot) once a poll newer than Stale has succeeded. The
//     device's session worker handles its requests one at a time, so a watch never waits on a domain that has been polled: one whose last
//     poll failed (or whose last good poll is stale) is refused engine_unavailable with retry_after_ms at once, and the domain keeps being
//     polled for the retry. Only a cold domain (no poll finished yet) is waited for, up to FirstWait, and its first poll ends that wait
//     whether it succeeded or failed.
//   - After the snapshot, each poll's changes go to every watcher of the domain as `presence` messages, from one goroutine per watcher: a
//     device slow to take them gets them merged (each extension's newest state, the newest parked list), never an unbounded queue. A change
//     may reach the device before its watch's ack (the ack goes out after Engine.Handle returns): the device keeps such changes and applies
//     them after the snapshot (packages/calling's PresenceWatcher).
//   - A watch ends with presence_unwatch, with the session (closed, replaced, dropped), when the device is signed out (even while an
//     emergency call keeps its session, D15) and when it detaches. A signed-out device's session may not watch: that is checked under the
//     hub's lock, which a sign-out's Drop also takes, so a watch either is refused or is ended by the Drop.
//   - presence_unwatch, and a second watch on the same session (which replaces the first), return only once the ended watch's sender has
//     stopped: every message of that watch goes out before the ack, so a device that waits for presence_unwatch's ack before it watches
//     again never takes an older change for a newer one. That wait is at most one message's write (the session's write timeout).
//   - A domain holds at most MaxStates extensions: the first it sees (in one poll, the lowest-numbered first); the others are left out and
//     the domain is logged once.
//   - A failed poll changes no state: the devices keep the last ones, and the failure is logged at once, then at most once a minute with a
//     count, naming the domain (presence_poll_failed). Once a failed poll finds the domain's last good one older than Stale, a watch that
//     asked (presence_watch's stale, feature presence_stale, P6c) is told its states are the last known (presence with stale true),
//     once, and the domain is logged (presence_stale); the next good poll tells it the changes since, with stale false. A watch that did
//     not ask is told nothing of it (the contract's v1 had no word for "not known now"). The status's presence.last_poll_ok is the last
//     good poll of any domain, all domains together: with several phone systems on one engine, one domain's failing polls show only in
//     those log lines.
//
// Nothing here is a secret: a state names an extension, never a number, a name, an address or a channel. The log names neither.
package presence

import (
	"cmp"
	"context"
	"log/slog"
	"maps"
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
	FirstWait  time.Duration // how long a watch waits for a cold domain's first poll before it is refused (500 ms)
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
	def(&c.FirstWait, 500*time.Millisecond)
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
	okAt     time.Time // the last good poll of any domain (the status's last_poll_ok: all domains together)
}

// domain is one phone system's presence: what the last good poll found, and who watches it. Guarded by Hub.mu.
type domain struct {
	name      string
	states    map[string]entry
	parked    []protocol.ParkedCall
	firstSeen map[string]time.Time // when each parked slot was first seen (a parked call the agent gives no time for)
	okAt      time.Time            // the last good poll
	polls     int                  // polls finished, good or failed: none means cold (a watch may wait for the first)
	polled    chan struct{}        // closed when the next poll finishes, good or failed, then replaced
	stale     bool                 // its watchers were told the states are the last known (the last good poll is older than Stale)
	watchers  map[*watcher]bool
	waiting   int       // watches waiting for a good poll
	wanted    time.Time // the last time anyone watched or waited (the linger counts from it)
	failures  int       // polls failed since the last good one
	unlogged  int       // of them, failures not logged yet
	loggedAt  time.Time
	dropped   bool // more than MaxStates extensions: those seen later are left out (logged once)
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

// Status is the status's presence (docs/A1-PLAN.md §10.8): devices watching now, and the last good poll of any domain (all domains
// together: one domain whose polls fail while another's succeed shows only in the presence_poll_failed log line, which names it).
func (h *Hub) Status() status.Presence {
	h.mu.Lock()
	defer h.mu.Unlock()
	return status.Presence{Watchers: len(h.watchers), LastPollOK: status.Time(h.okAt)}
}

func unavailable(retry time.Duration) *protocol.Error {
	return &protocol.Error{Code: protocol.ErrEngineUnavailable, Detail: "Colleagues' status is not available right now.",
		RetryAfterMS: int(retry / time.Millisecond)}
}

// Features are what presence announces in hello: presence, presence_stale (P6c: a watch may ask to be told when its states go out of
// date) and parked_party (a watch may ask for who is parked in each slot).
func Features() []string {
	return []string{protocol.FeaturePresence, protocol.FeaturePresenceStale, protocol.FeatureParkedParty}
}

// Watch is presence_watch: w watches its own domain from now on, and gets the domain's states and parked calls. A second watch on the
// same session replaces the first (a fresh snapshot; one watcher), once the first's sender has stopped. tellStale: the watch asked to be
// told when the states go out of date and when they are current again (presence_watch's stale; feature presence_stale). parties: the watch
// asked for the other party of each parked call (presence_watch's parties; feature parked_party).
func (h *Hub) Watch(ctx context.Context, w Watcher, tellStale, parties bool) (protocol.PresenceSnapshot, *protocol.Error) {
	h.mu.Lock()
	for old := h.watchers[w]; old != nil; old = h.watchers[w] {
		h.removeLocked(old)
		h.mu.Unlock()
		if !old.stop(ctx) {
			return protocol.PresenceSnapshot{}, unavailable(h.cfg.RetryAfter)
		}
		h.mu.Lock()
	}
	if perr := h.refusedLocked(w); perr != nil {
		h.mu.Unlock()
		return protocol.PresenceSnapshot{}, perr
	}
	d := h.domainLocked(w.Domain())
	if snap, ok := h.activateLocked(d, w, tellStale, parties); ok {
		h.mu.Unlock()
		return snap, nil
	}
	if d.polls > 0 { // polled, and the last poll failed (or the last good one is stale): nothing to wait for
		h.mu.Unlock()
		return protocol.PresenceSnapshot{}, unavailable(h.cfg.RetryAfter)
	}
	d.waiting++
	polled := d.polled
	h.mu.Unlock()
	t := time.NewTimer(h.cfg.FirstWait)
	defer t.Stop()
	select {
	case <-polled:
	case <-t.C:
	case <-ctx.Done():
	case <-w.Context().Done():
	}
	h.mu.Lock()
	defer h.mu.Unlock()
	d.waiting--
	d.wanted = h.now()
	if perr := h.refusedLocked(w); perr != nil {
		return protocol.PresenceSnapshot{}, perr
	}
	if ctx.Err() == nil && w.Context().Err() == nil {
		if snap, ok := h.activateLocked(d, w, tellStale, parties); ok {
			return snap, nil
		}
	}
	return protocol.PresenceSnapshot{}, unavailable(h.cfg.RetryAfter)
}

// refusedLocked is why w may not watch now: the gateway is stopping, or w's device was signed out. h.mu is held: a sign-out marks the
// session before its Drop takes h.mu, so a watch this lets through is ended by that Drop.
func (h *Hub) refusedLocked(w Watcher) *protocol.Error {
	switch {
	case h.closed:
		return unavailable(h.cfg.RetryAfter)
	case w.Revoked():
		return &protocol.Error{Code: protocol.ErrNotAllowed, Detail: "This device was signed out."}
	}
	return nil
}

// Unwatch is presence_unwatch: w's watch ends (none: nothing happens). It returns once that watch's sender has stopped, so nothing of the
// watch is sent after the ack (or ctx or w's session ended first).
func (h *Hub) Unwatch(ctx context.Context, w Watcher) {
	h.mu.Lock()
	wt := h.watchers[w]
	if wt != nil {
		h.removeLocked(wt)
	}
	h.mu.Unlock()
	if wt != nil {
		wt.stop(ctx)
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
			polled: make(chan struct{}), watchers: map[*watcher]bool{}}
		h.domains[name] = d
		h.wg.Add(1)
		go h.run(d)
	}
	d.wanted = h.now()
	return d
}

// activateLocked makes w a watcher of d and gives its snapshot, if d's last good poll is fresh (so d is not stale). h.mu is held.
func (h *Hub) activateLocked(d *domain, w Watcher, tellStale, parties bool) (protocol.PresenceSnapshot, bool) {
	if d.okAt.IsZero() || h.now().Sub(d.okAt) > h.cfg.Stale {
		return protocol.PresenceSnapshot{}, false
	}
	wt := &watcher{w: w, d: d, tellStale: tellStale, parties: parties, changes: map[string]protocol.PresenceState{}, wake: make(chan struct{}, 1),
		done: make(chan struct{}), stopped: make(chan struct{})}
	d.watchers[wt] = true
	h.watchers[w] = wt
	states := d.list()
	snap := protocol.PresenceSnapshot{States: states[:min(len(states), SnapshotMax)], Parked: forWatch(d.parked, parties)}
	if len(states) > SnapshotMax {
		wt.queue(states[SnapshotMax:], nil, false, nil)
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
	d.polls++
	close(d.polled) // a watch waiting on a cold domain is answered now, whether this poll succeeded or not
	d.polled = make(chan struct{})
	if err != nil {
		d.failures++
		d.unlogged++
		first, due := d.failures == 1, now.Sub(d.loggedAt) >= FailureLogEvery
		n := d.unlogged
		if first || due {
			d.unlogged, d.loggedAt = 0, now
		}
		// The last good poll is now older than a new watch may be served: the watchers' states are the last known (P6c).
		stale := !d.stale && !d.okAt.IsZero() && now.Sub(d.okAt) > h.cfg.Stale && h.ctx.Err() == nil
		d.stale = d.stale || stale
		targets := d.targets()
		h.mu.Unlock()
		switch {
		case h.ctx.Err() != nil: // stopping: not the agent's failure
		case first:
			h.log.Warn("presence: vox-agent's live failed", "event", "presence_poll_failed", "domain", d.name, "failures", n, "err", err)
		case due:
			h.log.Warn("presence: vox-agent's live is still failing", "event", "presence_poll_failed", "domain", d.name, "failures", n,
				"err", err)
		}
		if stale {
			h.log.Warn("presence: the states are out of date; watchers are told they are the last known", "event", "presence_stale",
				"domain", d.name, "watchers", len(targets), "last_ok_s", int(now.Sub(d.okAt)/time.Second))
			yes := true
			for _, wt := range targets {
				wt.queue(nil, nil, false, &yes)
			}
		}
		return
	}
	recovered, wasStale := d.failures, d.stale
	d.failures, d.unlogged, d.stale = 0, 0, false
	changes, dropped := d.apply(derive(live), now)
	parked, moved := d.park(live.Parked, now)
	d.okAt, h.okAt = now, now
	targets := d.targets()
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
	var current *bool // current again: told with this poll's changes, in one message
	if wasStale {
		current = new(bool)
	} else if len(changes) == 0 && !moved {
		return
	}
	for _, wt := range targets {
		wt.queue(changes, parked, moved, current)
	}
}

// targets is d's watchers now. h.mu is held.
func (d *domain) targets() []*watcher {
	out := make([]*watcher, 0, len(d.watchers))
	for wt := range d.watchers {
		out = append(out, wt)
	}
	return out
}

// apply takes one poll's observations: each extension whose state changed (a new one, one gone offline) is a change, since now; an
// extension seen for the first time ringing or on a call is so since its calls' start. New extensions are taken in extension order (never
// Go's map order), so a domain past MaxStates keeps the same ones every time: those it held already, then the lowest-numbered. It reports
// whether extensions were left out for MaxStates.
func (d *domain) apply(obs map[string]observed, now time.Time) ([]protocol.PresenceState, bool) {
	var changes []protocol.PresenceState
	dropped := false
	for _, ext := range slices.SortedFunc(maps.Keys(obs), byNumber) {
		o := obs[ext]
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
	from := map[string]protocol.Caller{}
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
			from[p.Slot] = protocol.Caller{Number: p.Number, Name: p.Name}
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
		list = append(list, protocol.ParkedCall{Slot: slot, Since: protocol.Timestamp(since[slot]), From: from[slot]})
	}
	moved := !slices.Equal(list, d.parked)
	d.parked = list
	return slices.Clone(list), moved
}

// forWatch is a copy of the parked list for a watch: with who is parked when the watch asked for it (parties), and without it for one that
// did not (an older app never sees a field it does not know).
func forWatch(list []protocol.ParkedCall, parties bool) []protocol.ParkedCall {
	out := slices.Clone(list)
	if !parties {
		for i := range out {
			out[i].From = protocol.Caller{}
		}
	}
	return out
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
	w         Watcher
	d         *domain
	tellStale bool          // the watch asked to be told when its states go out of date (presence_stale)
	parties   bool          // the watch asked for the other party of each parked call (parked_party)
	wake      chan struct{} // a change is waiting (capacity 1)
	done      chan struct{} // closed when the watch ends
	stopped   chan struct{} // closed when its sender has returned: nothing more of this watch is sent

	mu        sync.Mutex
	changes   map[string]protocol.PresenceState // the newest state of each extension not sent yet
	parked    []protocol.ParkedCall
	parkedSet bool
	stale     bool // the newest stale to tell (with staleSet); told is what the device was last told
	staleSet  bool
	told      bool
}

// queue merges changes (and the parked list, when withParked) into what wt has not sent yet, with whether its states are the last known
// (stale, when not nil: told only to a watch that asked for it), and wakes its sender. One call is one message, unless the sender takes the
// queue between two calls.
func (wt *watcher) queue(changes []protocol.PresenceState, parked []protocol.ParkedCall, withParked bool, stale *bool) {
	wt.mu.Lock()
	for _, c := range changes {
		wt.changes[c.Extension] = c
	}
	if withParked {
		wt.parked, wt.parkedSet = forWatch(parked, wt.parties), true
	}
	if stale != nil && wt.tellStale {
		wt.stale, wt.staleSet = *stale, true
	}
	wt.mu.Unlock()
	select {
	case wt.wake <- struct{}{}:
	default:
	}
}

// take is what wt has not sent yet, as messages of at most ChunkMax changes, the parked list and stale with the last; it empties the
// queue. A stale the device was told already is not told again (stale, then current again, before the sender woke: only the changes).
func (wt *watcher) take() []protocol.Presence {
	wt.mu.Lock()
	changes := make([]protocol.PresenceState, 0, len(wt.changes))
	for _, c := range wt.changes {
		changes = append(changes, c)
	}
	parked, withParked := wt.parked, wt.parkedSet
	var stale *bool
	if wt.staleSet && wt.stale != wt.told {
		v := wt.stale // a copy: the message is written after the lock is let go
		stale, wt.told = &v, v
	}
	wt.changes, wt.parked, wt.parkedSet, wt.staleSet = map[string]protocol.PresenceState{}, nil, false, false
	wt.mu.Unlock()
	slices.SortFunc(changes, func(a, b protocol.PresenceState) int { return byNumber(a.Extension, b.Extension) })
	var out []protocol.Presence
	for len(changes) > ChunkMax {
		out = append(out, protocol.Presence{Changes: changes[:ChunkMax]})
		changes = changes[ChunkMax:]
	}
	if len(changes) > 0 || withParked || stale != nil {
		last := protocol.Presence{Changes: changes, Stale: stale}
		if withParked {
			last.Parked = parked
		}
		out = append(out, last)
	}
	return out
}

// stop waits for wt's sender to return (its watch has ended): at most the message it is writing, which the session's write timeout bounds.
// It reports false when ctx or the session ended first.
func (wt *watcher) stop(ctx context.Context) bool {
	select {
	case <-wt.stopped:
		return true
	case <-ctx.Done():
	case <-wt.w.Context().Done():
	}
	return false
}

// send sends wt's changes until its watch ends. A session that is closing, signed out, or cannot be written to ends the watch.
func (h *Hub) send(wt *watcher) {
	defer close(wt.stopped)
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
