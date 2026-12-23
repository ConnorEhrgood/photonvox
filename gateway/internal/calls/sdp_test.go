package calls_test

// VOX-B-7 (December audit 2026-12-22): no audio description of a device's own reaches FreeSWITCH. Each place one could is tried here with
// what crashes FreeSWITCH 1.11.1 (a=crypto with an empty key, a video line) and with a line the gateway does not know; package sdp's own
// tests cover the check itself.

import (
	"context"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/ConnorEhrgood/photonvox/gateway/internal/fakedevice"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/fakefs"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/protocol"
)

const (
	emptyKey = "a=crypto:1 AES_CM_128_HMAC_SHA1_80 inline:\r\n"
	video    = "m=video 9 UDP/TLS/RTP/SAVPF 96\r\na=rtpmap:96 VP8/90000\r\n"
	unknown  = "a=unknown-thing:1\r\n"
)

func TestADevicesDescriptionIsCheckedAndRebuilt(t *testing.T) {
	b := newBed(t)
	ada := b.add("u-ada", domainA)
	b.push(domainA)
	remote := fakedevice.SDP("recvonly") + unknown // the device's answer to FreeSWITCH's re-offer
	o := b.options(ada)
	o.Reoffer = func(protocol.Reoffer) (string, bool) { return remote, true }
	d, err := fakedevice.Connect(context.Background(), o)
	if err != nil {
		t.Fatal(err)
	}
	defer d.Close()
	b.registered(ada, 1)
	request := func(m protocol.Body) protocol.Ack {
		t.Helper()
		a, err := d.Request(context.Background(), m)
		if err != nil {
			t.Fatal(err)
		}
		return a
	}

	// A call and a pickup: refused, and no INVITE is sent.
	for _, bad := range []string{emptyKey, video} {
		ackErr(t, request(protocol.Call{CallID: newID(), To: "9196", SDP: fakedevice.SDP("") + bad}), protocol.ErrBadRequest)
		ackErr(t, request(protocol.Pickup{CallID: newID(), Slot: "5901", SDP: fakedevice.SDP("") + bad}), protocol.ErrBadRequest)
	}
	if n := len(b.fs.Invites()); n != 0 {
		t.Fatalf("%d INVITEs reached FreeSWITCH", n)
	}
	// A line it does not know is left out, and the call goes on: its description is the gateway's own.
	id := newID()
	if a := request(protocol.Call{CallID: id, To: "9196", SDP: fakedevice.SDP("") + unknown}); !a.OK {
		t.Fatalf("%+v", a.Error)
	}
	b.next(d, "answered")
	inv := b.lastInvite()
	if strings.Contains(inv.Body, "unknown-thing") || !strings.Contains(inv.Body, fakedevice.FingerprintCanary) ||
		!strings.Contains(inv.Body, fakedevice.CandidateCanary) {
		t.Fatalf("FreeSWITCH got %q", inv.Body)
	}
	leg := b.fs.Leg(inv.CallID)

	// A re-offer: refused, the call stays up, and a good one goes through afterward.
	ackErr(t, request(protocol.Reoffer{CallID: id, SDP: fakedevice.SDP("sendonly") + emptyKey, Purpose: "hold"}), protocol.ErrBadRequest)
	if a := request(protocol.Reoffer{CallID: id, SDP: fakedevice.SDP("sendonly") + unknown, Purpose: "hold"}); !a.OK {
		t.Fatalf("%+v", a.Error)
	}
	if got := b.fs.Reinvites(); len(got) != 1 || strings.Contains(got[0], "unknown-thing") || !strings.Contains(got[0], "a=sendonly") {
		t.Fatalf("re-INVITEs %q", got)
	}
	// The device's answer to FreeSWITCH's re-offer, and the description a body-less re-INVITE gets later.
	for _, offer := range []string{fakefs.SDP("sendonly"), ""} {
		code, answer, err := leg.Reinvite(offer)
		if err != nil || code != 200 || strings.Contains(answer, "unknown-thing") || !strings.Contains(answer, "a=recvonly") {
			t.Fatalf("%v %d %q", err, code, answer)
		}
	}
	remote = fakedevice.SDP("recvonly") + emptyKey
	if code, answer, _ := leg.Reinvite(fakefs.SDP("sendonly")); code != 488 || answer != "" {
		t.Fatalf("a refused answer got %d %q", code, answer)
	}
	leg.Bye()
	b.next(d, "bye")

	// An answer: refused, and the call goes on ringing, so the app can answer again.
	og, ring := b.ring(d, ada, fakefs.OriginateOptions{})
	ackErr(t, request(protocol.Answer{CallID: ring.CallID, SDP: fakedevice.SDP("") + emptyKey}), protocol.ErrBadRequest)
	if a := request(protocol.Answer{CallID: ring.CallID, SDP: fakedevice.SDP("") + unknown}); !a.OK {
		t.Fatalf("%+v", a.Error)
	}
	select {
	case leg = <-og.Answered():
	case <-time.After(5 * time.Second):
		t.Fatal("not answered")
	}
	if code, answer, err := leg.Reinvite(""); err != nil || code != 200 || strings.Contains(answer, "unknown-thing") {
		t.Fatalf("%v %d %q", err, code, answer)
	}

	// The refusals are in the log by reason, with none of the device's text (bed.sweep looks for the canaries too).
	logs := b.logs.String()
	if strings.Count(logs, `"event":"sdp_refused"`) != 7 || !strings.Contains(logs, `"reason":"crypto"`) || !strings.Contains(logs, `"reason":"media"`) ||
		strings.Contains(logs, "AES_CM") || strings.Contains(logs, "VP8") {
		t.Errorf("the log: %s", logs)
	}
}

