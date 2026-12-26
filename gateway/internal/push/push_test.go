package push

import (
	"context"
	"errors"
	"reflect"
	"testing"
	"time"
)

func TestNoPushWakesNothing(t *testing.T) {
	var p Pusher = NoPush{}
	target := Target{Device: "6a9e2f14-3b7c-4d18-a5e0-9c4b2d7f1e36"}
	if p.Can(target) {
		t.Fatal("NoPush can push")
	}
	if err := p.Ring(context.Background(), target, Call{ID: "c"}); !errors.Is(err, ErrNoPush) {
		t.Fatalf("%v", err)
	}
	if err := p.Cancel(context.Background(), target, "c", Gone); !errors.Is(err, ErrNoPush) {
		t.Fatalf("%v", err)
	}
	if err := p.SignedOut(context.Background(), target); !errors.Is(err, ErrNoPush) {
		t.Fatalf("%v", err)
	}
	if p.Stats() != (Stats{}) {
		t.Fatalf("%+v", p.Stats())
	}
}

// The data is the contract with PVPush: docs/A3-ANDROID.md "The push message".
func TestTheDataOfACallAndOfACancelIsExactlyWhatTheNativeSideReads(t *testing.T) {
	c := Call{ID: "4f1c2b7e-9a3d-4e58-b6c0-1d2e3f4a5b6c", Number: "+15551234567", Name: "Ada Park", TTL: 30 * time.Second}
	if got, want := c.Data(), map[string]string{"t": "call", "c": c.ID, "n": "+15551234567", "name": "Ada Park"}; !reflect.DeepEqual(got, want) {
		t.Fatalf("%v", got)
	}
	c.Name = ""
	if got, want := c.Data(), map[string]string{"t": "call", "c": c.ID, "n": "+15551234567"}; !reflect.DeepEqual(got, want) {
		t.Fatalf("a caller with no name: %v", got)
	}
	if got, want := SignedOutData(), map[string]string{"t": "signed_out"}; !reflect.DeepEqual(got, want) {
		t.Fatalf("%v", got)
	}
	for why, want := range map[Reason]map[string]string{
		"":       {"t": "cancel", "c": "x"}, // not known: no `r`, as before 2026-12-23
		Gone:     {"t": "cancel", "c": "x", "r": "gone"},
		Answered: {"t": "cancel", "c": "x", "r": "answered"},
	} {
		if got := CancelData("x", why); !reflect.DeepEqual(got, want) {
			t.Fatalf("%q: %v", why, got)
		}
	}
}
