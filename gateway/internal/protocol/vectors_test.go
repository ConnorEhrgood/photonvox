package protocol

// The contracts' vectors with Go's standard library (docs/A1-PLAN.md P1, §6.3–6.4): the connect, enroll and pair strings and their
// signatures (RFC 6979, so Go reproduces them byte for byte), strict base64url, the connect host, pairing codes, the registry seal, the
// X-PhotonVox-Signature header and the TURN credential. These are reference reproductions: P5's devauth, registry, admin and turn packages
// run their own code against the same files.

import (
	"crypto"
	"crypto/aes"
	"crypto/cipher"
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/hkdf"
	"crypto/hmac"
	"crypto/sha1"
	"crypto/sha256"
	"crypto/x509"
	"encoding/asn1"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"math"
	"math/big"
	"net/url"
	"os"
	"path/filepath"
	"regexp"
	"strconv"
	"strings"
	"testing"
)

type callingVectors struct {
	Keys       map[string]testKey  `json:"keys"`
	Labels     map[string]string   `json:"labels"`
	Fields     map[string][]string `json:"fields"`
	Signatures []struct {
		Name   string         `json:"name"`
		Label  string         `json:"label"`
		Fields map[string]any `json:"fields"`
		String string         `json:"string"`
		Key    string         `json:"key"`
		Sig    string         `json:"sig"`
		Valid  bool           `json:"valid"`
	} `json:"signatures"`
	Base64URL []struct {
		Text string  `json:"text"`
		Hex  *string `json:"hex"`
	} `json:"base64url"`
	Hosts []struct{ URL, Host string } `json:"hosts"`
	Codes []struct {
		Typed      string  `json:"typed"`
		Normalized *string `json:"normalized"`
	} `json:"codes"`
}

type testKey struct {
	Label     string            `json:"label"`
	DHex      string            `json:"d_hex"`
	PKCS8     string            `json:"pkcs8"`
	SPKI      string            `json:"spki"`
	KeySHA256 string            `json:"key_sha256"`
	JWK       map[string]string `json:"jwk"`
}

func readVectors(t *testing.T, path string, into any) {
	t.Helper()
	raw, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	dec := json.NewDecoder(strings.NewReader(string(raw)))
	dec.UseNumber()
	if err := dec.Decode(into); err != nil {
		t.Fatalf("%s: %v", path, err)
	}
}

// b64uStrict is the only base64url either contract accepts: no padding, nothing but the 64 characters (Go's decoder skips \r and \n even
// in Strict mode, so they are refused first), and no stray bits.
func b64uStrict(s string) ([]byte, bool) {
	if !regexp.MustCompile(`^[A-Za-z0-9_-]*$`).MatchString(s) {
		return nil, false
	}
	b, err := base64.RawURLEncoding.Strict().DecodeString(s)
	return b, err == nil
}

func b64u(b []byte) string { return base64.RawURLEncoding.EncodeToString(b) }

func mustB64u(t *testing.T, s string) []byte {
	t.Helper()
	b, ok := b64uStrict(s)
	if !ok {
		t.Fatalf("not base64url: %q", s)
	}
	return b
}

func verifyP1363(pub *ecdsa.PublicKey, message, sig string) bool {
	raw, ok := b64uStrict(sig)
	if !ok || len(raw) != 64 {
		return false
	}
	digest := sha256.Sum256([]byte(message))
	return ecdsa.Verify(pub, digest[:], new(big.Int).SetBytes(raw[:32]), new(big.Int).SetBytes(raw[32:]))
}

func signingString(v callingVectors, label string, fields map[string]any) string {
	parts := []string{v.Labels[label]}
	for _, f := range v.Fields[label] {
		parts = append(parts, fmt.Sprint(fields[f]))
	}
	return strings.Join(parts, "\n")
}

