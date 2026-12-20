package config

import (
	"context"
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/rsa"
	"crypto/x509"
	"crypto/x509/pkix"
	"encoding/json"
	"encoding/pem"
	"fmt"
	"log/slog"
	"math/big"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"testing"
	"time"
)

const (
	testSecret = "TESTONLY gateway secret, protects nothing 0001"
	turnSecret = "TESTONLY turn secret, protects nothing 000000002"
)

// writeCert writes a self-signed pair valid until notAfter.
func writeCert(t *testing.T, dir string, notAfter time.Time) {
	t.Helper()
	key, _ := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	tmpl := &x509.Certificate{SerialNumber: big.NewInt(1), Subject: pkix.Name{CommonName: "10.10.0.60"}, NotBefore: time.Now().Add(-time.Hour),
		NotAfter: notAfter}
	der, err := x509.CreateCertificate(rand.Reader, tmpl, tmpl, &key.PublicKey, key)
	if err != nil {
		t.Fatal(err)
	}
	kder, _ := x509.MarshalPKCS8PrivateKey(key)
	os.WriteFile(filepath.Join(dir, "tls.crt"), pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: der}), 0o600)
	os.WriteFile(filepath.Join(dir, "tls.key"), pem.EncodeToMemory(&pem.Block{Type: "PRIVATE KEY", Bytes: kder}), 0o600)
}

// staging is the plan's staging configuration (§10.2), with a credentials directory holding every file.
func staging(t *testing.T) (map[string]string, string) {
	t.Helper()
	creds := t.TempDir()
	for name, v := range map[string]string{"secret": testSecret + "\n", "turn-secret": turnSecret, "agent-secret": "TESTONLY-agent-secret-protects-nothing-03\n"} {
		os.WriteFile(filepath.Join(creds, name), []byte(v), 0o600)
	}
	writeCert(t, creds, time.Now().Add(90*24*time.Hour))
	return map[string]string{
		"VOX_GATEWAY_INSTANCE_ID":   "3f6b2c1e-8a94-4d57-b0e3-6c2d9f1a7e48",
		"VOX_GATEWAY_PUBLIC_LISTEN": "10.10.0.60:8443",
		"VOX_GATEWAY_PUBLIC_NAMES":  "10.10.0.60:8443",
		"VOX_GATEWAY_ORIGINS":       "http://localhost:5183",
		"VOX_GATEWAY_ADMIN_LISTEN":  "10.10.0.60:8782",
		"VOX_GATEWAY_FS_WS":         "ws://127.0.0.1:5191",
		"VOX_GATEWAY_STUN_URLS":     "stun:10.10.0.60:3478",
		"VOX_GATEWAY_TURN_URLS":     "turn:10.10.0.60:3478?transport=udp,turn:10.10.0.60:3478?transport=tcp,turns:10.10.0.60:5349",
		"VOX_GATEWAY_TURN_TTL":      "4h",
		"VOX_GATEWAY_AGENT_URL":     "http://10.10.0.60:8780",
		"STATE_DIRECTORY":           "/var/lib/vox-gateway",
		"RUNTIME_DIRECTORY":         "/run/vox-gateway",
		"CREDENTIALS_DIRECTORY":     creds,
		"PATH":                      "/usr/bin",
	}, creds
}

func environ(m map[string]string) []string {
	var out []string
	for k, v := range m {
		out = append(out, k+"="+v)
	}
	return out
}

func TestTheStagingConfiguration(t *testing.T) {
	env, creds := staging(t)
	c, err := Load(environ(env))
	if err != nil {
		t.Fatal(err)
	}
	if c.InstanceID != env["VOX_GATEWAY_INSTANCE_ID"] || c.PublicNames[0] != "10.10.0.60:8443" || c.Origins[0] != "http://localhost:5183" ||
		len(c.TURNURLs) != 3 || c.TURNTTL != 4*time.Hour || c.ParkCode != "*5900" || c.PickupCode != "*{slot}" || c.MaxSilence != 168*time.Hour ||
		c.DrainMax != 300*time.Second || c.MaxSessions != 5000 || c.LogLevel != slog.LevelInfo || c.TLSCert != filepath.Join(creds, "tls.crt") {
		t.Fatalf("%+v", c)
	}
	if c.Secret.Reveal() != testSecret || !c.PreviousSecret.Empty() || len(c.Secrets()) != 1 {
		t.Fatal("the secret, with its final newline dropped")
	}
	os.WriteFile(filepath.Join(creds, "previous-secret"), []byte("TESTONLY previous secret, protects nothing 04"), 0o600)
	c, _ = Load(environ(env))
	if s := c.Secrets(); len(s) != 2 || s[1] != "TESTONLY previous secret, protects nothing 04" {
		t.Fatal("previous-secret is tried second")
	}
}

