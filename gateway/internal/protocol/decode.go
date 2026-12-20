package protocol

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"math"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"unicode/utf8"
)

// FieldError is why Decode refused a frame. Field is a JSON pointer ("" is the frame, "/body/sig" the signature); a missing or unknown
// property is named itself, not its object. Reason is a short phrase that never quotes the value (it may be an SDP or a signature).
type FieldError struct {
	Field  string
	Reason string
}

func (e *FieldError) Error() string {
	if e.Field == "" {
		return "protocol: the frame " + e.Reason
	}
	return "protocol: " + e.Field + " " + e.Reason
}

// Decode reads one frame strictly: one JSON object, of a type the receiving side accepts, with every field the contract requires, in the
// contract's form, and nothing else (no unknown field at any depth; keys match exactly, never case-insensitively as encoding/json does). It
// agrees with contract/calling/v1/calling.schema.json on every sample and invalid case (contract_test.go). A refusal is a *FieldError.
func Decode(frame []byte, d Direction) (Message, error) {
	if len(frame) > MaxFrameBytes {
		return Message{}, &FieldError{"", fmt.Sprintf("is larger than %d bytes", MaxFrameBytes)}
	}
	dec := json.NewDecoder(bytes.NewReader(frame))
	dec.UseNumber()
	var v any
	if err := dec.Decode(&v); err != nil {
		return Message{}, &FieldError{"", "is not JSON"}
	}
	if _, err := dec.Token(); !errors.Is(err, io.EOF) {
		return Message{}, &FieldError{"", "holds more than one JSON value"}
	}
	w := &walker{}
	root := w.object(v, "")
	typ := root.str("type", true, anyString)
	body, known := decoders[d][typ]
	if w.err == nil && !known {
		w.fail("/type", "is not a message "+d.sender()+" sends")
	}
	if w.err != nil {
		return Message{}, w.err
	}
	m := Message{Type: typ, ID: root.str("id", true, patID), TS: root.str("ts", true, patTimestamp)}
	if bv, ok := root.value("body", true); ok {
		m.Body = body(w.object(bv, "/body"))
	}
	root.done()
	if w.err != nil {
		return Message{}, w.err
	}
	return m, nil
}

func (d Direction) sender() string {
	if d == ToDevice {
		return "the gateway"
	}
	return "a device"
}

// ---- the contract's forms ----

// pattern is a string's form: a regular expression (the schema's, character for character: contract_test.go compares them) and a length
// in characters (code points, as JSON Schema counts).
type pattern struct {
	re       *regexp.Regexp
	min, max int // max 0: no limit
}

func pat(re string, min, max int) *pattern { return &pattern{regexp.MustCompile(re), min, max} }

var (
	anyString     = pat(``, 0, 0)
	patID         = pat(`^[A-Za-z0-9_-]{1,64}$`, 0, 0)
	patTimestamp  = pat(`^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z$`, 0, 0)
	patUUID       = pat(`^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$`, 0, 0)
	patNonce      = pat(`^[A-Za-z0-9_-]{42}[AEIMQUYcgkosw048]$`, 0, 0)
	patSignature  = pat(`^[A-Za-z0-9_-]{85}[AQgw]$`, 0, 0)
	patSDP        = pat(`^v=0`, 0, MaxSDP)
	patDialed     = pat(`^\+?[0-9*#]{1,32}$`, 0, 0)
	patDigits     = pat(`^[0-9*#A-D]{1,32}$`, 0, 0)
	patSlot       = pat(`^[0-9]{1,4}$`, 0, 0)
	patUserKey    = pat(`^[a-z0-9][a-z0-9_-]{0,39}$`, 0, 0)
	patExtension  = pat(`^[1-8][0-9]{1,4}$`, 0, 0)
	patLabel      = pat(`^[^<>%\x00-\x1f\x7f]+$`, 1, 100)
	patSentence   = pat(`^[^\x00-\x1f\x7f]+$`, 1, 300)
	patFeature    = pat(`^[a-z][a-z0-9_]{0,31}$`, 0, 0)
	patAppVersion = pat(`^[0-9A-Za-z][0-9A-Za-z.+_-]{0,39}$`, 0, 0)
	patSession    = pat(`^[A-Za-z0-9_-]{8,64}$`, 0, 0)
	patNumber     = pat(`^[0-9A-Za-z+*#._-]{1,64}$`, 0, 0)
	patCallerName = pat(`^[^\x00-\x1f\x7f]+$`, 1, 80)
	patICEURL     = pat(`^(stun|stuns|turn|turns):[!-~]+$`, 0, 256)
	patICEToken   = pat(`^[!-~]+$`, 1, 128)
)

