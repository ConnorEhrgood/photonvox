// Package agentclient is vox-gateway's client for vox-agent's `live` operation on its own engine (docs/A1-PLAN.md D19, §12.4): the
// gateway's own agent secret, limited at the agent to `live`, signs each request exactly as vox-api signs for vox-agent
// (X-PhotonVox-Signature, agent/vox_agent.py sign/verify). P6 reads the domain's parked calls from it (park learns its slot, pickup its lot
// key); P11's presence reads the rest.
//
// The agent reports the engine's facts and the calling contract is stricter (§12.4 "What the gateway must convert"): a parked call whose
// slot is not 1–4 digits is dropped here, and `since` is kept as the agent gave it (unix seconds, or none) for the caller to turn into the
// contract's timestamp.
package agentclient

import (
	"bytes"
	"context"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"regexp"
	"strings"
	"time"

	"github.com/ConnorEhrgood/photonvox/gateway/internal/admin"
)

// MaxAnswer is the most of an answer read: vox-agent's own MAX_SMALL.
const MaxAnswer = 256 << 10

// Timeout is one request's limit.
const Timeout = 3 * time.Second

var reSlot = regexp.MustCompile(`^[0-9]{1,4}$`)

// Parked is a call in the domain's valet lot.
type Parked struct {
	Slot   string // digits only (the contract's slot)
	LotKey string // the lot's own key for it, as printed (*5901 or 5901): what a pickup dials
	Since  *int64 // unix seconds, when the agent could tell
}

// Live is the part of `live` the gateway reads.
type Live struct {
	Parked []Parked
}

// Client calls one vox-agent.
type Client struct {
	URL    string // VOX_GATEWAY_AGENT_URL: http://<engine>:8780
	Secret string // the gateway's agent secret (credential agent-secret)
	HTTP   *http.Client
	Now    func() time.Time
}

// ErrRefused: the agent answered, but not 200 (a bad signature, an operation it does not allow, a domain it does not serve).
var ErrRefused = errors.New("agentclient: the agent refused the request")

// Live reads the domain's live state.
func (c *Client) Live(ctx context.Context, domain string) (Live, error) {
	body, _ := json.Marshal(map[string]string{"domain_name": domain})
	var raw struct {
		Parked []struct {
			Slot   string          `json:"slot"`
			LotKey string          `json:"lot_key"`
			Since  json.RawMessage `json:"since"`
		} `json:"parked"`
	}
	if err := c.post(ctx, "/v1/live", body, &raw); err != nil {
		return Live{}, err
	}
	out := Live{Parked: []Parked{}}
	for _, p := range raw.Parked {
		if !reSlot.MatchString(p.Slot) || p.LotKey == "" || len(p.LotKey) > 11 {
			continue
		}
		e := Parked{Slot: p.Slot, LotKey: p.LotKey}
		var since int64
		if json.Unmarshal(p.Since, &since) == nil && since > 0 {
			e.Since = &since
		}
		out.Parked = append(out.Parked, e)
	}
	return out, nil
}

func (c *Client) post(ctx context.Context, path string, body []byte, into any) error {
	ctx, cancel := context.WithTimeout(ctx, Timeout)
	defer cancel()
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, strings.TrimSuffix(c.URL, "/")+path, bytes.NewReader(body))
	if err != nil {
		return err
	}
	n := make([]byte, 12)
	if _, err := rand.Read(n); err != nil {
		return err
	}
	now := time.Now
	if c.Now != nil {
		now = c.Now
	}
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set(admin.SignatureHeader, admin.Sign(c.Secret, http.MethodPost, path, body, now().Unix(), hex.EncodeToString(n)))
	hc := c.HTTP
	if hc == nil {
		hc = http.DefaultClient
	}
	resp, err := hc.Do(req)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	data, err := io.ReadAll(io.LimitReader(resp.Body, MaxAnswer+1))
	switch {
	case err != nil:
		return err
	case len(data) > MaxAnswer:
		return errors.New("agentclient: the answer is too large")
	case resp.StatusCode != http.StatusOK:
		return fmt.Errorf("%w (%d)", ErrRefused, resp.StatusCode)
	}
	return json.Unmarshal(data, into)
}
