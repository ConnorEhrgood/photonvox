package limits

import (
	"fmt"
	"net/netip"
	"sync"
	"testing"
	"time"

	"github.com/ConnorEhrgood/photonvox/gateway/internal/protocol"
)

var t0 = time.Date(2026, 12, 15, 14, 0, 0, 0, time.UTC)

func TestABucketStartsFullEmptiesAndRefills(t *testing.T) {
	r := Every(3, time.Minute)
	var b Bucket
	for i := range 3 {
		if !r.Take(&b, t0) {
			t.Fatalf("take %d refused", i+1)
		}
	}
	if r.Take(&b, t0) {
		t.Fatal("a fourth take within the minute")
	}
	if r.Take(&b, t0.Add(19*time.Second)) {
		t.Fatal("refilled one token too early (3 a minute is one every 20 s)")
	}
	if !r.Take(&b, t0.Add(20*time.Second)) {
		t.Fatal("not refilled after 20 s")
	}
	// A clock that steps back adds nothing.
	if r.Take(&b, t0) {
		t.Fatal("a step back in time refilled the bucket")
	}
	// It never holds more than its burst.
	if r.full(&b, t0.Add(time.Hour)); b.tokens != 3 {
		t.Fatalf("holds %v after an hour, want 3", b.tokens)
	}
}

func TestPerSecondAllowsItsBurstThenItsRate(t *testing.T) {
	r := PerSecond(20, 40)
	var b Bucket
	n := 0
	for r.Take(&b, t0) {
		n++
	}
	if n != 40 {
		t.Fatalf("burst of %d, want 40", n)
	}
	n = 0
	for r.Take(&b, t0.Add(time.Second)) {
		n++
	}
	if n != 20 {
		t.Fatalf("%d in the next second, want 20", n)
	}
}

func TestBucketsArePerKeyAndForgetFullOnes(t *testing.T) {
	b := NewBuckets(Every(2, time.Minute))
	if !b.Allow("a", t0) || !b.Allow("a", t0) || b.Allow("a", t0) {
		t.Fatal("a: want two then a refusal")
	}
	if !b.Allow("b", t0) {
		t.Fatal("b is counted apart from a")
	}
	if b.Len() != 2 {
		t.Fatalf("Len %d", b.Len())
	}
	b.Prune(t0.Add(30 * time.Second)) // a has 1 of 2, b has 2 of 2 back
	if b.Len() != 1 || !b.has("a", t0.Add(30*time.Second)) {
		t.Fatalf("after prune: Len %d", b.Len())
	}
}

func TestCounterCapsEachKey(t *testing.T) {
	c := NewCounter(2)
	if !c.Acquire("ip") || !c.Acquire("ip") || c.Acquire("ip") {
		t.Fatal("want two then a refusal")
	}
	if !c.Acquire("other") || c.Total() != 3 {
		t.Fatalf("total %d", c.Total())
	}
	c.Release("ip")
	if !c.Acquire("ip") {
		t.Fatal("a released slot is free again")
	}
	c.Release("nobody") // nothing held: nothing happens
	c.Release("other")
	if _, ok := c.m["other"]; ok || c.Total() != 2 {
		t.Fatalf("a key at zero is forgotten; total %d", c.Total())
	}
}

func TestAKeyMayHaveACapOfItsOwn(t *testing.T) {
	c := NewCounter(1)
	for range 3 {
		if !c.AcquireUpTo("office", 3) {
			t.Fatal("want three")
		}
	}
	if c.AcquireUpTo("office", 3) || c.Acquire("office") || !c.Acquire("home") || c.Total() != 4 {
		t.Fatalf("a fourth, or the counter's own cap for the others; total %d", c.Total())
	}
}

func TestRecentRemembersForAWhile(t *testing.T) {
	r := NewRecent(time.Hour)
	if r.Has("a", t0) || !r.Mark("a", t0) || r.Mark("a", t0.Add(30*time.Minute)) {
		t.Fatal("new once, then known")
	}
	if !r.Has("a", t0.Add(89*time.Minute)) || r.Has("a", t0.Add(90*time.Minute)) {
		t.Fatal("an hour from its last mark")
	}
	r.Mark("b", t0.Add(time.Hour))
	r.Prune(t0.Add(100 * time.Minute))
	if r.Len() != 1 || !r.Has("b", t0.Add(100*time.Minute)) || !r.Mark("a", t0.Add(100*time.Minute)) {
		t.Fatalf("after prune: Len %d", r.Len())
	}
}

func TestCounterUnderConcurrency(t *testing.T) {
	c := NewCounter(50)
	var wg sync.WaitGroup
	got := make(chan bool, 100)
	for range 100 {
		wg.Go(func() { got <- c.Acquire("ip") })
	}
	wg.Wait()
	close(got)
	n := 0
	for ok := range got {
		if ok {
			n++
		}
	}
	if n != 50 || c.Total() != 50 {
		t.Fatalf("%d acquired, total %d; want 50", n, c.Total())
	}
}

