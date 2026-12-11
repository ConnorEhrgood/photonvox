package protocol

import (
	"encoding/json"
	"errors"
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"testing"
	"time"

	"github.com/santhosh-tekuri/jsonschema/v6"
)

func refusedAt(t *testing.T, frame string, d Direction) *FieldError {
	t.Helper()
	_, err := Decode([]byte(frame), d)
	var fe *FieldError
	if !errors.As(err, &fe) {
		t.Fatalf("accepted %s", frame)
	}
	return fe
}

const ice = `{"id":"m-1","type":"ice","ts":"2026-12-15T14:03:11.402Z","body":{}}`

func TestFramesThatAreNotOneObject(t *testing.T) {
	for frame, reason := range map[string]string{
		`{"id":`:    "is not JSON",
		ice + ` {}`: "holds more than one JSON value",
		`"ice"`:     "must be an object",
		strings.Repeat(" ", MaxFrameBytes) + ice[:1]: "is larger than 65536 bytes",
	} {
		if fe := refusedAt(t, frame, ToGateway); fe.Field != "" || fe.Reason != reason {
			t.Errorf("%.20q: %q %q", frame, fe.Field, fe.Reason)
		}
	}
	if got := refusedAt(t, ice+` {}`, ToGateway).Error(); got != "protocol: the frame holds more than one JSON value" {
		t.Errorf("Error() = %q", got)
	}
	if got := refusedAt(t, strings.Replace(ice, `{}`, `{"a/b~c":1}`, 1), ToGateway); got.Field != "/body/a~1b~0c" ||
		got.Error() != "protocol: /body/a~1b~0c is not a field here" {
		t.Errorf("a key with / and ~ is named %q (%s)", got.Field, got.Error())
	}
}

func TestKeysMatchExactlyNotAsEncodingJSONDoes(t *testing.T) {
	// encoding/json would read CALL_ID into call_id; the contract does not.
	frame := `{"id":"m-1","type":"park","ts":"2026-12-15T14:03:11.402Z","body":{"call_id":"4f1c2b7e-9a3d-4e51-8b62-0d7f3a9c1e24","CALL_ID":"x"}}`
	if fe := refusedAt(t, frame, ToGateway); fe.Field != "/body/CALL_ID" {
		t.Fatalf("named %q", fe.Field)
	}
}

func TestNumbers(t *testing.T) {
	dtmf := func(n string) string {
		return `{"id":"m-1","type":"dtmf","ts":"2026-12-15T14:03:11.402Z","body":{"call_id":"4f1c2b7e-9a3d-4e51-8b62-0d7f3a9c1e24","digits":"1","duration_ms":` + n + `}}`
	}
	for _, n := range []string{"100", "100.0", "1e2"} { // JSON Schema's integer is the number, not its spelling
		m, err := Decode([]byte(dtmf(n)), ToGateway)
		if err != nil || m.Body.(DTMF).DurationMS != 100 {
			t.Errorf("%s: %v", n, err)
		}
	}
	for n, reason := range map[string]string{`"100"`: "must be a number", "1e400": "must be a whole number", "100.5": "must be a whole number",
		"401": "must be 40 to 400", "null": "must be a number"} {
		if fe := refusedAt(t, dtmf(n), ToGateway); fe.Field != "/body/duration_ms" || fe.Reason != reason {
			t.Errorf("%s: %q %q", n, fe.Field, fe.Reason)
		}
	}
	ack := `{"id":"m-1","type":"ack","ts":"2026-12-15T14:03:11.402Z","body":{"ack":"g-1","ok":1,"result":{}}}`
	if fe := refusedAt(t, ack, ToGateway); fe.Field != "/body/ok" || fe.Reason != "must be true or false" {
		t.Errorf("ok 1: %q %q", fe.Field, fe.Reason)
	}
	missing := `{"id":"m-1","type":"ack","ts":"2026-12-15T14:03:11.402Z","body":{"ack":"g-1"}}`
	if fe := refusedAt(t, missing, ToGateway); fe.Field != "/body/ok" || fe.Reason != "is required" {
		t.Errorf("no ok: %q %q", fe.Field, fe.Reason)
	}
}

