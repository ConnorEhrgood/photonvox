// Package agentclient is vox-gateway's client for vox-agent's `live` operation on its own engine (docs/A1-PLAN.md D19, §12.4): the
// gateway's own agent secret, limited at the agent to `live`, signs each request exactly as vox-api signs for vox-agent
// (X-PhotonVox-Signature, agent/vox_agent.py sign/verify). P6 reads the domain's parked calls from it (park learns its slot, pickup its lot
// key); P11's presence (internal/presence) reads the registrations, the channels and the parked calls.
//
// The agent reports the engine's facts and the calling contract is stricter (§12.4 "What the gateway must convert"): a parked call whose
// slot is not 1–4 digits is dropped here, and `since` is kept as the agent gave it (unix seconds, or none) for the caller to turn into the
// contract's timestamp. Registrations and channels are passed on as the agent read them (only what presence uses, each field cut to
// MaxField characters); which of them name an extension is presence's to decide.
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

// MaxAnswer is the most of an answer read. `live` grows with its domain: about 150 bytes a registration and 300 a channel, so a domain at
// the calling contract's 2,000 extensions answers well over vox-agent's own MAX_SMALL (256 KiB, its request bodies), which this was until
// P11 polled `live` for presence.
const MaxAnswer = 1 << 20

// MaxField is the most characters kept of a registration's or a channel's field (an extension, a profile, a call state): longer ones are
// cut, never trusted to be short.
const MaxField = 64

// Timeout is one request's limit.
const Timeout = 3 * time.Second

var reSlot = regexp.MustCompile(`^[0-9]{1,4}$`)

// Parked is a call in the domain's valet lot.
type Parked struct {
	Slot   string // digits only (the contract's slot)
	LotKey string // the lot's own key for it, as printed (*5901 or 5901): what a pickup dials
	Since  *int64 // unix seconds, when the agent could tell
	Number string // the other party's number (the parked leg's caller ID), when the agent could tell and it is one a phone can show
	Name   string // and its name
}

// Registration is a phone registered for one of the domain's users, on any SIP profile (a desk phone on internal, an app device on apps).
type Registration struct {
	Extension string // the user part of the registration's user: an extension, or whatever the phone registered as
	Profile   string
}

// Channel is one leg of a call in the domain.
type Channel struct {
	Direction string // FreeSWITCH's: inbound (the phone placed this leg) or outbound (FreeSWITCH calls the phone)
	CallState string // FreeSWITCH's callstate: DOWN, RINGING, EARLY, ACTIVE, HELD, HANGUP…
	Presence  string // the user part of the leg's presence_id: the extension the leg belongs to, or ""
	// PresenceElsewhere: the agent says the presence_id's host is not the domain (vox-agent 0.5.0's presence_in_domain false), as on a
	// carrier's leg that FreeSWITCH gave <From user>@<From host>. An older agent does not say: false.
	PresenceElsewhere bool
	Gateway           bool   // a trunk leg (sofia/gateway/… or sofia/external/…)
	Created           *int64 // unix seconds, when the agent could tell
}

// Live is the part of `live` the gateway reads.
type Live struct {
	Registrations []Registration
	Channels      []Channel
	Parked        []Parked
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
		Registrations []struct {
			Extension string `json:"extension"`
			Profile   string `json:"profile"`
		} `json:"registrations"`
		Channels []struct {
			Direction string          `json:"direction"`
			CallState string          `json:"callstate"`
			Presence  string          `json:"presence"`
			InDomain  *bool           `json:"presence_in_domain"`
			Gateway   bool            `json:"gateway"`
			Created   json.RawMessage `json:"created"`
		} `json:"channels"`
		Parked []struct {
			Slot   string          `json:"slot"`
			LotKey string          `json:"lot_key"`
			Since  json.RawMessage `json:"since"`
			Number string          `json:"number"`
			Name   string          `json:"name"`
		} `json:"parked"`
	}
	if err := c.post(ctx, "/v1/live", body, &raw); err != nil {
		return Live{}, err
	}
	out := Live{Registrations: []Registration{}, Channels: []Channel{}, Parked: []Parked{}}
	for _, r := range raw.Registrations {
		out.Registrations = append(out.Registrations, Registration{Extension: cut(r.Extension), Profile: cut(r.Profile)})
	}
	for _, ch := range raw.Channels {
		e := Channel{Direction: cut(ch.Direction), CallState: cut(ch.CallState), Presence: cut(ch.Presence), Gateway: ch.Gateway,
			PresenceElsewhere: ch.InDomain != nil && !*ch.InDomain}
		e.Created = unix(ch.Created)
		out.Channels = append(out.Channels, e)
	}
	for _, p := range raw.Parked {
		if !reSlot.MatchString(p.Slot) || p.LotKey == "" || len(p.LotKey) > 11 {
			continue
		}
		number, name := party(p.Number, p.Name)
		out.Parked = append(out.Parked, Parked{Slot: p.Slot, LotKey: p.LotKey, Since: unix(p.Since), Number: number, Name: name})
	}
	return out, nil
}

// cut keeps at most MaxField characters of s.
var reParty = regexp.MustCompile(`^[0-9A-Za-z+*#._-]{1,64}$`)

// party is the other party of a parked call as the contract's `from` takes it: a number of the contract's form, else none (and then no
// name either), and a name without control characters, at most 80 characters, else none. Whatever the agent sent that does not fit is left out.
func party(number, name string) (string, string) {
	if !reParty.MatchString(number) {
		return "", ""
	}
	clean := strings.Map(func(r rune) rune {
		if r < 0x20 || r == 0x7f {
			return -1
		}
		return r
	}, name)
	if r := []rune(strings.TrimSpace(clean)); len(r) > 0 && len(r) <= 80 {
		return number, string(r)
	}
	return number, ""
}

func cut(s string) string {
	if r := []rune(s); len(r) > MaxField {
		return string(r[:MaxField])
	}
	return s
}

// unix is a positive whole number of unix seconds, or nil (null, missing, not a number).
func unix(raw json.RawMessage) *int64 {
	var t int64
	if json.Unmarshal(raw, &t) != nil || t <= 0 {
		return nil
	}
	return &t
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
