package push

import (
	"context"
	"errors"
	"testing"
)

// fakePusher is what A3's pushers will look like to the gateway: it records what it was asked to wake.
type fakePusher struct{ woke []string }

func (f *fakePusher) Wake(_ context.Context, device, call string) error {
	f.woke = append(f.woke, device+"/"+call)
	return nil
}

func TestNoPushWakesNothing(t *testing.T) {
	var p Pusher = NoPush{}
	if err := p.Wake(context.Background(), "d", "c"); !errors.Is(err, ErrNoPush) {
		t.Fatalf("%v", err)
	}
}

func TestAPusherIsReachedThroughTheInterface(t *testing.T) {
	f := &fakePusher{}
	var p Pusher = f
	if err := p.Wake(context.Background(), "6a9e2f14", "4f1c2b7e"); err != nil || len(f.woke) != 1 || f.woke[0] != "6a9e2f14/4f1c2b7e" {
		t.Fatalf("%v %v", err, f.woke)
	}
}