func TestListsThatAreNotLists(t *testing.T) {
	frame := `{"id":"m-1","type":"connect","ts":"2026-12-15T14:03:11.402Z","body":{"device_id":"6a9e2f14-3b7c-4d18-a5e0-9c4b2d7f1e36",` +
		`"sig":"` + strings.Repeat("A", 86) + `","platform":"ios","app_version":"1","resume":"4f1c2b7e-9a3d-4e51-8b62-0d7f3a9c1e24"}}`
	if fe := refusedAt(t, frame, ToGateway); fe.Field != "/body/resume" || fe.Reason != "must be a list" {
		t.Errorf("%q %q", fe.Field, fe.Reason)
	}
}

type unencodable struct{ C chan int }

func (unencodable) MessageType() string { return "ice" }

func TestEncodeRefusesWhatTheOtherSideWould(t *testing.T) {
	if _, err := Encode(Message{ID: "g-1", TS: "2026-12-15T14:03:11.402Z"}, ToDevice); err == nil {
		t.Error("no body")
	}
	if _, err := Encode(Message{ID: "g-1", TS: "2026-12-15T14:03:11.402Z", Body: unencodable{}}, ToGateway); err == nil {
		t.Error("a body json cannot write")
	}
	// A nil list where the contract wants [] (hello's features), and a message the device never sends.
	hello := Hello{Protocol: 1, Nonce: strings.Repeat("A", 43), ServerTime: "2026-12-15T14:03:11.402Z", ExpiresInS: 30}
	if _, err := Encode(Message{ID: "g-1", TS: "2026-12-15T14:03:11.402Z", Body: hello}, ToDevice); err == nil ||
		!strings.Contains(err.Error(), "/body/features must be a list") {
		t.Errorf("nil features: %v", err)
	}
	hello.Features = []string{}
	if _, err := Encode(Message{ID: "g-1", TS: "2026-12-15T14:03:11.402Z", Body: hello}, ToGateway); err == nil {
		t.Error("hello to the gateway")
	}
	out, err := Encode(Message{ID: "g-1", TS: Timestamp(time.Date(2026, 12, 15, 9, 3, 11, 402e6, time.FixedZone("EST", -5*3600))), Body: hello}, ToDevice)
	if err != nil || !strings.Contains(string(out), `"ts":"2026-12-15T14:03:11.402Z"`) || !strings.Contains(string(out), `"type":"hello"`) {
		t.Errorf("%s %v", out, err)
	}
}

func TestAnEmptyListIsNotALeftOutOne(t *testing.T) {
	// Found by FuzzDecode: presence's parked [] says no call is parked now; left out, it says nothing about parking. Encode keeps the two apart.
	for _, frame := range []string{
		`{"id":"g-1","type":"presence","ts":"2026-12-15T14:03:11.402Z","body":{"changes":[],"parked":[]}}`,
		`{"id":"g-1","type":"presence","ts":"2026-12-15T14:03:11.402Z","body":{"changes":[]}}`,
	} {
		m, err := Decode([]byte(frame), ToDevice)
		if err != nil {
			t.Fatal(err)
		}
		if out, err := Encode(m, ToDevice); err != nil || string(out) != frame {
			t.Errorf("%s encoded as %s (%v)", frame, out, err)
		}
	}
	connect := `{"id":"m-1","type":"connect","ts":"2026-12-15T14:03:11.402Z","body":{"device_id":"6a9e2f14-3b7c-4d18-a5e0-9c4b2d7f1e36",` +
		`"sig":"` + strings.Repeat("A", 86) + `","platform":"ios","app_version":"1","resume":[]}}`
	m, err := Decode([]byte(connect), ToGateway)
	if err != nil {
		t.Fatal(err)
	}
	if out, err := Encode(m, ToGateway); err != nil || string(out) != connect {
		t.Errorf("resume [] encoded as %s (%v)", out, err)
	}
}