var (
	platforms      = []string{"browser", "desktop", "ios", "android"}
	ringModes      = []string{"everywhere", "app", "desk"}
	lineStates     = []string{"ready", "unavailable"}
	lineReasons    = []string{"registry_stale", "credential_refused", "no_credential", "engine_unavailable"}
	progressStates = []string{"trying", "ringing", "early"}
	declineReasons = []string{"busy", "decline"}
	cancelReasons  = []string{"answered_elsewhere", "caller_gone", "timeout"}
	byeReasons     = []string{"hung_up", "remote_hung_up", "failed", "transferred", "signed_out", "shutdown", "lost"}
	purposes       = []string{"hold", "resume", "ice_restart", "remote"}
	transferStates = []string{"trying", "ringing", "done", "failed"}
	presenceStates = []string{"available", "ringing", "on_call", "offline"}
	signedOutWhy   = []string{"signed_out", "revoked", "removed"}
	resumedStates  = []string{"setup", "ringing", "active"}
)

// decoders: for each side, the messages it receives and how to read each body.
var decoders = map[Direction]map[string]func(*object) Body{
	ToGateway: {
		"connect": connectBody, "ice": empty(ICERequest{}), "call": callBody, "answer": answerBody, "decline": declineBody,
		"cancel": cancelRequestBody, "bye": byeBody, "reoffer": reofferBody, "dtmf": dtmfBody, "transfer": transferBody, "park": parkBody,
		"pickup": pickupBody, "presence_watch": presenceWatchBody, "presence_unwatch": empty(PresenceUnwatch{}), "ack": ackBody,
	},
	ToDevice: {
		"hello": helloBody, "ping": empty(Ping{}), "progress": progressBody, "answered": answeredBody, "ring": ringBody,
		"cancel": cancelNoticeBody, "bye": byeBody, "reoffer": reofferBody, "transfer_progress": transferProgressBody,
		"line": func(o *object) Body { return lineState(o) }, "presence": presenceBody, "signed_out": signedOutBody,
		"going_away": goingAwayBody, "ack": ackBody,
	},
}

func empty(b Body) func(*object) Body {
	return func(o *object) Body { o.done(); return b }
}

func helloBody(o *object) Body {
	b := Hello{
		Protocol: int(o.integer("protocol", true, 1, 1)), Nonce: o.str("nonce", true, patNonce), ServerTime: o.str("server_time", true, patTimestamp),
		ExpiresInS: int(o.integer("expires_in_s", true, 5, 120)), Features: o.strings("features", true, 0, 32, true, patFeature),
	}
	o.done()
	return b
}

func connectBody(o *object) Body {
	b := Connect{
		DeviceID: o.str("device_id", true, patUUID), Sig: o.str("sig", true, patSignature), Platform: o.enum("platform", true, platforms),
		AppVersion: o.str("app_version", true, patAppVersion), Resume: o.strings("resume", false, 0, MaxListedCalls, true, patUUID),
	}
	o.done()
	return b
}

func callBody(o *object) Body {
	b := Call{CallID: o.str("call_id", true, patUUID), To: o.str("to", true, patDialed), SDP: o.str("sdp", true, patSDP)}
	o.done()
	return b
}

func progressBody(o *object) Body {
	b := Progress{CallID: o.str("call_id", true, patUUID), State: o.enum("state", true, progressStates), SDP: o.str("sdp", false, patSDP)}
	o.done()
	return b
}

func answeredBody(o *object) Body {
	b := Answered{CallID: o.str("call_id", true, patUUID), SDP: o.str("sdp", true, patSDP)}
	o.done()
	return b
}

func ringBody(o *object) Body {
	b := Ring{CallID: o.str("call_id", true, patUUID)}
	if v, ok := o.value("from", true); ok {
		f := o.w.object(v, o.at("from"))
		b.From = Caller{Number: f.str("number", true, patNumber), Name: f.str("name", false, patCallerName)}
		f.done()
	}
	b.SDP = o.str("sdp", true, patSDP)
	if v, ok := o.value("ice", true); ok {
		b.ICE = iceConfig(o.w.object(v, o.at("ice")))
	}
	o.done()
	return b
}

