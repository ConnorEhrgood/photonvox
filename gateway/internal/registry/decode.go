package registry

import (
	"bytes"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"io"
	"log/slog"
	"math"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"unicode/utf8"
)

// Schema is the snapshot's schema name.
const Schema = "photonvox-registry.v1"

// MaxRevision is the largest revision: 2^53 - 1, so JavaScript reads every revision exactly.
const MaxRevision = 1<<53 - 1

// Envelope is the PUT body ({instance_id, revision, sealed}) or the DELETE body ({instance_id, revision}; Sealed is then "").
type Envelope struct {
	InstanceID string
	Revision   int64
	Sealed     string
}

// Snapshot is one phone system's registry (registry.schema.json).
type Snapshot struct {
	InstanceID    string
	PhoneSystemID string
	TenantID      string
	Domain        string
	Revision      int64
	IssuedAt      string
	Status        string // active, suspended
	Lines         []Line
	Devices       []Device
}

// Line is one user's app line: only users with at least one active device have one (D5).
type Line struct {
	User       string
	Extension  string
	Name       string
	Ring       string     // everywhere, app, desk
	Credential Credential // empty when PhotonVox holds no SIP password for the extension (null in the snapshot)
}

// Device is an app device: active, or a signed_out tombstone kept 30 days so its holder can be told to wipe.
type Device struct {
	ID        string
	User      string
	Platform  string // browser, desktop, ios, android
	PublicKey string // the uncompressed P-256 SPKI, base64url
	Wake      string // active devices: none, or fcm (A3: Push says where)
	Push      Push   // zero unless Wake is fcm
	State     string // active, signed_out
	Until     string // tombstones: when vox-api stops listing it
}

// Push is where to wake a device (A3, D14): its push service's kind and its registration token.
type Push struct {
	Kind  string // fcm
	Token PushToken
}

// PushToken is a device's push registration token. It never prints: fmt, slog and encoding/json show "[redacted]". Only Reveal gives the value
// (for the push request itself), and Hash gives a short digest for a log line that must tell two tokens apart.
type PushToken struct{ v string }

// NewPushToken makes a token from its value (the registry decodes them; tests and the push senders' tests make their own).
func NewPushToken(v string) PushToken { return PushToken{v} }

// Reveal is the token itself.
func (t PushToken) Reveal() string { return t.v }

// Empty says there is no token.
func (t PushToken) Empty() bool { return t.v == "" }

// Hash is the first 8 hex digits of the token's SHA-256: enough to tell two tokens apart in a log line, nothing to send a push with.
func (t PushToken) Hash() string {
	sum := sha256.Sum256([]byte(t.v))
	return hex.EncodeToString(sum[:4])
}

func (PushToken) String() string               { return redacted }
func (PushToken) GoString() string             { return redacted }
func (PushToken) LogValue() slog.Value         { return slog.StringValue(redacted) }
func (PushToken) MarshalJSON() ([]byte, error) { return []byte(`"` + redacted + `"`), nil }

// FieldError is why a body or snapshot was refused. Field is a JSON pointer into the request ("/sealed", "/snapshot/devices/3/id");
// Reason never quotes the value, which may be a credential.
type FieldError struct {
	Field  string
	Reason string
}

func (e *FieldError) Error() string { return strings.TrimPrefix(e.Field+" "+e.Reason, " ") }

// The schemas' forms, character for character (registry_test.go compares them with the schema files).
var (
	reUUID      = regexp.MustCompile(`^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$`)
	reTimestamp = regexp.MustCompile(`^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z$`)
	reDomain    = regexp.MustCompile(`^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+$`)
	reSealed    = regexp.MustCompile(`^[A-Za-z0-9_-]+$`)
	reUserKey   = regexp.MustCompile(`^[a-z0-9][a-z0-9_-]{0,39}$`)
	reExtension = regexp.MustCompile(`^[1-8][0-9]{1,4}$`)
	reName      = regexp.MustCompile(`^[^<>%\x00-\x1f\x7f]+$`)
	reSecret    = regexp.MustCompile(`^[!-~]{8,128}$`)
	rePublicKey = regexp.MustCompile(`^MFkwEwYHKoZIzj0CAQYIKoZIzj0DAQcDQgAE[A-Za-z0-9_-]{85}[AQgw]$`)
	rePushToken = regexp.MustCompile(`^[A-Za-z0-9_:-]{20,1000}$`)
)

