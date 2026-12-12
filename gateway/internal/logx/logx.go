// Package logx is vox-gateway's logger (docs/A1-PLAN.md §10.8): JSON lines on stdout with ts, level, msg and service=vox-gateway, and
// redaction that does not depend on every caller remembering it.
//
// Never logged: SDP, ICE candidates, SIP message text, Authorization or WWW-Authenticate headers, credentials, TURN secrets or
// credentials, nonces, signatures, pairing data. An attribute whose key names one of these is replaced by "[redacted]"; so is any string
// (the message, an attribute, an error) that looks like SDP, SIP text or a digest. Outside numbers keep their last 4 digits only, and a
// device is named by its first 8 hex digits (Device). There is no SIP trace switch.
package logx

import (
	"errors"
	"io"
	"log/slog"
	"strings"
)

// Redacted replaces what is never logged.
const Redacted = "[redacted]"

// New is the gateway's logger, writing JSON lines to w at level and above.
func New(w io.Writer, level slog.Leveler) *slog.Logger {
	h := slog.NewJSONHandler(w, &slog.HandlerOptions{Level: level, ReplaceAttr: replace})
	return slog.New(h).With("service", "vox-gateway")
}

// ParseLevel reads VOX_GATEWAY_LOG_LEVEL: debug, info, warn or error.
func ParseLevel(s string) (slog.Level, error) {
	switch s {
	case "debug":
		return slog.LevelDebug, nil
	case "info":
		return slog.LevelInfo, nil
	case "warn":
		return slog.LevelWarn, nil
	case "error":
		return slog.LevelError, nil
	}
	return 0, errors.New("logx: the level is debug, info, warn or error")
}

// secretKeys: an attribute whose key (in lower case) contains one of these is never logged.
var secretKeys = []string{"secret", "password", "passwd", "credential", "authoriz", "authenticat", "nonce", "signature", "token", "sdp",
	"pairing", "digest", "candidate", "fingerprint", "cookie", "private"}

// secretExact: keys too short to match by part.
var secretExact = map[string]bool{"sig": true, "code": true, "key": true, "body": true, "frame": true, "sip": true}

// numberKeys: an attribute with one of these keys is a phone number, logged as its last 4 digits.
var numberKeys = map[string]bool{"to": true, "from": true, "number": true, "caller": true, "callee": true, "dialed": true, "target": true,
	"did": true}

// secretText: a string holding one of these (in lower case) is SDP, SIP text or a digest, and is never logged.
var secretText = []string{"v=0", "a=fingerprint", "a=candidate", "a=ice-pwd", "a=crypto", "authorization:", "authenticate:", "digest ",
	"response=", "sip/2.0", " sip:", "turn:"}

func replace(groups []string, a slog.Attr) slog.Attr {
	if a.Key == slog.TimeKey && len(groups) == 0 {
		return slog.String("ts", a.Value.Time().UTC().Format("2006-01-02T15:04:05.000Z"))
	}
	key := strings.ToLower(a.Key)
	if secretExact[key] || containsAny(key, secretKeys) {
		return slog.String(a.Key, Redacted)
	}
	switch a.Value.Kind() {
	case slog.KindString:
		s := a.Value.String()
		if looksSecret(s) {
			return slog.String(a.Key, Redacted)
		}
		if numberKeys[key] {
			return slog.String(a.Key, Number(s))
		}
	case slog.KindAny:
		if err, ok := a.Value.Any().(error); ok && looksSecret(err.Error()) {
			return slog.String(a.Key, Redacted)
		}
	}
	return a
}

func containsAny(s string, parts []string) bool {
	for _, p := range parts {
		if strings.Contains(s, p) {
			return true
		}
	}
	return false
}

func looksSecret(s string) bool { return containsAny(strings.ToLower(s), secretText) }

// Number masks an outside number to its last 4 digits ("…4567"). A number of 4 digits or fewer (an extension, 911) is kept.
func Number(n string) string {
	var digits []byte
	for i := 0; i < len(n); i++ {
		if n[i] >= '0' && n[i] <= '9' {
			digits = append(digits, n[i])
		}
	}
	if len(digits) <= 4 {
		return n
	}
	return "…" + string(digits[len(digits)-4:])
}

// Device is how a log line names a device: its id's first 8 hex digits.
func Device(id string) string {
	if len(id) > 8 {
		return id[:8]
	}
	return id
}