func TestSecretsNeverPrint(t *testing.T) {
	env, _ := staging(t)
	c, _ := Load(environ(env))
	var buf strings.Builder
	slog.New(slog.NewJSONHandler(&buf, nil)).Info("config", "secret", c.Secret, "cfg", c.TURNSecret)
	for _, out := range []string{fmt.Sprintf("%v %+v %#v %s", c, *c, c.AgentSecret, c.Secret), buf.String()} {
		for _, s := range []string{testSecret, turnSecret, "agent-secret-protects"} {
			if strings.Contains(out, s) {
				t.Fatalf("printed a secret: %s", out)
			}
		}
	}
}

func TestNamesAndOriginsAreMadeCanonical(t *testing.T) {
	env, _ := staging(t)
	env["VOX_GATEWAY_PUBLIC_NAMES"] = "GW1.Vox.Example:443, gw1.vox.example:8443,[fd00::60]:8443"
	env["VOX_GATEWAY_ORIGINS"] = "HTTPS://Vox.PhotonInd.com,http://localhost:5183"
	env["VOX_GATEWAY_EMERGENCY"] = "999,+44112"
	env["VOX_GATEWAY_LOG_LEVEL"] = "debug"
	env["VOX_GATEWAY_ADMIN_LISTEN"] = "[fd00::60]:8782"
	// STUN and TURN servers by name or address, each kept as written (a browser takes them so).
	turn := "turn:GW1.Vox.Example:3478?transport=udp,turns:gw1.vox.example:5349?transport=tcp,turn:[fd00::60]:3478,turns:gw1.vox.example"
	env["VOX_GATEWAY_TURN_URLS"], env["VOX_GATEWAY_STUN_URLS"] = turn, "stuns:gw1.vox.example:5349,stun:10.10.0.60"
	c, err := Load(environ(env))
	if err != nil {
		t.Fatal(err)
	}
	if strings.Join(c.PublicNames, " ") != "gw1.vox.example gw1.vox.example:8443 [fd00::60]:8443" ||
		strings.Join(c.Origins, " ") != "https://vox.photonind.com http://localhost:5183" || len(c.Emergency) != 2 || c.LogLevel != slog.LevelDebug {
		t.Fatalf("%q %q", c.PublicNames, c.Origins)
	}
	if strings.Join(c.TURNURLs, ",") != turn || strings.Join(c.STUNURLs, ",") != "stuns:gw1.vox.example:5349,stun:10.10.0.60" {
		t.Fatalf("%q %q", c.TURNURLs, c.STUNURLs)
	}
}