func answerBody(o *object) Body {
	b := Answer{CallID: o.str("call_id", true, patUUID), SDP: o.str("sdp", true, patSDP)}
	o.done()
	return b
}

func declineBody(o *object) Body {
	b := Decline{CallID: o.str("call_id", true, patUUID), Reason: o.enum("reason", true, declineReasons)}
	o.done()
	return b
}

func cancelRequestBody(o *object) Body {
	b := CancelRequest{CallID: o.str("call_id", true, patUUID)}
	o.done()
	return b
}

func cancelNoticeBody(o *object) Body {
	b := CancelNotice{CallID: o.str("call_id", true, patUUID), Reason: o.enum("reason", true, cancelReasons)}
	o.done()
	return b
}

func byeBody(o *object) Body {
	b := Bye{CallID: o.str("call_id", true, patUUID), Reason: o.enum("reason", false, byeReasons), SIPStatus: int(o.integer("sip_status", false, 300, 699))}
	o.done()
	return b
}

func reofferBody(o *object) Body {
	b := Reoffer{CallID: o.str("call_id", true, patUUID), SDP: o.str("sdp", true, patSDP), Purpose: o.enum("purpose", true, purposes)}
	o.done()
	return b
}

func dtmfBody(o *object) Body {
	b := DTMF{CallID: o.str("call_id", true, patUUID), Digits: o.str("digits", true, patDigits), DurationMS: int(o.integer("duration_ms", true, 40, 400))}
	o.done()
	return b
}

func transferBody(o *object) Body {
	b := Transfer{CallID: o.str("call_id", true, patUUID)}
	if o.has("replaces") {
		b.Replaces = o.str("replaces", true, patUUID)
		o.absent("to", "must be left out of an attended transfer")
	} else {
		b.To = o.str("to", true, patDialed)
	}
	o.done()
	return b
}

func transferProgressBody(o *object) Body {
	b := TransferProgress{
		CallID: o.str("call_id", true, patUUID), Status: o.enum("status", true, transferStates), SIPStatus: int(o.integer("sip_status", false, 100, 699)),
	}
	o.done()
	return b
}

func parkBody(o *object) Body {
	b := Park{CallID: o.str("call_id", true, patUUID)}
	o.done()
	return b
}

func pickupBody(o *object) Body {
	b := Pickup{CallID: o.str("call_id", true, patUUID), Slot: o.str("slot", true, patSlot), SDP: o.str("sdp", true, patSDP)}
	o.done()
	return b
}

func lineState(o *object) Line {
	l := Line{
		User: o.str("user", true, patUserKey), Extension: o.str("extension", true, patExtension), Name: o.str("name", true, patLabel),
		Ring: o.enum("ring", true, ringModes), State: o.enum("state", true, lineStates),
	}
	if l.State == "ready" {
		o.absent("reason", "must be left out while the line is ready")
	} else {
		l.Reason = o.enum("reason", true, lineReasons)
	}
	o.done()
	return l
}

func presenceWatchBody(o *object) Body {
	b := PresenceWatch{Stale: o.optBoolean("stale"), Parties: o.optBoolean("parties")}
	o.done()
	return b
}

func presenceBody(o *object) Body {
	b := Presence{Changes: presenceStatesOf(o, "changes", true)}
	b.Parked = parkedCalls(o, "parked", false)
	b.Stale = o.optBoolean("stale")
	o.done()
	return b
}

func signedOutBody(o *object) Body {
	b := SignedOut{Reason: o.enum("reason", true, signedOutWhy)}
	o.done()
	return b
}

func goingAwayBody(o *object) Body {
	b := GoingAway{RetryAfterMS: int(o.integer("retry_after_ms", true, 2000, 5000))}
	o.done()
	return b
}

func ackBody(o *object) Body {
	a := Ack{Ack: o.str("ack", true, patID), OK: o.boolean("ok", true)}
	if a.OK {
		if v, ok := o.value("result", true); ok {
			a.Result = result(o.w.object(v, o.at("result")))
		}
		o.absent("error", "must be left out when ok is true")
	} else {
		if v, ok := o.value("error", true); ok {
			e := o.w.object(v, o.at("error"))
			a.Error = &Error{
				Code: e.enum("code", true, ErrorCodes), Detail: e.str("detail", true, patSentence),
				SIPStatus: int(e.integer("sip_status", false, 300, 699)), RetryAfterMS: int(e.integer("retry_after_ms", false, 1, 3600000)),
			}
			e.done()
		}
		o.absent("result", "must be left out when ok is false")
	}
	o.done()
	return a
}

