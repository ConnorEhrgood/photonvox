package agentclient

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/ConnorEhrgood/photonvox/gateway/internal/admin"
)

const secret = "TESTONLY-agent-secret-for-agentclient-tests"

// agent answers like vox-agent's live, checking the signature as vox_agent verify does.
func agent(t *testing.T, answer func(w http.ResponseWriter, domain string)) *httptest.Server {
	t.Helper()
	var replay admin.Replay
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		h, ok := admin.ParseSignature(r.Header.Get(admin.SignatureHeader), time.Now())
		body, _ := io.ReadAll(r.Body)
		if !ok || !admin.Verify([]string{secret}, h, r.Method, r.URL.Path, body) || !replay.First(h.Nonce, time.Now()) {
			w.WriteHeader(401)
			return
		}
		var req map[string]string
		if r.Method != "POST" || r.URL.Path != "/v1/live" || json.Unmarshal(body, &req) != nil || r.Header.Get("Content-Type") != "application/json" {
			w.WriteHeader(400)
			return
		}
		answer(w, req["domain_name"])
	}))
	t.Cleanup(srv.Close)
	return srv
}

func TestLiveReadsParkedCalls(t *testing.T) {
	srv := agent(t, func(w http.ResponseWriter, domain string) {
		if domain != "a1.vox.test" {
			w.WriteHeader(400)
			return
		}
		w.Write([]byte(`{"registrations": [], "channels": [], "gateways": [], "parked": [
			{"slot": "5901", "lot_key": "*5901", "since": 1765800000},
			{"slot": "5902", "lot_key": "5902", "since": null},
			{"slot": "12345", "lot_key": "*12345", "since": 1},
			{"slot": "59a1", "lot_key": "*59a1", "since": 1},
			{"slot": "5903", "lot_key": "", "since": 1},
			{"slot": "5904", "lot_key": "*5904", "since": "soon"}]}`))
	})
	c := &Client{URL: srv.URL + "/", Secret: secret}
	live, err := c.Live(context.Background(), "a1.vox.test")
	if err != nil {
		t.Fatal(err)
	}
	if len(live.Parked) != 3 || live.Parked[0].Slot != "5901" || live.Parked[0].LotKey != "*5901" || *live.Parked[0].Since != 1765800000 ||
		live.Parked[1].Since != nil || live.Parked[2].Slot != "5904" || live.Parked[2].Since != nil {
		t.Fatalf("%+v", live.Parked)
	}
	// Two requests in the same second are two nonces, never a replay.
	if _, err := c.Live(context.Background(), "a1.vox.test"); err != nil {
		t.Fatal(err)
	}
}

func TestLiveRefusals(t *testing.T) {
	srv := agent(t, func(w http.ResponseWriter, _ string) { w.Write([]byte(`{"parked": []}`)) })
	if _, err := (&Client{URL: srv.URL, Secret: "TESTONLY-another-secret-0000000000000"}).Live(context.Background(), "a1.vox.test"); !errors.Is(err, ErrRefused) {
		t.Fatalf("a wrong secret: %v", err)
	}
	// A clock far off makes a signature the agent refuses.
	off := &Client{URL: srv.URL, Secret: secret, Now: func() time.Time { return time.Now().Add(-time.Hour) }}
	if _, err := off.Live(context.Background(), "a1.vox.test"); !errors.Is(err, ErrRefused) {
		t.Fatalf("a stale signature: %v", err)
	}
	big := agent(t, func(w http.ResponseWriter, _ string) {
		w.Write([]byte(`{"parked": "` + strings.Repeat("x", MaxAnswer) + `"}`))
	})
	if _, err := (&Client{URL: big.URL, Secret: secret}).Live(context.Background(), "a1.vox.test"); err == nil || errors.Is(err, ErrRefused) {
		t.Fatalf("an answer too large: %v", err)
	}
	bad := agent(t, func(w http.ResponseWriter, _ string) { w.Write([]byte(`not json`)) })
	if _, err := (&Client{URL: bad.URL, Secret: secret}).Live(context.Background(), "a1.vox.test"); err == nil {
		t.Fatal("not JSON")
	}
	if _, err := (&Client{URL: "http://127.0.0.1:1", Secret: secret}).Live(context.Background(), "a1.vox.test"); err == nil {
		t.Fatal("nothing listening")
	}
	if _, err := (&Client{URL: "http://\x00", Secret: secret}).Live(context.Background(), "a1.vox.test"); err == nil {
		t.Fatal("a URL that does not parse")
	}
}
