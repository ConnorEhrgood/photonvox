package calls_test

// Edges the review of 2026-12-12 found, each against fakefs and the real gateway packages, under -race.

import (
	"context"
	"fmt"
	"sync"
	"testing"
	"time"

	"github.com/ConnorEhrgood/photonvox/gateway/internal/fakedevice"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/fakefs"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/limits"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/protocol"
)

// D15 keeps only what FreeSWITCH's emergency route takes (911 and 933, limits.Emergency.Kept). A call to extension 1911 or 112, which
// vox-api allows, is ended by revocation and by the grace like any other: the broad match of the limits let a signed-out device keep
// such a call, and its session and TURN credentials, as long as it liked.
func TestRevocationAndTheGraceEndCallsToExtensionsLike911(t *testing.T) {
	b := newBed(t)
	ada := b.add("u-ada", domainA)
	bob := b.add("u-bob", domainA)
	b.push(domainA)
	d := b.connect(ada)
	b.registered(ada, 1)
	_, leg := b.answered(d, "1911")
	ada.state = "signed_out"
	b.push(domainA)
	b.next(d, "signed_out")
	if code, _ := d.Closed(context.Background()); code != protocol.CloseSignedOut {
		t.Fatalf("closed %d", code)
	}
	select {
	case <-leg.Ended():
		if !leg.ByGateway() {
			t.Fatal("not the gateway's BYE")
		}
	case <-time.After(5 * time.Second):
		t.Fatal("the call to 1911 outlived the revocation")
	}

	d = b.connect(bob)
	b.registered(bob, 1)
	_, leg = b.answered(d, "112")
	d.Drop()
	select {
	case <-leg.Ended():
		if !leg.ByGateway() {
			t.Fatal("not the gateway's BYE")
		}
	case <-time.After(5 * time.Second):
		t.Fatal("the call to 112 outlived the grace")
	}
}

// The end of a drain hangs up a call to extension 7933; a 911 call stays up (D15).
func TestDrainEndsCallsToExtensionsLike911(t *testing.T) {
	b := newBed(t)
	ada := b.add("u-ada", domainA)
	b.push(domainA)
	d := b.connect(ada)
	b.registered(ada, 1)
	_, ext := b.answered(d, "7933")
	_, e911 := b.answered(d, "911")
	ctx, cancel := context.WithTimeout(context.Background(), 300*time.Millisecond)
	defer cancel()
	b.hub.Drain(ctx)
	b.engine.Shutdown(ctx)
	b.stopped.Store(true)
	select {
	case <-ext.Ended():
		if !ext.ByGateway() {
			t.Fatal("not the gateway's BYE")
		}
	case <-time.After(5 * time.Second):
		t.Fatal("the call to 7933 outlived the drain")
	}
	select {
	case <-e911.Ended():
		t.Fatal("the drain ended the 911 call")
	default:
	}
}

// FreeSWITCH may hang up as soon as the gateway ACKed its 200, before the gateway recorded the answer. The device then hears bye and never
// answered after it, and no dialog is left behind in the user agent.
func TestAByeRightAfterTheAnswerIsTheLastWord(t *testing.T) {
	b := newBed(t)
	b.fs.SetBehavior("7500", fakefs.Behavior{ByeOnAck: true})
	var ls []*line
	for i := range 6 {
		ls = append(ls, b.add(fmt.Sprintf("u-%d", i), domainA))
	}
	b.push(domainA)
	var devs []*fakedevice.Device
	for _, l := range ls {
		devs = append(devs, b.connect(l))
	}
	var wg sync.WaitGroup
	for _, d := range devs {
		wg.Add(1)
		go func() {
			defer wg.Done()
			for range limits.DeviceAttempts {
				id := newID()
				a, err := d.Request(context.Background(), protocol.Call{CallID: id, To: "7500", SDP: fakedevice.SDP("")})
				if err != nil || !a.OK {
					t.Errorf("call: %v %+v", err, a.Error)
					return
				}
				for {
					m, err := d.Next(context.Background(), "bye")
					if err != nil {
						t.Error(err)
						return
					}
					if m.Body.(protocol.Bye).CallID == id {
						break
					}
				}
				time.Sleep(250 * time.Millisecond) // under the session's message limit
			}
		}()
	}
	wg.Wait()
	b.eventually("no dialog left in the user agent", func() bool { return b.engine.UA().Dialogs() == 0 })
	for i, d := range devs {
		over := map[string]bool{}
		for _, f := range d.Frames() {
			m, err := protocol.Decode([]byte(f), protocol.ToDevice)
			if err != nil {
				t.Fatal(err)
			}
			switch body := m.Body.(type) {
			case protocol.Bye:
				over[body.CallID] = true
			case protocol.Answered:
				if over[body.CallID] {
					t.Errorf("device %d: answered after bye for %s", i, body.CallID)
				}
			}
		}
		if n := len(b.engine.Calls(ls[i].id)); n != 0 {
			t.Errorf("device %d: %d calls held", i, n)
		}
	}
}