func TestEveryResultShapeIsAnAckResult(t *testing.T) {
	for _, r := range []AckResult{Ready{}, ICEConfig{}, SDPResult{}, ParkResult{}, PresenceSnapshot{}, Empty{}} {
		r.ackResult()
	}
}

// FuzzDecode: Decode never panics, and whatever it accepts encodes and decodes back to the same message.
func FuzzDecode(f *testing.F) {
	paths, _ := filepath.Glob(filepath.Join(callingDir, "samples", "*.json"))
	invalid, _ := filepath.Glob(filepath.Join(callingDir, "invalid", "*.json"))
	for _, p := range paths {
		raw, _ := os.ReadFile(p)
		f.Add(raw, true)
		f.Add(raw, false)
	}
	for _, p := range invalid {
		raw, _ := os.ReadFile(p)
		var tc invalidCase
		if json.Unmarshal(raw, &tc) == nil {
			f.Add([]byte(tc.Message), tc.Direction == "to_gateway")
		}
	}
	f.Fuzz(func(t *testing.T, frame []byte, toGateway bool) {
		d := ToDevice
		if toGateway {
			d = ToGateway
		}
		m, err := Decode(frame, d)
		if err != nil {
			var fe *FieldError
			if !errors.As(err, &fe) {
				t.Fatalf("not a FieldError: %v", err)
			}
			return
		}
		out, err := Encode(m, d)
		if err != nil {
			t.Fatalf("decoded but does not encode: %v", err)
		}
		again, err := Decode(out, d)
		if err != nil || !reflect.DeepEqual(again, m) {
			t.Fatalf("round trip changed it: %v", err)
		}
	})
}

// ---- contract/gateway/v1: the schemas against their samples (the registry's decoder is P5's internal/registry) ----

const gatewayBase = "https://vox.photonind.com/contract/gateway/v1/"

type gatewayInvalid struct {
	Why      string          `json:"why"`
	Schema   string          `json:"schema"`
	Def      string          `json:"def"`
	Field    string          `json:"field"`
	Document json.RawMessage `json:"document"`
}

