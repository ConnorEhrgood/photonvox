package registry

import (
	"bytes"
	"fmt"
	"io/fs"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"sync"
	"time"
)

// TimeLayout is the contracts' time: RFC 3339 in UTC with milliseconds.
const TimeLayout = "2006-01-02T15:04:05.000Z"

// Config is what the store needs from the gateway's configuration.
type Config struct {
	Dir        string        // the gateway's STATE_DIRECTORY: the store keeps registry/ (0700) and last-contact in it
	InstanceID string        // VOX_GATEWAY_INSTANCE_ID
	Secrets    []string      // the secret, then the previous one during a rotation
	MaxSilence time.Duration // REGISTRY_MAX_SILENCE: no admin contact for longer makes the registry stale
}

// Store holds every domain's snapshot, in memory and on disk. Put and Delete are serialized; Lookup and the other readers never wait
// for a seal to open or a file to be written, only for the index to be swapped.
type Store struct {
	dir        string
	contactAt  string
	instance   string
	secrets    []string
	maxSilence time.Duration
	write      func(path string, data []byte) error // writeDurable on the real disk; tests put faults here

	putMu sync.Mutex // one Put or Delete at a time; held while reading what they change

	mu      sync.RWMutex
	domains map[string]*domain
	devices map[string]entry // device id → its domain and place in that domain's snapshot
	broken  map[string]bool  // domains whose file did not open at start: /readyz is 503 until a push replaces it

	contactMu sync.Mutex // one write of last-contact at a time
	contact   time.Time  // the last authenticated admin request
	saved     time.Time  // the time last-contact holds
}

// domain is what the gateway holds for one domain: a snapshot, a DELETE's kept revision (snap nil, body the DELETE body), or a file that
// did not open at start (snap and body nil; revision is its revision when that could be read, so no older push is taken).
type domain struct {
	revision int64
	body     []byte // the envelope or DELETE body exactly as received
	snap     *Snapshot
	lines    map[string]Line // by user
}

func (d *domain) rev() int64 {
	if d == nil {
		return 0
	}
	return d.revision
}

type entry struct {
	domain string
	i      int
}

// Load opens the store in c.Dir: it makes registry/ (0700), then loads every <domain>.json in it. A file that does not open (another
// instance's, a secret no longer configured, a rule broken) leaves its domain empty and the store not Ready until a push replaces it.
func Load(c Config) (*Store, error) {
	s := &Store{
		dir: filepath.Join(c.Dir, "registry"), contactAt: filepath.Join(c.Dir, "last-contact"), instance: c.InstanceID, secrets: c.Secrets,
		maxSilence: c.MaxSilence, write: func(p string, d []byte) error { return writeDurable(osFS{}, p, d) },
		domains: map[string]*domain{}, devices: map[string]entry{}, broken: map[string]bool{},
	}
	err := os.MkdirAll(s.dir, 0o700)
	if err == nil {
		err = os.Chmod(s.dir, 0o700)
	}
	var files []fs.DirEntry
	if err == nil {
		files, err = os.ReadDir(s.dir)
	}
	if err != nil {
		return nil, fmt.Errorf("registry: %w", err)
	}
	for _, f := range files {
		name, ok := strings.CutSuffix(f.Name(), ".json")
		if ok && ValidDomain(name) {
			body, err := os.ReadFile(filepath.Join(s.dir, f.Name()))
			s.load(name, body, err)
		}
	}
	b, _ := os.ReadFile(s.contactAt)
	if t, err := time.Parse(TimeLayout, string(b)); err == nil {
		s.contact, s.saved = t, t
	}
	return s, nil
}

func (s *Store) load(name string, body []byte, readErr error) {
	if readErr != nil {
		s.markBroken(name, 0)
		return
	}
	if env, err := DecodeEnvelope(body); err == nil && env.InstanceID == s.instance {
		snap, err := s.open(name, env)
		if err == nil && s.heldElsewhere(name, snap) < 0 {
			s.swap(name, &domain{revision: env.Revision, body: body, snap: snap})
			return
		}
		s.markBroken(name, env.Revision)
		return
	}
	if env, err := DecodeDelete(body); err == nil && env.InstanceID == s.instance {
		s.swap(name, &domain{revision: env.Revision, body: body})
		return
	}
	s.markBroken(name, 0)
}

func (s *Store) markBroken(name string, floor int64) {
	s.domains[name] = &domain{revision: floor}
	s.broken[name] = true
}

// Answer is what the admin API answers a PUT or DELETE.
type Answer struct {
	Status   int    // 200, 400, 403, 409 or 500
	Field    string // the JSON pointer into the request a refusal is for (/domain is the URL's)
	Error    string // one plain sentence for {"error"} (400, 403, 500)
	Revision int64  // 200: the revision now held ({revision}); 409: the current one ({current})
	Changed  bool   // the registry changed: open sessions in the domain must be checked again
}

func refused(status int, err error) Answer {
	fe := err.(*FieldError)
	return Answer{Status: status, Field: fe.Field, Error: sentence(fe)}
}

