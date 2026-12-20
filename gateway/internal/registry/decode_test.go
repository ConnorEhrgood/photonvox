package registry

import (
	"encoding/json"
	"errors"
	"fmt"
	"log/slog"
	"path/filepath"
	"sort"
	"strings"
	"testing"
)

func files(t *testing.T, dir string) []string {
	t.Helper()
	paths, err := filepath.Glob(filepath.Join(gatewayDir, dir, "*.json"))
	if err != nil || len(paths) == 0 {
		t.Fatalf("no files in %s", dir)
	}
	sort.Strings(paths)
	return paths
}

func fieldOf(t *testing.T, err error) *FieldError {
	t.Helper()
	var fe *FieldError
	if !errors.As(err, &fe) {
		t.Fatalf("not a FieldError: %v", err)
	}
	return fe
}

// schemaAt reads a JSON pointer ("$defs/uuid/pattern") in one of the gateway schemas.
func schemaAt(t *testing.T, file, ptr string) any {
	t.Helper()
	var v any
	if err := json.Unmarshal(readFile(t, filepath.Join(gatewayDir, file)), &v); err != nil {
		t.Fatal(err)
	}
	for _, p := range strings.Split(ptr, "/") {
		v = v.(map[string]any)[p]
	}
	return v
}

func TestTheFormsAreTheSchemas(t *testing.T) {
	reg, env := "registry.schema.json", "envelope.schema.json"
	for file, forms := range map[string]map[string]string{
		reg: {
			"$defs/uuid/pattern": reUUID.String(), "$defs/timestamp/pattern": reTimestamp.String(), "$defs/domain/pattern": reDomain.String(),
			"$defs/user_key/pattern": reUserKey.String(), "$defs/line/properties/extension/pattern": reExtension.String(),
			"$defs/line/properties/name/pattern": reName.String(), "$defs/line/properties/credential/pattern": reSecret.String(),
			"$defs/public_key/pattern": rePublicKey.String(), "properties/schema/const": Schema,
			"$defs/push/properties/token/pattern": rePushToken.String(),
		},
		env: {"properties/sealed/pattern": reSealed.String(), "$defs/domain/pattern": reDomain.String(), "$defs/uuid/pattern": reUUID.String()},
	} {
		for ptr, want := range forms {
			if got := schemaAt(t, file, ptr); got != want {
				t.Errorf("%s %s: %v, the Go form is %q", file, ptr, got, want)
			}
		}
	}
	for ptr, want := range map[string]float64{
		"$defs/domain/maxLength": maxDomain, "$defs/line/properties/name/maxLength": maxName, "properties/lines/maxItems": maxLines,
		"properties/devices/maxItems": maxDevs, "$defs/revision/maximum": MaxRevision, "$defs/revision/minimum": 1,
	} {
		if got := schemaAt(t, reg, ptr); got != want {
			t.Errorf("%s: %v, want %v", ptr, got, want)
		}
	}
	if schemaAt(t, env, "properties/sealed/minLength") != float64(minSealed) || schemaAt(t, env, "properties/sealed/maxLength") != float64(maxSealed) {
		t.Error("sealed's length")
	}
}

func TestTheSamplesDecode(t *testing.T) {
	for _, name := range []string{"registry.1.json", "registry.2.json", "registry.3.json"} {
		s, err := DecodeSnapshot(readFile(t, filepath.Join(gatewayDir, "samples", name)))
		if err != nil || len(s.Devices) == 0 {
			t.Fatalf("%s: %v", name, err)
		}
	}
	s, _ := DecodeSnapshot(readFile(t, filepath.Join(gatewayDir, "samples", "registry.1.json")))
	if s.Lines[0].Credential.Reveal() != "TESTONLYnotApassword0001" || !s.Lines[1].Credential.Empty() || s.Devices[2].Until == "" ||
		s.Devices[0].Wake != "none" || s.Revision != 1765483200123 || s.Status != "active" || s.Domain != "a1.vox.test" {
		t.Fatalf("read %+v", s)
	}
	p, err := DecodeSnapshot(readFile(t, filepath.Join(gatewayDir, "samples", "registry.3.json")))
	if err != nil || p.Devices[0].Wake != "fcm" || p.Devices[0].Push.Kind != "fcm" || p.Devices[1].Wake != "none" || !p.Devices[1].Push.Token.Empty() ||
		p.Devices[0].Push.Token.Reveal() != "TESTONLY-fcm-token:APA91bTESTONLYnotARealRegistrationToken0001" {
		t.Fatalf("registry.3.json: %v %+v", err, p.Devices)
	}
	if e, err := DecodeEnvelope(readFile(t, filepath.Join(gatewayDir, "samples", "envelope.1.json"))); err != nil || e.Revision != 1765483200123 {
		t.Fatalf("envelope.1.json: %v", err)
	}
	if e, err := DecodeDelete(readFile(t, filepath.Join(gatewayDir, "samples", "envelope.delete_body.1.json"))); err != nil || e.Sealed != "" {
		t.Fatalf("envelope.delete_body.1.json: %v", err)
	}
}