// TestEachRefusal: one setting wrong at a time, and the error names it (never a secret).
func TestEachRefusal(t *testing.T) {
	cases := []struct {
		name, value, want string
	}{
		{"VOX_GATEWAY_INSTANCE_ID", "", "VOX_GATEWAY_INSTANCE_ID is required"},
		{"VOX_GATEWAY_INSTANCE_ID", "3F6B2C1E-8A94-4D57-B0E3-6C2D9F1A7E48", "not a lower-case UUID"},
		{"VOX_GATEWAY_PUBLIC_LISTEN", "", "VOX_GATEWAY_PUBLIC_LISTEN is required"},
		{"VOX_GATEWAY_PUBLIC_LISTEN", "10.10.0.60", "is not host:port"},
		{"VOX_GATEWAY_PUBLIC_LISTEN", "gw.example:8443", "is not host:port"},
		{"VOX_GATEWAY_PUBLIC_LISTEN", "10.10.0.60:0", "is not host:port"},
		{"VOX_GATEWAY_PUBLIC_NAMES", "", "VOX_GATEWAY_PUBLIC_NAMES is required"},
		{"VOX_GATEWAY_PUBLIC_NAMES", "wss://10.10.0.60:8443/v1/device", "a name must be host or host:port"},
		{"VOX_GATEWAY_PUBLIC_NAMES", "10.10.0.60:84%43", "a name must be host or host:port"},
		// A host that is not a DNS name or an IP address (P12 review: a placeholder such as <gw.example> passed, and no device could
		// ever sign for it, since its URL holds the same characters only percent-encoded or not at all).
		{"VOX_GATEWAY_PUBLIC_NAMES", "<gw.example>:8443", "a name must be host or host:port"},
		{"VOX_GATEWAY_PUBLIC_NAMES", "gw_1.example:8443", "a name must be host or host:port"},
		{"VOX_GATEWAY_PUBLIC_NAMES", "-gw.example", "a name must be host or host:port"},
		{"VOX_GATEWAY_PUBLIC_NAMES", "gw..example", "a name must be host or host:port"},
		{"VOX_GATEWAY_PUBLIC_NAMES", "gw.example:0", "a name must be host or host:port"},
		{"VOX_GATEWAY_PUBLIC_NAMES", "gw.example:65536", "a name must be host or host:port"},
		// P12 review: a port a browser reads otherwise, and a host a browser reads as an IPv4 address (WHATWG "ends in a number").
		{"VOX_GATEWAY_PUBLIC_NAMES", "gw.example:08443", "a name must be host or host:port"},
		{"VOX_GATEWAY_PUBLIC_NAMES", "gw.example:00443", "a name must be host or host:port"},
		{"VOX_GATEWAY_PUBLIC_NAMES", "010.010.000.060:8443", "a name must be host or host:port"},
		{"VOX_GATEWAY_PUBLIC_NAMES", "1.2.3:8443", "a name must be host or host:port"},
		{"VOX_GATEWAY_PUBLIC_NAMES", "gw.0x1f:8443", "a name must be host or host:port"},
		{"VOX_GATEWAY_PUBLIC_NAMES", "4294967295", "a name must be host or host:port"},
		{"VOX_GATEWAY_PUBLIC_NAMES", strings.Repeat("a,", 16) + "a", "holds more than 16 items"},
		{"VOX_GATEWAY_ORIGINS", "*", "never * or null"},
		{"VOX_GATEWAY_ORIGINS", "https://*.photonind.com", "never * or null"},
		{"VOX_GATEWAY_ORIGINS", "null", "never * or null"},
		{"VOX_GATEWAY_ORIGINS", "https://vox.photonind.com/app", "never * or null"},
		{"VOX_GATEWAY_ORIGINS", "%zz", "never * or null"},
		{"VOX_GATEWAY_ADMIN_LISTEN", "", "VOX_GATEWAY_ADMIN_LISTEN is required"},
		{"VOX_GATEWAY_ADMIN_LISTEN", "0.0.0.0:8782", "never a wildcard or a public address"},
		{"VOX_GATEWAY_ADMIN_LISTEN", "[::]:8782", "never a wildcard or a public address"},
		{"VOX_GATEWAY_ADMIN_LISTEN", ":8782", "never a wildcard or a public address"},
		{"VOX_GATEWAY_ADMIN_LISTEN", "144.202.2.169:8782", "never a wildcard or a public address"},
		{"VOX_GATEWAY_ADMIN_LISTEN", "gw.internal:8782", "never a wildcard or a public address"},
		{"VOX_GATEWAY_ADMIN_LISTEN", "10.10.0.60:0", "never a wildcard or a public address"},
		{"VOX_GATEWAY_FS_WS", "ws://10.10.0.60:5191", "on a loopback address"},
		{"VOX_GATEWAY_FS_WS", "ws://localhost:5191", "on a loopback address"},
		{"VOX_GATEWAY_FS_WS", "http://127.0.0.1:5191", "on a loopback address"},
		{"VOX_GATEWAY_FS_WS", "ws://u:p@127.0.0.1:5191", "on a loopback address"},
		{"VOX_GATEWAY_FS_WS", "%zz", "on a loopback address"},
		{"VOX_GATEWAY_STUN_URLS", "turn:10.10.0.60:3478", "an item is not a STUN URL"},
		{"VOX_GATEWAY_TURN_URLS", "stun:10.10.0.60:3478", "an item is not a TURN URL"},
		// P12 review: the host and port held to a public name's rules (a placeholder left in passed), the transport only udp or tcp.
		{"VOX_GATEWAY_STUN_URLS", "stun:<live-a.gw.photoninfra.xyz>:3478", "an item is not a STUN URL"},
		{"VOX_GATEWAY_TURN_URLS", "turn:<live-a.gw.photoninfra.xyz>:3478?transport=udp", "an item is not a TURN URL"},
		{"VOX_GATEWAY_TURN_URLS", "turns:gw.example:5349?transport=tcp,turn:<gw.example>:3478", "an item is not a TURN URL"},
		{"VOX_GATEWAY_STUN_URLS", "stun:gw.example:3478?transport=udp", "an item is not a STUN URL"},
		{"VOX_GATEWAY_TURN_URLS", "turn:gw.example:3478?transport=sctp", "an item is not a TURN URL"},
		{"VOX_GATEWAY_TURN_URLS", "turn:gw.example:03478", "an item is not a TURN URL"},
		{"VOX_GATEWAY_TURN_URLS", "turn:gw.example:0", "an item is not a TURN URL"},
		{"VOX_GATEWAY_TURN_URLS", "turn:user@gw.example:3478", "an item is not a TURN URL"},
		{"VOX_GATEWAY_STUN_URLS", "stun:", "an item is not a STUN URL"},
		{"VOX_GATEWAY_STUN_URLS", "stun:" + strings.Repeat("a", 251), "an item is not a STUN URL"},
		{"VOX_GATEWAY_TURN_URLS", "turn:a,turn:b,turn:c,turn:d,turn:e", "holds more than 4 items"},
		{"VOX_GATEWAY_TURN_TTL", "30s", "VOX_GATEWAY_TURN_TTL must be a whole number of seconds"},
		{"VOX_GATEWAY_TURN_TTL", "4h0m0.5s", "VOX_GATEWAY_TURN_TTL must be a whole number of seconds"},
		{"VOX_GATEWAY_TURN_TTL", "four hours", "VOX_GATEWAY_TURN_TTL must be a whole number of seconds"},
		{"VOX_GATEWAY_AGENT_URL", "", "VOX_GATEWAY_AGENT_URL is required"},
		{"VOX_GATEWAY_AGENT_URL", "http://144.202.2.169:8780", "on a private or loopback address"},
		{"VOX_GATEWAY_AGENT_URL", "https://10.10.0.60:8780", "on a private or loopback address"},
		{"VOX_GATEWAY_AGENT_URL", "http://10.10.0.60:8780/v1", "on a private or loopback address"},
		{"VOX_GATEWAY_AGENT_URL", "%zz", "on a private or loopback address"},
		{"VOX_GATEWAY_PARK_CODE", "park", "is not a feature code"},
		{"VOX_GATEWAY_PICKUP_TEMPLATE", "*5901", "around one {slot}"},
		{"VOX_GATEWAY_PICKUP_TEMPLATE", "*{slot}{slot}", "around one {slot}"},
		{"VOX_GATEWAY_EMERGENCY", "911;933", "not in the form"},
		{"VOX_GATEWAY_REGISTRY_MAX_SILENCE", "1m", "VOX_GATEWAY_REGISTRY_MAX_SILENCE must be"},
		{"VOX_GATEWAY_DRAIN_MAX", "2h", "VOX_GATEWAY_DRAIN_MAX must be"},
		{"VOX_GATEWAY_MAX_SESSIONS", "0", "VOX_GATEWAY_MAX_SESSIONS must be a whole number from 1 to 100000"},
		{"VOX_GATEWAY_MAX_SESSIONS", "lots", "VOX_GATEWAY_MAX_SESSIONS must be a whole number"},
		{"VOX_GATEWAY_LOG_LEVEL", "trace", "VOX_GATEWAY_LOG_LEVEL is debug, info, warn or error"},
		{"STATE_DIRECTORY", "", "STATE_DIRECTORY is required"},
		{"STATE_DIRECTORY", "/var/lib/a:/var/lib/b", "STATE_DIRECTORY must be an absolute path"},
		{"RUNTIME_DIRECTORY", "run", "RUNTIME_DIRECTORY must be an absolute path"},
		{"CREDENTIALS_DIRECTORY", "", "CREDENTIALS_DIRECTORY is required"},
		{"VOX_GATEWAY_SECRET", testSecret, "VOX_GATEWAY_SECRET is not a setting (credentials come from LoadCredential=, never the environment)"},
		{"VOX_GATEWAY_ORIGIN", "http://localhost:5183", "VOX_GATEWAY_ORIGIN is not a setting"},
	}
	for _, c := range cases {
		env, _ := staging(t)
		env[c.name] = c.value
		_, err := Load(environ(env))
		if err == nil || !strings.Contains(err.Error(), c.want) {
			t.Errorf("%s=%q: %v", c.name, c.value, err)
		}
		if err != nil && strings.Contains(err.Error(), testSecret) {
			t.Errorf("%s: the error holds the secret", c.name)
		}
	}
}