const (
	maxDomain = 253
	minSealed = 38
	maxSealed = 16777088
	maxName   = 100
	maxLines  = 2000
	maxDevs   = 20000
)

// ValidDomain says whether s is a domain in the contract's form (lower case, as FusionPBX keeps it).
func ValidDomain(s string) bool { return len(s) <= maxDomain && reDomain.MatchString(s) }

// DecodeEnvelope reads a PUT body strictly (envelope.schema.json).
func DecodeEnvelope(body []byte) (Envelope, error) {
	r, o := parse(body, "")
	e := Envelope{InstanceID: o.str("instance_id", reUUID, 0, 0), Revision: o.revision("revision"),
		Sealed: o.str("sealed", reSealed, minSealed, maxSealed)}
	o.done()
	return e, r.result()
}

// DecodeDelete reads a DELETE body strictly (envelope.schema.json $defs/delete_body).
func DecodeDelete(body []byte) (Envelope, error) {
	r, o := parse(body, "")
	e := Envelope{InstanceID: o.str("instance_id", reUUID, 0, 0), Revision: o.revision("revision")}
	o.done()
	return e, r.result()
}

// DecodeSnapshot reads an opened snapshot strictly (registry.schema.json). Fields are named under /snapshot, as the request holds it.
func DecodeSnapshot(plaintext []byte) (*Snapshot, error) {
	r, o := parse(plaintext, "/snapshot")
	if o.str("schema", nil, 0, 0) != Schema && r.err == nil {
		r.fail(o.at("schema"), "must be "+Schema)
	}
	s := &Snapshot{
		InstanceID: o.str("instance_id", reUUID, 0, 0), PhoneSystemID: o.str("phone_system_id", reUUID, 0, 0),
		TenantID: o.str("tenant_id", reUUID, 0, 0), Domain: o.str("domain", reDomain, 0, maxDomain), Revision: o.revision("revision"),
		IssuedAt: o.str("issued_at", reTimestamp, 0, 0), Status: o.enum("status", "active", "suspended"),
	}
	o.list("lines", maxLines, func(l *object) {
		line := Line{User: l.str("user", reUserKey, 0, 0), Extension: l.str("extension", reExtension, 0, 0),
			Name: l.str("name", reName, 1, maxName), Ring: l.enum("ring", "everywhere", "app", "desk")}
		if v, ok := l.get("credential"); ok && v != nil {
			line.Credential = Credential{l.r.str(v, l.at("credential"), reSecret, 0, 0)}
		}
		s.Lines = append(s.Lines, line)
	})
	o.list("devices", maxDevs, func(d *object) {
		dev := Device{ID: d.str("id", reUUID, 0, 0), User: d.str("user", reUserKey, 0, 0),
			Platform: d.enum("platform", "browser", "desktop", "ios", "android"), PublicKey: d.str("public_key", rePublicKey, 0, 0),
			State: d.enum("state", "active", "signed_out")}
		switch dev.State {
		case "active":
			dev.Wake = d.enum("wake", "none", "fcm")
			if dev.Wake == "fcm" {
				dev.Push = d.push()
			} else {
				d.absent("push", "is only for a device woken by push")
			}
			d.absent("until", "is only for a signed_out tombstone")
		case "signed_out":
			dev.Until = d.str("until", reTimestamp, 0, 0)
			d.absent("wake", "is only for an active device")
			d.absent("push", "is only for an active device")
		}
		s.Devices = append(s.Devices, dev)
	})
	o.done()
	if err := r.result(); err != nil {
		return nil, err
	}
	return s, nil
}

// ---- a strict reader: every key must be read (done refuses the rest), and the first refusal wins ----

type reader struct{ err *FieldError }

func (r *reader) fail(field, reason string) {
	if r.err == nil {
		r.err = &FieldError{field, reason}
	}
}

func (r *reader) result() error {
	if r.err == nil {
		return nil
	}
	return r.err
}

// parse reads one JSON value (numbers kept exact) and opens it as an object at path.
func parse(b []byte, path string) (*reader, *object) {
	r := &reader{}
	dec := json.NewDecoder(bytes.NewReader(b))
	dec.UseNumber()
	var v any
	if err := dec.Decode(&v); err != nil {
		r.fail(path, "is not JSON")
	} else if _, err := dec.Token(); !errors.Is(err, io.EOF) {
		r.fail(path, "holds more than one JSON value")
	}
	return r, r.object(v, path)
}