// TestEveryInvalidCaseIsRefusedWithItsFieldNamed: the cases for what the gateway reads (the registry, the PUT body and the DELETE body);
// the answers' cases are the admin API's to keep (internal/admin).
func TestEveryInvalidCaseIsRefusedWithItsFieldNamed(t *testing.T) {
	read := map[string]func([]byte) error{
		"registry.schema.json":             func(b []byte) error { _, err := DecodeSnapshot(b); return err },
		"envelope.schema.json":             func(b []byte) error { _, err := DecodeEnvelope(b); return err },
		"envelope.schema.json#delete_body": func(b []byte) error { _, err := DecodeDelete(b); return err },
	}
	n := 0
	for _, path := range files(t, "invalid") {
		var tc struct {
			Schema, Def, Field string
			Document           json.RawMessage
		}
		if err := json.Unmarshal(readFile(t, path), &tc); err != nil {
			t.Fatal(err)
		}
		key := tc.Schema
		if tc.Def != "" {
			key += "#" + tc.Def
		}
		decode, ok := read[key]
		if !ok {
			continue
		}
		n++
		want := tc.Field
		if tc.Schema == "registry.schema.json" {
			want = "/snapshot" + want
		}
		if fe := fieldOf(t, decode(tc.Document)); fe.Field != want {
			t.Errorf("%s: refused at %q (%s), the case names %q", filepath.Base(path), fe.Field, fe.Reason, want)
		}
	}
	if n < 25 {
		t.Fatalf("only %d cases are for what the gateway reads", n)
	}
}

// snapshot is samples/registry.1.json as a map, to change one thing at a time.
func snapshot(t *testing.T) map[string]any {
	t.Helper()
	var m map[string]any
	if err := json.Unmarshal(readFile(t, filepath.Join(gatewayDir, "samples", "registry.1.json")), &m); err != nil {
		t.Fatal(err)
	}
	return m
}

func compact(t *testing.T, v any) []byte {
	t.Helper()
	b, err := json.Marshal(v)
	if err != nil {
		t.Fatal(err)
	}
	return b
}

func TestTheReaderRefusesEachWrongForm(t *testing.T) {
	cases := []struct {
		name   string
		change func(m map[string]any)
		field  string
		reason string
	}{
		{"schema missing", func(m map[string]any) { delete(m, "schema") }, "/snapshot/schema", "is required"},
		{"schema a number", func(m map[string]any) { m["schema"] = 1 }, "/snapshot/schema", "must be a string"},
		{"name empty", func(m map[string]any) { line(m, 0)["name"] = "" }, "/snapshot/lines/0/name", "must be 1 to 100 characters"},
		{"name 101 characters", func(m map[string]any) { line(m, 0)["name"] = strings.Repeat("é", 101) }, "/snapshot/lines/0/name",
			"must be 1 to 100 characters"},
		{"name 100 characters, not bytes", func(m map[string]any) { line(m, 0)["name"] = strings.Repeat("é", 100) }, "", ""},
		{"a credential that is a number", func(m map[string]any) { line(m, 0)["credential"] = 12345678 }, "/snapshot/lines/0/credential",
			"must be a string"},
		{"lines an object", func(m map[string]any) { m["lines"] = map[string]any{} }, "/snapshot/lines", "must be a list"},
		{"a line that is a string", func(m map[string]any) { m["lines"] = []any{"u-ada"} }, "/snapshot/lines/0", "must be an object"},
		{"2001 lines", func(m map[string]any) { m["lines"] = make([]any, 2001) }, "/snapshot/lines", "must hold at most 2000 items"},
		{"devices missing", func(m map[string]any) { delete(m, "devices") }, "/snapshot/devices", "is required"},
		{"revision a string", func(m map[string]any) { m["revision"] = "1" }, "/snapshot/revision", "must be a number"},
		{"revision 5.5", func(m map[string]any) { m["revision"] = 5.5 }, "/snapshot/revision", "must be a whole number from 1 to 9007199254740991"},
		{"revision 2^53", func(m map[string]any) { m["revision"] = json.Number("9007199254740992") }, "/snapshot/revision",
			"must be a whole number from 1 to 9007199254740991"},
		{"revision 1e400", func(m map[string]any) { m["revision"] = json.Number("1e400") }, "/snapshot/revision",
			"must be a whole number from 1 to 9007199254740991"},
		{"revision 0", func(m map[string]any) { m["revision"] = 0 }, "/snapshot/revision", "must be a whole number from 1 to 9007199254740991"},
		{"revision 1765483200123.0 is the integer", func(m map[string]any) { m["revision"] = json.Number("1765483200123.0") }, "", ""},
		{"wake an unknown kind", func(m map[string]any) { dev(m, 0)["wake"] = "apns" }, "/snapshot/devices/0/wake", "must be one of none, fcm"},
		{"push a string", func(m map[string]any) { dev(m, 0)["wake"], dev(m, 0)["push"] = "fcm", "token" }, "/snapshot/devices/0/push", "must be an object"},
		{"push without a kind", func(m map[string]any) {
			dev(m, 0)["wake"], dev(m, 0)["push"] = "fcm", map[string]any{"token": goodToken}
		},
			"/snapshot/devices/0/push/kind", "is required"},
		{"push a kind that is a number", func(m map[string]any) {
			dev(m, 0)["wake"], dev(m, 0)["push"] = "fcm", map[string]any{"kind": 1, "token": goodToken}
		}, "/snapshot/devices/0/push/kind", "must be one of fcm"},
		{"push a token that is a number", func(m map[string]any) {
			dev(m, 0)["wake"], dev(m, 0)["push"] = "fcm", map[string]any{"kind": "fcm", "token": 1}
		}, "/snapshot/devices/0/push/token", "must be a string"},
		{"push a good one", func(m map[string]any) {
			dev(m, 0)["wake"], dev(m, 0)["push"] = "fcm", map[string]any{"kind": "fcm", "token": goodToken}
		}, "", ""},
		{"status a number", func(m map[string]any) { m["status"] = 1 }, "/snapshot/status", "must be one of active, suspended"},
		{"two unknown keys: the first named", func(m map[string]any) { m["zz"], m["aa"] = 1, 1 }, "/snapshot/aa", "is not a field here"},
	}
	for _, c := range cases {
		m := snapshot(t)
		c.change(m)
		_, err := DecodeSnapshot(compact(t, m))
		if c.field == "" {
			if err != nil {
				t.Errorf("%s: %v", c.name, err)
			}
			continue
		}
		if fe := fieldOf(t, err); fe.Field != c.field || fe.Reason != c.reason {
			t.Errorf("%s: %q %q", c.name, fe.Field, fe.Reason)
		}
	}
}