// sentence makes a refusal's {"error"}: the field and why, when the field's name is safe to repeat (it may be a key the request made
// up), else only why.
func sentence(fe *FieldError) string {
	for _, c := range fe.Field {
		if !(c >= 'a' && c <= 'z' || c >= '0' && c <= '9' || strings.ContainsRune("/_.-", c)) || len(fe.Field) > 120 {
			return "a field " + fe.Reason
		}
	}
	return strings.TrimPrefix(fe.Field+" "+fe.Reason, " ")
}

// MaxStoredDomain is the longest domain the store can keep: its file, "<domain>.json", is written as "<domain>.json.tmp" first, and a
// file name holds at most 255 bytes. The contract allows 253; vox-api's domain names are at most 200. A longer one is refused with 400.
const MaxStoredDomain = 255 - len(".json.tmp")

// storable refuses a domain that is not in the contract's form, or too long to be kept on disk (400 at /domain).
func storable(name string) error {
	switch {
	case !ValidDomain(name):
		return &FieldError{"/domain", "is not a lower-case FusionPBX domain"}
	case len(name) > MaxStoredDomain:
		return &FieldError{"/domain", "is longer than the 246 characters this gateway can keep on disk"}
	}
	return nil
}

// Put applies PUT /v1/registry/{name}, after the admin API has checked the signature and the size. In the README's order: the instance
// (403), the revision (409; an equal revision with an identical body is 200), the seal, the schema and the rules across fields (400). The
// envelope is written to disk as received before the index is swapped, so the gateway never serves what it could not keep (500).
func (s *Store) Put(name string, body []byte) Answer {
	if err := storable(name); err != nil {
		return refused(400, err)
	}
	env, err := DecodeEnvelope(body)
	if err != nil {
		return refused(400, err)
	}
	if env.InstanceID != s.instance {
		return Answer{Status: 403, Field: "/instance_id", Error: "the instance_id is not this gateway's"}
	}
	s.putMu.Lock()
	defer s.putMu.Unlock()
	d := s.domains[name]
	if cur := d.rev(); env.Revision <= cur { // cur >= 1 here, so d is not nil
		if env.Revision == cur && d.snap != nil && bytes.Equal(d.body, body) {
			return Answer{Status: 200, Revision: cur}
		}
		return Answer{Status: 409, Field: "/revision", Revision: cur}
	}
	snap, err := s.open(name, env)
	if err != nil {
		return refused(400, err)
	}
	if i := s.heldElsewhere(name, snap); i >= 0 {
		return refused(400, &FieldError{fmt.Sprintf("/snapshot/devices/%d/id", i), "is held by another domain on this gateway"})
	}
	if err := s.write(filepath.Join(s.dir, name+".json"), body); err != nil {
		return Answer{Status: 500, Error: "the registry could not be written to disk"}
	}
	s.swap(name, &domain{revision: env.Revision, body: body, snap: snap})
	return Answer{Status: 200, Revision: env.Revision, Changed: true}
}

// Delete applies DELETE /v1/registry/{name}: the domain is dropped (its devices are no longer known) and its revision kept, on disk like
// a snapshot, so no older PUT brings it back. A domain the gateway does not hold is dropped all the same.
func (s *Store) Delete(name string, body []byte) Answer {
	if err := storable(name); err != nil {
		return refused(400, err)
	}
	env, err := DecodeDelete(body)
	if err != nil {
		return refused(400, err)
	}
	if env.InstanceID != s.instance {
		return Answer{Status: 403, Field: "/instance_id", Error: "the instance_id is not this gateway's"}
	}
	s.putMu.Lock()
	defer s.putMu.Unlock()
	if cur := s.domains[name].rev(); env.Revision <= cur {
		return Answer{Status: 409, Field: "/revision", Revision: cur}
	}
	if err := s.write(filepath.Join(s.dir, name+".json"), body); err != nil {
		return Answer{Status: 500, Error: "the registry could not be written to disk"}
	}
	s.swap(name, &domain{revision: env.Revision, body: body})
	return Answer{Status: 200, Revision: env.Revision, Changed: true}
}

// open unseals a snapshot for name and applies the rules the request alone decides.
func (s *Store) open(name string, env Envelope) (*Snapshot, error) {
	pt, ok := Unseal(s.secrets, s.instance, name, env.Revision, env.Sealed)
	if !ok {
		return nil, &FieldError{"/sealed", "does not open with this gateway's secret"}
	}
	snap, err := DecodeSnapshot(pt)
	if err != nil {
		return nil, err
	}
	if err := snap.check(env, name); err != nil {
		return nil, err
	}
	return snap, nil
}

// heldElsewhere is the index of the first of snap's devices that another domain holds, or -1. Callers hold putMu (or are Load).
func (s *Store) heldElsewhere(name string, snap *Snapshot) int {
	for i, d := range snap.Devices {
		if e, ok := s.devices[d.ID]; ok && e.domain != name {
			return i
		}
	}
	return -1
}

