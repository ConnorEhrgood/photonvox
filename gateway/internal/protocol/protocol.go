// Package protocol is contract/calling/v1 in Go (docs/A1-PLAN.md §6.1–6.2): the messages an app device and vox-gateway exchange over
// wss://<host>/v1/device, a strict decoder that names the field it refuses, and the protocol's constants.
//
// The contract's files are the reference: contract_test.go holds Decode to every sample and invalid case in contract/calling/v1 (with
// santhosh-tekuri/jsonschema as the second opinion), and vectors_test.go reproduces the contracts' vectors. Messages carry no SIP
// credential: the only credential is a TURN REST credential in an ICE server.
package protocol

// Subprotocol is the WebSocket subprotocol; an upgrade without it is refused (HTTP 400).
const Subprotocol = "photonvox.calling.v1"

// Limits (§6.1).
const (
	MaxFrameBytes = 65536 // a larger frame closes the session with CloseTooLarge
	MaxSDP        = 16384 // characters
	MaxCalls      = 3     // calls at once per device (limits.calls in ready); emergency calls bypass it (A1-PLAN §10.7)
	// MaxListedCalls is the most calls a connect may resume and a ready may list: limits.calls at its most (10) and the emergency calls
	// that bypass it. The gateway never holds more calls for one device than this, so every call it holds can be listed.
	MaxListedCalls = 16
)

// Close codes (§6.2; the contract's $defs/close_code).
const (
	CloseNormal       = 1000
	CloseRestarting   = 1012 // after going_away
	CloseBadMessage   = 4400 // a bad message, or no subprotocol
	CloseUnauthorized = 4401 // every authentication failure alike; never proof of revocation, so a device never wipes on it
	CloseNoConnect    = 4408 // no connect within 10 s
	CloseReplaced     = 4409 // a newer session of the same device
	CloseSignedOut    = 4410 // only after a valid signature by a revoked key: the device wipes its key
	CloseTooLarge     = 4413
	CloseTooMany      = 4429
)

// CloseCodes lists every close code, as the contract does.
var CloseCodes = []int{CloseNormal, CloseRestarting, CloseBadMessage, CloseUnauthorized, CloseNoConnect, CloseReplaced, CloseSignedOut,
	CloseTooLarge, CloseTooMany}

// Error codes in a failed ack (§6.2; the contract's $defs/error_code).
const (
	ErrBadRequest        = "bad_request"
	ErrUnknownCall       = "unknown_call" // also for another device's call, so call ids cannot be probed
	ErrCallGone          = "call_gone"
	ErrNotAllowed        = "not_allowed"
	ErrBusy              = "busy"
	ErrTooMany           = "too_many"
	ErrLineUnavailable   = "line_unavailable"
	ErrEngineUnavailable = "engine_unavailable"
	ErrTimeout           = "timeout"
	ErrNotSupported      = "not_supported"
	ErrDraining          = "draining"
	ErrInternal          = "internal"
)

// ErrorCodes lists every error code, as the contract does.
var ErrorCodes = []string{ErrBadRequest, ErrUnknownCall, ErrCallGone, ErrNotAllowed, ErrBusy, ErrTooMany, ErrLineUnavailable,
	ErrEngineUnavailable, ErrTimeout, ErrNotSupported, ErrDraining, ErrInternal}

// Features a gateway may announce in hello. A device uses a feature's messages only when it is announced.
const (
	FeatureHold     = "hold"
	FeatureDTMF     = "dtmf"
	FeatureTransfer = "transfer"
	FeaturePark     = "park"
	FeaturePresence = "presence"
	// FeaturePresenceStale (P6c, 2026-12-12): a watch may ask to be told when its states go out of date (PresenceWatch.Stale), and is then
	// sent Presence.Stale. Announced with presence only.
	FeaturePresenceStale = "presence_stale"
	// FeatureParkedParty (2026-12-20): a watch may ask for the other party of each parked call (PresenceWatch.Parties), and is then sent
	// ParkedCall.From where the engine could tell. Announced with presence only.
	FeatureParkedParty = "parked_party"
)

