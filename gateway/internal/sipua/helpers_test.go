package sipua

import (
	"bytes"
	"context"
	"log/slog"
	"strings"
	"testing"

	"github.com/emiago/sipgo/sip"
)

func TestContactUsers(t *testing.T) {
	if u := ContactUser(device); u != "pv-6a9e2f143b7c4d18a5e09c4b2d7f1e36" {
		t.Fatal(u)
	}
	if DeviceOf(ContactUser(device)) != device {
		t.Fatal("no round trip")
	}
	for _, bad := range []string{"", "201", "pv-", "pv-6a9e2f143b7c4d18a5e09c4b2d7f1e3", "pv-6A9E2F143B7C4D18A5E09C4B2D7F1E36",
		"pv-6a9e2f143b7c4d18a5e09c4b2d7f1e3g", "xx-6a9e2f143b7c4d18a5e09c4b2d7f1e36"} {
		if DeviceOf(bad) != "" {
			t.Errorf("%q names a device", bad)
		}
	}
}

func TestEscapeHeaderValue(t *testing.T) {
	got := EscapeHeaderValue(`a1b2@fs;to-tag=Xy_9;from-tag=z.k~!*'()[]/?:+$ "%<>&`)
	want := `a1b2%40fs%3Bto-tag%3DXy_9%3Bfrom-tag%3Dz.k~!*'()[]/?:+$%20%22%25%3C%3E%26`
	if got != want {
		t.Fatalf("%s\n%s", got, want)
	}
}

// A number's '#' is %23 in a SIP URI's user part (RFC 3261 §25.1 user has no '#'; review 2026-12-12).
func TestEscapeUser(t *testing.T) {
	for in, want := range map[string]string{"*72#": "*72%23", "+15551234567": "+15551234567", "#": "%23", "*5900": "*5900",
		"a b@c;d%": "a%20b%40c%3Bd%25"} {
		if got := EscapeUser(in); got != want {
			t.Errorf("%q: %q, want %q", in, got, want)
		}
	}
}

func TestUnquote(t *testing.T) {
	for in, want := range map[string]string{`Ada Park`: `Ada Park`, `\"Ada\" <x>`: `"Ada" <x>`, `back\\slash`: `back\slash`, `end\`: `end\`} {
		if got := unquote(in); got != want {
			t.Errorf("%q: %q, want %q", in, got, want)
		}
	}
}

// sipgo's own lines reach the gateway's log only at Warn and above, through its redaction.
func TestSipgoLogsGoThroughTheRedactingLogger(t *testing.T) {
	var buf bytes.Buffer
	prev := sipgoLog.target.Load()
	defer func() {
		if prev != nil {
			sipgoLog.target.Store(prev)
		}
	}()
	sipgoLog.set(slog.NewJSONHandler(&buf, &slog.HandlerOptions{Level: slog.LevelDebug}))
	l := sip.DefaultLogger().With("caller", "test").WithGroup("g")
	l.Debug("a debug line is dropped")
	l.Warn("kept", "k", "v")
	if !l.Enabled(context.Background(), slog.LevelWarn) || l.Enabled(context.Background(), slog.LevelInfo) {
		t.Fatal("levels")
	}
	l.With("more", 1).Error("kept too")
	out := buf.String()
	if strings.Contains(out, "debug line") || !strings.Contains(out, `"component":"sipgo"`) || !strings.Contains(out, `"caller":"test"`) ||
		!strings.Contains(out, `"more":1`) {
		t.Fatal(out)
	}
	sip.DefaultLogger().WithGroup("x").Warn("direct")
	if !strings.Contains(buf.String(), "direct") {
		t.Fatal(buf.String())
	}
}

func TestNewRefusesAnAddressItCannotUse(t *testing.T) {
	for _, u := range []string{"wss://127.0.0.1:5091", "ws://127.0.0.1", "ws://127.0.0.1:x", "http://127.0.0.1:5091", "::"} {
		if _, err := New(Config{FSWS: u}, &handler{}); err == nil {
			t.Errorf("%s was taken", u)
		}
	}
}
