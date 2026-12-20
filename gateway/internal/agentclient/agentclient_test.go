package agentclient

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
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
	if len(live.Registrations) != 0 || len(live.Channels) != 0 {
		t.Fatalf("none in the answer, none read: %+v", live)
	}
	// Two requests in the same second are two nonces, never a replay.
	if _, err := c.Live(context.Background(), "a1.vox.test"); err != nil {
		t.Fatal(err)
	}
}

// The other party of a parked call (vox-agent 0.6.0: number and name of the parked leg): kept when the number is one the contract allows,
// and its name only with it, without control characters and at most 80 characters; an older agent says nothing and nothing is read.
func TestLiveReadsTheParkedParty(t *testing.T) {
	long := strings.Repeat("n", 81)
	srv := agent(t, func(w http.ResponseWriter, _ string) {
		fmt.Fprintf(w, `{"registrations": [], "channels": [], "gateways": [], "parked": [
			{"slot": "5901", "lot_key": "*5901", "since": 1, "number": "+15551234", "name": "Ada Park"},
			{"slot": "5902", "lot_key": "*5902", "since": 1, "number": "202"},
			{"slot": "5903", "lot_key": "*5903", "since": 1, "number": "202", "name": "Bea\u0007\n Ortiz "},
			{"slot": "5904", "lot_key": "*5904", "since": 1, "number": "202", "name": "%s"},
			{"slot": "5905", "lot_key": "*5905", "since": 1, "number": "<script>", "name": "Nobody"},
			{"slot": "5906", "lot_key": "*5906", "since": 1, "name": "No number"},
			{"slot": "5907", "lot_key": "*5907", "since": 1}]}`, long)
	})
	live, err := (&Client{URL: srv.URL + "/", Secret: secret}).Live(context.Background(), "a1.vox.test")
	if err != nil {
		t.Fatal(err)
	}
	got := ""
	for _, p := range live.Parked {
		got += fmt.Sprintf("%s=%q/%q ", p.Slot, p.Number, p.Name)
	}
	want := `5901="+15551234"/"Ada Park" 5902="202"/"" 5903="202"/"Bea Ortiz" 5904="202"/"" 5905=""/"" 5906=""/"" 5907=""/"" `
	if got != want {
		t.Fatalf("got  %s\nwant %s", got, want)
	}
}

// What presence reads (P11): each registration's extension and profile, each channel's direction, call state, presence (and whether its
// host is the domain: vox-agent 0.5.0; an older agent does not say), whether it is on a trunk and when it started, as vox-agent's `live` sends them (agent/vox_agent.py _live; agent/tests pins the keys). The rest is left
// out, and a field longer than MaxField is cut.
func TestLiveReadsRegistrationsAndChannels(t *testing.T) {
	long := strings.Repeat("9", MaxField+10)
	srv := agent(t, func(w http.ResponseWriter, _ string) {
		w.Write([]byte(`{"registrations": [
			{"extension": "201", "agent": "Yealink SIP-T54W", "expires_s": 290, "reachable": true, "ping": "reachable", "profile": "internal"},
			{"extension": "202", "agent": "PhotonVox-gateway/x", "expires_s": null, "reachable": true, "ping": "other", "profile": "apps"},
			{"extension": "` + long + `", "profile": "internal"}],
		"channels": [
			{"uuid": "9b7c1d2e-0000-4000-8000-000000000001", "call": "c1", "direction": "outbound", "gateway": false, "profile": "internal",
			 "cid_num": "202", "dest": "201", "callee_num": "201", "callstate": "RINGING", "presence": "201", "presence_in_domain": true,
			 "created": 1765800000},
			{"uuid": "9b7c1d2e-0000-4000-8000-000000000002", "direction": "inbound", "gateway": true, "callstate": "ACTIVE", "presence": "",
			 "presence_in_domain": false, "created": null},
			{"direction": "inbound", "callstate": "ACTIVE", "presence": "203", "created": "soon"},
			{"direction": "inbound", "gateway": false, "profile": "htc", "callstate": "RINGING", "presence": "4410", "presence_in_domain": false}],
		"gateways": [], "parked": []}`))
	})
	live, err := (&Client{URL: srv.URL, Secret: secret}).Live(context.Background(), "a1.vox.test")
	if err != nil {
		t.Fatal(err)
	}
	want := []Registration{{Extension: "201", Profile: "internal"}, {Extension: "202", Profile: "apps"}, {Extension: long[:MaxField], Profile: "internal"}}
	if fmt.Sprint(live.Registrations) != fmt.Sprint(want) {
		t.Fatalf("registrations: %+v", live.Registrations)
	}
	c := live.Channels
	if len(c) != 4 || c[0].Direction != "outbound" || c[0].CallState != "RINGING" || c[0].Presence != "201" || c[0].Gateway || *c[0].Created != 1765800000 ||
		c[0].PresenceElsewhere || !c[1].Gateway || c[1].Created != nil || !c[1].PresenceElsewhere || c[2].Presence != "203" || c[2].Created != nil ||
		c[2].PresenceElsewhere || c[3].Presence != "4410" || c[3].Gateway || !c[3].PresenceElsewhere {
		t.Fatalf("channels: %+v", c)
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
