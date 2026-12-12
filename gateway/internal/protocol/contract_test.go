package protocol

// contract/calling/v1 against Decode and Encode (docs/A1-PLAN.md P1): every sample decodes exactly where the schema says it is valid and
// encodes back to itself; every invalid case is refused with the field it names, by the schema (santhosh-tekuri/jsonschema, test only)
// and by Decode alike. The patterns, enums and codes here are the schema's, character for character.

import (
	"encoding/json"
	"errors"
	"os"
	"path/filepath"
	"reflect"
	"slices"
	"sort"
	"strconv"
	"strings"
	"testing"

	"github.com/santhosh-tekuri/jsonschema/v6"
	"github.com/santhosh-tekuri/jsonschema/v6/kind"
)

var callingDir = filepath.Join("..", "..", "..", "contract", "calling", "v1")

const callingID = "https://vox.photonind.com/contract/calling/v1/calling.schema.json"

var directions = map[string]Direction{"to_gateway": ToGateway, "to_device": ToDevice}

func readJSON(t *testing.T, path string) any {
	t.Helper()
	f, err := os.Open(path)
	if err != nil {
		t.Fatal(err)
	}
	defer f.Close()
	v, err := jsonschema.UnmarshalJSON(f)
	if err != nil {
		t.Fatalf("%s: %v", path, err)
	}
	return v
}

// compiler holds the contract's schema files, so any of their $defs can be compiled on its own.
func compiler(t *testing.T, dir, id, file string) *jsonschema.Compiler {
	t.Helper()
	c := jsonschema.NewCompiler()
	c.DefaultDraft(jsonschema.Draft2020)
	if err := c.AddResource(id, readJSON(t, filepath.Join(dir, file))); err != nil {
		t.Fatal(err)
	}
	return c
}

func compile(t *testing.T, c *jsonschema.Compiler, loc string) *jsonschema.Schema {
	t.Helper()
	s, err := c.Compile(loc)
	if err != nil {
		t.Fatalf("compile %s: %v", loc, err)
	}
	return s
}

func callingSchema(t *testing.T) map[string]any {
	return readJSON(t, filepath.Join(callingDir, "calling.schema.json")).(map[string]any)
}

// at resolves a JSON pointer ("#/$defs/x/properties/y") in a schema document.
func at(t *testing.T, doc any, ptr string) any {
	t.Helper()
	v := doc
	for _, part := range strings.Split(strings.TrimPrefix(ptr, "#/"), "/") {
		m, ok := v.(map[string]any)
		if !ok {
			t.Fatalf("%s: %q is not an object", ptr, part)
		}
		if v, ok = m[part]; !ok {
			t.Fatalf("%s: no %q", ptr, part)
		}
	}
	return v
}

// defsByType: for each side, type -> the $def that message is.
func defsByType(t *testing.T, schema map[string]any) map[string]map[string]string {
	out := map[string]map[string]string{}
	for name := range directions {
		out[name] = map[string]string{}
		for _, r := range at(t, schema, "#/$defs/"+name+"/oneOf").([]any) {
			def := strings.TrimPrefix(r.(map[string]any)["$ref"].(string), "#/$defs/")
			out[name][at(t, schema, "#/$defs/"+def+"/properties/type/const").(string)] = def
		}
	}
	return out
}

func escape(s string) string { return strings.NewReplacer("~", "~0", "/", "~1").Replace(s) }

// fieldsOf: every field a validation error names (a missing or unknown property names itself), as the Python and TypeScript tests count.
func fieldsOf(err error) map[string]bool {
	out := map[string]bool{}
	var ve *jsonschema.ValidationError
	if !errors.As(err, &ve) {
		return out
	}
	var walk func(*jsonschema.ValidationError)
	walk = func(e *jsonschema.ValidationError) {
		base := ""
		for _, p := range e.InstanceLocation {
			base += "/" + escape(p)
		}
		switch k := e.ErrorKind.(type) {
		case *kind.Required:
			for _, m := range k.Missing {
				out[base+"/"+escape(m)] = true
			}
		case *kind.AdditionalProperties:
			for _, p := range k.Properties {
				out[base+"/"+escape(p)] = true
			}
		default:
			out[base] = true
		}
		for _, c := range e.Causes {
			walk(c)
		}
	}
	walk(ve)
	return out
}

func files(t *testing.T, dir string) []string {
	t.Helper()
	paths, err := filepath.Glob(filepath.Join(dir, "*.json"))
	if err != nil || len(paths) == 0 {
		t.Fatalf("no files in %s (%v)", dir, err)
	}
	sort.Strings(paths)
	return paths
}

func sameJSON(t *testing.T, a, b []byte) bool {
	t.Helper()
	var x, y any
	if err := json.Unmarshal(a, &x); err != nil {
		t.Fatal(err)
	}
	if err := json.Unmarshal(b, &y); err != nil {
		t.Fatal(err)
	}
	return reflect.DeepEqual(x, y)
}

