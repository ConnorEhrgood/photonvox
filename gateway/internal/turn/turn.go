// Package turn mints coturn REST credentials (docs/A1-PLAN.md §10.9, D5): the gateway, never vox-api, holds the TURN secret. A username
// is `<unix expiry>:<8 random hex>`, opaque, so coturn's logs name no device or organization; its credential is
// base64(HMAC-SHA1(turn secret, username)). Credentials are minted in ready, in each ring and on ice, valid for the TTL (4 h, so a long
// relayed call is not cut when its allocation refreshes).
//
// contract/gateway/v1/vectors.json "turn" is the reference.
package turn

import (
	"crypto/hmac"
	"crypto/sha1"
	"encoding/base64"
	"encoding/hex"
	"io"
	"strconv"
	"time"

	"github.com/ConnorEhrgood/photonvox/gateway/internal/protocol"
)

// Credential is the coturn REST credential for username.
func Credential(secret, username string) string {
	m := hmac.New(sha1.New, []byte(secret))
	m.Write([]byte(username))
	return base64.StdEncoding.EncodeToString(m.Sum(nil))
}

// Username is `<unix expiry>:<random hex>`.
func Username(expiry time.Time, random []byte) string {
	return strconv.FormatInt(expiry.Unix(), 10) + ":" + hex.EncodeToString(random)
}

// Minter hands out ICE servers: the STUN URLs as they are, the TURN URLs with a fresh credential.
type Minter struct {
	Secret string
	TTL    time.Duration
	STUN   []string // stun: and stuns: URLs (at most 4: one ICE server)
	TURN   []string // turn: and turns: URLs (at most 4: one ICE server)
	Random io.Reader
	Issued func() // counts each credential minted (status turn.issued_5m); may be nil
}

// ICE is a fresh ice_config: no servers when none are configured, else one STUN server and one TURN server with its own credential.
func (m *Minter) ICE(now time.Time) (protocol.ICEConfig, error) {
	cfg := protocol.ICEConfig{Servers: []protocol.ICEServer{}, TTLS: int(m.TTL / time.Second)}
	if len(m.STUN) > 0 {
		cfg.Servers = append(cfg.Servers, protocol.ICEServer{URLs: m.STUN})
	}
	if len(m.TURN) > 0 {
		r := make([]byte, 4)
		if _, err := io.ReadFull(m.Random, r); err != nil {
			return protocol.ICEConfig{}, err
		}
		user := Username(now.Add(m.TTL), r)
		cfg.Servers = append(cfg.Servers, protocol.ICEServer{URLs: m.TURN, Username: user, Credential: Credential(m.Secret, user)})
		if m.Issued != nil {
			m.Issued()
		}
	}
	return cfg, nil
}
