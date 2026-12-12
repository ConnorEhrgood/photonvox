package calls

import (
	"context"
	"testing"
	"time"
)

// A NOTIFY's Event id and sipfrag status, as FreeSWITCH writes them (Event: refer;id=<the REFER's CSeq>; "SIP/2.0 200 OK").
func TestEventIDAndSipfrag(t *testing.T) {
	for in, want := range map[string]uint32{"id=7": 7, " ID = 12 ": 12, "x=1;id=3": 3, "": 0, "id=": 0, "id=x": 0, "id=4294967296": 0} {
		if got := eventID(in); got != want {
			t.Errorf("eventID(%q) = %d, want %d", in, got, want)
		}
	}
	for in, want := range map[string]int{"SIP/2.0 200 OK\r\n": 200, "SIP/2.0 403 Forbidden": 403, "SIP/2.0 100 Trying\r\nX: y": 100,
		"": 0, "SIP/2.0": 0, "HTTP/1.1 200 OK": 0, "SIP/2.0 abc": 0, "SIP/2.0 99 Low": 0, "SIP/2.0 700 High": 0} {
		if got := sipfrag([]byte(in)); got != want {
			t.Errorf("sipfrag(%q) = %d, want %d", in, got, want)
		}
	}
}

// A transfer takes the result of its own REFER only: a late NOTIFY of an earlier REFER on the call (its Event id another CSeq) is
// skipped; one that names no id is taken; a subscription that ended without a result is no result; once the call ended, the result is
// waited for Timings.TransferAfterBye at most.
func TestReferResultIsItsOwnREFERs(t *testing.T) {
	e := &Engine{t: Timings{TransferAfterBye: 50 * time.Millisecond}.withDefaults()}
	c := newCall("6a9e2f14-3b7c-4d18-a5e0-000000000001", &device{id: "d"}, "o", false)
	w := &referWatch{final: make(chan referFinal, 8)}
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	w.final <- referFinal{id: 3, status: 200}
	w.final <- referFinal{id: 5, status: 403}
	if st, ok := e.referResult(ctx, c, w, 5); st != 403 || !ok {
		t.Fatalf("got %d %v, want 403", st, ok)
	}
	w.final <- referFinal{status: 202}
	if st, ok := e.referResult(ctx, c, w, 9); st != 202 || !ok {
		t.Fatalf("got %d %v, want 202", st, ok)
	}
	w.final <- referFinal{id: 9}
	if st, ok := e.referResult(ctx, c, w, 9); st != 0 || ok {
		t.Fatalf("got %d %v, want no result", st, ok)
	}
	close(c.done)
	start := time.Now()
	if _, ok := e.referResult(ctx, c, w, 9); ok || time.Since(start) > time.Second {
		t.Fatalf("waited %v after the call ended", time.Since(start))
	}
	short, stop := context.WithTimeout(context.Background(), 20*time.Millisecond)
	defer stop()
	if _, ok := e.referResult(short, newCall("x", &device{id: "d"}, "o", false), w, 9); ok {
		t.Fatal("a result from nowhere")
	}
}