func TestEverySampleDecodesWhereTheSchemaAcceptsItAndEncodesBack(t *testing.T) {
	c := compiler(t, callingDir, callingID, "calling.schema.json")
	whole := compile(t, c, callingID)
	side := map[string]*jsonschema.Schema{}
	for name := range directions {
		side[name] = compile(t, c, callingID+"#/$defs/"+name)
	}
	covered := map[string]bool{}
	for _, path := range files(t, filepath.Join(callingDir, "samples")) {
		t.Run(filepath.Base(path), func(t *testing.T) {
			inst := readJSON(t, path)
			if err := whole.Validate(inst); err != nil {
				t.Fatalf("the schema refuses a sample: %v", err)
			}
			raw, err := os.ReadFile(path)
			if err != nil {
				t.Fatal(err)
			}
			accepted := 0
			for name, d := range directions {
				schemaOK := side[name].Validate(inst) == nil
				m, err := Decode(raw, d)
				if schemaOK != (err == nil) {
					t.Fatalf("%s: schema says %v, Decode says %v", name, schemaOK, err)
				}
				if err != nil {
					continue
				}
				accepted++
				covered[name+" "+m.Type] = true
				out, err := Encode(m, d)
				if err != nil {
					t.Fatalf("%s: Encode: %v", name, err)
				}
				if !sameJSON(t, out, raw) {
					t.Fatalf("%s: encoded back as\n%s", name, out)
				}
			}
			if accepted == 0 {
				t.Fatal("neither side accepts it")
			}
		})
	}
	for name, byType := range defsByType(t, callingSchema(t)) {
		for typ := range byType {
			if !covered[name+" "+typ] {
				t.Errorf("no sample of %s %s", name, typ)
			}
		}
	}
}

type invalidCase struct {
	Why       string          `json:"why"`
	Direction string          `json:"direction"`
	Field     string          `json:"field"`
	Message   json.RawMessage `json:"message"`
}

func TestEveryInvalidCaseIsRefusedWithItsFieldNamed(t *testing.T) {
	c := compiler(t, callingDir, callingID, "calling.schema.json")
	byType := defsByType(t, callingSchema(t))
	for _, path := range files(t, filepath.Join(callingDir, "invalid")) {
		t.Run(filepath.Base(path), func(t *testing.T) {
			raw, err := os.ReadFile(path)
			if err != nil {
				t.Fatal(err)
			}
			var tc invalidCase
			dec := json.NewDecoder(strings.NewReader(string(raw)))
			dec.DisallowUnknownFields()
			if err := dec.Decode(&tc); err != nil {
				t.Fatal(err)
			}
			d, ok := directions[tc.Direction]
			if !ok {
				t.Fatalf("direction %q", tc.Direction)
			}
			inst, err := jsonschema.UnmarshalJSON(strings.NewReader(string(tc.Message)))
			if err != nil {
				t.Fatal(err)
			}
			if compile(t, c, callingID+"#/$defs/"+tc.Direction).Validate(inst) == nil {
				t.Fatal("the schema accepts it")
			}
			var typ string
			if m, ok := inst.(map[string]any); ok {
				typ, _ = m["type"].(string)
			}
			if def, known := byType[tc.Direction][typ]; known {
				if got := fieldsOf(compile(t, c, callingID+"#/$defs/"+def).Validate(inst)); !got[tc.Field] {
					t.Fatalf("the schema's errors name %v, not %s", got, tc.Field)
				}
			} else if tc.Field != "" && tc.Field != "/type" {
				t.Fatalf("not a message this side receives, so the field is the frame or /type, not %s", tc.Field)
			}
			_, err = Decode(tc.Message, d)
			var fe *FieldError
			if !errors.As(err, &fe) {
				t.Fatalf("Decode accepted it (%v)", err)
			}
			if fe.Field != tc.Field {
				t.Fatalf("Decode names %q (%s), the case names %q", fe.Field, fe.Reason, tc.Field)
			}
		})
	}
}

func TestEveryMessageEachSideReceivesHasADecoderAndNoOther(t *testing.T) {
	for name, byType := range defsByType(t, callingSchema(t)) {
		var want, got []string
		for typ := range byType {
			want = append(want, typ)
		}
		for typ := range decoders[directions[name]] {
			got = append(got, typ)
		}
		slices.Sort(want)
		slices.Sort(got)
		if !slices.Equal(want, got) {
			t.Errorf("%s: the schema has %v, Decode reads %v", name, want, got)
		}
	}
}

