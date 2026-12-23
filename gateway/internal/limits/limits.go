// Package limits holds vox-gateway's limits, all in memory in one process (docs/A1-PLAN.md §10.4, §10.7): token buckets per key, caps
// on things held open (with a listener that caps connections before their upgrade, listener.go), failed-connect blocks, and the emergency
// classification that lets a 911 call past every call limit.
//
// The package is gated at 100% of statements (gateway/scripts/cover-gate.sh): each rule is a table row in limits_test.go.
package limits

import (
	"net/netip"
	"sync"
	"time"
)

// Bucket is one token bucket: Burst tokens at most, refilled at Rate tokens a second. It is not safe for concurrent use on its own
// (Buckets and its callers hold a lock).
type Bucket struct {
	tokens float64
	last   time.Time
}

// Rate is how a bucket fills: at most Burst tokens, Per second.
type Rate struct {
	Burst float64
	Per   float64 // tokens added each second
}

// Every is n events in any period of d: a bucket of n that refills n every d.
func Every(n int, d time.Duration) Rate {
	return Rate{Burst: float64(n), Per: float64(n) / d.Seconds()}
}

// PerSecond is r events a second with bursts of up to burst.
func PerSecond(r float64, burst int) Rate { return Rate{Burst: float64(burst), Per: r} }

// fill brings b up to now. A new bucket (zero time) starts full.
func (r Rate) fill(b *Bucket, now time.Time) {
	if b.last.IsZero() {
		b.tokens = r.Burst
	} else if dt := now.Sub(b.last).Seconds(); dt > 0 {
		b.tokens = min(r.Burst, b.tokens+dt*r.Per)
	}
	b.last = now
}

// Take spends one token from b if it holds one.
func (r Rate) Take(b *Bucket, now time.Time) bool {
	r.fill(b, now)
	if b.tokens < 1 {
		return false
	}
	b.tokens--
	return true
}

// has says whether b holds a token now, without spending it.
func (r Rate) has(b *Bucket, now time.Time) bool {
	r.fill(b, now)
	return b.tokens >= 1
}

// full says whether b has refilled completely, so forgetting it changes nothing.
func (r Rate) full(b *Bucket, now time.Time) bool {
	r.fill(b, now)
	return b.tokens >= r.Burst
}

// Buckets is a bucket per key (an IP, a device, an extension). Full buckets are forgotten by Prune, so memory follows recent activity.
type Buckets struct {
	mu   sync.Mutex
	rate Rate
	m    map[string]*Bucket
}

// NewBuckets makes an empty set of buckets that fill at r.
func NewBuckets(r Rate) *Buckets { return &Buckets{rate: r, m: map[string]*Bucket{}} }

// Allow spends one of key's tokens if it has one.
func (b *Buckets) Allow(key string, now time.Time) bool {
	b.mu.Lock()
	defer b.mu.Unlock()
	return b.rate.Take(b.get(key), now)
}

func (b *Buckets) get(key string) *Bucket {
	k, ok := b.m[key]
	if !ok {
		k = &Bucket{}
		b.m[key] = k
	}
	return k
}

// has says whether key could spend a token now.
func (b *Buckets) has(key string, now time.Time) bool {
	b.mu.Lock()
	defer b.mu.Unlock()
	return b.rate.has(b.get(key), now)
}

// Prune forgets every bucket that has refilled completely.
func (b *Buckets) Prune(now time.Time) {
	b.mu.Lock()
	defer b.mu.Unlock()
	for k, v := range b.m {
		if b.rate.full(v, now) {
			delete(b.m, k)
		}
	}
}

// Len is the number of keys remembered.
func (b *Buckets) Len() int {
	b.mu.Lock()
	defer b.mu.Unlock()
	return len(b.m)
}

// Counter counts things held open per key (sockets per IP) under a cap. A key at zero is forgotten.
type Counter struct {
	mu  sync.Mutex
	max int
	m   map[string]int
	sum int
}

// NewCounter makes a counter that allows at most max per key.
func NewCounter(max int) *Counter { return &Counter{max: max, m: map[string]int{}} }

// Acquire takes one for key unless key already holds max.
func (c *Counter) Acquire(key string) bool { return c.AcquireWithin(key, -1) }

// AcquireWithin takes one for key unless key already holds max or, when total is not negative, every key together holds total.
func (c *Counter) AcquireWithin(key string, total int) bool { return c.acquire(key, c.max, total) }

