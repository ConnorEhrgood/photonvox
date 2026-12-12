package devauth

import (
	"bytes"
	"crypto"
	"crypto/ecdh"
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/sha256"
	"crypto/x509"
	"encoding/asn1"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"math/big"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"testing/iotest"
	"time"
)

var callingDir = filepath.Join("..", "..", "..", "contract", "calling", "v1")

type vectors struct {
	Keys map[string]struct{ SPKI, PKCS8 string } `json:"keys"`
	Sigs []struct {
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
}

func load(t testing.TB) vectors {
	t.Helper()
	raw, err := os.ReadFile(filepath.Join(callingDir, "vectors.json"))
	if err != nil {
		t.Fatal(err)
	}
	var v vectors
	if err := json.Unmarshal(raw, &v); err != nil {
		t.Fatal(err)
	}
	return v
}

func b64u(b []byte) string { return base64.RawURLEncoding.EncodeToString(b) }

func TestBase64URLIsStrict(t *testing.T) {
	for _, c := range load(t).Base64URL {
		b, ok := Base64URL(c.Text)
		switch {
		case c.Hex == nil && ok:
			t.Errorf("%q decoded; it must be refused", c.Text)
		case c.Hex != nil && (!ok || hex.EncodeToString(b) != *c.Hex):
			t.Errorf("%q gave %x, %v", c.Text, b, ok)
		}
	}
	for _, s := range []string{"AQ\rID", "AQ+D", "AQ/D", "AQ=D"} {
		if _, ok := Base64URL(s); ok {
			t.Errorf("%q decoded", s)
		}
	}
}

func TestTheVectorKeysParse(t *testing.T) {
	for name, k := range load(t).Keys {
		pub, err := ParseSPKI(k.SPKI)
		if err != nil {
			t.Fatalf("%s: %v", name, err)
		}
		der, _ := x509.MarshalPKIXPublicKey(pub)
		if b64u(der) != k.SPKI || pub.Curve != elliptic.P256() {
			t.Fatalf("%s: does not round trip", name)
		}
	}
}

func TestKeysThatAreRefused(t *testing.T) {
	v := load(t)
	good, _ := Base64URL(v.Keys["device"].SPKI)
	p384, _ := ecdsa.GenerateKey(elliptic.P384(), rand.Reader)
	p384DER, _ := x509.MarshalPKIXPublicKey(&p384.PublicKey)
	x25519, _ := ecdh.X25519().GenerateKey(rand.Reader)
	x25519DER, _ := x509.MarshalPKIXPublicKey(x25519.PublicKey())
	offCurve := bytes.Clone(good)
	offCurve[len(offCurve)-1] ^= 1
	compressed := append([]byte{0x30, 0x39, 0x30, 0x13, 0x06, 0x07, 0x2a, 0x86, 0x48, 0xce, 0x3d, 0x02, 0x01, 0x06, 0x08, 0x2a, 0x86, 0x48,
		0xce, 0x3d, 0x03, 0x01, 0x07, 0x03, 0x22, 0x00, 0x02 | (good[90] & 1)}, good[27:59]...)
	cases := map[string]string{
		"empty":                   "",
		"not base64url":           strings.ReplaceAll(v.Keys["device"].SPKI, "_", "/"),
		"padded":                  v.Keys["device"].SPKI + "=",
		"one byte short":          b64u(good[:90]),
		"one byte long":           b64u(append(bytes.Clone(good), 0)),
		"a P-384 key":             b64u(p384DER),
		"an X25519 key":           b64u(x25519DER),
		"a compressed point":      b64u(compressed),
		"a point off the curve":   b64u(offCurve),
		"the private key (PKCS8)": v.Keys["device"].PKCS8,
		"another header":          b64u(append([]byte{0x31}, good[1:]...)),
	}
	for name, s := range cases {
		if _, err := ParseSPKI(s); !errors.Is(err, ErrKey) {
			t.Errorf("%s: %v", name, err)
		}
	}
}

func TestEverySignatureVector(t *testing.T) {
	v := load(t)
	for _, c := range v.Sigs {
		t.Run(c.Name, func(t *testing.T) {
			pub, err := ParseSPKI(v.Keys[c.Key].SPKI)
			if err != nil {
				t.Fatal(err)
			}
			if got := Verify(pub, []byte(c.String), c.Sig); got != c.Valid {
				t.Fatalf("Verify gave %v", got)
			}
			if c.Label != "connect" {
				return
			}
			// The gateway's own string, and the host list: only the device's host (anywhere in the list) verifies.
			id, nonce, host := fmt.Sprint(c.Fields["device_id"]), fmt.Sprint(c.Fields["nonce"]), fmt.Sprint(c.Fields["host"])
			if string(ConnectString(id, nonce, host)) != c.String {
				t.Fatalf("ConnectString %q", ConnectString(id, nonce, host))
			}
			if got := VerifyConnect(pub, id, nonce, c.Sig, []string{"other.example", host}); got != c.Valid {
				t.Fatalf("VerifyConnect gave %v", got)
			}
			if c.Valid && VerifyConnect(pub, id, nonce, c.Sig, []string{"other.example", host + ":8443"}) {
				t.Fatal("verified for hosts the device did not sign")
			}
			if c.Valid && VerifyConnect(pub, id, nonce, c.Sig, nil) {
				t.Fatal("verified with no public names")
			}
		})
	}
}

func TestSignaturesThatAreRefused(t *testing.T) {
	priv, _ := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	msg := []byte("photonvox-connect.v1\nd\nn\nh")
	digest := sha256.Sum256(msg)
	der, _ := ecdsa.SignASN1(rand.Reader, priv, digest[:])
	n := elliptic.P256().Params().N.FillBytes(make([]byte, 32))
	cases := map[string]string{
		"DER":                b64u(der),
		"r and s zero":       b64u(make([]byte, 64)),
		"r and s the order":  b64u(append(bytes.Clone(n), n...)),
		"not base64url":      strings.Repeat("A", 85) + "=",
		"65 bytes":           b64u(make([]byte, 65)),
		"a stray bit at end": strings.Repeat("A", 85) + "B",
	}
	for name, sig := range cases {
		if Verify(&priv.PublicKey, msg, sig) {
			t.Errorf("%s verified", name)
		}
	}
}

func TestTheHostComesFromTheDevicesOwnURL(t *testing.T) {
	for _, c := range load(t).Hosts {
		if got, err := Host(c.URL); err != nil || got != c.Host {
			t.Errorf("%s: %q (%v), want %q", c.URL, got, err, c.Host)
		}
	}
	for _, bad := range []string{"https://gw1.vox.example/v1/device", "wss:///v1/device", "wss://user:pw@gw1.vox.example/v1/device",
		"wss://gw1.vox.example:8443%zz/", "gw1.vox.example:8443", ""} {
		if got, err := Host(bad); err == nil {
			t.Errorf("%q gave %q", bad, got)
		}
	}
}

func TestANonceIsRandomSingleUseAndExpires(t *testing.T) {
	t0 := time.Date(2026, 12, 15, 14, 0, 0, 0, time.UTC)
	a, err := NewChallenge(rand.Reader, t0)
	if err != nil {
		t.Fatal(err)
	}
	b, _ := NewChallenge(rand.Reader, t0)
	raw, ok := Base64URL(a.Nonce())
	if !ok || len(raw) != NonceBytes || len(a.Nonce()) != 43 || a.Nonce() == b.Nonce() {
		t.Fatalf("nonce %q", a.Nonce())
	}
	if got, ok := a.Take(t0.Add(NonceTTL)); !ok || got != a.Nonce() {
		t.Fatal("refused at exactly 30 s")
	}
	if _, ok := a.Take(t0.Add(time.Second)); ok {
		t.Fatal("taken twice")
	}
	if _, ok := b.Take(t0.Add(NonceTTL + time.Nanosecond)); ok {
		t.Fatal("taken after 30 s")
	}
	if _, err := NewChallenge(iotest.ErrReader(errors.New("no entropy")), t0); err == nil {
		t.Fatal("a failing random source made a nonce")
	}
}

// FuzzParseSPKI: ParseSPKI never panics, and every key it accepts is the 91-byte SPKI it was given.
func FuzzParseSPKI(f *testing.F) {
	v := load(f)
	for _, k := range v.Keys {
		f.Add(k.SPKI)
		f.Add(k.PKCS8)
	}
	f.Add("MFkwEwYHKoZIzj0CAQYIKoZIzj0DAQcDQgAE")
	f.Fuzz(func(t *testing.T, s string) {
		pub, err := ParseSPKI(s)
		if err != nil {
			return
		}
		der, err := x509.MarshalPKIXPublicKey(pub)
		if err != nil || b64u(der) != s {
			t.Fatalf("accepted %q, which is not its own SPKI", s)
		}
	})
}

// FuzzVerifyConnect: VerifyConnect never panics, and accepts only a canonical 64-byte signature that the vector key made over exactly
// that connect string: its r is the r of the key's own deterministic (RFC 6979) signature of the string.
func FuzzVerifyConnect(f *testing.F) {
	v := load(f)
	pub, err := ParseSPKI(v.Keys["device"].SPKI)
	if err != nil {
		f.Fatal(err)
	}
	der, _ := base64.RawURLEncoding.DecodeString(v.Keys["device"].PKCS8)
	key, err := x509.ParsePKCS8PrivateKey(der)
	if err != nil {
		f.Fatal(err)
	}
	priv := key.(*ecdsa.PrivateKey)
	for _, c := range v.Sigs {
		if c.Label == "connect" {
			f.Add(fmt.Sprint(c.Fields["device_id"]), fmt.Sprint(c.Fields["nonce"]), c.Sig, fmt.Sprint(c.Fields["host"]))
		}
	}
	f.Fuzz(func(t *testing.T, id, nonce, sig, host string) {
		if !VerifyConnect(pub, id, nonce, sig, []string{host}) {
			return
		}
		raw, ok := Base64URL(sig)
		if !ok || len(raw) != SignatureBytes || b64u(raw) != sig {
			t.Fatalf("accepted a signature that is not canonical P1363: %q", sig)
		}
		digest := sha256.Sum256(ConnectString(id, nonce, host))
		own, err := priv.Sign(nil, digest[:], crypto.SHA256) // a nil random source signs deterministically
		if err != nil {
			t.Fatal(err)
		}
		var rs struct{ R, S *big.Int }
		if _, err := asn1.Unmarshal(own, &rs); err != nil || !bytes.Equal(rs.R.FillBytes(make([]byte, 32)), raw[:32]) {
			t.Fatalf("accepted a signature the device key did not make over this string: %q", sig)
		}
	})
}