// The check never costs a real app its emergency call: what each browser and platform sends passes on a call to an emergency number
// (fakefs answers it in this process; nothing is dialed).
func TestEveryAppsDescriptionReachesTheEmergencyRoute(t *testing.T) {
	b := newBed(t)
	ada := b.add("u-ada", domainA)
	b.push(domainA)
	d := b.connect(ada)
	b.registered(ada, 1)
	for _, name := range []string{"chrome-offer", "chrome-recvonly", "firefox-offer", "webkit-offer", "safari-offer", "android-offer"} {
		text, err := os.ReadFile("../sdp/testdata/" + name + ".sdp")
		if err != nil {
			t.Fatal(err)
		}
		id := newID()
		if a, err := d.Request(context.Background(), protocol.Call{CallID: id, To: "911", SDP: string(text)}); err != nil || !a.OK {
			t.Fatalf("%s: %v %+v", name, err, a.Error)
		}
		b.next(d, "answered")
		if inv := b.lastInvite(); !inv.Authorized || !strings.HasPrefix(inv.RURI, "sip:911@") || !strings.Contains(inv.Body, "\r\na=fingerprint:sha-256 ") {
			t.Fatalf("%s: FreeSWITCH got %+v", name, inv)
		}
		if a, err := d.Request(context.Background(), protocol.Bye{CallID: id}); err != nil || !a.OK {
			t.Fatalf("%s: %v %+v", name, err, a.Error)
		}
	}
}

// An answer repeats the transport of FreeSWITCH's offer, which is not the word the device's own offers have. Refusing it made every incoming call to
// an app fail on staging (2026-12-23), and nothing here showed it: the fakes offered what a browser offers.
func TestAnAnswerInTheEnginesOwnFormIsTaken(t *testing.T) {
	b := newBed(t)
	ada := b.add("u-ada", domainA)
	b.push(domainA)
	d := b.connect(ada)
	b.registered(ada, 1)
	for _, name := range []string{"chrome-answer-engine", "firefox-answer-engine", "webkit-answer-engine", ""} {
		og, ring := b.ring(d, ada, fakefs.OriginateOptions{})
		if !strings.Contains(ring.SDP, "\r\nm=audio 16384 RTP/SAVPF ") {
			t.Fatalf("fakefs does not offer as FreeSWITCH does: %q", ring.SDP)
		}
		answer := fakedevice.AnswerSDP(ring.SDP, "")
		if name != "" {
			text, err := os.ReadFile("../sdp/testdata/" + name + ".sdp")
			if err != nil {
				t.Fatal(err)
			}
			answer = string(text)
		}
		if a, err := d.Request(context.Background(), protocol.Answer{CallID: ring.CallID, SDP: answer}); err != nil || !a.OK {
			t.Fatalf("%s: %v %+v", name, err, a.Error)
		}
		select {
		case leg := <-og.Answered():
			leg.Bye()
			b.next(d, "bye")
		case <-time.After(5 * time.Second):
			t.Fatalf("%s: not answered", name)
		}
	}
}