// Direction is which side receives a message: the contract's to_gateway and to_device.
type Direction int

const (
	ToGateway Direction = iota + 1 // sent by a device; the gateway decodes these
	ToDevice                       // sent by the gateway; a device (or the test harness's fake device) decodes these
)

// Message is one frame: {id, type, ts, body}.
type Message struct {
	ID   string `json:"id"`   // ^[A-Za-z0-9_-]{1,64}$, idempotent per session
	Type string `json:"type"` // set from Body by Encode
	TS   string `json:"ts"`   // RFC 3339 UTC with milliseconds (Timestamp)
	Body Body   `json:"body"`
}

// Body is a message's body; its type names the message.
type Body interface{ MessageType() string }

// Hello is the gateway's first frame (not acked).
type Hello struct {
	Protocol   int      `json:"protocol"` // 1
	Nonce      string   `json:"nonce"`    // 32 bytes, base64url: what connect signs
	ServerTime string   `json:"server_time"`
	ExpiresInS int      `json:"expires_in_s"`
	Features   []string `json:"features"`
}

// Connect is the device's proof of its key; acked with Ready, refused with a close.
type Connect struct {
	DeviceID   string   `json:"device_id"`
	Sig        string   `json:"sig"` // P1363 r||s, base64url, over the connect string (§6.3)
	Platform   string   `json:"platform"`
	AppVersion string   `json:"app_version"`
	Resume     []string `json:"resume,omitzero"` // nil: left out; empty: []
}

// Ping is the gateway's keepalive, every 25 s; the device acks it.
type Ping struct{}

// ICERequest asks for fresh STUN/TURN servers; acked with ICEConfig.
type ICERequest struct{}

// Call is an outgoing call with the device's offer.
type Call struct {
	CallID string `json:"call_id"`
	To     string `json:"to"` // digits, * and #, an optional leading +; never a SIP URI
	SDP    string `json:"sdp"`
}

// Progress says an outgoing call is trying, ringing or has early media.
type Progress struct {
	CallID string `json:"call_id"`
	State  string `json:"state"`
	SDP    string `json:"sdp,omitempty"`
}

// Answered says an outgoing call was answered.
type Answered struct {
	CallID string `json:"call_id"`
	SDP    string `json:"sdp"`
}

// Ring is an incoming call with FreeSWITCH's offer and fresh ICE servers.
type Ring struct {
	CallID string    `json:"call_id"`
	From   Caller    `json:"from"`
	SDP    string    `json:"sdp"`
	ICE    ICEConfig `json:"ice"`
}

// Caller is who is calling.
type Caller struct {
	Number string `json:"number"`
	Name   string `json:"name,omitempty"`
}

// Answer answers a ringing call.
type Answer struct {
	CallID string `json:"call_id"`
	SDP    string `json:"sdp"`
}

// Decline stops ringing on this device only (busy: 486, decline: 603).
type Decline struct {
	CallID string `json:"call_id"`
	Reason string `json:"reason"`
}

// CancelRequest is a device giving up its own unanswered outgoing call (type cancel, to the gateway).
type CancelRequest struct {
	CallID string `json:"call_id"`
}

// CancelNotice says an incoming call stopped ringing (type cancel, to a device).
type CancelNotice struct {
	CallID string `json:"call_id"`
	Reason string `json:"reason"` // answered_elsewhere, caller_gone, timeout
}

// Bye ends a call, either way.
type Bye struct {
	CallID    string `json:"call_id"`
	Reason    string `json:"reason,omitempty"`
	SIPStatus int    `json:"sip_status,omitempty"` // 300-699
}

// Reoffer is a new offer in an answered call, either way; acked with SDPResult.
type Reoffer struct {
	CallID  string `json:"call_id"`
	SDP     string `json:"sdp"`
	Purpose string `json:"purpose"` // hold, resume, ice_restart, remote
}

// DTMF is the INFO fallback for digits.
type DTMF struct {
	CallID     string `json:"call_id"`
	Digits     string `json:"digits"`
	DurationMS int    `json:"duration_ms"`
}