func TestTheTestOnlyKeysFollowFromTheirLabels(t *testing.T) {
	var v callingVectors
	readVectors(t, filepath.Join(callingDir, "vectors.json"), &v)
	for name, k := range v.Keys {
		t.Run(name, func(t *testing.T) {
			if !strings.Contains(k.Label, "TEST-ONLY") {
				t.Fatal("not marked TEST-ONLY")
			}
			d := sha256.Sum256([]byte(k.Label))
			priv, err := ecdsa.ParseRawPrivateKey(elliptic.P256(), d[:])
			if err != nil {
				t.Fatal(err)
			}
			if hex.EncodeToString(d[:]) != k.DHex {
				t.Fatal("d")
			}
			parsed, err := x509.ParsePKCS8PrivateKey(mustB64u(t, k.PKCS8))
			if err != nil || !parsed.(*ecdsa.PrivateKey).Equal(priv) {
				t.Fatalf("pkcs8: %v", err)
			}
			spki, err := x509.MarshalPKIXPublicKey(&priv.PublicKey)
			if err != nil {
				t.Fatal(err)
			}
			if b64u(spki) != k.SPKI || len(spki) != 91 {
				t.Fatalf("spki %s", b64u(spki))
			}
			if sum := sha256.Sum256(spki); hex.EncodeToString(sum[:]) != k.KeySHA256 {
				t.Fatal("key_sha256")
			}
			point, _ := priv.PublicKey.Bytes() // 0x04 || X || Y
			if k.JWK["x"] != b64u(point[1:33]) || k.JWK["y"] != b64u(point[33:]) || k.JWK["crv"] != "P-256" || k.JWK["kty"] != "EC" {
				t.Fatal("jwk")
			}
		})
	}
}

func TestEverySignatureVectorReproduces(t *testing.T) {
	var v callingVectors
	readVectors(t, filepath.Join(callingDir, "vectors.json"), &v)
	short := 0
	for _, c := range v.Signatures {
		if raw, ok := b64uStrict(c.Sig); c.Valid && ok && len(raw) == 64 && (raw[0] == 0 || raw[32] == 0) {
			short++
		}
	}
	if short == 0 {
		t.Error("no valid signature has an r or s shorter than 32 bytes, so a P1363 encoder that forgets to pad would pass")
	}
	for _, c := range v.Signatures {
		t.Run(c.Name, func(t *testing.T) {
			if got := signingString(v, c.Label, c.Fields); got != c.String {
				t.Fatalf("signing string\n%q\nwant\n%q", got, c.String)
			}
			k := v.Keys[c.Key]
			pubAny, err := x509.ParsePKIXPublicKey(mustB64u(t, k.SPKI))
			if err != nil {
				t.Fatal(err)
			}
			pub := pubAny.(*ecdsa.PublicKey)
			if got := verifyP1363(pub, c.String, c.Sig); got != c.Valid {
				t.Fatalf("verify gave %v", got)
			}
			if !c.Valid {
				return
			}
			// RFC 6979: a nil random source signs deterministically, and Python's deterministic_signing made the vector.
			privAny, err := x509.ParsePKCS8PrivateKey(mustB64u(t, k.PKCS8))
			if err != nil {
				t.Fatal(err)
			}
			digest := sha256.Sum256([]byte(c.String))
			der, err := privAny.(*ecdsa.PrivateKey).Sign(nil, digest[:], crypto.SHA256)
			if err != nil {
				t.Fatal(err)
			}
			var rs struct{ R, S *big.Int }
			if _, err := asn1.Unmarshal(der, &rs); err != nil {
				t.Fatal(err)
			}
			p1363 := append(rs.R.FillBytes(make([]byte, 32)), rs.S.FillBytes(make([]byte, 32))...)
			if b64u(p1363) != c.Sig {
				t.Fatalf("signed %s", b64u(p1363))
			}
			if !patSignature.re.MatchString(c.Sig) {
				t.Fatal("the contract's signature pattern refuses it")
			}
		})
	}
}

func TestBase64URLIsStrict(t *testing.T) {
	var v callingVectors
	readVectors(t, filepath.Join(callingDir, "vectors.json"), &v)
	for _, c := range v.Base64URL {
		b, ok := b64uStrict(c.Text)
		switch {
		case c.Hex == nil && ok:
			t.Errorf("%q decoded; it must be refused", c.Text)
		case c.Hex != nil && (!ok || hex.EncodeToString(b) != *c.Hex):
			t.Errorf("%q gave %x, %v", c.Text, b, ok)
		}
	}
}

// hostOf is the connect string's host: the device's stored URL's host in lower case, with :port unless the port is 443.
func hostOf(raw string) (string, error) {
	u, err := url.Parse(raw)
	if err != nil {
		return "", err
	}
	name := strings.ToLower(u.Hostname())
	if strings.Contains(name, ":") {
		name = "[" + name + "]"
	}
	if p := u.Port(); p != "" && p != "443" {
		return name + ":" + p, nil
	}
	return name, nil
}

func TestTheConnectHostComesFromTheDevicesOwnURL(t *testing.T) {
	var v callingVectors
	readVectors(t, filepath.Join(callingDir, "vectors.json"), &v)
	for _, c := range v.Hosts {
		if got, err := hostOf(c.URL); err != nil || got != c.Host {
			t.Errorf("%s: %q (%v), want %q", c.URL, got, err, c.Host)
		}
	}
}

