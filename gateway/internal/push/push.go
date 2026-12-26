// Package push is where a call wakes an app that is not connected (docs/A1-PLAN.md §10.6 step 3, §10.9; docs/ARCHITECTURE.md §18a "Calls that
// ring when the app is closed"). A1 had no push: NoPush was the only Pusher, and an INVITE to a device that was not connected got 480. A3 adds FCM
// (internal/push/fcm) behind the same interface; APNs VoIP (iOS) is a later sender.
//
// What a push carries, and nothing else (docs/A3-ANDROID.md "The push message", which PVPush's native lane reads): a high-priority data message
// with `t` ("call" or "cancel"), `c` (the call's id, the one `ring` will carry), and for a call `n` (the caller's number) and `name` (the caller's
// display name, left out when there is none), for a cancel `r` (why it stopped ringing, left out when that is not known). A device that was signed
// out while it was not connected gets `t` "signed_out" and nothing else: its owner has to know that it neither rings nor calls 911. No SDP, no ICE, no extension, no domain, no credential, no organization: the app learns the rest
// once it has connected and claimed the call.
//
// A push token is a registry.PushToken: it never prints, and nothing here logs it (a call is named by its id, a device by its first 8 digits, a
// token by registry.PushToken.Hash at most).
package push

import (
	"context"
	"errors"
	"time"

	"github.com/ConnorEhrgood/photonvox/gateway/internal/registry"
)

// Errors a Pusher answers with.
var (
	// ErrNoPush: this gateway cannot wake devices (NoPush; or a device whose kind no sender here serves).
	ErrNoPush = errors.New("push: this gateway cannot wake devices")
	// ErrTokenInvalid: the push service says the token is not registered any more (the app was uninstalled, or its token rotated). The sender
	// has already stopped offering that token (Can answers false for it), and the admin API names the device (calls.Engine.Unwakeable).
	ErrTokenInvalid = errors.New("push: the push service no longer knows this token")
	// ErrRejected: the push service refused the message for good (a bad request, a forbidden sender): retrying cannot help.
	ErrRejected = errors.New("push: the push service refused the message")
	// ErrUnavailable: the push service could not be reached or kept failing after the retries.
	ErrUnavailable = errors.New("push: the push service could not be reached")
)

// Target is the device to wake: its id (logs name its first 8 digits) and the registry's push registration for it.
type Target struct {
	Device string
	Push   registry.Push
}

// Call is what an incoming-call push tells the app.
type Call struct {
	ID     string        // the gateway's call id: the `call_id` of the ring that follows, and the push's collapse key
	Number string        // the caller's number as the ring's from.number
	Name   string        // the caller's display name; "" when the caller has none
	TTL    time.Duration // how long the push service keeps the message when the device is unreachable: the ring time
}

// Message kinds, the `t` of a push's data.
const (
	KindCall      = "call"
	KindCancel    = "cancel"
	KindSignedOut = "signed_out"
)

// Data is the data of a call push: t, c, n and name (name left out when empty). The values are strings, as every push service requires.
func (c Call) Data() map[string]string {
	d := map[string]string{"t": KindCall, "c": c.ID, "n": c.Number}
	if c.Name != "" {
		d["name"] = c.Name
	}
	return d
}

// Reason is why a call stopped ringing before the device answered it, the `r` of a cancel push (December audit, APP-12): with it a phone whose
// app is closed can say "Missed call", and say nothing of one that was taken elsewhere. An older app ignores it.
type Reason string

// The reasons. "" is not sent: the gateway gave the call up itself, and other phones may still ring.
const (
	Gone     Reason = "gone"     // the caller hung up, or nobody answered in time
	Answered Reason = "answered" // another phone or app answered it
)

// CancelData is the data of a cancel push: the call ended before the device answered it.
func CancelData(callID string, why Reason) map[string]string {
	d := map[string]string{"t": KindCancel, "c": callID}
	if why != "" {
		d["r"] = string(why)
	}
	return d
}

// SignedOutData is the data of the last push a signed-out device gets. An older app ignores it.
func SignedOutData() map[string]string { return map[string]string{"t": KindSignedOut} }

// Stats are a Pusher's counters since the start, for the status. Counts only: never a token or a message.
type Stats struct {
	Enabled       bool  // a sender is configured
	Sent          int64 // call pushes the push service accepted
	Canceled      int64 // cancel pushes it accepted
	Failed        int64 // pushes that failed for good (a rejection, a token it no longer knows, the retries used up)
	Retried       int64 // attempts made again after a 5xx, a 429 or a connection failure
	InvalidTokens int64 // tokens the push service said it no longer knows (each is also a Failed)
	TokenRefresh  int64 // access tokens obtained
}

// Pusher wakes a device for an incoming call and tells it the call ended.
type Pusher interface {
	// Can says a push could be sent to t now: a sender for its kind is configured and the token is not one the push service has said it
	// no longer knows. The engine keeps such a device registered with FreeSWITCH while it has no session, and holds a call for it.
	Can(t Target) bool
	// Ring sends the incoming-call push. It returns when the push service accepted the message (or failed for good); ctx bounds it.
	Ring(ctx context.Context, t Target, c Call) error
	// Cancel sends the cancel push for a call that ended before the device answered it, with why when that is known.
	Cancel(ctx context.Context, t Target, callID string, why Reason) error
	// SignedOut tells a device that is not connected that it was signed out: it no longer rings, and can call nobody, 911 included.
	SignedOut(ctx context.Context, t Target) error
	// Stats are the counters since the start.
	Stats() Stats
}

// NoPush wakes nothing (A1, and a gateway with no push credential).
type NoPush struct{}

// Can is always false.
func (NoPush) Can(Target) bool { return false }

// Ring answers ErrNoPush.
func (NoPush) Ring(context.Context, Target, Call) error { return ErrNoPush }

// Cancel answers ErrNoPush.
func (NoPush) Cancel(context.Context, Target, string, Reason) error { return ErrNoPush }

// SignedOut answers ErrNoPush.
func (NoPush) SignedOut(context.Context, Target) error { return ErrNoPush }

// Stats says nothing is configured.
func (NoPush) Stats() Stats { return Stats{} }