// swap puts d in place of what name held, and reindexes its devices.
func (s *Store) swap(name string, d *domain) {
	if d.snap != nil {
		d.lines = make(map[string]Line, len(d.snap.Lines))
		for _, l := range d.snap.Lines {
			d.lines[l.User] = l
		}
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	if old := s.domains[name]; old != nil && old.snap != nil {
		for _, dev := range old.snap.Devices {
			delete(s.devices, dev.ID)
		}
	}
	if d.snap != nil {
		for i, dev := range d.snap.Devices {
			s.devices[dev.ID] = entry{name, i}
		}
	}
	s.domains[name] = d
	delete(s.broken, name)
}

// State is what the registry says of a device.
type State int

const (
	Unknown   State = iota // not in the registry (or a tombstone past its until): close 4401
	Active                 // may connect and call
	SignedOut              // a tombstone: a valid signature by its key gets signed_out and close 4410
)

// View is a device as the registry holds it, with its domain's facts and (for an active device) its line.
type View struct {
	Domain        string
	TenantID      string
	PhoneSystemID string
	Status        string // the organization: active or suspended (its devices keep calling either way)
	Device        Device
	Line          Line // zero for a tombstone
}

// Lookup finds a device. Sessions call it on every request, so a revocation applies to open sessions at once.
func (s *Store) Lookup(id string, now time.Time) (View, State) {
	s.mu.RLock()
	defer s.mu.RUnlock()
	e, ok := s.devices[id]
	if !ok {
		return View{}, Unknown
	}
	d := s.domains[e.domain]
	dev := d.snap.Devices[e.i]
	v := View{Domain: e.domain, TenantID: d.snap.TenantID, PhoneSystemID: d.snap.PhoneSystemID, Status: d.snap.Status, Device: dev}
	if dev.State == "active" {
		v.Line = d.lines[dev.User]
		return v, Active
	}
	if until, err := time.Parse(TimeLayout, dev.Until); err == nil && !now.Before(until) {
		return View{}, Unknown
	}
	return v, SignedOut
}

// PushDevices is every active device the registry wakes by push (wake fcm), across domains, with its line. The call engine keeps each
// registered with FreeSWITCH while it has no session, so a call for it can be held while the app is woken. Sorted by device id.
func (s *Store) PushDevices() []View {
	s.mu.RLock()
	defer s.mu.RUnlock()
	var out []View
	for name, d := range s.domains {
		if d.snap == nil {
			continue
		}
		for _, dev := range d.snap.Devices {
			if dev.State == "active" && dev.Wake == "fcm" {
				out = append(out, View{Domain: name, TenantID: d.snap.TenantID, PhoneSystemID: d.snap.PhoneSystemID, Status: d.snap.Status, Device: dev,
					Line: d.lines[dev.User]})
			}
		}
	}
	slices.SortFunc(out, func(a, b View) int { return strings.Compare(a.Device.ID, b.Device.ID) })
	return out
}

// Revisions is every domain held, with its revision (GET /v1/registry). A dropped domain and one whose file did not open are left out.
func (s *Store) Revisions() map[string]int64 {
	s.mu.RLock()
	defer s.mu.RUnlock()
	out := map[string]int64{}
	for name, d := range s.domains {
		if d.snap != nil {
			out[name] = d.revision
		}
	}
	return out
}

// Counts are the status's registry counts: domains held, active devices, lines.
func (s *Store) Counts() (domains, devices, lines int) {
	s.mu.RLock()
	defer s.mu.RUnlock()
	for _, d := range s.domains {
		if d.snap != nil {
			domains++
			lines += len(d.snap.Lines)
			for _, dev := range d.snap.Devices {
				if dev.State == "active" {
					devices++
				}
			}
		}
	}
	return domains, devices, lines
}

// Ready says every domain file opened at start (or was replaced by a push since): /readyz.
func (s *Store) Ready() bool {
	s.mu.RLock()
	defer s.mu.RUnlock()
	return len(s.broken) == 0
}

// Contact records an authenticated admin request (the sweep's signed GET every 5 minutes is one). It is kept on disk at most once a
// minute, so a restart does not reset the max-silence clock.
func (s *Store) Contact(now time.Time) error {
	s.contactMu.Lock()
	defer s.contactMu.Unlock()
	s.mu.Lock()
	s.contact = now
	due := now.Sub(s.saved) >= time.Minute
	s.mu.Unlock()
	if !due {
		return nil
	}
	if err := s.write(s.contactAt, []byte(now.UTC().Format(TimeLayout))); err != nil {
		return fmt.Errorf("registry: keeping the last admin contact: %w", err)
	}
	s.saved = now
	return nil
}

// LastContact is the last authenticated admin request; zero before the first.
func (s *Store) LastContact() time.Time {
	s.mu.RLock()
	defer s.mu.RUnlock()
	return s.contact
}

// Stale says vox-api has not reached the gateway for longer than the max silence (or never has). New connects then get their line as
// unavailable (registry_stale); calls already up continue.
func (s *Store) Stale(now time.Time) bool {
	c := s.LastContact()
	return c.IsZero() || now.Sub(c) > s.maxSilence
}
