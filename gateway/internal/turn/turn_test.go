package turn

import (
	"bytes"
	"encoding/hex"
	"encoding/json"
	"errors"
	"os"
	"path/filepath"
	"testing"
	"testing/iotest"
	"time"

	"github.com/ConnorEhrgood/photonvox/gateway/internal/protocol"
)

func TestTheVector(t *testing.T) {
	raw, err := os.ReadFile(filepath.Join("..", "..", "..", "contract", "gateway", "v1", "vectors.json"))
	if err != nil {
		t.Fatal(err)
	}
	var v struct {
		TURN struct {
			Secret     string `json:"secret"`
			RandomHex  string `json:"random_hex"`
			Username   string `json:"username"`
			Credential string `json:"credential"`
			Now        int64  `json:"now"`
			TTLS       int64  `json:"ttl_s"`
		} `json:"turn"`
	}
	if err := json.Unmarshal(raw, &v); err != nil {
		t.Fatal(err)
	}
	c := v.TURN
	random, _ := hex.DecodeString(c.RandomHex)
	now := time.Unix(c.Now, 0)
	ttl := time.Duration(c.TTLS) * time.Second
	if got := Username(now.Add(ttl), random); got != c.Username {
		t.Fatalf("username %q", got)
	}
	if got := Credential(c.Secret, c.Username); got != c.Credential {
		t.Fatalf("credential %q", got)
	}
	issued := 0
	m := &Minter{Secret: c.Secret, TTL: ttl, STUN: []string{"stun:10.10.0.60:3478"},
		TURN: []string{"turn:10.10.0.60:3478?transport=udp", "turns:10.10.0.60:5349"}, Random: bytes.NewReader(random), Issued: func() { issued++ }}
	ice, err := m.ICE(now)
	if err != nil {
		t.Fatal(err)
	}
	if len(ice.Servers) != 2 || ice.TTLS != 14400 || ice.Servers[0].Credential != "" || ice.Servers[1].Username != c.Username ||
		ice.Servers[1].Credential != c.Credential || issued != 1 {
		t.Fatalf("%+v", ice)
	}
	// What the gateway sends a device must be what the device accepts.
	ack := protocol.Ack{Ack: "m-1", OK: true, Result: ice}
	if _, err := protocol.Encode(protocol.Message{ID: "g-1", TS: protocol.Timestamp(now), Body: ack}, protocol.ToDevice); err != nil {
		t.Fatal(err)
	}
}

func TestEachCredentialIsFresh(t *testing.T) {
	m := &Minter{Secret: "s", TTL: time.Hour, TURN: []string{"turn:x"}, Random: bytes.NewReader([]byte{1, 2, 3, 4, 5, 6, 7, 8})}
	a, _ := m.ICE(time.Unix(0, 0))
	b, _ := m.ICE(time.Unix(0, 0))
	if a.Servers[0].Username == b.Servers[0].Username || a.Servers[0].Credential == b.Servers[0].Credential {
		t.Fatal("two credentials alike")
	}
}

func TestNoServersAndNoEntropy(t *testing.T) {
	ice, err := (&Minter{TTL: time.Hour}).ICE(time.Now())
	if err != nil || ice.Servers == nil || len(ice.Servers) != 0 || ice.TTLS != 3600 {
		t.Fatalf("%+v %v", ice, err)
	}
	m := &Minter{TTL: time.Hour, TURN: []string{"turn:x"}, Random: iotest.ErrReader(errors.New("no entropy"))}
	if _, err := m.ICE(time.Now()); err == nil {
		t.Fatal("minted without a random username")
	}
}