func TestEachCredentialRefusal(t *testing.T) {
	cases := []struct {
		file, content, want string
		remove              bool
	}{
		{"secret", "", "credential secret cannot be read", true},
		{"secret", "short\n", "credential secret must be one line of 32 or more characters", false},
		{"secret", strings.Repeat("a", 31) + "\n", "credential secret must be one line", false},
		{"secret", strings.Repeat("a", 32) + "\nsecond line", "credential secret must be one line", false},
		{"secret", strings.Repeat("a", 31) + "\xff", "credential secret must be one line", false},
		{"previous-secret", "short", "credential previous-secret must be one line", false},
		{"turn-secret", "", "credential turn-secret cannot be read", true},
		{"agent-secret", strings.Repeat("a", 40) + "\t", "credential agent-secret must be one line", false},
		{"tls.crt", "", "credential tls.crt is missing (there is no plaintext mode)", true},
		{"tls.key", "", "credential tls.key is missing", true},
	}
	for _, c := range cases {
		env, creds := staging(t)
		p := filepath.Join(creds, c.file)
		if c.remove {
			os.Remove(p)
		} else {
			os.WriteFile(p, []byte(c.content), 0o600)
		}
		if _, err := Load(environ(env)); err == nil || !strings.Contains(err.Error(), c.want) {
			t.Errorf("%s: %v", c.file, err)
		}
	}
	env, creds := staging(t)
	os.Mkdir(filepath.Join(creds, "previous-secret"), 0o700) // there, but not a file
	if _, err := Load(environ(env)); err == nil || !strings.Contains(err.Error(), "credential previous-secret cannot be read") {
		t.Errorf("previous-secret a directory: %v", err)
	}
	// A secret of 32 characters with a CRLF ending is accepted without it.
	env, creds = staging(t)
	os.WriteFile(filepath.Join(creds, "secret"), []byte(strings.Repeat("é", 32)+"\r\n"), 0o600)
	if c, err := Load(environ(env)); err != nil || c.Secret.Reveal() != strings.Repeat("é", 32) {
		t.Errorf("32 characters (not bytes): %v", err)
	}
}

