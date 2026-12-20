package status

import (
	"context"
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/santhosh-tekuri/jsonschema/v6"
)

var t0 = time.Date(2026, 12, 15, 14, 3, 11, 402_000_000, time.UTC)

// Validate checks a status (or health) document against contract/gateway/v1/status.schema.json; other packages' tests use the same file.
func validate(t *testing.T, doc any, def string) {
	t.Helper()
	const id = "https://vox.photonind.com/contract/gateway/v1/status.schema.json"
	f, err := os.Open(filepath.Join("..", "..", "..", "contract", "gateway", "v1", "status.schema.json"))
	if err != nil {
		t.Fatal(err)
	}
	defer f.Close()
	schema, _ := jsonschema.UnmarshalJSON(f)
	c := jsonschema.NewCompiler()
	c.DefaultDraft(jsonschema.Draft2020)
	c.AddResource(id, schema)
	loc := id
	if def != "" {
		loc += "#/$defs/" + def
	}
	s, err := c.Compile(loc)
	if err != nil {
		t.Fatal(err)
	}
	b, _ := json.Marshal(doc)
	inst, _ := jsonschema.UnmarshalJSON(strings.NewReader(string(b)))
	if err := s.Validate(inst); err != nil {
		t.Fatalf("%s: %v", b, err)
	}
}

func sample() Status {
	return Status{Version: "dev", StartedAt: t0.Format(TimeLayout), InstanceID: "3f6b2c1e-8a94-4d57-b0e3-6c2d9f1a7e48",
		Registry: Registry{Domains: 1, Devices: 2, Lines: 2, Stale: true, LastAdminContact: Time(time.Time{})},
		FS:       FS{Since: t0.Format(TimeLayout)}, TLS: TLS{NotAfter: t0.Format(TimeLayout)}, Presence: Presence{LastPollOK: Time(t0)}, Push: Push{Enabled: true, Sent: 12, Claimed: 9}}
}

func TestTheDocumentsAreTheSchemas(t *testing.T) {
	s := sample()
	validate(t, s, "")
	s.Registry.LastAdminContact = Time(t0)
	validate(t, s, "")
	for _, st := range []string{"up", "ready", "not_ready"} {
		validate(t, Health{Status: st, Version: "a1b2c3d"}, "health")
	}
	if *Time(t0) != "2026-12-15T14:03:11.402Z" || Time(time.Time{}) != nil {
		t.Fatal("Time")
	}
}

func TestAWindowCountsTheLastFiveMinutes(t *testing.T) {
	var w Window
	for i := range 3 {
		w.Add(t0.Add(time.Duration(i) * time.Second))
	}
	w.Add(t0.Add(2 * time.Minute))
	if n := w.Count(t0); n != 3 {
		t.Fatalf("now: %d", n)
	}
	if n := w.Count(t0.Add(4 * time.Minute)); n != 4 {
		t.Fatalf("4 minutes on: %d", n)
	}
	if n := w.Count(t0.Add(5 * time.Minute)); n != 1 {
		t.Fatalf("5 minutes on, the first minute has left: %d", n)
	}
	w.Add(t0.Add(5 * time.Minute)) // reuses the first minute's bucket
	if n := w.Count(t0.Add(5 * time.Minute)); n != 2 {
		t.Fatalf("a reused bucket starts again: %d", n)
	}
	if n := w.Count(t0.Add(time.Hour)); n != 0 {
		t.Fatalf("an hour on: %d", n)
	}
	var c Counters
	c.AuthFailures.Add(t0)
	c.BlockedIPs.Add(t0)
	c.BlockedIPs.Add(t0)
	if got := c.Security(t0); got != (Security{AuthFailures: 1, BlockedIPs: 2}) {
		t.Fatalf("%+v", got)
	}
}

func TestTheHeartbeatFile(t *testing.T) {
	dir := t.TempDir()
	path := filepath.Join(dir, "status.json")
	ctx, cancel := context.WithCancel(context.Background())
	var mu sync.Mutex
	calls, errs := 0, 0
	done := make(chan struct{})
	go func() {
		Heartbeat(ctx, path, 5*time.Millisecond, func() Status {
			mu.Lock()
			defer mu.Unlock()
			calls++
			s := sample()
			s.Calls.Active = calls
			return s
		}, func(error) { errs++ })
		close(done)
	}()
	for {
		mu.Lock()
		n := calls
		mu.Unlock()
		if n >= 3 {
			break
		}
		time.Sleep(time.Millisecond)
	}
	cancel()
	<-done
	var got Status
	b, _ := os.ReadFile(path)
	if err := json.Unmarshal(b, &got); err != nil || got.Calls.Active < 2 || errs != 0 {
		t.Fatalf("%s %v %d", b, err, errs)
	}
	if info, _ := os.Stat(path); info.Mode().Perm() != 0o644 {
		t.Fatalf("mode %v", info.Mode().Perm())
	}
	// A directory that is not there: every write fails and is reported.
	ctx, cancel = context.WithCancel(context.Background())
	reported := make(chan error, 1)
	go Heartbeat(ctx, filepath.Join(dir, "missing", "status.json"), time.Hour, sample, func(err error) { reported <- err; cancel() })
	if err := <-reported; err == nil {
		t.Fatal("no failure reported")
	}
}
