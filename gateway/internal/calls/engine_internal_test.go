package calls

import (
	"log/slog"
	"sync"
	"testing"
)

// logCall runs on SIP goroutines (an in-dialog BYE, a ring's end) without the engine's lock, while Attach changes the device record under
// it. It must read only what the call kept when it was made (review 2026-12-12: it read the record's organization, a race under -race
// that failed scenario 7 when a pickup's dial rewrote the record as FreeSWITCH's BYE was logged).
func TestLogCallReadsNothingTheLockGuards(t *testing.T) {
	e := &Engine{log: slog.New(slog.DiscardHandler), devices: map[string]*device{}}
	dev := &device{id: "6a9e2f14-3b7c-4d18-a5e0-9c4b2d7f1e36", org: "org-a", calls: map[string]*call{}}
	c := newCall("call-1", dev, "org-a", false)
	var wg sync.WaitGroup
	wg.Add(1)
	go func() {
		defer wg.Done()
		for range 2000 {
			e.mu.Lock()
			dev.domain, dev.user, dev.org, dev.platform = "a1.vox.test", "u-ada", "org-b", "browser" // what bind does
			e.mu.Unlock()
		}
	}()
	for range 2000 {
		e.logCall("a line", "event", c)
	}
	wg.Wait()
}