func TestEveryProblemIsReportedAtOnce(t *testing.T) {
	_, err := Load([]string{"VOX_GATEWAY_TURN_TTL=1s", "NOEQUALS"})
	for _, want := range []string{"VOX_GATEWAY_INSTANCE_ID is required", "VOX_GATEWAY_ADMIN_LISTEN is required", "VOX_GATEWAY_TURN_TTL must be",
		"CREDENTIALS_DIRECTORY is required"} {
		if err == nil || !strings.Contains(err.Error(), want) {
			t.Errorf("missing %q in %v", want, err)
		}
	}
}

func TestVersionDefaultsToDev(t *testing.T) {
	if Version != "dev" {
		t.Fatalf("Version = %q without -ldflags, want %q", Version, "dev")
	}
}

func TestTheCertificateReloadsWhenItChanges(t *testing.T) {
	dir := t.TempDir()
	first := time.Now().Add(30 * 24 * time.Hour).Truncate(time.Second)
	writeCert(t, dir, first)
	c, err := LoadCertificate(filepath.Join(dir, "tls.crt"), filepath.Join(dir, "tls.key"))
	if err != nil {
		t.Fatal(err)
	}
	if !c.NotAfter().Equal(first) {
		t.Fatalf("not_after %v", c.NotAfter())
	}
	if changed, err := c.Reload(); changed || err != nil {
		t.Fatal("reloaded an unchanged pair")
	}
	got, _ := c.GetCertificate(nil)
	if got == nil || got.Leaf == nil {
		t.Fatal("no certificate")
	}
	// A renewal: new files with a newer mtime.
	second := first.Add(60 * 24 * time.Hour)
	writeCert(t, dir, second)
	future := time.Now().Add(time.Minute)
	os.Chtimes(filepath.Join(dir, "tls.crt"), future, future)
	if changed, err := c.Reload(); !changed || err != nil || !c.NotAfter().Equal(second) {
		t.Fatalf("renewal: %v %v %v", changed, err, c.NotAfter())
	}
	// A half-written renewal keeps the old pair.
	os.WriteFile(filepath.Join(dir, "tls.key"), []byte("garbage"), 0o600)
	os.Chtimes(filepath.Join(dir, "tls.key"), future.Add(time.Minute), future.Add(time.Minute))
	if changed, err := c.Reload(); changed || err == nil || !c.NotAfter().Equal(second) {
		t.Fatalf("a bad pair: %v %v", changed, err)
	}
	os.Remove(filepath.Join(dir, "tls.crt"))
	if _, err := c.Reload(); err == nil {
		t.Fatal("a missing file")
	}
	if _, err := LoadCertificate(filepath.Join(dir, "tls.crt"), filepath.Join(dir, "tls.key")); err == nil {
		t.Fatal("loaded without a certificate")
	}
}