func normalizeCode(typed string) (string, bool) {
	bare := strings.NewReplacer("-", "", " ", "").Replace(typed)
	if !regexp.MustCompile(`^[A-Za-z0-9]{8}$`).MatchString(bare) {
		return "", false
	}
	bare = strings.ToUpper(bare)
	for _, c := range bare {
		if !strings.ContainsRune("ABCDEFGHJKLMNPQRSTUVWXYZ23456789", c) {
			return "", false
		}
	}
	return bare, true
}

func TestPairingCodesNormalizeTheSameEverywhere(t *testing.T) {
	var v callingVectors
	readVectors(t, filepath.Join(callingDir, "vectors.json"), &v)
	for _, c := range v.Codes {
		got, ok := normalizeCode(c.Typed)
		if (c.Normalized == nil) == ok || (ok && got != *c.Normalized) {
			t.Errorf("%q gave %q, %v", c.Typed, got, ok)
		}
	}
}

// ---- contract/gateway/v1 ----

var gatewayDir = filepath.Join("..", "..", "..", "contract", "gateway", "v1")

type sealCase struct {
	Name      string `json:"name"`
	Secret    string `json:"secret"`
	AAD       string `json:"aad"`
	Sealed    string `json:"sealed"`
	Plaintext string `json:"plaintext"`
}

type gatewayVectors struct {
	Secrets map[string]string `json:"secrets"`
	HKDF    struct {
		Salt   string            `json:"salt"`
		Info   string            `json:"info"`
		Length int               `json:"length"`
		Keys   map[string]string `json:"keys"`
	} `json:"hkdf"`
	Seal struct {
		Secret     string      `json:"secret"`
		InstanceID string      `json:"instance_id"`
		Domain     string      `json:"domain"`
		Revision   json.Number `json:"revision"`
		AAD        string      `json:"aad"`
		NonceHex   string      `json:"nonce_hex"`
		Plaintext  string      `json:"plaintext"`
		Sealed     string      `json:"sealed"`
	} `json:"seal"`
	Opens      []sealCase `json:"opens"`
	Refused    []sealCase `json:"refused"`
	Signatures []struct {
		Secret, Method, Path, Body, N, Header string
		T                                     int64
	} `json:"signatures"`
	Implausible []struct {
		Why    string `json:"why"`
		Now    int64  `json:"now"`
		Header string `json:"header"`
	} `json:"implausible"`
	Plausible []struct {
		Why    string `json:"why"`
		Now    int64  `json:"now"`
		Header string `json:"header"`
	} `json:"plausible"`
	TURN struct {
		Secret     string `json:"secret"`
		Now        int64  `json:"now"`
		TTLS       int64  `json:"ttl_s"`
		RandomHex  string `json:"random_hex"`
		Username   string `json:"username"`
		Credential string `json:"credential"`
	} `json:"turn"`
}

func registryKey(t *testing.T, secret string) []byte {
	t.Helper()
	k, err := hkdf.Key(sha256.New, []byte(secret), []byte("photonvox-gateway"), "registry.v1", 32)
	if err != nil {
		t.Fatal(err)
	}
	return k
}

func gcm(t *testing.T, key []byte) cipher.AEAD {
	t.Helper()
	block, err := aes.NewCipher(key)
	if err != nil {
		t.Fatal(err)
	}
	a, err := cipher.NewGCM(block)
	if err != nil {
		t.Fatal(err)
	}
	return a
}

func open(t *testing.T, v gatewayVectors, c sealCase) (string, bool) {
	raw, ok := b64uStrict(c.Sealed)
	if !ok || len(raw) < 12+16 {
		return "", false
	}
	pt, err := gcm(t, registryKey(t, v.Secrets[c.Secret])).Open(nil, raw[:12], raw[12:], []byte(c.AAD))
	return string(pt), err == nil
}

