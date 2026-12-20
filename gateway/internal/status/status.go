// Package status is vox-gateway's status (docs/A1-PLAN.md §10.8; contract/gateway/v1/status.schema.json): the document GET /v1/status
// answers and /run/vox-gateway/status.json repeats every 5 s, and the 5-minute security and TURN counters in it. Counters only: never a
// secret, a number, an address or a key.
package status

import (
	"context"
	"encoding/json"
	"os"
	"path/filepath"
	"sync"
	"time"
)

// TimeLayout is the contracts' time.
const TimeLayout = "2006-01-02T15:04:05.000Z"

// Status is GET /v1/status.
type Status struct {
	Version    string   `json:"version"`
	StartedAt  string   `json:"started_at"`
	InstanceID string   `json:"instance_id"`
	Draining   bool     `json:"draining"`
	Registry   Registry `json:"registry"`
	FS         FS       `json:"fs"`
	Sessions   int      `json:"sessions"`
	Calls      Calls    `json:"calls"`
	Security   Security `json:"security_5m"`
	TURN       TURN     `json:"turn"`
	TLS        TLS      `json:"tls"`
	Presence   Presence `json:"presence"`
	Push       Push     `json:"push"`
}

// Registry is the registry's counts and freshness.
type Registry struct {
	Domains          int     `json:"domains"`
	Devices          int     `json:"devices"` // active devices
	Lines            int     `json:"lines"`
	Stale            bool    `json:"stale"`
	LastAdminContact *string `json:"last_admin_contact"`
}

// FS is the link to FreeSWITCH's apps profile and its registrations (P6).
type FS struct {
	Connected     bool          `json:"connected"`
	Since         string        `json:"since"`
	Registrations Registrations `json:"registrations"`
}

// Registrations counts the devices' REGISTERs.
type Registrations struct {
	OK      int `json:"ok"`
	Failed  int `json:"failed"`
	Pending int `json:"pending"`
}

// Calls counts calls now and since the start.
type Calls struct {
	Active     int        `json:"active"`
	Setup      int        `json:"setup"`
	SinceStart CallTotals `json:"since_start"`
}

// CallTotals are the calls since the start, by how they ended.
type CallTotals struct {
	Answered int `json:"answered"`
	Failed   int `json:"failed"`
	Canceled int `json:"canceled"`
}

// Security is the last 5 minutes' refusals.
type Security struct {
	AuthFailures int `json:"auth_failures"` // connects closed 4401
	RateLimited  int `json:"rate_limited"`  // sockets closed 4429
	BlockedIPs   int `json:"blocked_ips"`   // addresses blocked for failed connects
}

// TURN counts credentials minted.
type TURN struct {
	Issued5m int `json:"issued_5m"`
}

// TLS is the public certificate's expiry.
type TLS struct {
	NotAfter string `json:"not_after"`
}

// Presence is P11's watchers and polls.
type Presence struct {
	Watchers   int     `json:"watchers"`
	LastPollOK *string `json:"last_poll_ok"`
}

// Push is the push path's counters since the start (A3): calls held for a device that was woken and handed to it when it connected
// (claimed) or ended with no session ever holding them (unclaimed), and the push service's own results. Counts only: never a token.
type Push struct {
	Enabled       bool `json:"enabled"` // a push credential is configured
	Sent          int  `json:"sent"`
	Canceled      int  `json:"canceled"`
	Failed        int  `json:"failed"`
	Retried       int  `json:"retried"`
	InvalidTokens int  `json:"invalid_tokens"`
	Claimed       int  `json:"claimed"`
	Unclaimed     int  `json:"unclaimed"`
}

// Health is GET /healthz and /readyz.
type Health struct {
	Status  string `json:"status"` // up, ready, not_ready
	Version string `json:"version"`
}

// Time formats t for the status, or nil when t is zero (never happened).
func Time(t time.Time) *string {
	if t.IsZero() {
		return nil
	}
	s := t.UTC().Format(TimeLayout)
	return &s
}

// Window counts events over the last 5 minutes, in one-minute buckets (the current minute and the four before it).
type Window struct {
	mu      sync.Mutex
	buckets [5]bucket
}

type bucket struct {
	minute int64
	n      int
}

// Add counts one event at now.
func (w *Window) Add(now time.Time) {
	m := now.Unix() / 60
	w.mu.Lock()
	defer w.mu.Unlock()
	b := &w.buckets[m%5]
	if b.minute != m {
		*b = bucket{minute: m}
	}
	b.n++
}

// Count is the events in the last 5 minutes at now.
func (w *Window) Count(now time.Time) int {
	m := now.Unix() / 60
	w.mu.Lock()
	defer w.mu.Unlock()
	n := 0
	for _, b := range w.buckets {
		if b.minute > m-5 && b.minute <= m {
			n += b.n
		}
	}
	return n
}

// Counters are the 5-minute counters the gateway keeps.
type Counters struct {
	AuthFailures Window
	RateLimited  Window
	BlockedIPs   Window
	TURNIssued   Window
}

// Security is the counters' security_5m at now.
func (c *Counters) Security(now time.Time) Security {
	return Security{AuthFailures: c.AuthFailures.Count(now), RateLimited: c.RateLimited.Count(now), BlockedIPs: c.BlockedIPs.Count(now)}
}

// Write replaces path with s (0644: it holds counters only), so a reader never sees half a file.
func Write(path string, s Status) error {
	b, _ := json.Marshal(s) // a Status always marshals
	tmp := filepath.Join(filepath.Dir(path), "."+filepath.Base(path)+".tmp")
	err := os.WriteFile(tmp, append(b, '\n'), 0o644)
	if err == nil {
		err = os.Rename(tmp, path)
	}
	return err
}

// Heartbeat writes get() to path every interval until ctx ends (install.sh --when-idle reads calls.active from it), reporting failures.
func Heartbeat(ctx context.Context, path string, every time.Duration, get func() Status, report func(error)) {
	t := time.NewTicker(every)
	defer t.Stop()
	for {
		if err := Write(path, get()); err != nil {
			report(err)
		}
		select {
		case <-ctx.Done():
			return
		case <-t.C:
		}
	}
}
