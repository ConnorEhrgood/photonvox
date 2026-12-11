// Package devauth proves a device's key at connect (docs/A1-PLAN.md §6.3, §10.4, D9): a P-256 public key in the contract's SPKI form, an
// IEEE P1363 signature (r‖s, 64 bytes; DER is refused), the connect string over a per-socket nonce and the host the device dialed, and
// the nonce itself (32 bytes from crypto/rand, single use, 30 s).
//
// contract/calling/v1/vectors.json is the reference (devauth_test.go reproduces it). The package is gated at 100% of statements.
package devauth

import (
	"bytes"
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/sha256"
	"encoding/base64"
	"errors"
	"io"
	"math/big"
	"net/url"
	"strings"
	"sync"
	"time"
)

const (
	// ConnectLabel starts the connect string.
	ConnectLabel = "photonvox-connect.v1"
	// NonceBytes is the size of a hello nonce.
	NonceBytes = 32
	// NonceTTL is how long a hello nonce may be signed (hello.expires_in_s).
	NonceTTL = 30 * time.Second
	// SignatureBytes is a P1363 P-256 signature: r and s, 32 bytes each.
	SignatureBytes = 64
	// SPKIBytes is an uncompressed P-256 SubjectPublicKeyInfo.
	SPKIBytes = 91
)

// spkiHeader is the fixed start of every uncompressed P-256 SPKI, up to and including the point's 0x04: the registry schema's
// "MFkwEwYHKoZIzj0CAQYIKoZIzj0DAQcDQgAE".
var spkiHeader = []byte{0x30, 0x59, 0x30, 0x13, 0x06, 0x07, 0x2a, 0x86, 0x48, 0xce, 0x3d, 0x02, 0x01, 0x06, 0x08, 0x2a, 0x86, 0x48, 0xce,
	0x3d, 0x03, 0x01, 0x07, 0x03, 0x42, 0x00, 0x04}

// ErrKey is any public key that is not an uncompressed P-256 SPKI with a point on the curve.
var ErrKey = errors.New("devauth: not a P-256 public key in the contract's form")

// Base64URL decodes the contracts' strict base64url: the 64 characters only (no padding, no whitespace: Go's decoder skips \r and \n even
// in Strict mode, so the characters are checked first) and canonical (no stray bits in the last character).
func Base64URL(s string) ([]byte, bool) {
	for i := 0; i < len(s); i++ {
		if c := s[i]; !(c >= 'A' && c <= 'Z' || c >= 'a' && c <= 'z' || c >= '0' && c <= '9' || c == '-' || c == '_') {
			return nil, false
		}
	}
	b, err := base64.RawURLEncoding.Strict().DecodeString(s)
	return b, err == nil
}

// ParseSPKI reads a registry public_key: 91 bytes of uncompressed P-256 SubjectPublicKeyInfo in strict base64url, its point on the curve.
// A compressed point, another curve, another algorithm or private material is refused.
func ParseSPKI(s string) (*ecdsa.PublicKey, error) {
	raw, ok := Base64URL(s)
	if !ok || len(raw) != SPKIBytes || !bytes.HasPrefix(raw, spkiHeader) {
		return nil, ErrKey
	}
	pub, err := ecdsa.ParseUncompressedPublicKey(elliptic.P256(), raw[len(spkiHeader)-1:])
	if err != nil {
		return nil, ErrKey
	}
	return pub, nil
}

// ConnectString is what a device signs at connect: the label, its device id, the hello nonce and the host it dialed, newline-joined.
func ConnectString(deviceID, nonce, host string) []byte {
	return []byte(ConnectLabel + "\n" + deviceID + "\n" + nonce + "\n" + host)
}

// Verify checks a P1363 signature (strict base64url of exactly 64 bytes) over message with pub. r or s of zero, or not below the curve's
// order, fails; so does a DER signature, by its length.
func Verify(pub *ecdsa.PublicKey, message []byte, sig string) bool {
	raw, ok := Base64URL(sig)
	if !ok || len(raw) != SignatureBytes {
		return false
	}
	digest := sha256.Sum256(message)
	return ecdsa.Verify(pub, digest[:], new(big.Int).SetBytes(raw[:32]), new(big.Int).SetBytes(raw[32:]))
}

// VerifyConnect checks a connect signature for one of the gateway's public names (VOX_GATEWAY_PUBLIC_NAMES, each already a Host form):
// the device signs the host from the URL it stored at enrollment, never one the gateway told it, so a relay cannot reuse its signature.
func VerifyConnect(pub *ecdsa.PublicKey, deviceID, nonce, sig string, hosts []string) bool {
	for _, h := range hosts {
		if Verify(pub, ConnectString(deviceID, nonce, h), sig) {
			return true
		}
	}
	return false
}

// Host is the connect string's host for a device URL: its host in lower case, an IPv6 address in brackets, with :port unless the port is
// 443. Only wss:// URLs with a host and no user information are accepted.
func Host(raw string) (string, error) {
	u, err := url.Parse(raw)
	if err != nil || u.Scheme != "wss" || u.Hostname() == "" || u.User != nil {
		return "", errors.New("devauth: not a wss:// URL with a host")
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

// Challenge is one socket's hello nonce: 32 random bytes, which a connect may sign once, within NonceTTL of the hello.
type Challenge struct {
	mu     sync.Mutex
	nonce  string
	issued time.Time
	spent  bool
}

// NewChallenge draws a nonce from random (crypto/rand.Reader in the gateway).
func NewChallenge(random io.Reader, now time.Time) (*Challenge, error) {
	b := make([]byte, NonceBytes)
	if _, err := io.ReadFull(random, b); err != nil {
		return nil, err
	}
	return &Challenge{nonce: base64.RawURLEncoding.EncodeToString(b), issued: now}, nil
}

// Nonce is what hello carries.
func (c *Challenge) Nonce() string { return c.nonce }

// Take spends the nonce: it answers it once, and only within NonceTTL of the hello.
func (c *Challenge) Take(now time.Time) (string, bool) {
	c.mu.Lock()
	defer c.mu.Unlock()
	if c.spent || now.Sub(c.issued) > NonceTTL {
		return "", false
	}
	c.spent = true
	return c.nonce, true
}