func TestThePatternsAreTheSchemas(t *testing.T) {
	schema := callingSchema(t)
	body := func(msg, field string) string { return "#/$defs/" + msg + "/properties/body/properties/" + field }
	for ptr, p := range map[string]*pattern{
		"#/$defs/id": patID, "#/$defs/timestamp": patTimestamp, "#/$defs/uuid": patUUID, "#/$defs/nonce": patNonce,
		"#/$defs/signature": patSignature, "#/$defs/sdp": patSDP, "#/$defs/dialed": patDialed, "#/$defs/digits": patDigits,
		"#/$defs/slot": patSlot, "#/$defs/user_key": patUserKey, "#/$defs/extension": patExtension, "#/$defs/label": patLabel,
		"#/$defs/sentence": patSentence, "#/$defs/feature": patFeature, body("connect", "app_version"): patAppVersion,
		"#/$defs/ready/properties/session": patSession, body("ring", "from") + "/properties/number": patNumber,
		body("ring", "from") + "/properties/name": patCallerName, "#/$defs/ice_server/properties/urls/items": patICEURL,
		"#/$defs/ice_server/properties/username": patICEToken, "#/$defs/ice_server/properties/credential": patICEToken,
		"#/$defs/park_result/properties/slot": patSlot,
	} {
		s := at(t, schema, ptr).(map[string]any)
		if s["pattern"] != p.re.String() {
			t.Errorf("%s: schema %q, Go %q", ptr, s["pattern"], p.re.String())
		}
		for key, want := range map[string]int{"minLength": p.min, "maxLength": p.max} {
			got := 0
			if n, ok := s[key].(json.Number); ok {
				got, _ = strconv.Atoi(string(n))
			}
			if got != want {
				t.Errorf("%s: %s %d in the schema, %d in Go", ptr, key, got, want)
			}
		}
	}
}

func TestTheEnumsAndCodesAreTheSchemas(t *testing.T) {
	schema := callingSchema(t)
	body := func(msg, field string) string { return "#/$defs/" + msg + "/properties/body/properties/" + field }
	for ptr, values := range map[string][]string{
		"#/$defs/platform": platforms, "#/$defs/ring_mode": ringModes, "#/$defs/line_state/properties/state": lineStates,
		"#/$defs/line_state/properties/reason": lineReasons, body("progress", "state"): progressStates, body("decline", "reason"): declineReasons,
		body("cancel_notice", "reason"): cancelReasons, body("bye", "reason"): byeReasons, body("reoffer", "purpose"): purposes,
		body("transfer_progress", "status"): transferStates, "#/$defs/presence_state/properties/state": presenceStates,
		body("signed_out", "reason"): signedOutWhy, "#/$defs/ready/properties/calls/items/properties/state": resumedStates,
		"#/$defs/error_code": ErrorCodes,
	} {
		var got []string
		for _, v := range at(t, schema, ptr+"/enum").([]any) {
			got = append(got, v.(string))
		}
		if !slices.Equal(got, values) {
			t.Errorf("%s: schema %v, Go %v", ptr, got, values)
		}
	}
	var closes []int
	for _, v := range at(t, schema, "#/$defs/close_code/enum").([]any) {
		n, _ := strconv.Atoi(string(v.(json.Number)))
		closes = append(closes, n)
	}
	if !slices.Equal(closes, CloseCodes) {
		t.Errorf("close codes: schema %v, Go %v", closes, CloseCodes)
	}
	if want := []string{FeatureHold, FeatureDTMF, FeatureTransfer, FeaturePark, FeaturePresence, FeaturePresenceStale}; !strings.Contains(
		at(t, schema, "#/$defs/feature/description").(string), strings.Join(want, ", ")) {
		t.Errorf("the schema's feature list is not %v", want)
	}
}

// The lists of a device's calls hold every call it can have: limits.calls at its most, and the emergency calls that bypass that cap
// (A1-PLAN §10.7). A list capped at MaxCalls could not resume a call placed beside three others, or ack a ready that holds one.
func TestTheCallListsHoldMoreThanTheCallCap(t *testing.T) {
	schema := callingSchema(t)
	num := func(ptr string) int {
		n, err := strconv.Atoi(string(at(t, schema, ptr).(json.Number)))
		if err != nil {
			t.Fatal(err)
		}
		return n
	}
	for _, ptr := range []string{"#/$defs/connect/properties/body/properties/resume/maxItems", "#/$defs/ready/properties/calls/maxItems"} {
		if got := num(ptr); got != MaxListedCalls {
			t.Errorf("%s: schema %d, Go %d", ptr, got, MaxListedCalls)
		}
	}
	if most := num("#/$defs/ready/properties/limits/properties/calls/maximum"); MaxListedCalls <= most || MaxCalls > most {
		t.Errorf("limits.calls is at most %d: MaxCalls %d must fit it and MaxListedCalls %d exceed it", most, MaxCalls, MaxListedCalls)
	}
}