func TestTheBlockerBlocksAfterTooManyFailures(t *testing.T) {
	b := NewBlocker(10, 15*time.Minute, 15*time.Minute)
	ip := "198.51.100.7"
	for i := range 10 {
		if b.Fail(ip, t0) {
			t.Fatalf("failure %d blocked", i+1)
		}
	}
	if b.Blocked(ip, t0) {
		t.Fatal("blocked after 10 failures; the 11th blocks")
	}
	if !b.Fail(ip, t0) || !b.Blocked(ip, t0) {
		t.Fatal("the 11th failure starts a block")
	}
	if b.Fail(ip, t0.Add(time.Second)) {
		t.Fatal("a failure while blocked does not start another block")
	}
	if b.Blocked("203.0.113.9", t0) {
		t.Fatal("another address is not blocked")
	}
	if !b.Blocked(ip, t0.Add(15*time.Minute-time.Nanosecond)) {
		t.Fatal("unblocked before 15 minutes")
	}
	if b.Blocked(ip, t0.Add(15*time.Minute)) {
		t.Fatal("still blocked after 15 minutes")
	}
	if _, ok := b.until[ip]; ok {
		t.Fatal("an ended block is forgotten")
	}
}

func TestBlockerPrune(t *testing.T) {
	b := NewBlocker(1, time.Minute, time.Minute)
	b.Fail("a", t0)
	b.Fail("a", t0) // blocked until t0+1m
	b.Fail("b", t0.Add(30*time.Second))
	b.Fail("b", t0.Add(30*time.Second)) // blocked until t0+1m30s
	b.Prune(t0.Add(time.Minute))
	if _, ok := b.until["a"]; ok {
		t.Fatal("a's ended block was kept")
	}
	if _, ok := b.until["b"]; !ok {
		t.Fatal("b's block was dropped early")
	}
	if b.failures.Len() != 1 {
		t.Fatalf("failure counts kept: %d, want b's only", b.failures.Len())
	}
}

func TestIPKey(t *testing.T) {
	for in, want := range map[string]string{
		"198.51.100.7":                  "198.51.100.7",
		"::ffff:198.51.100.7":           "198.51.100.7",
		"2001:db8:1:2:3:4:5:6":          "2001:db8:1:2::/64",
		"2001:db8:1:2:ffff:ffff:ffff:1": "2001:db8:1:2::/64",
		"fd00::60":                      "fd00::/64",
	} {
		if got := IPKey(netip.MustParseAddr(in)); got != want {
			t.Errorf("%s: %s, want %s", in, got, want)
		}
	}
}

// TestTheEmergencyExemptionAcrossNumberForms is generated: every prefix a dialer may put before 911 or 933 (a trunk digit, a country
// code, a + or a feature code) against the numbers that are not emergencies.
func TestTheEmergencyExemptionAcrossNumberForms(t *testing.T) {
	e := NewEmergency(nil)
	yes := []string{"112"}
	for _, core := range []string{"911", "933"} {
		for _, prefix := range []string{"", "+", "1", "+1", "9", "8", "*", "#", "*67", "*82", "*67+1", "*679"} {
			yes = append(yes, prefix+core)
		}
		yes = append(yes, core+"#", "*"+core+"*")
	}
	for _, n := range yes {
		if !e.Is(n) {
			t.Errorf("%q is an emergency number", n)
		}
	}
	no := []string{"", "+", "*", "*67", "988", "411", "611", "711", "811", "0911", "99911", "9111", "91", "9112", "1112", "112112", "933933",
		"2015550911", "+12015550933", "*6", "*6#988", "*67988", "*6799911"}
	for _, n := range no {
		if e.Is(n) {
			t.Errorf("%q is not an emergency number", n)
		}
	}
}

// Kept (D15: the calls the gateway never ends) is narrower than the exemption: 112 and 1911 to 7911 or 1933 to 7933 may be a colleague's
// extension (vox-api's extensions are ^[1-8][0-9]{1,4}$ less the reserved numbers), and a number with + or # in it never reaches
// FreeSWITCH's emergency route (review 2026-12-12).
func TestKeptIsWhatTheEmergencyRouteTakes(t *testing.T) {
	e := NewEmergency(nil)
	for _, n := range []string{"911", "933", "9911", "8911", "9933", "8933", "*67911", "*679911", "*82933", "*00911"} {
		if !e.Kept(n) || !e.Is(n) {
			t.Errorf("%q is kept", n)
		}
	}
	for _, n := range []string{"112", "1911", "2911", "7911", "1933", "7933", "+911", "+1911", "911#", "#911", "*911*", "*67112", "*671911",
		"*6911", "*a9911"} {
		if e.Kept(n) {
			t.Errorf("%q is not kept", n)
		}
		if !e.Is(n) && n != "*a9911" {
			t.Errorf("%q is still exempt from the limits", n)
		}
	}
	for _, n := range []string{"", "+", "*67", "988", "9111", "99911", "2015550911"} {
		if e.Kept(n) {
			t.Errorf("%q is not kept", n)
		}
	}
	x := NewEmergency([]string{"999", "+44 112 000"})
	for _, n := range []string{"999", "+999", "*67999", "44112000", "911"} {
		if !x.Kept(n) {
			t.Errorf("%q: listed in VOX_GATEWAY_EMERGENCY", n)
		}
	}
	for _, n := range []string{"9999", "999#", "*6999", "*67+", "+44 112 000"} {
		if x.Kept(n) {
			t.Errorf("%q is not kept", n)
		}
	}
}