// result reads an ack's result, telling the shapes apart as the schema's $defs/result does.
func result(o *object) AckResult {
	switch {
	case o.has("session"):
		r := Ready{Session: o.str("session", true, patSession)}
		if v, ok := o.value("line", true); ok {
			r.Line = lineState(o.w.object(v, o.at("line")))
		}
		r.Features = o.strings("features", true, 0, 32, true, patFeature)
		if v, ok := o.value("limits", true); ok {
			l := o.w.object(v, o.at("limits"))
			r.Limits = Limits{Calls: int(l.integer("calls", true, 1, 10)), MessageBytes: int(l.integer("message_bytes", true, 1024, 1048576))}
			l.done()
		}
		if v, ok := o.value("ice", true); ok {
			r.ICE = iceConfig(o.w.object(v, o.at("ice")))
		}
		r.Calls = []ResumedCall{}
		o.each("calls", true, 0, MaxListedCalls, func(c *object) {
			r.Calls = append(r.Calls, ResumedCall{CallID: c.str("call_id", true, patUUID), State: c.enum("state", true, resumedStates)})
		})
		o.done()
		return r
	case o.has("servers"):
		return iceConfig(o)
	case o.has("sdp"):
		r := SDPResult{SDP: o.str("sdp", true, patSDP)}
		o.done()
		return r
	case o.has("slot"):
		r := ParkResult{}
		if v, _ := o.value("slot", true); v != nil {
			s := o.w.str(v, o.at("slot"), patSlot)
			r.Slot = &s
		}
		o.done()
		return r
	case o.has("states"):
		r := PresenceSnapshot{States: presenceStatesOf(o, "states", true), Parked: parkedCalls(o, "parked", true)}
		o.done()
		return r
	default:
		o.done()
		return Empty{}
	}
}

func iceConfig(o *object) ICEConfig {
	c := ICEConfig{Servers: []ICEServer{}}
	o.each("servers", true, 0, 8, func(s *object) {
		srv := ICEServer{
			URLs: s.strings("urls", true, 1, 4, false, patICEURL), Username: s.str("username", false, patICEToken),
			Credential: s.str("credential", false, patICEToken),
		}
		if s.has("credential") && !s.has("username") {
			s.value("username", true)
		}
		c.Servers = append(c.Servers, srv)
	})
	c.TTLS = int(o.integer("ttl_s", true, 60, 86400))
	o.done()
	return c
}

func presenceStatesOf(o *object, key string, required bool) []PresenceState {
	out := []PresenceState{}
	o.each(key, required, 0, 2000, func(s *object) {
		out = append(out, PresenceState{Extension: s.str("extension", true, patExtension), State: s.enum("state", true, presenceStates),
			Since: s.str("since", true, patTimestamp)})
	})
	return out
}

func parkedCalls(o *object, key string, required bool) []ParkedCall {
	if !required && !o.has(key) {
		o.value(key, false)
		return nil
	}
	out := []ParkedCall{}
	o.each(key, required, 0, 100, func(p *object) {
		c := ParkedCall{Slot: p.str("slot", true, patSlot), Since: p.str("since", true, patTimestamp)}
		if v, ok := p.value("from", false); ok {
			f := p.w.object(v, p.at("from"))
			c.From = Caller{Number: f.str("number", true, patNumber), Name: f.str("name", false, patCallerName)}
			f.done()
		}
		out = append(out, c)
	})
	return out
}

// ---- the walker: the first refusal wins, and later checks are no-ops ----

type walker struct{ err *FieldError }

func (w *walker) fail(field, reason string) {
	if w.err == nil {
		w.err = &FieldError{field, reason}
	}
}

// object is one JSON object being read: every key it has must be read (done refuses the rest).
type object struct {
	w    *walker
	path string
	m    map[string]any // nil when the value was not an object
	read map[string]bool
}

func (w *walker) object(v any, path string) *object {
	m, ok := v.(map[string]any)
	if !ok {
		w.fail(path, "must be an object")
	}
	return &object{w: w, path: path, m: m, read: map[string]bool{}}
}

func (o *object) at(key string) string {
	return o.path + "/" + strings.NewReplacer("~", "~0", "/", "~1").Replace(key)
}

func (o *object) has(key string) bool {
	_, ok := o.m[key]
	return ok
}

