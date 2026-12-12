package limits

import (
	"regexp"
	"strings"
	"sync"
	"time"

	"github.com/ConnorEhrgood/photonvox/gateway/internal/protocol"
)

// Per-call limits (§10.7).
const (
	DeviceAttempts    = 10  // call attempts a minute per device
	ExtensionAttempts = 20  // per extension
	OrgAttempts       = 200 // per organization
)

var emergencyDigits = regexp.MustCompile(`^[1-9]?(911|933)$`)

// Emergency says which dialed numbers are emergency calls. Such a call (Is) bypasses every call limit, the drain refusal and the device's
// cap of 3 calls (§10.7); only the bound of 16 calls a device may hold still applies. That match is broad on purpose: it only lets a call
// through, and never changes its route, which FreeSWITCH's own rules choose. Which calls the gateway never ends (D15) is the narrow Kept.
type Emergency struct{ extra map[string]bool }

// NewEmergency adds the numbers VOX_GATEWAY_EMERGENCY lists to the built-in ones (911, 933 and 112, with an optional leading digit before
// 911 and 933, as in 9911 or 1911). Each extra number is compared by its digits.
func NewEmergency(extra []string) Emergency {
	e := Emergency{extra: map[string]bool{}}
	for _, n := range extra {
		if d := digitsOf(n); d != "" {
			e.extra[d] = true
		}
	}
	return e
}

// Is says whether number, as a device dialed it (the contract's `to`: digits, * and #, an optional leading +), is an emergency call. It is
// judged by its digits, and again by its digits after a leading feature code of * and two digits (*67911: 911 with the caller ID hidden).
func (e Emergency) Is(number string) bool {
	if e.matches(digitsOf(number)) {
		return true
	}
	if len(number) > 3 && number[0] == '*' && isDigit(number[1]) && isDigit(number[2]) {
		return e.matches(digitsOf(number[3:]))
	}
	return false
}

func (e Emergency) matches(d string) bool {
	return emergencyDigits.MatchString(d) || d == "112" || e.extra[d]
}

// keptDigits is what FreeSWITCH's locked emergency route sends to the PSAP (api/app/compiler: 911 and 933, after a site's outside-line
// digit 8 or 9 or none), after an optional feature code of * and two digits (*67911: 911 with the caller ID hidden).
var keptDigits = regexp.MustCompile(`^(?:\*[0-9]{2})?[89]?(?:911|933)$`)

// Kept says whether a call to number is one the gateway must never end (D15: not by revocation, a lost session's grace, a resume that
// leaves it out, nor a drain). It is narrower than Is, on purpose: vox-api lets 112, 1911 to 7911 and 1933 to 7933 be extensions, so a
// call to a colleague there is not an emergency call and a signed-out device does not keep it. 8911, 9911, 8933 and 9933 are reserved
// (never extensions), so the outside-line digit is always accepted. A number VOX_GATEWAY_EMERGENCY lists is kept when it is dialed as
// listed (digits, with an optional + and an optional feature code before them).
func (e Emergency) Kept(number string) bool {
	if keptDigits.MatchString(number) {
		return true
	}
	if len(number) > 3 && number[0] == '*' && isDigit(number[1]) && isDigit(number[2]) {
		number = number[3:]
	}
	number = strings.TrimPrefix(number, "+")
	return isDigits(number) && e.extra[number]
}

func isDigits(s string) bool {
	for i := 0; i < len(s); i++ {
		if !isDigit(s[i]) {
			return false
		}
	}
	return s != ""
}

func digitsOf(s string) string {
	var b strings.Builder
	for i := 0; i < len(s); i++ {
		if isDigit(s[i]) {
			b.WriteByte(s[i])
		}
	}
	return b.String()
}

func isDigit(c byte) bool { return c >= '0' && c <= '9' }

// CallKey names who a call attempt counts against.
type CallKey struct {
	Device    string
	Extension string // the domain and the extension, so two organizations' 201s are counted apart
	Org       string
}

// CallLimits admits new calls: the per-device, per-extension and per-organization attempt rates, the device's cap of 3 calls at once,
// the drain, and the bound of 16 (§10.7).
type CallLimits struct {
	mu        sync.Mutex
	device    *Buckets
	extension *Buckets
	org       *Buckets
	emergency Emergency
}

// NewCallLimits makes the call limits with the emergency numbers e.
func NewCallLimits(e Emergency) *CallLimits {
	return &CallLimits{
		device:    NewBuckets(Every(DeviceAttempts, time.Minute)),
		extension: NewBuckets(Every(ExtensionAttempts, time.Minute)),
		org:       NewBuckets(Every(OrgAttempts, time.Minute)),
		emergency: e,
	}
}

// Emergency is the classification the limits use.
func (c *CallLimits) Emergency() Emergency { return c.emergency }

// Admit decides one new call to number by k's device, which already holds held calls. It answers "" when the call may go ahead, else the
// contract's error code: too_many (the bound of 16, the cap of 3, or a rate) or draining. An emergency call is refused only by the bound
// of 16, and spends no attempt; an admitted call spends one attempt from each rate.
func (c *CallLimits) Admit(k CallKey, number string, held int, draining bool, now time.Time) string {
	if held >= protocol.MaxListedCalls {
		return protocol.ErrTooMany
	}
	if c.emergency.Is(number) {
		return ""
	}
	if draining {
		return protocol.ErrDraining
	}
	if held >= protocol.MaxCalls {
		return protocol.ErrTooMany
	}
	c.mu.Lock()
	defer c.mu.Unlock()
	if !c.device.has(k.Device, now) || !c.extension.has(k.Extension, now) || !c.org.has(k.Org, now) {
		return protocol.ErrTooMany
	}
	c.device.Allow(k.Device, now)
	c.extension.Allow(k.Extension, now)
	c.org.Allow(k.Org, now)
	return ""
}

// Prune forgets refilled attempt counts.
func (c *CallLimits) Prune(now time.Time) {
	c.device.Prune(now)
	c.extension.Prune(now)
	c.org.Prune(now)
}
