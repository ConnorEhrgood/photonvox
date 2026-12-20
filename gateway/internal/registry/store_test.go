package registry

import (
	"bytes"
	"crypto/rand"
	"encoding/json"
	"errors"
	"fmt"
	"io/fs"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"testing"
	"time"
)

const instance = "3f6b2c1e-8a94-4d57-b0e3-6c2d9f1a7e48" // the samples' instance

var (
	t0       = time.Date(2026, 12, 15, 14, 3, 11, 0, time.UTC)
	secret   = "photonvox gateway v1 TEST-ONLY secret, protects nothing"
	previous = "photonvox gateway v1 TEST-ONLY previous secret, protects nothing"
)

func newStore(t testing.TB) *Store {
	t.Helper()
	s, err := Load(Config{Dir: t.TempDir(), InstanceID: instance, Secrets: []string{secret, previous}, MaxSilence: 168 * time.Hour})
	if err != nil {
		t.Fatal(err)
	}
	return s
}

// putBody seals snapshot (any JSON value) for the domain and revision and makes the PUT body vox-api would send.
func putBody(t testing.TB, inst, domain string, revision int64, snapshot []byte, sealWith string) []byte {
	t.Helper()
	sealed, err := Seal(sealWith, inst, domain, revision, snapshot, rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	b, _ := json.Marshal(map[string]any{"instance_id": inst, "revision": revision, "sealed": sealed})
	return b
}

func deleteBody(inst string, revision int64) []byte {
	b, _ := json.Marshal(map[string]any{"instance_id": inst, "revision": revision})
	return b
}

// sample is samples/registry.1.json at another domain and revision.
func sample(t testing.TB, domain string, revision int64) []byte {
	t.Helper()
	var m map[string]any
	if err := json.Unmarshal(readFile(t, filepath.Join(gatewayDir, "samples", "registry.1.json")), &m); err != nil {
		t.Fatal(err)
	}
	m["domain"], m["revision"] = domain, revision
	b, _ := json.Marshal(m)
	return b
}

func put(t testing.TB, s *Store, domain string, revision int64) Answer {
	t.Helper()
	return s.Put(domain, putBody(t, instance, domain, revision, sample(t, domain, revision), secret))
}

const (
	ada     = "6a9e2f14-3b7c-4d18-a5e0-9c4b2d7f1e36" // u-ada's active device in registry.1.json
	cy      = "d4e8a2c6-0b9f-4e13-a7d5-2c6e8b0f4a19" // u-cy's (no credential)
	adaGone = "b1c7d3e9-5f2a-4b86-8e14-7a3d9c0f2b65" // u-ada's tombstone, until 2027-01-14
)

type semanticCase struct {
	Why  string `json:"why"`
	Held map[string]struct {
		Revision int64    `json:"revision"`
		Devices  []string `json:"devices"`
		Deleted  bool     `json:"deleted"`
	} `json:"held"`
	Request struct {
		Method     string          `json:"method"`
		Domain     string          `json:"domain"`
		InstanceID string          `json:"instance_id"`
		Revision   int64           `json:"revision"`
		Snapshot   json.RawMessage `json:"snapshot"`
	} `json:"request"`
	Status int              `json:"status"`
	Field  string           `json:"field"`
	Answer map[string]int64 `json:"answer"`
}

// TestEverySemanticCase runs contract/gateway/v1/semantic/: what the gateway holds, a request every schema accepts, and its answer.
func TestEverySemanticCase(t *testing.T) {
	for _, path := range files(t, "semantic") {
		t.Run(strings.TrimSuffix(filepath.Base(path), ".json"), func(t *testing.T) {
			var c semanticCase
			if err := json.Unmarshal(readFile(t, path), &c); err != nil {
				t.Fatal(err)
			}
			s := newStore(t)
			for name, h := range c.Held {
				d := &domain{revision: h.Revision}
				if !h.Deleted {
					d.snap = &Snapshot{}
					for _, id := range h.Devices {
						d.snap.Devices = append(d.snap.Devices, Device{ID: id, State: "active"})
					}
				}
				s.swap(name, d)
			}
			r := c.Request
			var a Answer
			if r.Method == "PUT" {
				var compactSnap bytes.Buffer
				json.Compact(&compactSnap, r.Snapshot)
				a = s.Put(r.Domain, putBody(t, r.InstanceID, r.Domain, r.Revision, compactSnap.Bytes(), secret))
			} else {
				a = s.Delete(r.Domain, deleteBody(r.InstanceID, r.Revision))
			}
			if a.Status != c.Status || a.Field != c.Field {
				t.Fatalf("%d %q (%s), the case says %d %q: %s", a.Status, a.Field, a.Error, c.Status, c.Field, c.Why)
			}
			if c.Answer != nil {
				want := c.Answer["revision"] + c.Answer["current"]
				if a.Revision != want {
					t.Fatalf("answered %d, want %v", a.Revision, c.Answer)
				}
			}
			if a.Changed != (a.Status == 200) {
				t.Fatalf("changed %v", a.Changed)
			}
		})
	}
}

func TestPutThenLookup(t *testing.T) {
	s := newStore(t)
	if a := put(t, s, "a1.vox.test", 100); a.Status != 200 || a.Revision != 100 || !a.Changed {
		t.Fatalf("%+v", a)
	}
	v, st := s.Lookup(ada, t0)
	if st != Active || v.Domain != "a1.vox.test" || v.Line.Extension != "201" || v.Line.Credential.Reveal() != "TESTONLYnotApassword0001" ||
		v.TenantID != "0c4d2a9e-7b36-4f8a-a1d5-3e9b7c6f2d40" || v.PhoneSystemID != "8d2e4f60-1b3c-4a75-9e8d-0f6a2b4c1d93" || v.Status != "active" ||
		v.Device.PublicKey == "" {
		t.Fatalf("ada: %v %+v", st, v)
	}
	if v, st := s.Lookup(cy, t0); st != Active || !v.Line.Credential.Empty() || v.Line.Ring != "app" {
		t.Fatalf("cy: %v %+v", st, v)
	}
	if v, st := s.Lookup(adaGone, t0); st != SignedOut || v.Line != (Line{}) || v.Device.User != "u-ada" {
		t.Fatalf("tombstone: %v %+v", st, v)
	}
	if _, st := s.Lookup(adaGone, time.Date(2027, 1, 14, 0, 0, 0, 0, time.UTC)); st != Unknown {
		t.Fatal("a tombstone past its until is unknown")
	}
	if _, st := s.Lookup("00000000-0000-4000-8000-000000000000", t0); st != Unknown {
		t.Fatal("an unknown device")
	}
	if d, devs, lines := s.Counts(); d != 1 || devs != 2 || lines != 2 {
		t.Fatalf("counts %d %d %d", d, devs, lines)
	}
	if r := s.Revisions(); len(r) != 1 || r["a1.vox.test"] != 100 {
		t.Fatalf("revisions %v", r)
	}
}

func TestATombstoneWithAnUnreadableUntilStaysATombstone(t *testing.T) {
	s := newStore(t)
	m := map[string]any{}
	json.Unmarshal(sample(t, "a1.vox.test", 7), &m)
	m["devices"].([]any)[2].(map[string]any)["until"] = "2027-13-40T00:00:00.000Z" // the schema's form, not a date
	b, _ := json.Marshal(m)
	if a := s.Put("a1.vox.test", putBody(t, instance, "a1.vox.test", 7, b, secret)); a.Status != 200 {
		t.Fatalf("%+v", a)
	}
	if _, st := s.Lookup(adaGone, t0.AddDate(10, 0, 0)); st != SignedOut {
		t.Fatal("a tombstone whose until cannot be read is kept")
	}
}

func TestTheRevisionRule(t *testing.T) {
	s := newStore(t)
	body := putBody(t, instance, "a1.vox.test", 50, sample(t, "a1.vox.test", 50), secret)
	if a := s.Put("a1.vox.test", body); a.Status != 200 {
		t.Fatalf("%+v", a)
	}
	if a := s.Put("a1.vox.test", body); a.Status != 200 || a.Revision != 50 || a.Changed {
		t.Fatalf("an equal revision with an identical body: %+v", a)
	}
	if a := put(t, s, "a1.vox.test", 50); a.Status != 409 || a.Revision != 50 || a.Field != "/revision" {
		t.Fatalf("an equal revision with another body (a new seal): %+v", a)
	}
	if a := put(t, s, "a1.vox.test", 49); a.Status != 409 || a.Revision != 50 {
		t.Fatalf("an older revision: %+v", a)
	}
	if a := s.Delete("a1.vox.test", deleteBody(instance, 50)); a.Status != 409 || a.Revision != 50 {
		t.Fatalf("a DELETE at the held revision: %+v", a)
	}
	if a := s.Delete("a1.vox.test", deleteBody(instance, 51)); a.Status != 200 || !a.Changed {
		t.Fatalf("a newer DELETE: %+v", a)
	}
	if _, st := s.Lookup(ada, t0); st != Unknown {
		t.Fatal("a deleted domain's devices are unknown")
	}
	if len(s.Revisions()) != 0 {
		t.Fatal("a deleted domain is not listed")
	}
	if a := s.Delete("a1.vox.test", deleteBody(instance, 51)); a.Status != 409 {
		t.Fatalf("the same DELETE again: %+v", a)
	}
	if a := put(t, s, "a1.vox.test", 51); a.Status != 409 || a.Revision != 51 {
		t.Fatalf("a PUT not newer than the DELETE: %+v", a)
	}
	if a := put(t, s, "a1.vox.test", 52); a.Status != 200 {
		t.Fatalf("a newer PUT brings it back: %+v", a)
	}
}

func TestRequestsThatAreRefusedBeforeTheSeal(t *testing.T) {
	s := newStore(t)
	for name, c := range map[string]struct {
		a      Answer
		status int
		field  string
	}{
		"a PUT to an upper-case domain":    {s.Put("A1.vox.test", nil), 400, "/domain"},
		"a DELETE of an upper-case domain": {s.Delete("A1.vox.test", nil), 400, "/domain"},
		"a PUT body that is not JSON":      {s.Put("a1.vox.test", []byte("{")), 400, ""},
		"a DELETE body with sealed":        {s.Delete("a1.vox.test", putBody(t, instance, "a1.vox.test", 1, []byte("{}"), secret)), 400, "/sealed"},
		"a DELETE of another instance":     {s.Delete("a1.vox.test", deleteBody("00000000-0000-4000-8000-000000000000", 9)), 403, "/instance_id"},
		"a seal under another secret": {s.Put("a1.vox.test", putBody(t, instance, "a1.vox.test", 1, sample(t, "a1.vox.test", 1),
			"photonvox gateway v1 TEST-ONLY other secret, protects nothing")), 400, "/sealed"},
		"a seal for another domain": {s.Put("a1.vox.test", putBody(t, instance, "b2.vox.test", 1, sample(t, "a1.vox.test", 1), secret)), 400,
			"/sealed"},
		"a sealed snapshot that is not one": {s.Put("a1.vox.test", putBody(t, instance, "a1.vox.test", 1, []byte(`{"schema":1}`), secret)),
			400, "/snapshot/schema"},
	} {
		if c.a.Status != c.status || c.a.Field != c.field || c.a.Changed || (c.status != 409 && c.a.Error == "") {
			t.Errorf("%s: %+v", name, c.a)
		}
	}
	if a := s.Put("a1.vox.test", putBody(t, instance, "a1.vox.test", 3, sample(t, "a1.vox.test", 3), previous)); a.Status != 200 {
		t.Fatalf("a seal under the previous secret (a rotation) opens: %+v", a)
	}
}

func TestRefusalSentencesNeverRepeatAMadeUpKey(t *testing.T) {
	for fe, want := range map[FieldError]string{
		{"/snapshot/devices/3/id", "is the same as an earlier one"}: "/snapshot/devices/3/id is the same as an earlier one",
		{"", "is not JSON"}:                                     "is not JSON",
		{"/Evil\u0000key", "is not a field here"}:               "a field is not a field here",
		{"/" + strings.Repeat("a", 120), "is not a field here"}: "a field is not a field here",
	} {
		if got := sentence(&fe); got != want {
			t.Errorf("%q: %q", fe.Field, got)
		}
	}
	m := snapshot(t)
	m["Password \t"] = "x"
	s := newStore(t)
	if a := s.Put("a1.vox.test", putBody(t, instance, "a1.vox.test", 1, compact(t, m), secret)); a.Error != "a field is not a field here" {
		t.Fatalf("%+v", a)
	}
}

// TestTheStateFileHoldsNoPlaintext: the envelope is kept exactly as received, 0600 in a 0700 directory, and nothing in the state
// directory holds a credential, a name or an extension. The envelope's keys are exactly instance_id, revision and sealed, and sealed is
// the ciphertext as sent; the canaries are looked for everywhere but inside it, since random base64url holds a short one like "201" by
// chance (about 1 run in 200 when the whole file was searched).
func TestTheStateFileHoldsNoPlaintext(t *testing.T) {
	dir := t.TempDir()
	s, err := Load(Config{Dir: dir, InstanceID: instance, Secrets: []string{secret}, MaxSilence: time.Hour})
	if err != nil {
		t.Fatal(err)
	}
	body := putBody(t, instance, "a1.vox.test", 9, sample(t, "a1.vox.test", 9), secret)
	if a := s.Put("a1.vox.test", body); a.Status != 200 {
		t.Fatalf("%+v", a)
	}
	if err := s.Contact(t0); err != nil {
		t.Fatal(err)
	}
	if got := readFile(t, filepath.Join(dir, "registry", "a1.vox.test.json")); !bytes.Equal(got, body) {
		t.Fatal("the file is not the envelope as received")
	}
	info, _ := os.Stat(filepath.Join(dir, "registry"))
	if info.Mode().Perm() != 0o700 {
		t.Fatalf("registry/ is %v", info.Mode().Perm())
	}
	filepath.WalkDir(dir, func(p string, d fs.DirEntry, err error) error {
		if d.IsDir() {
			return nil
		}
		info, _ := d.Info()
		if info.Mode().Perm() != 0o600 {
			t.Errorf("%s is %v", p, info.Mode().Perm())
		}
		content := readFile(t, p)
		if filepath.Ext(p) == ".json" {
			var env map[string]json.RawMessage
			if err := json.Unmarshal(content, &env); err != nil || len(env) != 3 || env["instance_id"] == nil || env["revision"] == nil {
				t.Fatalf("%s is not an envelope: %v", p, err)
			}
			var sealed string
			if err := json.Unmarshal(env["sealed"], &sealed); err != nil || !bytes.Contains(body, []byte(`"sealed":"`+sealed+`"`)) {
				t.Fatalf("%s: sealed is not the ciphertext as sent", p)
			}
			content = bytes.Replace(content, []byte(sealed), nil, 1)
		}
		for _, canary := range []string{"TESTONLYnotApassword0001", "Ada Park", "u-ada", "201", "photonvox-registry"} {
			if bytes.Contains(content, []byte(canary)) {
				t.Errorf("%s holds %q", p, canary)
			}
		}
		return nil
	})
}

func TestARestartServesFromDisk(t *testing.T) {
	dir := t.TempDir()
	cfg := Config{Dir: dir, InstanceID: instance, Secrets: []string{secret}, MaxSilence: time.Hour}
	s, _ := Load(cfg)
	put(t, s, "a1.vox.test", 10)
	put(t, s, "b2.vox.test", 11) // the same devices in another domain: refused
	m := map[string]any{}
	json.Unmarshal(sample(t, "b2.vox.test", 12), &m)
	m["devices"] = m["devices"].([]any)[1:2] // u-cy's device alone
	m["devices"].([]any)[0].(map[string]any)["id"] = "0e1f2a3b-4c5d-4e6f-8a9b-0c1d2e3f4a5b"
	m["lines"] = m["lines"].([]any)[1:]
	if a := s.Put("b2.vox.test", putBody(t, instance, "b2.vox.test", 12, compact(t, m), secret)); a.Status != 200 {
		t.Fatalf("%+v", a)
	}
	s.Delete("c3.vox.test", deleteBody(instance, 5))
	s.Contact(t0)
	os.WriteFile(filepath.Join(dir, "registry", "notes.txt"), []byte("x"), 0o600)
	os.WriteFile(filepath.Join(dir, "registry", "Upper.json"), []byte("x"), 0o600)

	again, err := Load(cfg)
	if err != nil {
		t.Fatal(err)
	}
	if !again.Ready() {
		t.Fatal("not ready after a clean restart")
	}
	if r := again.Revisions(); len(r) != 2 || r["a1.vox.test"] != 10 || r["b2.vox.test"] != 12 {
		t.Fatalf("revisions %v", r)
	}
	if v, st := again.Lookup(ada, t0); st != Active || v.Line.Credential.Reveal() != "TESTONLYnotApassword0001" {
		t.Fatal("ada after a restart")
	}
	if a := again.Put("c3.vox.test", putBody(t, instance, "c3.vox.test", 5, sample(t, "c3.vox.test", 5), secret)); a.Status != 409 {
		t.Fatalf("a DELETE's revision is kept across a restart: %+v", a)
	}
	if !again.LastContact().Equal(t0) || again.Stale(t0.Add(time.Hour)) || !again.Stale(t0.Add(time.Hour+time.Millisecond)) {
		t.Fatalf("the last contact is kept across a restart: %v", again.LastContact())
	}
}

func TestFilesThatDoNotOpenAtStart(t *testing.T) {
	dir := t.TempDir()
	reg := filepath.Join(dir, "registry")
	os.MkdirAll(reg, 0o755)
	write := func(name string, b []byte) { os.WriteFile(filepath.Join(reg, name), b, 0o600) }
	write("garbage.vox.test.json", []byte("not json"))
	write("rotated.vox.test.json", putBody(t, instance, "rotated.vox.test", 40, sample(t, "rotated.vox.test", 40),
		"a secret no longer configured, long enough"))
	write("foreign.vox.test.json", putBody(t, "00000000-0000-4000-8000-000000000000", "foreign.vox.test", 3,
		sample(t, "foreign.vox.test", 3), secret))
	write("foreigndelete.vox.test.json", deleteBody("00000000-0000-4000-8000-000000000000", 3))
	write("a1.vox.test.json", putBody(t, instance, "a1.vox.test", 8, sample(t, "a1.vox.test", 8), secret))
	write("b2.vox.test.json", putBody(t, instance, "b2.vox.test", 9, sample(t, "b2.vox.test", 9), secret)) // a1's devices again
	os.Mkdir(filepath.Join(reg, "dir.vox.test.json"), 0o700)

	s, err := Load(Config{Dir: dir, InstanceID: instance, Secrets: []string{secret}, MaxSilence: time.Hour})
	if err != nil {
		t.Fatal(err)
	}
	if info, _ := os.Stat(reg); info.Mode().Perm() != 0o700 {
		t.Fatal("registry/ is made 0700")
	}
	if s.Ready() {
		t.Fatal("ready with files that did not open")
	}
	if r := s.Revisions(); len(r) != 1 || r["a1.vox.test"] != 8 {
		t.Fatalf("only a1 is held: %v", r)
	}
	if !s.Stale(t0) || !s.LastContact().IsZero() {
		t.Fatal("no admin contact yet: stale")
	}
	// The seal that no longer opens kept its revision: an older or equal push is refused, a newer one replaces it.
	if a := put(t, s, "rotated.vox.test", 40); a.Status != 409 || a.Revision != 40 {
		t.Fatalf("%+v", a)
	}
	empty := func(name string, rev int64) []byte {
		m := map[string]any{}
		json.Unmarshal(sample(t, name, rev), &m)
		m["devices"], m["lines"] = []any{}, []any{}
		return putBody(t, instance, name, rev, compact(t, m), secret)
	}
	// A directory where the file should be cannot be replaced by a push: it stays broken until someone removes it.
	if a := s.Put("dir.vox.test", empty("dir.vox.test", 41)); a.Status != 500 {
		t.Fatalf("%+v", a)
	}
	os.Remove(filepath.Join(reg, "dir.vox.test.json"))
	for _, name := range []string{"rotated.vox.test", "garbage.vox.test", "foreign.vox.test", "foreigndelete.vox.test", "dir.vox.test",
		"b2.vox.test"} {
		if s.Ready() {
			t.Fatalf("ready before %s was replaced", name)
		}
		if a := s.Put(name, empty(name, 41)); a.Status != 200 {
			t.Fatalf("%s: %+v", name, a)
		}
	}
	if !s.Ready() {
		t.Fatal("ready once every broken domain was pushed")
	}
}

func TestLoadFailsWhenTheStateDirectoryCannotBeUsed(t *testing.T) {
	f := filepath.Join(t.TempDir(), "a-file")
	os.WriteFile(f, nil, 0o600)
	if _, err := Load(Config{Dir: f}); err == nil {
		t.Fatal("loaded under a file")
	}
}

// faultFS fails the step named by fail.
type faultFS struct {
	fail  string
	steps *[]string
}

type faultFile struct{ fs faultFS }

func (f faultFS) step(name string) error {
	*f.steps = append(*f.steps, name)
	if f.fail == name {
		return errors.New(name + " failed")
	}
	return nil
}

func (f faultFS) OpenFile(name string, flag int, perm os.FileMode) (file, error) {
	what := "open"
	if flag == os.O_RDONLY {
		what = "open dir"
	}
	if err := f.step(what); err != nil {
		return nil, err
	}
	return faultFile{f}, nil
}

func (f faultFS) Rename(string, string) error   { return f.step("rename") }
func (f faultFile) Write(b []byte) (int, error) { return len(b), f.fs.step("write") }
func (f faultFile) Sync() error                 { return f.fs.step("sync") }
func (f faultFile) Close() error                { return f.fs.step("close") }

func TestWriteDurableStopsAtTheFirstFailure(t *testing.T) {
	for fail, want := range map[string]string{
		"":         "open write sync close rename open dir sync close",
		"open":     "open",
		"write":    "open write close",
		"sync":     "open write sync close",
		"close":    "open write sync close",
		"rename":   "open write sync close rename",
		"open dir": "open write sync close rename open dir",
	} {
		var steps []string
		err := writeDurable(faultFS{fail, &steps}, "/x/a1.vox.test.json", []byte("{}"))
		if (err != nil) != (fail != "" && fail != "open dir") || strings.Join(steps, " ") != want {
			t.Errorf("failing %q: %v after %v", fail, err, steps)
		}
	}
	if err := writeDurable(osFS{}, filepath.Join(t.TempDir(), "missing", "x.json"), nil); err == nil {
		t.Fatal("wrote into a missing directory")
	}
}

func TestAWriteThatFailsChangesNothing(t *testing.T) {
	s := newStore(t)
	put(t, s, "a1.vox.test", 1)
	s.write = func(string, []byte) error { return errors.New("disk full") }
	if a := put(t, s, "a1.vox.test", 2); a.Status != 500 || a.Error == "" || a.Changed {
		t.Fatalf("%+v", a)
	}
	if a := s.Delete("a1.vox.test", deleteBody(instance, 3)); a.Status != 500 {
		t.Fatalf("%+v", a)
	}
	if r := s.Revisions(); r["a1.vox.test"] != 1 {
		t.Fatalf("revisions %v", r)
	}
	if _, st := s.Lookup(ada, t0); st != Active {
		t.Fatal("the old snapshot is still served")
	}
	if err := s.Contact(t0); err == nil || s.LastContact() != t0 {
		t.Fatalf("the contact is recorded in memory, and the failed write reported: %v", err)
	}
	if !s.saved.IsZero() {
		t.Fatal("a failed write is retried at the next contact")
	}
}

func TestTheLastContactIsWrittenAtMostOnceAMinute(t *testing.T) {
	s := newStore(t)
	var writes []string
	s.write = func(p string, b []byte) error { writes = append(writes, string(b)); return nil }
	for _, d := range []time.Duration{0, 10 * time.Second, 59 * time.Second, time.Minute, 90 * time.Second, 2 * time.Minute} {
		if err := s.Contact(t0.Add(d)); err != nil {
			t.Fatal(err)
		}
	}
	if fmt.Sprint(writes) != "[2026-12-15T14:03:11.000Z 2026-12-15T14:04:11.000Z 2026-12-15T14:05:11.000Z]" {
		t.Fatalf("writes %v", writes)
	}
	if s.Stale(t0.Add(2*time.Minute)) || !s.LastContact().Equal(t0.Add(2*time.Minute)) {
		t.Fatal("the latest contact counts")
	}
}

func TestLookupsWhilePushesSwapTheIndex(t *testing.T) {
	s := newStore(t)
	put(t, s, "a1.vox.test", 1)
	var wg sync.WaitGroup
	stop := make(chan struct{})
	for range 4 {
		wg.Go(func() {
			for {
				select {
				case <-stop:
					return
				default:
					if _, st := s.Lookup(ada, t0); st != Active {
						t.Error("ada vanished during a push")
						return
					}
					s.Counts()
					s.Revisions()
					s.Ready()
				}
			}
		})
	}
	for r := int64(2); r < 20; r++ {
		if a := put(t, s, "a1.vox.test", r); a.Status != 200 {
			t.Fatalf("%+v", a)
		}
	}
	close(stop)
	wg.Wait()
}

// FuzzOpenRegistry: a PUT body, and a snapshot sealed for the gateway, never panic the store; whatever it accepts holds to the rules
// across fields, and stays as received on disk.
func FuzzOpenRegistry(f *testing.F) {
	f.Add(readFile(f, filepath.Join(gatewayDir, "samples", "envelope.1.json")), readFile(f, filepath.Join(gatewayDir, "samples", "registry.1.json")))
	for _, name := range []string{"registry.2.json", "envelope.delete_body.1.json"} {
		f.Add([]byte("{}"), readFile(f, filepath.Join(gatewayDir, "samples", name)))
	}
	paths, _ := filepath.Glob(filepath.Join(gatewayDir, "invalid", "registry.*.json"))
	for _, p := range paths {
		var tc struct{ Document json.RawMessage }
		json.Unmarshal(readFile(f, p), &tc)
		f.Add([]byte(`{"instance_id":"`+instance+`","revision":1,"sealed":"`+strings.Repeat("A", 40)+`"}`), []byte(tc.Document))
	}
	f.Fuzz(func(t *testing.T, body, plaintext []byte) {
		s := newStore(t)
		var disk [][]byte
		s.write = func(_ string, b []byte) error { disk = append(disk, b); return nil }
		s.Put("a1.vox.test", body) // whatever it is, it must not panic
		s.Delete("a1.vox.test", body)
		a := s.Put("b2.vox.test", putBody(t, instance, "b2.vox.test", MaxRevision, plaintext, secret))
		if a.Status != 200 {
			if a.Status != 400 && a.Status != 409 {
				t.Fatalf("status %d", a.Status)
			}
			return
		}
		if !bytes.Equal(disk[len(disk)-1][:15], []byte(`{"instance_id":`)) {
			t.Fatal("not the envelope on disk")
		}
		snap, err := DecodeSnapshot(plaintext)
		if err != nil {
			t.Fatalf("accepted a snapshot its reader refuses: %v", err)
		}
		lines := map[string]bool{}
		for _, l := range snap.Lines {
			lines[l.User] = true
		}
		for _, d := range snap.Devices {
			v, st := s.Lookup(d.ID, t0)
			if d.State == "active" && (st != Active || !lines[d.User] || v.Line.User != d.User) {
				t.Fatalf("active device %s: %v %+v", d.ID, st, v)
			}
		}
	})
}

// domainOf makes a valid domain of exactly n characters (63-character labels, then .test).
func domainOf(n int) string {
	var labels []string
	for left := n - len(".test"); left > 0; {
		k := min(63, left)
		if left-k == 1 { // no room for a label after the dot: make this one shorter
			k--
		}
		labels = append(labels, strings.Repeat("a", k))
		left -= k + 1
	}
	return strings.Join(labels, ".") + ".test"
}

// TestADomainTooLongToKeepOnDiskIsRefused: the contract allows 253 characters, but "<domain>.json.tmp" must fit a 255-byte file name, so
// the store keeps domains up to 246 characters and refuses a longer one with 400 at /domain, not 500 on every push.
func TestADomainTooLongToKeepOnDiskIsRefused(t *testing.T) {
	dir := t.TempDir()
	cfg := Config{Dir: dir, InstanceID: instance, Secrets: []string{secret}, MaxSilence: time.Hour}
	s, _ := Load(cfg)
	longest := domainOf(MaxStoredDomain)
	if len(longest) != 246 || !ValidDomain(longest) {
		t.Fatalf("%d", len(longest))
	}
	if a := put(t, s, longest, 3); a.Status != 200 {
		t.Fatalf("246 characters: %+v", a)
	}
	if again, _ := Load(cfg); again.Revisions()[longest] != 3 {
		t.Fatal("not kept across a restart")
	}
	for _, n := range []int{MaxStoredDomain + 1, 253} {
		d := domainOf(n)
		if len(d) != n || !ValidDomain(d) {
			t.Fatalf("%d", len(d))
		}
		for what, a := range map[string]Answer{"PUT": put(t, s, d, 4), "DELETE": s.Delete(d, deleteBody(instance, 4))} {
			if a.Status != 400 || a.Field != "/domain" || a.Error != "/domain is longer than the 246 characters this gateway can keep on disk" {
				t.Errorf("%s at %d characters: %+v", what, n, a)
			}
		}
	}
}

// The devices the registry wakes by push (A3): listed across domains with their line, active ones only, in id order; and Lookup carries the token.
func TestPushDevicesAreTheActiveOnesWokenByPush(t *testing.T) {
	s := newStore(t)
	if got := s.PushDevices(); len(got) != 0 {
		t.Fatalf("an empty store: %+v", got)
	}
	var m map[string]any
	if err := json.Unmarshal(readFile(t, filepath.Join(gatewayDir, "samples", "registry.3.json")), &m); err != nil {
		t.Fatal(err)
	}
	other := func(domain string, revision int64, id string) {
		var c map[string]any
		json.Unmarshal(readFile(t, filepath.Join(gatewayDir, "samples", "registry.3.json")), &c)
		c["domain"], c["revision"] = domain, revision
		devs := c["devices"].([]any)
		for _, d := range devs { // the ids are another domain's: renumber them so none is held twice
			dm := d.(map[string]any)
			dm["id"] = strings.Replace(dm["id"].(string), dm["id"].(string)[:8], id, 1)
		}
		b, _ := json.Marshal(c)
		if a := s.Put(domain, putBody(t, instance, domain, revision, b, secret)); a.Status != 200 {
			t.Fatalf("%+v", a)
		}
	}
	m["domain"], m["revision"] = "a1.vox.test", float64(100)
	b, _ := json.Marshal(m)
	if a := s.Put("a1.vox.test", putBody(t, instance, "a1.vox.test", 100, b, secret)); a.Status != 200 {
		t.Fatalf("%+v", a)
	}
	got := s.PushDevices()
	if len(got) != 1 || got[0].Device.ID != ada || got[0].Domain != "a1.vox.test" || got[0].Line.User != "u-ada" || got[0].Line.Extension != "201" ||
		got[0].Device.Push.Kind != "fcm" || got[0].Device.Push.Token.Reveal() != goodToken || got[0].TenantID == "" || got[0].Status != "active" {
		t.Fatalf("%+v", got)
	}
	if v, st := s.Lookup(ada, t0); st != Active || v.Device.Wake != "fcm" || v.Device.Push.Token.Reveal() != goodToken {
		t.Fatalf("%v %+v", st, v)
	}
	if _, st := s.Lookup(cy, t0); st != Active {
		t.Fatal("cy")
	}
	other("b1.vox.test", 200, "11111111")
	if got := s.PushDevices(); len(got) != 2 || got[0].Device.ID > got[1].Device.ID {
		t.Fatalf("two domains, sorted by id: %+v", got)
	}
	// A DELETE drops a domain's devices from the list.
	if a := s.Delete("b1.vox.test", deleteBody(instance, 300)); a.Status != 200 {
		t.Fatalf("%+v", a)
	}
	if got := s.PushDevices(); len(got) != 1 {
		t.Fatalf("%+v", got)
	}
}