func TestWatchReportsChangesUntilStopped(t *testing.T) {
	dir := t.TempDir()
	writeCert(t, dir, time.Now().Add(time.Hour))
	c, _ := LoadCertificate(filepath.Join(dir, "tls.crt"), filepath.Join(dir, "tls.key"))
	ctx, cancel := context.WithCancel(context.Background())
	var mu sync.Mutex
	var reports []string
	done := make(chan struct{})
	go func() {
		c.Watch(ctx, 5*time.Millisecond, func(changed bool, err error) {
			mu.Lock()
			reports = append(reports, fmt.Sprint(changed, err != nil))
			mu.Unlock()
		})
		close(done)
	}()
	time.Sleep(20 * time.Millisecond)
	writeCert(t, dir, time.Now().Add(2*time.Hour))
	future := time.Now().Add(time.Minute)
	os.Chtimes(filepath.Join(dir, "tls.crt"), future, future)
	deadline := time.Now().Add(2 * time.Second)
	for {
		mu.Lock()
		n := len(reports)
		mu.Unlock()
		if n > 0 || time.Now().After(deadline) {
			break
		}
		time.Sleep(5 * time.Millisecond)
	}
	cancel()
	<-done
	mu.Lock()
	defer mu.Unlock()
	if len(reports) == 0 || reports[0] != "true false" {
		t.Fatalf("reports %v", reports)
	}
}

// ---- the push credential (A3): optional, and when present it must be a service account key file ----

func serviceAccountFile(t *testing.T) []byte {
	t.Helper()
	key, err := rsa.GenerateKey(rand.Reader, 2048)
	if err != nil {
		t.Fatal(err)
	}
	der, _ := x509.MarshalPKCS8PrivateKey(key)
	b, _ := json.Marshal(map[string]string{"type": "service_account", "project_id": "photonvox-test", "private_key_id": "0123456789abcdef",
		"private_key": string(pem.EncodeToMemory(&pem.Block{Type: "PRIVATE KEY", Bytes: der})), "client_email": "vox@photonvox-test.iam.gserviceaccount.com",
		"token_uri": "https://oauth2.googleapis.com/token"})
	return b
}

func TestTheFCMServiceAccountIsAnOptionalCredentialThatIsReadAndNeverPrints(t *testing.T) {
	env, creds := staging(t)
	if c, err := Load(environ(env)); err != nil || c.FCMAccount != nil {
		t.Fatalf("with no push credential the gateway wakes nothing: %v", err)
	}
	os.WriteFile(filepath.Join(creds, "fcm-service-account"), serviceAccountFile(t), 0o600)
	c, err := Load(environ(env))
	if err != nil || c.FCMAccount == nil || c.FCMAccount.ProjectID != "photonvox-test" {
		t.Fatalf("%v", err)
	}
	var buf strings.Builder
	slog.New(slog.NewJSONHandler(&buf, nil)).Info("config", "fcm", c.FCMAccount)
	for _, out := range []string{fmt.Sprintf("%v %+v %#v %s", c, *c, c.FCMAccount, c.FCMAccount), buf.String()} {
		if strings.Contains(out, "BEGIN") || strings.Contains(out, "photonvox-test") || strings.Contains(out, "0123456789abcdef") {
			t.Fatalf("printed the service account: %s", out)
		}
	}
}

func TestAServiceAccountThatIsNotOneIsRefusedByNameNotByContent(t *testing.T) {
	for name, body := range map[string]string{"not json": "{ BEGINSECRETMATERIAL", "not an account": `{"type":"authorized_user"}`} {
		env, creds := staging(t)
		os.WriteFile(filepath.Join(creds, "fcm-service-account"), []byte(body), 0o600)
		_, err := Load(environ(env))
		if err == nil || !strings.Contains(err.Error(), "credential fcm-service-account: ") || strings.Contains(err.Error(), "BEGINSECRET") {
			t.Errorf("%s: %v", name, err)
		}
	}
	env, creds := staging(t)
	os.Mkdir(filepath.Join(creds, "fcm-service-account"), 0o700) // there, but not a file
	if _, err := Load(environ(env)); err == nil || !strings.Contains(err.Error(), "credential fcm-service-account cannot be read") {
		t.Errorf("a directory: %v", err)
	}
}
