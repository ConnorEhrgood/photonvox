package logx

import (
	"bytes"
	"encoding/json"
	"errors"
	"log/slog"
	"strings"
	"testing"
)

const (
	canaryPassword = "TESTONLYcanaryPassword0042"
	canarySDP      = "v=0\r\no=- 1 1 IN IP4 10.0.0.1\r\na=fingerprint:sha-256 AA:BB\r\na=candidate:1 1 udp 2122260223 10.0.0.1 50000 typ host\r\n"
	canaryAuth     = `Authorization: Digest username="201", realm="a1.vox.test", nonce="abc", response="0123456789abcdef"`
	canaryTURN     = "iMc+oTWt0H9BV12PqkT4XBK1b/k="
)

func logged(t *testing.T, f func(*slog.Logger)) (string, []map[string]any) {
	t.Helper()
	var buf bytes.Buffer
	f(New(&buf, slog.LevelDebug))
	var lines []map[string]any
	for _, l := range strings.Split(strings.TrimSpace(buf.String()), "\n") {
		var m map[string]any
		if err := json.Unmarshal([]byte(l), &m); err != nil {
			t.Fatalf("not a JSON line: %q", l)
		}
		lines = append(lines, m)
	}
	return buf.String(), lines
}

// TestRedactionCanaries: every way a secret could reach a log line, with a canary that must not appear.
func TestRedactionCanaries(t *testing.T) {
	out, lines := logged(t, func(l *slog.Logger) {
		l.Info("registered", "password", canaryPassword, "credential", canaryTURN, "sdp", canarySDP, "sig", "c2lnbmF0dXJl", "nonce", "bm9uY2U",
			"turn_secret", canaryPassword, "pairing_code", "ABCD-EFGH", "Authorization", canaryAuth)
		l.Info("answer", "detail", canarySDP, "header", canaryAuth, "err", errors.New("refused: "+canaryAuth))
		l.Info(canarySDP)
		l.WithGroup("sip").Info("request", "WWW-Authenticate", canaryAuth, "message", "INVITE sip:201@a1.vox.test SIP/2.0\r\n"+canaryAuth)
		l.Info("key", "code", "4F7K-2QXM", "key", "MFkwEwYH", "private_key", "MIGH", "body", `{"sealed":"x"}`)
	})
	for _, canary := range []string{canaryPassword, canaryTURN, "a=fingerprint", "a=candidate", "response=", "c2lnbmF0dXJl", "bm9uY2U",
		"ABCD-EFGH", "4F7K-2QXM", "MFkwEwYH", "MIGH", "sealed", "SIP/2.0"} {
		if strings.Contains(out, canary) {
			t.Errorf("logged %q:\n%s", canary, out)
		}
	}
	if lines[1]["err"] != Redacted || lines[2]["msg"] != Redacted || lines[3]["sip"].(map[string]any)["message"] != Redacted {
		t.Errorf("%v", lines)
	}
}

func TestTheLineFormAndNumbers(t *testing.T) {
	_, lines := logged(t, func(l *slog.Logger) {
		l.Info("call", "to", "+12015550123", "from", "201", "number", "911", "device", Device("6a9e2f14-3b7c-4d18-a5e0-9c4b2d7f1e36"),
			"org_id", "0c4d2a9e", "event", "answered", "err", errors.New("timeout"), "count", 3)
		l.Debug("debug")
	})
	m := lines[0]
	if m["service"] != "vox-gateway" || m["level"] != "INFO" || m["msg"] != "call" || m["to"] != "…0123" || m["from"] != "201" ||
		m["number"] != "911" || m["device"] != "6a9e2f14" || m["err"] != "timeout" || m["count"] != float64(3) {
		t.Fatalf("%v", m)
	}
	if ts, ok := m["ts"].(string); !ok || len(ts) != 24 || !strings.HasSuffix(ts, "Z") || m["time"] != nil {
		t.Fatalf("ts %v", m["ts"])
	}
	if len(lines) != 2 {
		t.Fatal("debug is logged at debug")
	}
}

func TestNumberAndDevice(t *testing.T) {
	for in, want := range map[string]string{"+12015550123": "…0123", "2015550123": "…0123", "201": "201", "20123": "…0123", "911": "911",
		"": "", "anonymous": "anonymous"} {
		if got := Number(in); got != want {
			t.Errorf("Number(%q) = %q", in, got)
		}
	}
	if Device("6a9e2f14-3b7c") != "6a9e2f14" || Device("short") != "short" {
		t.Error("Device")
	}
}

func TestParseLevel(t *testing.T) {
	for s, want := range map[string]slog.Level{"debug": slog.LevelDebug, "info": slog.LevelInfo, "warn": slog.LevelWarn, "error": slog.LevelError} {
		if got, err := ParseLevel(s); err != nil || got != want {
			t.Errorf("%s: %v %v", s, got, err)
		}
	}
	if _, err := ParseLevel("trace"); err == nil {
		t.Error("trace")
	}
}
