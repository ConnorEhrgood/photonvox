package calls_test

// Edges the review of 2026-12-12 found, each against fakefs and the real gateway packages, under -race.

import (
	"context"
	"testing"
	"time"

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