func TestExtraEmergencyNumbersAreComparedByDigits(t *testing.T) {
	e := NewEmergency([]string{"999", "+44 112 000", "", "none"})
	for _, n := range []string{"999", "+999", "*67999", "44112000"} {
		if !e.Is(n) {
			t.Errorf("%q: listed in VOX_GATEWAY_EMERGENCY", n)
		}
	}
	if e.Is("9999") || len(e.extra) != 2 {
		t.Errorf("extra %v", e.extra)
	}
}

func TestCallAdmission(t *testing.T) {
	k := CallKey{Device: "d1", Extension: "a1.vox.test/201", Org: "org1"}
	cases := []struct {
		name     string
		number   string
		held     int
		draining bool
		want     string
	}{
		{"an ordinary call", "202", 0, false, ""},
		{"the device holds its cap of 3", "202", protocol.MaxCalls, false, protocol.ErrTooMany},
		{"draining", "202", 0, true, protocol.ErrDraining},
		{"911 beside 3 calls", "911", protocol.MaxCalls, false, ""},
		{"911 while draining", "911", 0, true, ""},
		{"911 as the 16th call", "911", protocol.MaxListedCalls - 1, false, ""},
		{"911 as the 17th call", "911", protocol.MaxListedCalls, false, protocol.ErrTooMany},
		{"anything as the 17th call", "202", protocol.MaxListedCalls, false, protocol.ErrTooMany},
	}
	for _, c := range cases {
		l := NewCallLimits(NewEmergency(nil))
		if got := l.Admit(k, c.number, c.held, c.draining, t0); got != c.want {
			t.Errorf("%s: %q, want %q", c.name, got, c.want)
		}
	}
}

func TestCallRatesPerDeviceExtensionAndOrganization(t *testing.T) {
	l := NewCallLimits(NewEmergency(nil))
	if l.Emergency().Is("202") || !l.Emergency().Is("911") {
		t.Fatal("Emergency is the classification the limits use")
	}
	dev := CallKey{Device: "d1", Extension: "a/201", Org: "o"}
	for i := range DeviceAttempts {
		if got := l.Admit(dev, "202", 0, false, t0); got != "" {
			t.Fatalf("attempt %d: %q", i+1, got)
		}
	}
	if got := l.Admit(dev, "202", 0, false, t0); got != protocol.ErrTooMany {
		t.Fatalf("the 11th attempt in a minute: %q", got)
	}
	if got := l.Admit(dev, "911", 0, false, t0); got != "" {
		t.Fatalf("911 after the rate is spent: %q", got)
	}
	// Another device on the same extension: the extension's 20 a minute (10 spent above) stop it after 10 more.
	other := CallKey{Device: "d2", Extension: "a/201", Org: "o"}
	for i := range ExtensionAttempts - DeviceAttempts {
		if got := l.Admit(other, "202", 0, false, t0); got != "" {
			t.Fatalf("d2 attempt %d: %q", i+1, got)
		}
	}
	third := CallKey{Device: "d3", Extension: "a/201", Org: "o"}
	if got := l.Admit(third, "202", 0, false, t0); got != protocol.ErrTooMany {
		t.Fatalf("the extension's 21st attempt: %q", got)
	}
	// A refusal spends nothing: d3's own bucket is untouched, so on another extension it still has all 10.
	l.Prune(t0.Add(time.Minute))
	if l.device.Len() != 0 || l.extension.Len() != 0 || l.org.Len() != 0 {
		t.Fatal("refilled counts are forgotten")
	}
	// The organization's 200 a minute across many devices and extensions.
	for i := range OrgAttempts {
		k := CallKey{Device: fmt.Sprint("d", i), Extension: fmt.Sprint("a/", 200+i), Org: "big"}
		if got := l.Admit(k, "202", 0, false, t0.Add(time.Minute)); got != "" {
			t.Fatalf("org attempt %d: %q", i+1, got)
		}
	}
	if got := l.Admit(CallKey{Device: "dx", Extension: "a/999", Org: "big"}, "202", 0, false, t0.Add(time.Minute)); got != protocol.ErrTooMany {
		t.Fatalf("the organization's 201st attempt: %q", got)
	}
	if got := l.Admit(CallKey{Device: "dx", Extension: "a/999", Org: "big"}, "933", 0, false, t0.Add(time.Minute)); got != "" {
		t.Fatalf("933 past the organization's rate: %q", got)
	}
}