// Transfer is blind (To) or attended (Replaces, the device's other call), never both.
type Transfer struct {
	CallID   string `json:"call_id"`
	To       string `json:"to,omitempty"`
	Replaces string `json:"replaces,omitempty"`
}

// TransferProgress reports a transfer's NOTIFYs.
type TransferProgress struct {
	CallID    string `json:"call_id"`
	Status    string `json:"status"`
	SIPStatus int    `json:"sip_status,omitempty"` // 100-699
}

// Park parks a call on the next free slot; acked with ParkResult. A device never names a slot.
type Park struct {
	CallID string `json:"call_id"`
}

// Pickup takes a parked call, like Call.
type Pickup struct {
	CallID string `json:"call_id"`
	Slot   string `json:"slot"` // digits only (FusionPBX's *5901 is slot "5901")
	SDP    string `json:"sdp"`
}

// Line is the device's line: the line message's body, and part of Ready.
type Line struct {
	User      string `json:"user"`
	Extension string `json:"extension"`
	Name      string `json:"name"`
	Ring      string `json:"ring"`             // everywhere, app, desk
	State     string `json:"state"`            // ready, unavailable
	Reason    string `json:"reason,omitempty"` // only when unavailable: registry_stale, credential_refused, no_credential, engine_unavailable
}

// PresenceWatch watches the device's own domain; acked with PresenceSnapshot. Stale true (feature presence_stale, P6c) asks to be told
// when the states go out of date and when they are current again (Presence.Stale); nil leaves the field out, and false asks nothing.
//
// Parties true (feature parked_party) asks that each parked call carries who is parked (ParkedCall.From); a watch that does not ask is
// sent the entries as before, so an older app never sees a field it does not know.
type PresenceWatch struct {
	Stale   *bool `json:"stale,omitzero"`
	Parties *bool `json:"parties,omitzero"`
}

// PresenceUnwatch stops watching.
type PresenceUnwatch struct{}

// Presence is what changed, sent only to a device that is watching. Parked nil leaves the parked list out; an empty, non-nil Parked
// sends [] (no call is parked now), which is not the same thing. Stale (feature presence_stale, P6c; only to a watch that asked for it):
// true, the gateway cannot read the states now and those the device holds are the last known; false, they are current again (the changes
// since come with it); nil leaves it out (no change).
type Presence struct {
	Changes []PresenceState `json:"changes"`
	Parked  []ParkedCall    `json:"parked,omitzero"`
	Stale   *bool           `json:"stale,omitzero"`
}

// PresenceState is one extension's state.
type PresenceState struct {
	Extension string `json:"extension"`
	State     string `json:"state"` // available, ringing, on_call, offline
	Since     string `json:"since"`
}

// ParkedCall is a call waiting in a parking slot. From is the other party (the caller ID of the parked leg), only to a watch that asked
// for it (PresenceWatch.Parties) and only where the engine could tell: the zero Caller is left out.
type ParkedCall struct {
	Slot  string `json:"slot"`
	Since string `json:"since"`
	From  Caller `json:"from,omitzero"`
}

// SignedOut tells a device it was signed out (then close 4410; not acked).
type SignedOut struct {
	Reason string `json:"reason"` // signed_out, revoked, removed
}

// GoingAway announces a restart (then close 1012; not acked).
type GoingAway struct {
	RetryAfterMS int `json:"retry_after_ms"` // 2000-5000
}

// Ack answers a message: OK with a Result, or not OK with an Error.
type Ack struct {
	Ack    string    `json:"ack"`
	OK     bool      `json:"ok"`
	Result AckResult `json:"result,omitempty"`
	Error  *Error    `json:"error,omitempty"`
}

// Error is a failed ack's reason.
type Error struct {
	Code         string `json:"code"`
	Detail       string `json:"detail"` // one plain sentence, at most 300 characters
	SIPStatus    int    `json:"sip_status,omitempty"`
	RetryAfterMS int    `json:"retry_after_ms,omitempty"`
}