func TestTheGatewayContract(t *testing.T) {
	c := jsonschema.NewCompiler()
	c.DefaultDraft(jsonschema.Draft2020)
	for _, f := range []string{"registry.schema.json", "envelope.schema.json", "status.schema.json"} {
		if err := c.AddResource(gatewayBase+f, readJSON(t, filepath.Join(gatewayDir, f))); err != nil {
			t.Fatal(err)
		}
	}
	loc := func(file, def string) string {
		if def == "" {
			return gatewayBase + file
		}
		return gatewayBase + file + "#/$defs/" + def
	}
	for _, path := range files(t, filepath.Join(gatewayDir, "samples")) {
		parts := strings.Split(strings.TrimSuffix(filepath.Base(path), ".json"), ".")
		def := ""
		if len(parts) == 3 {
			def = parts[1]
		}
		if err := compile(t, c, loc(parts[0]+".schema.json", def)).Validate(readJSON(t, path)); err != nil {
			t.Errorf("%s: %v", filepath.Base(path), err)
		}
	}
	for _, path := range files(t, filepath.Join(gatewayDir, "invalid")) {
		var tc gatewayInvalid
		raw, _ := os.ReadFile(path)
		dec := json.NewDecoder(strings.NewReader(string(raw)))
		dec.DisallowUnknownFields()
		if err := dec.Decode(&tc); err != nil {
			t.Fatalf("%s: %v", path, err)
		}
		inst, err := jsonschema.UnmarshalJSON(strings.NewReader(string(tc.Document)))
		if err != nil {
			t.Fatal(err)
		}
		if got := fieldsOf(compile(t, c, loc(tc.Schema, tc.Def)).Validate(inst)); !got[tc.Field] {
			t.Errorf("%s: errors name %v, not %s", filepath.Base(path), got, tc.Field)
		}
	}
	// semantic/: requests every schema accepts, refused (or not) only by the rules across fields that P5's internal/registry applies.
	for _, path := range files(t, filepath.Join(gatewayDir, "semantic")) {
		var tc struct {
			Request struct {
				Method     string          `json:"method"`
				InstanceID string          `json:"instance_id"`
				Revision   json.Number     `json:"revision"`
				Snapshot   json.RawMessage `json:"snapshot"`
			} `json:"request"`
			Status int `json:"status"`
		}
		raw, _ := os.ReadFile(path)
		if err := json.Unmarshal(raw, &tc); err != nil {
			t.Fatalf("%s: %v", path, err)
		}
		body := `{"instance_id":"` + tc.Request.InstanceID + `","revision":` + string(tc.Request.Revision)
		if tc.Request.Method == "PUT" {
			snap, err := jsonschema.UnmarshalJSON(strings.NewReader(string(tc.Request.Snapshot)))
			if err != nil {
				t.Fatal(err)
			}
			if err := compile(t, c, loc("registry.schema.json", "")).Validate(snap); err != nil {
				t.Errorf("%s: the snapshot is not schema-valid: %v", filepath.Base(path), err)
			}
			body += `,"sealed":"` + strings.Repeat("A", 38) + `"}`
		} else {
			body += `}`
		}
		inst, err := jsonschema.UnmarshalJSON(strings.NewReader(body))
		if err != nil {
			t.Fatal(err)
		}
		def := map[string]string{"PUT": "", "DELETE": "delete_body"}[tc.Request.Method]
		if err := compile(t, c, loc("envelope.schema.json", def)).Validate(inst); err != nil {
			t.Errorf("%s: the %s body is not schema-valid: %v", filepath.Base(path), tc.Request.Method, err)
		}
	}
}

func TestAnEmergencyCallBesideAFullDeviceCanBeListed(t *testing.T) {
	// Three calls and a 911 call: the reconnecting device resumes all four, and the gateway's ready lists all four.
	ids := []string{"4f1c2b7e-9a3d-4e51-8b62-0d7f3a9c1e24", "a7d03e5b-6c19-4f82-9e47-1b8c5d2f0a63", "c2e8f1a4-7b3d-4e96-8a05-3d1f9b6c2e70",
		"e91b4d27-0c6a-4f38-b2d5-8a7e3c1f0b94"}
	calls := []ResumedCall{}
	for _, id := range ids {
		calls = append(calls, ResumedCall{CallID: id, State: "active"})
	}
	ready := Ready{Session: "s-Jt4wVb81Rq", Line: Line{User: "u-ada", Extension: "201", Name: "Ada Park", Ring: "everywhere", State: "ready"},
		Features: []string{}, Limits: Limits{Calls: MaxCalls, MessageBytes: MaxFrameBytes}, ICE: ICEConfig{Servers: []ICEServer{}, TTLS: 14400},
		Calls: calls}
	if _, err := Encode(Message{ID: "g-1", TS: "2026-12-15T14:03:11.402Z", Body: Ack{Ack: "m-1", OK: true, Result: ready}}, ToDevice); err != nil {
		t.Errorf("ready with %d calls: %v", len(calls), err)
	}
	connect := Connect{DeviceID: "6a9e2f14-3b7c-4d18-a5e0-9c4b2d7f1e36", Sig: strings.Repeat("A", 86), Platform: "browser", AppVersion: "0.1.0",
		Resume: ids}
	if _, err := Encode(Message{ID: "m-1", TS: "2026-12-15T14:03:11.402Z", Body: connect}, ToGateway); err != nil {
		t.Errorf("connect resuming %d calls: %v", len(ids), err)
	}
}
