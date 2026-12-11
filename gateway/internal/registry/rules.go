package registry

import (
	"fmt"
	"log/slog"
)

// check applies the rules across fields that the request alone decides (contract/gateway/v1 README "Rules across fields"), in the README's
// order: the snapshot against its request, uniqueness within it, then active devices against lines and lines against active devices. The
// last rule, that no other domain holds one of its device ids, needs the store (Store.heldElsewhere).
func (s *Snapshot) check(env Envelope, domain string) error {
	switch {
	case s.InstanceID != env.InstanceID:
		return &FieldError{"/snapshot/instance_id", "differs from the request's instance_id"}
	case s.Domain != domain:
		return &FieldError{"/snapshot/domain", "differs from the domain in the URL"}
	case s.Revision != env.Revision:
		return &FieldError{"/snapshot/revision", "differs from the request's revision"}
	}
	for _, u := range []struct {
		n     int
		key   func(int) string
		where string
	}{
		{len(s.Devices), func(i int) string { return s.Devices[i].ID }, "devices/%d/id"},
		{len(s.Devices), func(i int) string { return s.Devices[i].PublicKey }, "devices/%d/public_key"},
		{len(s.Lines), func(i int) string { return s.Lines[i].User }, "lines/%d/user"},
		{len(s.Lines), func(i int) string { return s.Lines[i].Extension }, "lines/%d/extension"},
	} {
		seen := make(map[string]bool, u.n)
		for i := range u.n {
			k := u.key(i)
			if seen[k] {
				return &FieldError{fmt.Sprintf("/snapshot/"+u.where, i), "is the same as an earlier one"}
			}
			seen[k] = true
		}
	}
	lineUsers := make(map[string]bool, len(s.Lines))
	for _, l := range s.Lines {
		lineUsers[l.User] = true
	}
	activeUsers := map[string]bool{}
	for i, d := range s.Devices {
		if d.State == "active" {
			if !lineUsers[d.User] {
				return &FieldError{fmt.Sprintf("/snapshot/devices/%d/user", i), "has an active device but no line"}
			}
			activeUsers[d.User] = true
		}
	}
	for i, l := range s.Lines {
		if !activeUsers[l.User] {
			return &FieldError{fmt.Sprintf("/snapshot/lines/%d/user", i), "has a line but no active device"}
		}
	}
	return nil
}

// Credential is a line's SIP password. It never prints: fmt, slog and encoding/json all show "[redacted]". Only Reveal gives the value,
// for the digest (P6's sipua), and only an equal Credential compares equal.
type Credential struct{ v string }

// Reveal is the password itself.
func (c Credential) Reveal() string { return c.v }

// Empty says PhotonVox holds no password for the extension (the line is then unavailable: no_credential).
func (c Credential) Empty() bool { return c.v == "" }

const redacted = "[redacted]"

func (Credential) String() string               { return redacted }
func (Credential) GoString() string             { return redacted }
func (Credential) LogValue() slog.Value         { return slog.StringValue(redacted) }
func (Credential) MarshalJSON() ([]byte, error) { return []byte(`"` + redacted + `"`), nil }
