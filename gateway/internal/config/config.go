// Package config holds vox-gateway's settings and the refusal rules for them (docs/A1-PLAN.md §10.2).
//
// Settings come from the environment (/etc/vox-gateway.env, non-secret only). Credentials come only from files systemd hands over with
// LoadCredential= ($CREDENTIALS_DIRECTORY): a credential, or any VOX_GATEWAY_ variable the gateway does not know, in the environment
// refuses to start. Load reports every problem at once, naming the variable or file and never a secret's value.
package config

import (
	"errors"
	"fmt"
	"log/slog"
	"net"
	"net/netip"
	"net/url"
	"os"
	"path/filepath"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/ConnorEhrgood/photonvox/gateway/internal/devauth"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/logx"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/push/fcm"
)

// Version is the commit the binary was built from, set at link time:
//
//	go build -ldflags "-X github.com/ConnorEhrgood/photonvox/gateway/internal/config.Version=<sha>" ./cmd/vox-gateway
//
// A binary built without it says "dev".
var Version = "dev"

// MinSecret is the shortest credential accepted, in characters.
const MinSecret = 32

// Config is the gateway's configuration.
type Config struct {
	InstanceID   string   // VOX_GATEWAY_INSTANCE_ID: the pbx_instance this gateway serves; a push for another is refused (403)
	PublicListen string   // VOX_GATEWAY_PUBLIC_LISTEN: devices' wss:// listener, host:port
	PublicNames  []string // VOX_GATEWAY_PUBLIC_NAMES: the hosts a connect may be signed for, in the connect string's form
	Origins      []string // VOX_GATEWAY_ORIGINS: browser origins allowed to open a socket (a missing Origin is allowed: native apps)
	AdminListen  string   // VOX_GATEWAY_ADMIN_LISTEN: the admin API, a private or loopback ip:port, never a wildcard
	FSWS         string   // VOX_GATEWAY_FS_WS: FreeSWITCH's apps profile, ws:// or wss:// on a loopback address
	STUNURLs     []string // VOX_GATEWAY_STUN_URLS
	TURNURLs     []string // VOX_GATEWAY_TURN_URLS
	TURNTTL      time.Duration
	AgentURL     string // VOX_GATEWAY_AGENT_URL: vox-agent on the engine, http:// on an inside address
	ParkCode     string // VOX_GATEWAY_PARK_CODE: the valet auto-slot code (*5900)
	PickupCode   string // VOX_GATEWAY_PICKUP_TEMPLATE: the retrieve code with {slot} (*{slot})
	Emergency    []string
	MaxSilence   time.Duration // VOX_GATEWAY_REGISTRY_MAX_SILENCE
	DrainMax     time.Duration // VOX_GATEWAY_DRAIN_MAX
	MaxSessions  int           // VOX_GATEWAY_MAX_SESSIONS
	LogLevel     slog.Level    // VOX_GATEWAY_LOG_LEVEL
	StateDir     string        // STATE_DIRECTORY (systemd, 0700): the registry
	RuntimeDir   string        // RUNTIME_DIRECTORY (systemd): the status.json heartbeat

	Secret         Secret // credential secret: the admin API's HMAC and the registry seal
	PreviousSecret Secret // credential previous-secret (optional): accepted beside Secret during a rotation
	TURNSecret     Secret // credential turn-secret: coturn's static-auth-secret
	AgentSecret    Secret // credential agent-secret: vox-agent's gateway-only secret (live)
	TLSCert        string // credential tls.crt: the path
	TLSKey         string // credential tls.key: the path
	// FCMAccount is credential fcm-service-account (optional, A3): the Firebase service account key file the push path signs its access token
	// with (docs/A3-ANDROID.md). Without it the gateway wakes no device: an INVITE to one that is not connected gets 480, as in A1. It never prints.
	FCMAccount *fcm.Account
}

// Secrets are the gateway secrets in the order they are tried: the secret, then the previous one when there is one.
func (c *Config) Secrets() []string {
	out := []string{c.Secret.Reveal()}
	if !c.PreviousSecret.Empty() {
		out = append(out, c.PreviousSecret.Reveal())
	}
	return out
}

// Secret is a credential. It never prints: fmt and slog show "[redacted]"; only Reveal gives the value.
type Secret struct{ v string }

// Reveal is the credential itself.
func (s Secret) Reveal() string { return s.v }

// Empty says the credential was not given (only previous-secret may be left out).
func (s Secret) Empty() bool { return s.v == "" }

func (Secret) String() string       { return logx.Redacted }
func (Secret) GoString() string     { return logx.Redacted }
func (Secret) LogValue() slog.Value { return slog.StringValue(logx.Redacted) }