// AckResult is an ack's result. Decode tells the shapes apart by their first field, in this order: session (Ready), servers (ICEConfig),
// sdp (SDPResult), slot (ParkResult), states (PresenceSnapshot), otherwise Empty.
type AckResult interface{ ackResult() }

// Ready answers connect.
type Ready struct {
	Session  string        `json:"session"`
	Line     Line          `json:"line"`
	Features []string      `json:"features"`
	Limits   Limits        `json:"limits"`
	ICE      ICEConfig     `json:"ice"`
	Calls    []ResumedCall `json:"calls"`
}

// Limits are the session's limits.
type Limits struct {
	Calls        int `json:"calls"`
	MessageBytes int `json:"message_bytes"`
}

// ResumedCall is a call the gateway still holds for a reconnecting device.
type ResumedCall struct {
	CallID string `json:"call_id"`
	State  string `json:"state"` // setup, ringing, active
}

// ICEConfig is the STUN/TURN servers to use, and for how long.
type ICEConfig struct {
	Servers []ICEServer `json:"servers"`
	TTLS    int         `json:"ttl_s"`
}

// ICEServer is one RTCIceServer. Credential is a short-lived TURN REST credential.
type ICEServer struct {
	URLs       []string `json:"urls"`
	Username   string   `json:"username,omitempty"`
	Credential string   `json:"credential,omitempty"`
}

// SDPResult answers a reoffer.
type SDPResult struct {
	SDP string `json:"sdp"`
}

// ParkResult answers park: the slot, or nil when the gateway could not tell which.
type ParkResult struct {
	Slot *string `json:"slot"`
}

// PresenceSnapshot answers presence_watch.
type PresenceSnapshot struct {
	States []PresenceState `json:"states"`
	Parked []ParkedCall    `json:"parked"`
}

// CallOf is the call a device's request names (its call_id), or "" for a request that names none (ice, presence_watch...).
func CallOf(b Body) string {
	switch b := b.(type) {
	case Call:
		return b.CallID
	case Answer:
		return b.CallID
	case Decline:
		return b.CallID
	case CancelRequest:
		return b.CallID
	case Bye:
		return b.CallID
	case Reoffer:
		return b.CallID
	case DTMF:
		return b.CallID
	case Transfer:
		return b.CallID
	case Park:
		return b.CallID
	case Pickup:
		return b.CallID
	}
	return ""
}

// Empty is the result of most acks: {}.
type Empty struct{}

func (Hello) MessageType() string            { return "hello" }
func (Connect) MessageType() string          { return "connect" }
func (Ping) MessageType() string             { return "ping" }
func (ICERequest) MessageType() string       { return "ice" }
func (Call) MessageType() string             { return "call" }
func (Progress) MessageType() string         { return "progress" }
func (Answered) MessageType() string         { return "answered" }
func (Ring) MessageType() string             { return "ring" }
func (Answer) MessageType() string           { return "answer" }
func (Decline) MessageType() string          { return "decline" }
func (CancelRequest) MessageType() string    { return "cancel" }
func (CancelNotice) MessageType() string     { return "cancel" }
func (Bye) MessageType() string              { return "bye" }
func (Reoffer) MessageType() string          { return "reoffer" }
func (DTMF) MessageType() string             { return "dtmf" }
func (Transfer) MessageType() string         { return "transfer" }
func (TransferProgress) MessageType() string { return "transfer_progress" }
func (Park) MessageType() string             { return "park" }
func (Pickup) MessageType() string           { return "pickup" }
func (Line) MessageType() string             { return "line" }
func (PresenceWatch) MessageType() string    { return "presence_watch" }
func (PresenceUnwatch) MessageType() string  { return "presence_unwatch" }
func (Presence) MessageType() string         { return "presence" }
func (SignedOut) MessageType() string        { return "signed_out" }
func (GoingAway) MessageType() string        { return "going_away" }
func (Ack) MessageType() string              { return "ack" }

func (Ready) ackResult()            {}
func (ICEConfig) ackResult()        {}
func (SDPResult) ackResult()        {}
func (ParkResult) ackResult()       {}
func (PresenceSnapshot) ackResult() {}
func (Empty) ackResult()            {}
