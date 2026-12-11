// Package registry is vox-gateway's registry store (docs/A1-PLAN.md §10.3, D3–D5; contract/gateway/v1): the snapshot of each phone
// system's app lines and devices that vox-api pushes, sealed, to PUT /v1/registry/{domain}.
//
//   - Sealing: HKDF-SHA256 of the gateway secret gives an AES-256-GCM key; the AAD binds instance, domain and revision (seal.go).
//   - Reading: the envelope, the DELETE body and the snapshot are read strictly, naming the field a refusal is for (decode.go), then the
//     rules across fields that JSON Schema cannot say (rules.go).
//   - Keeping: each envelope is written to disk exactly as received (0600 in a 0700 directory, fsync, rename), so plaintext never touches
//     disk, and the gateway serves from it while vox-api is down (store.go).
//
// The package is gated at 100% of statements; contract/gateway/v1's samples, invalid cases, semantic cases and vectors are its tests.
package registry

import (
	"crypto/aes"
	"crypto/cipher"
	"crypto/hkdf"
	"crypto/sha256"
	"io"
	"strconv"

	"github.com/ConnorEhrgood/photonvox/gateway/internal/devauth"
)

const (
	hkdfSalt = "photonvox-gateway"
	hkdfInfo = "registry.v1"
	aadLabel = "photonvox-registry.v1"
	nonceLen = 12
	tagLen   = 16
)

// Key derives the registry's AES-256 key from a gateway secret: HKDF-SHA256(ikm = the secret's UTF-8, salt "photonvox-gateway",
// info "registry.v1", 32 bytes).
func Key(secret string) []byte {
	k, _ := hkdf.Key(sha256.New, []byte(secret), []byte(hkdfSalt), hkdfInfo, 32) // fails only for a length SHA-256 cannot give
	return k
}

// AAD binds a seal to one instance, domain and revision, so it cannot be replayed to another.
func AAD(instanceID, domain string, revision int64) []byte {
	return []byte(aadLabel + "\n" + instanceID + "\n" + domain + "\n" + strconv.FormatInt(revision, 10))
}

func aead(secret string) cipher.AEAD {
	block, _ := aes.NewCipher(Key(secret)) // a 32-byte key always makes a cipher
	a, _ := cipher.NewGCM(block)           // and AES always makes a GCM
	return a
}

// Seal is vox-api's side, for tests and the testbed: base64url of nonce ‖ ciphertext ‖ tag, with a nonce read from random.
func Seal(secret, instanceID, domain string, revision int64, plaintext []byte, random io.Reader) (string, error) {
	nonce := make([]byte, nonceLen)
	if _, err := io.ReadFull(random, nonce); err != nil {
		return "", err
	}
	sealed := aead(secret).Seal(nonce, nonce, plaintext, AAD(instanceID, domain, revision))
	return b64u(sealed), nil
}

// Unseal opens a seal with each secret in turn (the current one, then the previous one during a rotation).
func Unseal(secrets []string, instanceID, domain string, revision int64, sealed string) ([]byte, bool) {
	raw, ok := devauth.Base64URL(sealed)
	if !ok || len(raw) < nonceLen+tagLen {
		return nil, false
	}
	aad := AAD(instanceID, domain, revision)
	for _, s := range secrets {
		if pt, err := aead(s).Open(nil, raw[:nonceLen], raw[nonceLen:], aad); err == nil {
			return pt, true
		}
	}
	return nil, false
}
