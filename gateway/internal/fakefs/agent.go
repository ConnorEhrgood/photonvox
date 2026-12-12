package fakefs

import (
	"encoding/json"
	"io"
	"net/http"
	"time"

	"github.com/ConnorEhrgood/photonvox/gateway/internal/admin"
)

// Agent is a fake vox-agent serving `live` (POST /v1/live) for the gateway's agentclient: the request signed with secret in vox-agent's
// form (agent/vox_agent.py verify, Replay), the domain's parked calls from fakefs's lot, and no registrations, channels or gateways.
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
		parked := fs.Lot(req.Domain)
		if parked == nil {
			parked = []Parked{}
		}
		answer(200, map[string]any{"registrations": []any{}, "channels": []any{}, "gateways": []any{}, "parked": parked})
	})
}
