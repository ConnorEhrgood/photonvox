// Package admin is vox-gateway's admin API (docs/A1-PLAN.md §6.4, §10.3; contract/gateway/v1): what vox-api calls on the management
// network to push each phone system's registry and read the gateway's revisions, status and last-seen times.
//
// Every request but GET /healthz and GET /readyz is signed exactly as app/engine/agent.sign() signs for vox-agent, and checked as
// agent/vox_agent.py verify(), Replay and plausible() check it (this file is their port): X-PhotonVox-Signature
// t=<unix>,n=<hex nonce>,v1=<hex HMAC-SHA256(secret, "<t>.<n>.<METHOD>.<path>." + body)>, the time within ±300 s, the nonce 16–64
// lower-case hex digits and never seen before in the window. The header, the nonce and the route are judged before the body is read.
package admin

import (
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"math"
	"regexp"
	"strconv"
	"strings"
	"sync"
	"time"
)

// SkewS is how far a request's time may be from the gateway's, either way.
const SkewS = 300

// Header is a plausible X-PhotonVox-Signature: its time, nonce and MAC.
type Header struct {
	T     int64
	Nonce string
	MAC   string
}

var reNonce = regexp.MustCompile(`^[0-9a-f]{16,64}$`)

// ParseSignature is vox_agent.plausible: the header is comma-separated key=value parts with t (a whole number), n and v1 among them,
// t within SkewS of now and n 16–64 lower-case hex digits. A part without "=", or a key given twice, is not plausible.
func ParseSignature(h string, now time.Time) (Header, bool) {
	parts := map[string]string{}
	for _, p := range strings.Split(h, ",") {
		k, v, ok := strings.Cut(p, "=")
		if _, twice := parts[k]; !ok || twice {
			return Header{}, false
		}
		parts[k] = v
	}
	t, err := strconv.ParseInt(parts["t"], 10, 64)
	mac, hasMAC := parts["v1"]
	skew := math.Abs(float64(now.UnixNano())/1e9 - float64(t)) // as vox_agent compares, with the fraction of a second
	if err != nil || !hasMAC || skew > SkewS || !reNonce.MatchString(parts["n"]) {
		return Header{}, false
	}
	return Header{T: t, Nonce: parts["n"], MAC: mac}, true
}

// Sign makes the header vox-api sends (app/engine/agent.sign), for tests and the testbed.
func Sign(secret, method, path string, body []byte, t int64, nonce string) string {
	return "t=" + strconv.FormatInt(t, 10) + ",n=" + nonce + ",v1=" + mac(secret, method, path, body, t, nonce)
}

func mac(secret, method, path string, body []byte, t int64, nonce string) string {
	m := hmac.New(sha256.New, []byte(secret))
	m.Write([]byte(strconv.FormatInt(t, 10) + "." + nonce + "." + method + "." + path + "."))
	m.Write(body)
	return hex.EncodeToString(m.Sum(nil))
}

// Verify checks h's MAC with each secret (the current one, then the previous one during a rotation), in constant time.
func Verify(secrets []string, h Header, method, path string, body []byte) bool {
	for _, s := range secrets {
		if hmac.Equal([]byte(mac(s, method, path, body, h.T, h.Nonce)), []byte(h.MAC)) {
			return true
		}
	}
	return false
}

// Replay is vox_agent.Replay: the nonces seen in the last 2 × SkewS, so a captured request cannot be sent again while its time is still
// accepted. Only requests whose MAC verified are recorded, so only vox-api can fill it.
type Replay struct {
	mu   sync.Mutex
	seen map[string]time.Time
}

// Seen says whether nonce was recorded (checked before the body is read).
func (r *Replay) Seen(nonce string) bool {
	r.mu.Lock()
	defer r.mu.Unlock()
	_, ok := r.seen[nonce]
	return ok
}

// First records nonce at now and says whether it is new; nonces older than the window are forgotten.
func (r *Replay) First(nonce string, now time.Time) bool {
	r.mu.Lock()
	defer r.mu.Unlock()
	if r.seen == nil {
		r.seen = map[string]time.Time{}
	}
	for k, t := range r.seen {
		if t.Before(now.Add(-2 * SkewS * time.Second)) {
			delete(r.seen, k)
		}
	}
	if _, ok := r.seen[nonce]; ok {
		return false
	}
	r.seen[nonce] = now
	return true
}