// known is every VOX_GATEWAY_ variable; any other refuses to start, so a misspelled one is never silently ignored.
var known = []string{"VOX_GATEWAY_INSTANCE_ID", "VOX_GATEWAY_PUBLIC_LISTEN", "VOX_GATEWAY_PUBLIC_NAMES", "VOX_GATEWAY_ORIGINS",
	"VOX_GATEWAY_ADMIN_LISTEN", "VOX_GATEWAY_FS_WS", "VOX_GATEWAY_STUN_URLS", "VOX_GATEWAY_TURN_URLS", "VOX_GATEWAY_TURN_TTL",
	"VOX_GATEWAY_AGENT_URL", "VOX_GATEWAY_PARK_CODE", "VOX_GATEWAY_PICKUP_TEMPLATE", "VOX_GATEWAY_EMERGENCY",
	"VOX_GATEWAY_REGISTRY_MAX_SILENCE", "VOX_GATEWAY_DRAIN_MAX", "VOX_GATEWAY_MAX_SESSIONS", "VOX_GATEWAY_LOG_LEVEL"}

var (
	reUUID     = regexp.MustCompile(`^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$`)
	reICE      = regexp.MustCompile(`^(stuns?|turns?):([!-~]{1,250}?)(\?transport=(udp|tcp))?$`)
	reParkCode = regexp.MustCompile(`^[*#]?[0-9]{2,8}$`)
	rePickup   = regexp.MustCompile(`^[*#0-9]{0,8}\{slot\}[*#0-9]{0,8}$`)
	reNumber   = regexp.MustCompile(`^\+?[0-9]{2,15}$`)
	reSecret   = regexp.MustCompile(`^[^\x00-\x1f\x7f]+$`)
	reDNSName  = regexp.MustCompile(`^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)*[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$`)
	// reNumericLabel is a last label that makes the WHATWG URL parser read a host as an IPv4 address ("ends in a number").
	reNumericLabel = regexp.MustCompile(`^([0-9]+|0x[0-9a-f]*)$`)
)

// Load reads the configuration from environ (os.Environ()) and the credential files.
func Load(environ []string) (*Config, error) {
	env := map[string]string{}
	var errs []error
	for _, kv := range environ {
		k, v, _ := strings.Cut(kv, "=")
		env[k] = v
		if strings.HasPrefix(k, "VOX_GATEWAY_") && !slices.Contains(known, k) {
			errs = append(errs, fmt.Errorf("%s is not a setting (credentials come from LoadCredential=, never the environment)", k))
		}
	}
	l := &loader{env: env, errs: errs}
	c := &Config{
		InstanceID:   l.str("VOX_GATEWAY_INSTANCE_ID", "", "is not a lower-case UUID", reUUID.MatchString),
		PublicListen: l.str("VOX_GATEWAY_PUBLIC_LISTEN", "", "is not host:port", hostPort),
		PublicNames:  l.list("VOX_GATEWAY_PUBLIC_NAMES", true, 16, publicName),
		Origins:      l.list("VOX_GATEWAY_ORIGINS", false, 16, origin),
		AdminListen:  l.str("VOX_GATEWAY_ADMIN_LISTEN", "", "must be a private or loopback ip:port, never a wildcard or a public address", insideIPPort),
		FSWS:         l.str("VOX_GATEWAY_FS_WS", "ws://127.0.0.1:5191", "must be ws:// or wss:// on a loopback address", loopbackWS),
		STUNURLs:     l.list("VOX_GATEWAY_STUN_URLS", false, 4, iceURL("stun")),
		TURNURLs:     l.list("VOX_GATEWAY_TURN_URLS", false, 4, iceURL("turn")),
		TURNTTL:      l.duration("VOX_GATEWAY_TURN_TTL", "4h", time.Minute, 24*time.Hour),
		AgentURL:     l.str("VOX_GATEWAY_AGENT_URL", "", "must be http:// on a private or loopback address", insideHTTP),
		ParkCode:     l.str("VOX_GATEWAY_PARK_CODE", "*5900", "is not a feature code", reParkCode.MatchString),
		PickupCode:   l.str("VOX_GATEWAY_PICKUP_TEMPLATE", "*{slot}", "must be digits, * and # around one {slot}", rePickup.MatchString),
		Emergency:    l.list("VOX_GATEWAY_EMERGENCY", false, 16, matcher(reNumber)),
		MaxSilence:   l.duration("VOX_GATEWAY_REGISTRY_MAX_SILENCE", "168h", 15*time.Minute, 30*24*time.Hour),
		DrainMax:     l.duration("VOX_GATEWAY_DRAIN_MAX", "300s", time.Second, time.Hour),
		MaxSessions:  l.integer("VOX_GATEWAY_MAX_SESSIONS", "5000", 1, 100000),
		StateDir:     l.str("STATE_DIRECTORY", "", "must be an absolute path (systemd's StateDirectory=)", absolute),
		RuntimeDir:   l.str("RUNTIME_DIRECTORY", "/run/vox-gateway", "must be an absolute path", absolute),
	}
	if lv, err := logx.ParseLevel(l.get("VOX_GATEWAY_LOG_LEVEL", "info")); err != nil {
		l.fail("VOX_GATEWAY_LOG_LEVEL is debug, info, warn or error")
	} else {
		c.LogLevel = lv
	}
	creds := l.str("CREDENTIALS_DIRECTORY", "", "must be an absolute path (systemd's LoadCredential=)", absolute)
	if creds != "" {
		c.Secret = l.secret(creds, "secret", true)
		c.PreviousSecret = l.secret(creds, "previous-secret", false)
		c.TURNSecret = l.secret(creds, "turn-secret", true)
		c.AgentSecret = l.secret(creds, "agent-secret", true)
		c.FCMAccount = l.serviceAccount(creds, "fcm-service-account")
		c.TLSCert, c.TLSKey = filepath.Join(creds, "tls.crt"), filepath.Join(creds, "tls.key")
		for _, f := range []string{c.TLSCert, c.TLSKey} {
			if _, err := os.Stat(f); err != nil {
				l.fail("credential " + filepath.Base(f) + " is missing (there is no plaintext mode)")
			}
		}
	}
	if len(l.errs) > 0 {
		return nil, errors.Join(l.errs...)
	}
	return c, nil
}

