package fakefs

import (
	"encoding/json"
	"io"
	"net/http"
	"strings"
	"time"

	"github.com/ConnorEhrgood/photonvox/gateway/internal/admin"
)

// Phone is a desk phone fakefs's agent reports in `live` (on profile internal), beside the gateway's own registrations: idle, or with a call
// that rings it or that it is on.
type Phone struct {
	Extension string
	Call      string // "" (none), "ringing" (FreeSWITCH calling it: an outbound leg, RINGING) or "on_call" (an inbound leg, ACTIVE)
}

// SetPhones sets the desk phones the agent reports for domain (none: nil).
func (fs *FS) SetPhones(domain string, phones []Phone) {
	fs.mu.Lock()
	defer fs.mu.Unlock()
	fs.phones[domain] = append([]Phone(nil), phones...)
}

// SetCarrierCalls sets the outside calls ringing in on domain that the agent reports, one per caller ID: a carrier's leg on a trunk profile
// of its own (htc, as on CT 600: not a gateway leg), in the domain's context, with the presence_id FreeSWITCH gives it from its From
// (<caller ID>@<the carrier's address>), so `presence` is the caller ID and `presence_in_domain` false (vox-agent 0.5.0).
func (fs *FS) SetCarrierCalls(domain string, callerIDs []string) {
	fs.mu.Lock()
	defer fs.mu.Unlock()
	fs.carrier[domain] = append([]string(nil), callerIDs...)
}

type liveRegistration struct {
	Extension string `json:"extension"`
	Agent     string `json:"agent"`
	Profile   string `json:"profile"`
}

type liveChannel struct {
	Direction string `json:"direction"`
	Gateway   bool   `json:"gateway"`
	Profile   string `json:"profile"`
	CallState string `json:"callstate"`
	Presence  string `json:"presence"`
	InDomain  bool   `json:"presence_in_domain"`
	Created   int64  `json:"created"`
}

// live is what vox-agent's `live` would report of fakefs now, for domain: registrations, legs and parked calls (vox_agent.py _live). Every
// leg but a carrier's names the domain in its presence_id (FusionPBX's dial string and directory, and the gateway's From).
func (fs *FS) live(domain string) map[string]any {
	now := time.Now()
	fs.mu.Lock()
	defer fs.mu.Unlock()
	regs, chans := []liveRegistration{}, []liveChannel{}
	for _, b := range fs.bindings {
		if ext, d, _ := strings.Cut(b.AOR, "@"); d == domain && now.Before(b.Expires) {
			regs = append(regs, liveRegistration{Extension: ext, Agent: "PhotonVox-gateway", Profile: "apps"})
		}
	}
	for _, p := range fs.phones[domain] {
		regs = append(regs, liveRegistration{Extension: p.Extension, Agent: "Yealink SIP-T54W", Profile: "internal"})
		switch p.Call {
		case "ringing":
			chans = append(chans, liveChannel{Direction: "outbound", Profile: "internal", CallState: "RINGING", Presence: p.Extension, InDomain: true,
				Created: now.Unix()})
		case "on_call":
			chans = append(chans, liveChannel{Direction: "inbound", Profile: "internal", CallState: "ACTIVE", Presence: p.Extension, InDomain: true,
				Created: now.Unix()})
		}
	}
	for _, cid := range fs.carrier[domain] {
		chans = append(chans, liveChannel{Direction: "inbound", Profile: "htc", CallState: "RINGING", Presence: cid, Created: now.Unix()})
	}
	for _, l := range fs.legs {
		if l.Domain != domain {
			continue
		}
		c := liveChannel{Direction: "outbound", Profile: "apps", CallState: "ACTIVE", Presence: l.Number, InDomain: true, Created: now.Unix()}
		if l.FromGW { // the gateway placed it: the device's own extension is the caller (its From)
			c.Direction, c.Presence = "inbound", l.remote.User
		}
		chans = append(chans, c)
	}
	for f, at := range fs.ringing {
		if at[0] == domain && f.Status() < 200 {
			chans = append(chans, liveChannel{Direction: "outbound", Profile: "apps", CallState: "RINGING", Presence: at[1], InDomain: true,
				Created: now.Unix()})
		}
	}
	parked := append([]Parked{}, fs.lots[domain]...)
	return map[string]any{"registrations": regs, "channels": chans, "gateways": []any{}, "parked": parked}
}

// Agent is a fake vox-agent serving `live` (POST /v1/live) for the gateway's agentclient: the request signed with secret in vox-agent's
// form (agent/vox_agent.py verify, Replay); the domain's registrations, legs and desk phones (live) and its parked calls from fakefs's
// lot; no gateways.
func (fs *FS) Agent(secret string) http.Handler {
	var replay admin.Replay
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		answer := func(code int, v any) {
			w.Header().Set("Content-Type", "application/json")
			w.WriteHeader(code)
			json.NewEncoder(w).Encode(v)
		}
		now := time.Now()
		h, ok := admin.ParseSignature(r.Header.Get("X-PhotonVox-Signature"), now)
		if !ok {
			answer(401, map[string]string{"error": "bad signature"})
			return
		}
		body, _ := io.ReadAll(io.LimitReader(r.Body, 256<<10))
		if !admin.Verify([]string{secret}, h, r.Method, r.URL.Path, body) || !replay.First(h.Nonce, now) {
			answer(401, map[string]string{"error": "bad signature"})
			return
		}
		if r.Method != http.MethodPost || r.URL.Path != "/v1/live" {
			answer(404, map[string]string{"error": "no such operation"})
			return
		}
		var req struct {
			Domain string `json:"domain_name"`
		}
		if json.Unmarshal(body, &req) != nil || req.Domain == "" {
			answer(400, map[string]string{"error": "the body must name a domain"})
			return
		}
		fs.mu.Lock()
		wait, down := fs.agentDelay, fs.agentDown
		fs.mu.Unlock()
		if down {
			answer(503, map[string]string{"error": "vox-agent is not answering"})
			return
		}
		select {
		case <-time.After(wait):
		case <-r.Context().Done():
			return
		}
		answer(200, fs.live(req.Domain))
	})
}
