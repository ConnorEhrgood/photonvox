// Package push is where a call wakes an app that is not connected (docs/A1-PLAN.md §10.6 step 3, §10.9). A1 has no push: NoPush is the
// only Pusher, and an INVITE to a device that is not connected gets 480. A3 adds APNs VoIP and FCM behind the same interface.
package push

import (
	"context"
	"errors"
)

// ErrNoPush is NoPush's answer: the device cannot be woken.
var ErrNoPush = errors.New("push: this gateway cannot wake devices")

// Pusher wakes a device for an incoming call.
type Pusher interface {
	Wake(ctx context.Context, device, call string) error
}

// NoPush wakes nothing (A1).
type NoPush struct{}

// Wake answers ErrNoPush.
func (NoPush) Wake(context.Context, string, string) error { return ErrNoPush }