type loader struct {
	env  map[string]string
	errs []error
}

func (l *loader) fail(msg string) { l.errs = append(l.errs, errors.New(msg)) }

func (l *loader) get(name, def string) string {
	if v := strings.TrimSpace(l.env[name]); v != "" {
		return v
	}
	return def
}

// str reads a required setting (def "") or one with a default, refusing it when ok says no.
func (l *loader) str(name, def, why string, ok func(string) bool) string {
	v := l.get(name, def)
	switch {
	case v == "":
		l.fail(name + " is required")
	case !ok(v):
		l.fail(name + " " + why)
	default:
		return v
	}
	return ""
}

// list reads a comma-separated setting of at most max items, each made canonical by item (or refused with its reason).
func (l *loader) list(name string, required bool, max int, item func(string) (string, error)) []string {
	v := l.get(name, "")
	if v == "" {
		if required {
			l.fail(name + " is required")
		}
		return nil
	}
	parts := strings.Split(v, ",")
	if len(parts) > max {
		l.fail(fmt.Sprintf("%s holds more than %d items", name, max))
		return nil
	}
	var out []string
	for _, p := range parts {
		canon, err := item(strings.TrimSpace(p))
		if err != nil {
			l.fail(fmt.Sprintf("%s: %v", name, err))
			continue
		}
		out = append(out, canon)
	}
	return out
}

func (l *loader) duration(name, def string, min, max time.Duration) time.Duration {
	d, err := time.ParseDuration(l.get(name, def))
	if err != nil || d < min || d > max || d%time.Second != 0 {
		l.fail(fmt.Sprintf("%s must be a whole number of seconds from %v to %v (Go's form: 300s, 4h)", name, min, max))
		return 0
	}
	return d
}

func (l *loader) integer(name, def string, min, max int) int {
	n, err := strconv.Atoi(l.get(name, def))
	if err != nil || n < min || n > max {
		l.fail(fmt.Sprintf("%s must be a whole number from %d to %d", name, min, max))
		return 0
	}
	return n
}

// secret reads one credential file: one line (a final newline is dropped) of MinSecret characters or more, with no control characters.
func (l *loader) secret(dir, name string, required bool) Secret {
	b, err := os.ReadFile(filepath.Join(dir, name))
	if err != nil {
		if required || !errors.Is(err, os.ErrNotExist) {
			l.fail("credential " + name + " cannot be read")
		}
		return Secret{}
	}
	s := strings.TrimSuffix(strings.TrimSuffix(string(b), "\n"), "\r")
	if utf8.RuneCountInString(s) < MinSecret || !utf8.ValidString(s) || !reSecret.MatchString(s) {
		l.fail(fmt.Sprintf("credential %s must be one line of %d or more characters", name, MinSecret))
		return Secret{}
	}
	return Secret{s}
}

// serviceAccount reads an optional Google service account key file credential: absent is fine (the feature is then off), present must be one.
// What is wrong with it is named, never what it holds.
func (l *loader) serviceAccount(dir, name string) *fcm.Account {
	b, err := os.ReadFile(filepath.Join(dir, name))
	if errors.Is(err, os.ErrNotExist) {
		return nil
	}
	if err != nil {
		l.fail("credential " + name + " cannot be read")
		return nil
	}
	a, err := fcm.ParseAccount(b)
	if err != nil {
		l.fail("credential " + name + ": " + err.Error())
		return nil
	}
	return a
}

// ---- the forms ----

