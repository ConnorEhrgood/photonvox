package sipua

import (
	"encoding/json"
	"log/slog"
	"net"
	"strings"
	"testing"
	"time"

	"github.com/emiago/sipgo/sip"

	"github.com/ConnorEhrgood/photonvox/gateway/internal/fakefs"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/logx"
)

// lines is every JSON log line with event ev.
func lines(t *testing.T, logs *syncBuffer, ev string) []map[string]any {
	t.Helper()
	var out []map[string]any
	for _, l := range strings.Split(strings.TrimSpace(logs.String()), "\n") {
		var m map[string]any
		if l == "" || json.Unmarshal([]byte(l), &m) != nil {
			continue
		}
		if m["event"] == ev {
			out = append(out, m)
		}
	}
	return out
}

// A FreeSWITCH that cannot be reached is logged (P6b; SPIKES §2f: on CT 610 the staging guard dropped the gateway's packets to
// 127.0.0.1:5091 and nothing said so): the first failure at once, then at most one line per LogEvery however fast the supervisor redials,
// each with the failures so far; when FreeSWITCH is back, the connected line says how many failed. No line carries a credential.
func TestALinkThatCannotBeReachedIsLogged(t *testing.T) {
	ln, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	addr := ln.Addr().String()
	ln.Close() // nothing listens there now: every dial is refused
	logs := &syncBuffer{}
	h := &handler{}
	tm := Timings{BackoffMin: 5 * time.Millisecond, BackoffMax: 20 * time.Millisecond, LogEvery: 300 * time.Millisecond}
	ua, err := New(Config{FSWS: "ws://" + addr, Timings: tm, Log: logx.New(logs, slog.LevelDebug)}, h)
	if err != nil {
		t.Fatal(err)
	}
	defer ua.Close()
	ua.Register(device, Binding{Domain: domain, Extension: "201", Credential: password})
	time.Sleep(time.Second)
	failed := lines(t, logs, "fs_unreachable")
	if len(failed) < 2 || len(failed) > 5 {
		t.Fatalf("%d lines in 1 s (LogEvery 300 ms):\n%s", len(failed), logs.String())
	}
	first, last := failed[0], failed[len(failed)-1]
	if first["level"] != "WARN" || first["reason"] != "refused" || first["fs"] != addr || first["failures"] != 1.0 {
		t.Fatalf("first line %v", first)
	}
	if n, _ := last["failures"].(float64); n <= float64(len(failed)) { // the supervisor redialed far more often than it logged
		t.Fatalf("last line %v after %d lines", last, len(failed))
	}

	fs, err := fakefs.NewAt(addr)
	if err != nil {
		t.Fatal(err)
	}
	defer fs.Close()
	fs.AddUser(domain, "201", password)
	eventually(t, "connected", func() bool { up, _ := ua.Connected(); return up })
	eventually(t, "registered", func() bool { return len(fs.Bindings("201@"+domain)) == 1 })
	connected := lines(t, logs, "fs_connected")
	if len(connected) != 1 || connected[0]["after_failures"] == nil {
		t.Fatalf("connected %v", connected)
	}
	if strings.Contains(logs.String(), password) || strings.Contains(logs.String(), "Authorization") {
		t.Fatalf("a credential in the log:\n%s", logs.String())
	}
	// A loss after that is the connection's own line, and failures count from zero again.
	fs.Close()
	eventually(t, "the loss logged", func() bool { return len(lines(t, logs, "fs_lost")) == 1 })
	eventually(t, "a new failure logged", func() bool {
		f := lines(t, logs, "fs_unreachable")
		return len(f) > len(failed) && f[len(failed)]["failures"] == 1.0
	})
}

// sipgo hands each request its own goroutine, so FreeSWITCH's requests in a dialog may be handled out of order: a transfer's last NOTIFY
// after its BYE of the transferor (P6b). Each is taken whatever its CSeq; only a re-INVITE older than the newest request is refused (500).
func TestRequestsInADialogAreTakenOutOfOrder(t *testing.T) {
	b := newBed(t, Timings{})
	b.ua.Register(device, Binding{Domain: domain, Extension: "201", Credential: password})
	b.registered("201@"+domain, 1)
	got := make(chan string, 8)
	b.h.set(func(in *Incoming) {
		_, confirmed, err := in.Answer([]byte("v=0\r\n"), func(r *Request) {
			got <- r.Method
			r.Respond(200, "OK")
		})
		if err == nil {
			<-confirmed
		}
	})
	o := b.fs.Originate("201@"+domain, fakefs.OriginateOptions{FromNumber: "202"})
	var leg *fakefs.Leg
	select {
	case leg = <-o.Answered():
	case <-time.After(5 * time.Second):
		t.Fatal("not answered")
	}
	reinvite := leg.Prepare(sip.INVITE, "")
	notify := leg.Prepare(sip.NOTIFY, "")
	info := leg.Prepare(sip.INFO, "")
	bye := leg.Prepare(sip.BYE, "")
	for _, c := range []struct {
		req  *sip.Request
		want int
	}{{info, 200}, {bye, 200}, {notify, 200}, {reinvite, 500}} {
		if st, err := leg.Send(c.req); err != nil || st != c.want {
			t.Fatalf("%s: %d %v, want %d", c.req.Method, st, err, c.want)
		}
	}
	var methods []string
	for len(methods) < 3 {
		select {
		case m := <-got:
			methods = append(methods, m)
		case <-time.After(5 * time.Second):
			t.Fatalf("handled %v", methods)
		}
	}
	if strings.Join(methods, " ") != "INFO BYE NOTIFY" {
		t.Fatalf("handled %v", methods)
	}
}