// AcquireUpTo takes one for key unless key already holds max, a cap of this key's own in place of the counter's.
func (c *Counter) AcquireUpTo(key string, max int) bool { return c.acquire(key, max, -1) }

func (c *Counter) acquire(key string, max, total int) bool {
	c.mu.Lock()
	defer c.mu.Unlock()
	if c.m[key] >= max || (total >= 0 && c.sum >= total) {
		return false
	}
	c.m[key]++
	c.sum++
	return true
}

// Release gives one back. Releasing a key that holds none does nothing.
func (c *Counter) Release(key string) {
	c.mu.Lock()
	defer c.mu.Unlock()
	if c.m[key] == 0 {
		return
	}
	c.sum--
	if c.m[key]--; c.m[key] == 0 {
		delete(c.m, key)
	}
}

// Total is what every key holds together.
func (c *Counter) Total() int {
	c.mu.Lock()
	defer c.mu.Unlock()
	return c.sum
}

// Recent remembers a key for a while after it was last marked (an address a device proved itself from, a device that failed to).
type Recent struct {
	mu   sync.Mutex
	keep time.Duration
	m    map[string]time.Time
}

// NewRecent remembers each key for keep after its last mark.
func NewRecent(keep time.Duration) *Recent { return &Recent{keep: keep, m: map[string]time.Time{}} }

// Mark remembers key from now on, and says whether it was forgotten or never known before.
func (r *Recent) Mark(key string, now time.Time) bool {
	r.mu.Lock()
	defer r.mu.Unlock()
	fresh := !r.has(key, now)
	r.m[key] = now
	return fresh
}

// Has says whether key was marked within the time kept.
func (r *Recent) Has(key string, now time.Time) bool {
	r.mu.Lock()
	defer r.mu.Unlock()
	return r.has(key, now)
}

func (r *Recent) has(key string, now time.Time) bool {
	t, ok := r.m[key]
	return ok && now.Sub(t) < r.keep
}

// Prune forgets every key whose time is over.
func (r *Recent) Prune(now time.Time) {
	r.mu.Lock()
	defer r.mu.Unlock()
	for k := range r.m {
		if !r.has(k, now) {
			delete(r.m, k)
		}
	}
}

// Len is the number of keys remembered.
func (r *Recent) Len() int {
	r.mu.Lock()
	defer r.mu.Unlock()
	return len(r.m)
}

// Blocker blocks a key that fails too often: Failures in any period of Window, then refused for Block (§10.4: 10 failed connects in 15
// minutes, then 4429 for 15 minutes).
type Blocker struct {
	mu       sync.Mutex
	failures *Buckets
	block    time.Duration
	until    map[string]time.Time
}

// NewBlocker blocks a key for block after failures failures within window.
func NewBlocker(failures int, window, block time.Duration) *Blocker {
	return &Blocker{failures: NewBuckets(Every(failures, window)), block: block, until: map[string]time.Time{}}
}

// Blocked says whether key is blocked now; a block that has ended is forgotten.
func (b *Blocker) Blocked(key string, now time.Time) bool {
	b.mu.Lock()
	defer b.mu.Unlock()
	t, ok := b.until[key]
	if ok && !now.Before(t) {
		delete(b.until, key)
		return false
	}
	return ok
}

// Fail records one failure for key, and reports true when this failure starts a block.
func (b *Blocker) Fail(key string, now time.Time) bool {
	if b.failures.Allow(key, now) {
		return false
	}
	b.mu.Lock()
	defer b.mu.Unlock()
	if _, ok := b.until[key]; ok {
		return false
	}
	b.until[key] = now.Add(b.block)
	return true
}

// Prune forgets ended blocks and refilled failure counts.
func (b *Blocker) Prune(now time.Time) {
	b.failures.Prune(now)
	b.mu.Lock()
	defer b.mu.Unlock()
	for k, t := range b.until {
		if !now.Before(t) {
			delete(b.until, k)
		}
	}
}

// IPKey is the key a client address is limited by: an IPv4 address (or an IPv4-mapped IPv6 one) alone, an IPv6 address by its /64,
// because one IPv6 host usually holds a whole /64 (§10.4).
func IPKey(a netip.Addr) string {
	a = a.Unmap()
	if a.Is4() {
		return a.String()
	}
	p, _ := a.Prefix(64) // fails only for the zero Addr, which no connection has
	return p.String()
}