func line(m map[string]any, i int) map[string]any { return m["lines"].([]any)[i].(map[string]any) }
func dev(m map[string]any, i int) map[string]any  { return m["devices"].([]any)[i].(map[string]any) }

const goodToken = "TESTONLY-fcm-token:APA91bTESTONLYnotARealRegistrationToken0001"

// A push token never prints (fmt, slog, JSON): only Reveal gives it, and Hash is a digest that tells two tokens apart.
func TestAPushTokenNeverPrints(t *testing.T) {
	tok := NewPushToken(goodToken)
	var buf strings.Builder
	slog.New(slog.NewJSONHandler(&buf, nil)).Info("x", "t", tok, "p", Push{Kind: "fcm", Token: tok})
	j, _ := json.Marshal(map[string]any{"t": tok, "d": Device{Push: Push{Kind: "fcm", Token: tok}}})
	for _, out := range []string{fmt.Sprintf("%v %+v %#v %s", tok, Push{Kind: "fcm", Token: tok}, tok, tok), buf.String(), string(j)} {
		if strings.Contains(out, "APA91b") || strings.Contains(out, "TESTONLY-fcm") || !strings.Contains(out, "[redacted]") {
			t.Errorf("printed: %s", out)
		}
	}
	if tok.Reveal() != goodToken || tok.Empty() || !(PushToken{}).Empty() {
		t.Fatal("Reveal and Empty")
	}
	if h := tok.Hash(); len(h) != 8 || h != NewPushToken(goodToken).Hash() || h == NewPushToken(goodToken+"x").Hash() || strings.Contains(goodToken, h) {
		t.Fatalf("hash %q", h)
	}
}

func TestBodiesThatAreNotOneObject(t *testing.T) {
	for body, reason := range map[string]string{"": "is not JSON", "{": "is not JSON", "{} {}": "holds more than one JSON value",
		"[]": "must be an object", "null": "must be an object"} {
		fe := fieldOf(t, func() error { _, err := DecodeEnvelope([]byte(body)); return err }())
		if fe.Field != "" || fe.Reason != reason || fe.Error() != reason {
			t.Errorf("%q: %q %q", body, fe.Field, fe.Reason)
		}
		if _, err := DecodeSnapshot([]byte(body)); fieldOf(t, err).Field != "/snapshot" {
			t.Errorf("%q: a snapshot's refusal is named under /snapshot", body)
		}
	}
	if err := fieldOf(t, func() error { _, err := DecodeDelete([]byte(`{"instance_id":"x"}`)); return err }()); err.Error() !=
		"/instance_id is not in the contract's form" {
		t.Errorf("%v", err)
	}
}

func TestValidDomain(t *testing.T) {
	long := strings.Repeat(strings.Repeat("a", 63)+".", 4)[:254]
	for d, want := range map[string]bool{"a1.vox.test": true, "A1.vox.test": false, "vox": false, "-a.test": false, "a_b.test": false,
		long: false, long[:253]: true, strings.Repeat("a", 64) + ".test": false} {
		if ValidDomain(d) != want {
			t.Errorf("%q: %v", d, !want)
		}
	}
}