// value marks key as read and returns it; a required key that is missing is refused.
func (o *object) value(key string, required bool) (any, bool) {
	o.read[key] = true
	v, ok := o.m[key]
	if !ok && required && o.m != nil {
		o.w.fail(o.at(key), "is required")
	}
	return v, ok
}

// absent refuses key if it is there (the schema's `false`).
func (o *object) absent(key, reason string) {
	o.read[key] = true
	if o.has(key) {
		o.w.fail(o.at(key), reason)
	}
}

// done refuses the first key (in sorted order) that nothing read.
func (o *object) done() {
	var extra []string
	for k := range o.m {
		if !o.read[k] {
			extra = append(extra, k)
		}
	}
	if len(extra) > 0 {
		slices.Sort(extra)
		o.w.fail(o.at(extra[0]), "is not a field here")
	}
}

func (o *object) str(key string, required bool, p *pattern) string {
	v, ok := o.value(key, required)
	if !ok {
		return ""
	}
	return o.w.str(v, o.at(key), p)
}

func (w *walker) str(v any, path string, p *pattern) string {
	s, ok := v.(string)
	if !ok {
		w.fail(path, "must be a string")
		return ""
	}
	if n := utf8.RuneCountInString(s); n < p.min || (p.max > 0 && n > p.max) {
		w.fail(path, fmt.Sprintf("must be %d to %d characters", p.min, p.max))
		return ""
	}
	if !p.re.MatchString(s) {
		w.fail(path, "is not in the contract's form")
		return ""
	}
	return s
}

func (o *object) enum(key string, required bool, values []string) string {
	v, ok := o.value(key, required)
	if !ok {
		return ""
	}
	if s, isString := v.(string); isString && slices.Contains(values, s) {
		return s
	}
	o.w.fail(o.at(key), "must be one of "+strings.Join(values, ", "))
	return ""
}

func (o *object) boolean(key string, required bool) bool {
	v, ok := o.value(key, required)
	if !ok {
		return false
	}
	b, isBool := v.(bool)
	if !isBool {
		o.w.fail(o.at(key), "must be true or false")
	}
	return b
}

// optBoolean reads an optional true or false: nil when it is left out, so Encode gives back what came.
func (o *object) optBoolean(key string) *bool {
	if !o.has(key) {
		return nil
	}
	b := o.boolean(key, false)
	return &b
}

// integer reads a whole number in [min, max]. As in JSON Schema, 40.0 is the integer 40.
func (o *object) integer(key string, required bool, min, max int64) int64 {
	v, ok := o.value(key, required)
	if !ok {
		return 0
	}
	n, isNumber := v.(json.Number)
	if !isNumber {
		o.w.fail(o.at(key), "must be a number")
		return 0
	}
	f, err := strconv.ParseFloat(string(n), 64)
	if err != nil || f != math.Trunc(f) {
		o.w.fail(o.at(key), "must be a whole number")
		return 0
	}
	if f < float64(min) || f > float64(max) {
		o.w.fail(o.at(key), fmt.Sprintf("must be %d to %d", min, max))
		return 0
	}
	return int64(f)
}

// array reads a list of minItems to maxItems values.
func (o *object) array(key string, required bool, min, max int) ([]any, bool) {
	v, ok := o.value(key, required)
	if !ok {
		return nil, false
	}
	items, isArray := v.([]any)
	if !isArray {
		o.w.fail(o.at(key), "must be a list")
		return nil, false
	}
	if len(items) < min || len(items) > max {
		o.w.fail(o.at(key), fmt.Sprintf("must hold %d to %d items", min, max))
		return nil, false
	}
	return items, true
}

func (o *object) strings(key string, required bool, min, max int, unique bool, p *pattern) []string {
	items, ok := o.array(key, required, min, max)
	if !ok {
		return nil
	}
	out := make([]string, 0, len(items))
	for i, it := range items {
		out = append(out, o.w.str(it, o.at(key)+"/"+strconv.Itoa(i), p))
	}
	if o.w.err == nil && unique {
		seen := map[string]bool{}
		for _, s := range out {
			if seen[s] {
				o.w.fail(o.at(key), "must not repeat an item")
			}
			seen[s] = true
		}
	}
	return out
}

func (o *object) each(key string, required bool, min, max int, read func(*object)) {
	items, _ := o.array(key, required, min, max)
	for i, it := range items {
		item := o.w.object(it, o.at(key)+"/"+strconv.Itoa(i))
		read(item)
		item.done()
	}
}