type object struct {
	r    *reader
	path string
	m    map[string]any
	read map[string]bool
}

func (r *reader) object(v any, path string) *object {
	m, ok := v.(map[string]any)
	if !ok {
		r.fail(path, "must be an object")
	}
	return &object{r: r, path: path, m: m, read: map[string]bool{}}
}

func (o *object) at(key string) string { return o.path + "/" + key } // the contract's keys hold no / or ~

// get marks key read and returns it; a missing key is refused (every key the reader asks for is required).
func (o *object) get(key string) (any, bool) {
	o.read[key] = true
	v, ok := o.m[key]
	if !ok {
		o.r.fail(o.at(key), "is required")
	}
	return v, ok
}

// absent refuses key if it is there (the schema's `false`).
func (o *object) absent(key, reason string) {
	o.read[key] = true
	if _, ok := o.m[key]; ok {
		o.r.fail(o.at(key), reason)
	}
}

// push reads a device's push registration, which is required (the caller knows its wake is fcm).
func (o *object) push() Push {
	v, ok := o.get("push")
	if !ok {
		return Push{}
	}
	p := o.r.object(v, o.at("push"))
	out := Push{Kind: p.enum("kind", "fcm"), Token: PushToken{p.str("token", rePushToken, 0, 0)}}
	p.done()
	return out
}

// done refuses the first key (in sorted order) nothing read.
func (o *object) done() {
	var extra []string
	for k := range o.m {
		if !o.read[k] {
			extra = append(extra, k)
		}
	}
	if len(extra) > 0 {
		slices.Sort(extra)
		o.r.fail(o.at(extra[0]), "is not a field here")
	}
}

func (o *object) str(key string, re *regexp.Regexp, min, max int) string {
	v, ok := o.get(key)
	if !ok {
		return ""
	}
	return o.r.str(v, o.at(key), re, min, max)
}

// str reads a string of min to max characters (max 0: no limit) in the form re (nil: any).
func (r *reader) str(v any, path string, re *regexp.Regexp, min, max int) string {
	s, ok := v.(string)
	switch {
	case !ok:
		r.fail(path, "must be a string")
	case utf8.RuneCountInString(s) < min || max > 0 && utf8.RuneCountInString(s) > max:
		r.fail(path, "must be "+strconv.Itoa(min)+" to "+strconv.Itoa(max)+" characters")
	case re != nil && !re.MatchString(s):
		r.fail(path, "is not in the contract's form")
	default:
		return s
	}
	return ""
}

func (o *object) enum(key string, values ...string) string {
	v, ok := o.get(key)
	if !ok {
		return ""
	}
	if s, isString := v.(string); isString && slices.Contains(values, s) {
		return s
	}
	o.r.fail(o.at(key), "must be one of "+strings.Join(values, ", "))
	return ""
}

// revision reads an integer from 1 to MaxRevision. As in JSON Schema, 5.0 is the integer 5; 5.5 and 1e300 are refused.
func (o *object) revision(key string) int64 {
	v, ok := o.get(key)
	if !ok {
		return 0
	}
	n, isNumber := v.(json.Number)
	if !isNumber {
		o.r.fail(o.at(key), "must be a number")
		return 0
	}
	f, err := strconv.ParseFloat(string(n), 64)
	if err != nil || f < 1 || f > MaxRevision || f != math.Trunc(f) {
		o.r.fail(o.at(key), "must be a whole number from 1 to "+strconv.Itoa(MaxRevision))
		return 0
	}
	return int64(f)
}

// list reads an array of at most max objects, each read by each and then checked for unknown keys.
func (o *object) list(key string, max int, each func(*object)) {
	v, ok := o.get(key)
	if !ok {
		return
	}
	items, isArray := v.([]any)
	if !isArray {
		o.r.fail(o.at(key), "must be a list")
		return
	}
	if len(items) > max {
		o.r.fail(o.at(key), "must hold at most "+strconv.Itoa(max)+" items")
		return
	}
	for i, it := range items {
		item := o.r.object(it, o.at(key)+"/"+strconv.Itoa(i))
		each(item)
		item.done()
	}
}

func b64u(b []byte) string { return base64.RawURLEncoding.EncodeToString(b) }