func TestTheRegistrySealReproducesAndOpensOnlyWithEverythingRight(t *testing.T) {
	var v gatewayVectors
	readVectors(t, filepath.Join(gatewayDir, "vectors.json"), &v)
	if v.HKDF.Salt != "photonvox-gateway" || v.HKDF.Info != "registry.v1" || v.HKDF.Length != 32 {
		t.Fatal("hkdf parameters")
	}
	for name, want := range v.HKDF.Keys {
		if hex.EncodeToString(registryKey(t, v.Secrets[name])) != want {
			t.Errorf("hkdf %s", name)
		}
	}
	s := v.Seal
	if s.AAD != "photonvox-registry.v1\n"+s.InstanceID+"\n"+s.Domain+"\n"+s.Revision.String() {
		t.Fatal("aad")
	}
	nonce, _ := hex.DecodeString(s.NonceHex)
	sealed := b64u(gcm(t, registryKey(t, v.Secrets[s.Secret])).Seal(append([]byte{}, nonce...), nonce, []byte(s.Plaintext), []byte(s.AAD)))
	if sealed != s.Sealed {
		t.Fatal("seal differs")
	}
	if pt, ok := open(t, v, sealCase{Secret: s.Secret, AAD: s.AAD, Sealed: s.Sealed}); !ok || pt != s.Plaintext {
		t.Fatal("does not open")
	}
	for _, c := range v.Opens {
		if pt, ok := open(t, v, c); !ok || pt != c.Plaintext {
			t.Errorf("%s: does not open", c.Name)
		}
	}
	for _, c := range v.Refused {
		if _, ok := open(t, v, c); ok {
			t.Errorf("%s: opened", c.Name)
		}
	}
}

func TestTheSealedRegistryAndItsEnvelopeAreTheSamples(t *testing.T) {
	var v gatewayVectors
	readVectors(t, filepath.Join(gatewayDir, "vectors.json"), &v)
	reg, err := os.ReadFile(filepath.Join(gatewayDir, "samples", "registry.1.json"))
	if err != nil {
		t.Fatal(err)
	}
	if !sameJSON(t, reg, []byte(v.Seal.Plaintext)) {
		t.Fatal("the plaintext is not samples/registry.1.json")
	}
	env, err := os.ReadFile(filepath.Join(gatewayDir, "samples", "envelope.1.json"))
	if err != nil {
		t.Fatal(err)
	}
	want, _ := json.Marshal(map[string]any{"instance_id": v.Seal.InstanceID, "revision": v.Seal.Revision, "sealed": v.Seal.Sealed})
	if !sameJSON(t, env, want) {
		t.Fatal("samples/envelope.1.json does not carry the seal")
	}
}

func signHeader(secret, method, path, body string, t int64, nonce string) string {
	m := hmac.New(sha256.New, []byte(secret))
	fmt.Fprintf(m, "%d.%s.%s.%s.%s", t, nonce, method, path, body)
	return fmt.Sprintf("t=%d,n=%s,v1=%s", t, nonce, hex.EncodeToString(m.Sum(nil)))
}

// plausible is vox_agent.plausible: well formed, within ±300 s, a 16-64 lower-case hex nonce. The gateway checks it before reading a body.
func plausible(header string, now int64) bool {
	parts := map[string]string{}
	for _, p := range strings.Split(header, ",") {
		k, val, ok := strings.Cut(p, "=")
		if !ok {
			return false
		}
		parts[k] = val
	}
	t, err := strconv.ParseInt(parts["t"], 10, 64)
	_, hasMAC := parts["v1"]
	if err != nil || !hasMAC {
		return false
	}
	return math.Abs(float64(now-t)) <= 300 && regexp.MustCompile(`^[0-9a-f]{16,64}$`).MatchString(parts["n"])
}

func TestTheSignatureHeader(t *testing.T) {
	var v gatewayVectors
	readVectors(t, filepath.Join(gatewayDir, "vectors.json"), &v)
	for _, c := range v.Signatures {
		if got := signHeader(v.Secrets[c.Secret], c.Method, c.Path, c.Body, c.T, c.N); got != c.Header {
			t.Errorf("%s %s: %s", c.Method, c.Path, got)
		}
		if !plausible(c.Header, c.T) {
			t.Errorf("%s %s: not plausible", c.Method, c.Path)
		}
	}
	for _, c := range v.Implausible {
		if plausible(c.Header, c.Now) {
			t.Errorf("%s: plausible", c.Why)
		}
	}
	for _, c := range v.Plausible {
		if !plausible(c.Header, c.Now) {
			t.Errorf("%s: not plausible", c.Why)
		}
	}
}

func TestTheTURNCredential(t *testing.T) {
	var v gatewayVectors
	readVectors(t, filepath.Join(gatewayDir, "vectors.json"), &v)
	c := v.TURN
	if c.Username != fmt.Sprintf("%d:%s", c.Now+c.TTLS, c.RandomHex) || c.TTLS != 4*3600 {
		t.Fatal("username")
	}
	m := hmac.New(sha1.New, []byte(c.Secret))
	m.Write([]byte(c.Username))
	if base64.StdEncoding.EncodeToString(m.Sum(nil)) != c.Credential {
		t.Fatal("credential")
	}
}
