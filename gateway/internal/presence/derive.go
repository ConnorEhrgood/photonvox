package presence

import (
	"regexp"
	"strings"

	"github.com/ConnorEhrgood/photonvox/gateway/internal/agentclient"
)

// The contract's presence states (contract/calling/v1 presence_state).
const (
	Available = "available" // registered somewhere (a desk phone, an app device), with no call
	Ringing   = "ringing"   // a call rings one of its phones
	OnCall    = "on_call"   // on a call: placing one, talking, or holding one
	Offline   = "offline"   // nothing registered for it
)

// reExtension is the contract's extension (^[1-8][0-9]{1,4}$, as vox-api's document): a registration or a channel that names anything else
// (a number, a feature code, a gateway's own user) is no colleague and is left out.
var reExtension = regexp.MustCompile(`^[1-8][0-9]{1,4}$`)

// rank orders the states an extension's phones and calls can put it in: the highest wins. On a call outranks ringing, so call waiting
// reads as on a call.
var rank = map[string]int{Offline: 0, Available: 1, Ringing: 2, OnCall: 3}

// observed is an extension's state in one read of `live`, with the earliest start (unix seconds) of the calls that make it ringing or on a
// call (0 when no such call says when it started).
type observed struct {
	state   string
	started int64
}

// derive reads each extension's state from one `live` (docs/A1-PLAN.md D19, P11):
//   - a registration on any profile makes its extension available;
//   - a leg whose presence_id names an extension makes it ringing or on a call (legState), whatever is registered;
//   - a trunk leg is left out: its presence_id, if any, is the far end's; so is a leg whose presence_id's host is not the domain (vox-agent
//     0.5.0 says so): with manage-presence on, FreeSWITCH gives an inbound leg with none <From user>@<From host>, so a carrier's leg on a
//     profile of its own (CT 600's htc, not a gateway leg) with a short caller ID would otherwise name the extension of that number;
//   - an extension in neither is not in the result: offline, for the caller to tell.
func derive(l agentclient.Live) map[string]observed {
	out := map[string]observed{}
	for _, r := range l.Registrations {
		if reExtension.MatchString(r.Extension) {
			out[r.Extension] = observed{state: Available}
		}
	}
	for _, c := range l.Channels {
		st := legState(c)
		if c.Gateway || c.PresenceElsewhere || st == "" || !reExtension.MatchString(c.Presence) {
			continue
		}
		var started int64
		if c.Created != nil {
			started = *c.Created
		}
		cur := out[c.Presence]
		switch {
		case rank[st] > rank[cur.state]:
			cur = observed{state: st, started: started}
		case st == cur.state && started > 0 && (cur.started == 0 || started < cur.started):
			cur.started = started
		}
		out[c.Presence] = cur
	}
	return out
}

// legState is what one leg says of the extension it belongs to. FreeSWITCH names a leg's direction from its own side: an inbound leg is a
// call the phone placed (on a call from the first moment, ringing out or talking); an outbound leg is FreeSWITCH calling the phone, which
// rings it until the call is answered (ACTIVE) or held. A leg hanging up says nothing.
func legState(c agentclient.Channel) string {
	switch strings.ToUpper(c.CallState) {
	case "HANGUP":
		return ""
	case "ACTIVE", "HELD", "UNHELD":
		return OnCall
	}
	if strings.EqualFold(c.Direction, "outbound") {
		return Ringing
	}
	return OnCall
}