func matcher(re *regexp.Regexp) func(string) (string, error) {
	return func(s string) (string, error) {
		if !re.MatchString(s) {
			return "", fmt.Errorf("an item is not in the form %s", re)
		}
		return s, nil
	}
}

func hostPort(s string) bool {
	host, port, err := net.SplitHostPort(s)
	n, perr := strconv.Atoi(port)
	if err != nil || perr != nil || n < 1 || n > 65535 {
		return false
	}
	_, aerr := netip.ParseAddr(host)
	return host == "" || aerr == nil
}

// publicName is a name devices dial, as host[:port], made into the connect string's host (lower case, no :443).
func publicName(s string) (string, error) {
	bad := errors.New("a name must be host or host:port")
	if strings.ContainsAny(s, "/@?#") || s == "" {
		return "", bad
	}
	h, err := devauth.Host("wss://" + s + "/v1/device")
	if err != nil {
		return "", bad
	}
	// The host must be one a device's URL can hold as it is: a DNS name or an IP address, with a port of 1-65535 (P12 review: url.Parse
	// takes a host such as <gw.example> or gw_1.example, for which no device could ever sign).
	host, port := h, ""
	if i := strings.LastIndex(h, ":"); i > strings.LastIndex(h, "]") {
		host, port = h[:i], h[i+1:]
	}
	// A port as a browser and the client write it (P12 review: :08443 passed here and stayed so in the connect string, while a device's
	// connectHost and a browser read 8443, so every connect failed 4401).
	if port != "" {
		if n, err := strconv.Atoi(port); err != nil || n < 1 || n > 65535 || strconv.Itoa(n) != port {
			return "", bad
		}
	}
	if _, err := netip.ParseAddr(strings.Trim(host, "[]")); err == nil {
		return h, nil // devauth.Host brackets an IPv6 address, and only that
	}
	// A name whose last label is a number (1.2.3, 010.010.000.060) is not a DNS name to a browser: the WHATWG URL parser reads it as an
	// IPv4 address (1.2.0.3, octal 8.8.0.48), so the device would dial another host than the one named here.
	last := host[strings.LastIndex(host, ".")+1:]
	if len(host) > 253 || !reDNSName.MatchString(host) || reNumericLabel.MatchString(last) {
		return "", bad
	}
	return h, nil
}

// iceURL is a STUN (kind "stun") or TURN ("turn") server's URL as a browser takes it (RFC 7064, 7065): stun[s]:host[:port], or
// turn[s]:host[:port][?transport=udp|tcp]. Its host[:port] is held to a public name's rules (P12 review: `stun:<gw.example>:3478`, a
// placeholder left in, passed, and devices were handed servers no browser could reach).
func iceURL(kind string) func(string) (string, error) {
	form := map[string]string{"stun": "stun[s]:host[:port]", "turn": "turn[s]:host[:port][?transport=udp|tcp]"}[kind]
	return func(s string) (string, error) {
		bad := fmt.Errorf("an item is not a %s URL (%s, the host a DNS name or an IP address)", strings.ToUpper(kind), form)
		m := reICE.FindStringSubmatch(s)
		if m == nil || strings.TrimSuffix(m[1], "s") != kind || (m[3] != "" && kind != "turn") {
			return "", bad
		}
		if _, err := publicName(m[2]); err != nil {
			return "", bad
		}
		return s, nil
	}
}

// origin is a browser origin, scheme://host[:port], in lower case; * and "null" are refused.
func origin(s string) (string, error) {
	u, err := url.Parse(s)
	if strings.Contains(s, "*") || err != nil || (u.Scheme != "https" && u.Scheme != "http") || u.Host == "" || u.Path != "" ||
		u.RawQuery != "" || u.Fragment != "" || u.User != nil {
		return "", errors.New("an origin must be scheme://host[:port], never * or null")
	}
	return strings.ToLower(u.Scheme + "://" + u.Host), nil
}

func addrPort(s string) (netip.AddrPort, bool) {
	ap, err := netip.ParseAddrPort(s)
	return ap, err == nil && ap.Port() != 0
}

func insideIPPort(s string) bool {
	ap, ok := addrPort(s)
	a := ap.Addr().Unmap()
	return ok && (a.IsPrivate() || a.IsLoopback())
}

func loopbackWS(s string) bool {
	u, err := url.Parse(s)
	if err != nil || (u.Scheme != "ws" && u.Scheme != "wss") || u.User != nil {
		return false
	}
	ap, ok := addrPort(u.Host)
	return ok && ap.Addr().Unmap().IsLoopback()
}

func insideHTTP(s string) bool {
	u, err := url.Parse(s)
	return err == nil && u.Scheme == "http" && u.User == nil && (u.Path == "" || u.Path == "/") && insideIPPort(u.Host)
}

func absolute(s string) bool { return filepath.IsAbs(s) && !strings.Contains(s, ":") }
