package session

import (
	"fmt"
	"testing"
	"time"

	"github.com/ConnorEhrgood/photonvox/gateway/internal/protocol"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/registry"
)

const callID = "4f1c2b7e-9a3d-4e51-8b62-0d7f3a9c1e24"

func TestASignOutReachesAnOpenSessionAtOnce(t *testing.T) {
	b := newBed(t)
	ada, cy := b.add("u-ada"), b.add("u-cy")
	b.push(domain)
	c, _ := b.connect(ada)
	other, _ := b.connect(cy)
	ada.state = "signed_out"
	b.push(domain)
	if m := c.next("signed_out"); m.Body.(protocol.SignedOut).Reason != "signed_out" {
		t.Fatalf("%+v", m)
	}
	if code := c.closed(); code != protocol.CloseSignedOut {
		t.Fatalf("%d", code)
	}
	e := b.engine.snapshot()
	if fmt.Sprint(e.revoked) != fmt.Sprint([]string{ada.id}) || len(e.changed) != 2 {
		t.Fatalf("%+v", e)
	}
	if a := other.ackFor(other.send(protocol.ICERequest{})); !a.OK {
		t.Fatal("another device on the domain is untouched")
	}
}

func TestADeviceGoneFromTheRegistryIsRemoved(t *testing.T) {
	b := newBed(t)
	ada, cy := b.add("u-ada"), b.add("u-cy")
	b.push(domain)
	c, _ := b.connect(ada)
	b.devices = []*device{cy}
	b.push(domain)
	if m := c.next("signed_out"); m.Body.(protocol.SignedOut).Reason != "removed" {
		t.Fatalf("%+v", m)
	}
	if code := c.closed(); code != protocol.CloseSignedOut {
		t.Fatalf("%d", code)
	}
}

func TestEveryRequestChecksTheRegistry(t *testing.T) {
	b := newBed(t)
	ada := b.add("u-ada")
	b.add("u-cy")
	b.push(domain)
	c, _ := b.connect(ada)
	ada.state = "signed_out"
	// The store changes, and no Changed call comes (a push whose reconcile has not run yet): the next request finds it.
	b.put(domain)
	c.send(protocol.Call{CallID: callID, To: "202", SDP: "v=0"})
	if m := c.next("signed_out"); m.Body.(protocol.SignedOut).Reason != "signed_out" {
		t.Fatalf("%+v", m)
	}
	if code := c.closed(); code != protocol.CloseSignedOut {
		t.Fatalf("%d", code)
	}
	if e := b.engine.snapshot(); len(e.handled) != 0 {
		t.Fatal("the request was not handled")
	}
}

func TestALineChangeIsSentAndTheDeviceStays(t *testing.T) {
	b := newBed(t)
	ada := b.add("u-ada")
	b.push(domain)
	c, _ := b.connect(ada)
	ada.name = "Ada Park-Lee"
	b.push(domain)
	if l := c.next("line").Body.(protocol.Line); l.Name != "Ada Park-Lee" || l.State != "ready" {
		t.Fatalf("%+v", l)
	}
	b.push(domain) // nothing changed for ada: no line
	if a := c.ackFor(c.send(protocol.ICERequest{})); !a.OK {
		t.Fatal("still connected")
	}
	ada.credential = nil
	b.push(domain)
	if l := c.next("line").Body.(protocol.Line); l.State != "unavailable" || l.Reason != "no_credential" {
		t.Fatalf("%+v", l)
	}
}

func TestADeviceMovedToAnotherDomainIsRemovedFromItsSession(t *testing.T) {
	b := newBed(t)
	ada, cy := b.add("u-ada"), b.add("u-cy")
	b.push(domain)
	c, _ := b.connect(ada)
	b.devices = []*device{cy}
	b.put(domain)
	ada.domain = "b2.vox.test"
	b.devices = []*device{cy, ada}
	b.put("b2.vox.test")
	if _, st := b.store.Lookup(ada.id, b.clock.now()); st != registry.Active {
		t.Fatal("ada is active in b2")
	}
	b.hub.Changed(domain)
	if m := c.next("signed_out"); m.Body.(protocol.SignedOut).Reason != "removed" {
		t.Fatalf("%+v", m)
	}
}

// TestAnEmergencyCallSurvivesRevocation is D15: the session stays while the 911 call is up, new calls go to the engine marked revoked
// (it refuses them), and signed_out follows the call's end.
func TestAnEmergencyCallSurvivesRevocation(t *testing.T) {
	b := newBed(t)
	ada, cy := b.add("u-ada"), b.add("u-cy")
	b.push(domain)
	c, _ := b.connect(ada)
	b.engine.setCalls(ada.id, protocol.ResumedCall{CallID: callID, State: "active"}, protocol.ResumedCall{CallID: "a7d03e5b-6c19-4f82-9e47-1b8c5d2f0a63", State: "active"})
	b.engine.mu.Lock()
	b.engine.emergency[ada.id] = true
	b.engine.mu.Unlock()
	ada.state = "signed_out"
	b.push(domain)
	s := b.hub.Session(ada.id)
	if s == nil || !s.Revoked() || s.RevokedReason() != "signed_out" {
		t.Fatal("the session stays, revoked")
	}
	if a := c.ackFor(c.send(protocol.Bye{CallID: callID})); !a.OK {
		t.Fatalf("%+v", a)
	}
	b.push(domain) // a second push revokes nothing twice
	if e := b.engine.snapshot(); len(e.revoked) != 1 || !e.sawRevoked[0] {
		t.Fatalf("%+v", e)
	}
	b.engine.setCalls(ada.id, protocol.ResumedCall{CallID: callID, State: "active"})
	b.hub.CallsEnded(ada.id) // a call is still up: nothing
	if b.hub.Session(ada.id) == nil {
		t.Fatal("closed with a call up")
	}
	b.hub.CallsEnded(cy.id)   // not revoked: nothing
	b.hub.CallsEnded(newID()) // no session: nothing
	b.engine.endCalls(ada.id) // the 911 call ends
	b.hub.CallsEnded(ada.id)  // said twice: signed out once
	if m := c.next("signed_out"); m.Body.(protocol.SignedOut).Reason != "signed_out" {
		t.Fatalf("%+v", m)
	}
	if code := c.closed(); code != protocol.CloseSignedOut {
		t.Fatalf("%d", code)
	}
}

func TestAPushForAnotherDomainLeavesSessionsAlone(t *testing.T) {
	b := newBed(t)
	ada := b.add("u-ada")
	b.push(domain)
	c, _ := b.connect(ada)
	other := b.add("u-bo")
	other.domain = "b2.vox.test"
	b.push("b2.vox.test")
	if a := c.ackFor(c.send(protocol.ICERequest{})); !a.OK {
		t.Fatal(a)
	}
	if reasonFor(registry.Unknown) != "removed" || reasonFor(registry.SignedOut) != "signed_out" {
		t.Fatal("reasons")
	}
}

// connectFrame sends d's connect on c without waiting for anything.
func connectFrame(c *client, d *device, resume ...string) string {
	return c.send(protocol.Connect{DeviceID: d.id, Sig: d.sign(c.hello.Nonce, host), Platform: "browser", AppVersion: "0.1.0", Resume: resume})
}

// TestASignOutThatLandsWhileConnectingIsCaught: connect looks the device up before the session is registered. A push that swaps the
// registry in between lists the domain's sessions without this one, so its Changed cannot reach it; ready checks the registry again once
// the session is registered. The device gets signed_out and 4410 in place of ready, and the engine never attaches it.
func TestASignOutThatLandsWhileConnectingIsCaught(t *testing.T) {
	b := newBed(t)
	ada := b.add("u-ada")
	b.add("u-cy")
	b.push(domain)
	pushed := make(chan struct{})
	hook := func() { ada.state = "signed_out"; b.push(domain); close(pushed) }
	b.onICE.Store(&hook)
	c := b.open(nil)
	connectFrame(c, ada)
	if m := c.recv(); m.Type != "signed_out" || m.Body.(protocol.SignedOut).Reason != "signed_out" {
		t.Fatalf("the answer to connect is %s, not signed_out", m.Type)
	}
	if code := c.closed(); code != protocol.CloseSignedOut {
		t.Fatalf("%d", code)
	}
	<-pushed
	eventually(t, "the session is gone", func() bool { return b.hub.Session(ada.id) == nil })
	if e := b.engine.snapshot(); fmt.Sprint(e.revoked) != fmt.Sprint([]string{ada.id}) || len(e.attached) != 0 || len(e.detached) != 0 {
		t.Fatalf("the engine was told: %+v", e)
	}
}

// TestASignOutWhileConnectingKeepsAnEmergencyCall is the same race while the engine still holds the device's 911 call from a socket that
// dropped (D15): the session stays, revoked, so the device gets ready and its call back; signed_out follows the call's end.
func TestASignOutWhileConnectingKeepsAnEmergencyCall(t *testing.T) {
	b := newBed(t)
	ada := b.add("u-ada")
	b.add("u-cy")
	b.push(domain)
	b.engine.setCalls(ada.id, protocol.ResumedCall{CallID: callID, State: "active"})
	b.engine.mu.Lock()
	b.engine.emergency[ada.id] = true
	b.engine.mu.Unlock()
	pushed := make(chan struct{})
	hook := func() { ada.state = "signed_out"; b.push(domain); close(pushed) }
	b.onICE.Store(&hook)
	c := b.open(nil)
	ready, ok := c.ackFor(connectFrame(c, ada, callID)).Result.(protocol.Ready)
	if !ok || len(ready.Calls) != 1 {
		t.Fatalf("ready with the 911 call: %+v", ready)
	}
	<-pushed
	eventually(t, "attached", func() bool { return len(b.engine.snapshot().attached) == 1 })
	if s := b.hub.Session(ada.id); s == nil || s.RevokedReason() != "signed_out" || !b.engine.snapshot().attachedS[0].Revoked() {
		t.Fatal("the session stays, revoked, and the engine sees it revoked when it attaches")
	}
	b.engine.endCalls(ada.id)
	if m := c.next("signed_out"); m.Body.(protocol.SignedOut).Reason != "signed_out" {
		t.Fatalf("%+v", m)
	}
	if code := c.closed(); code != protocol.CloseSignedOut {
		t.Fatalf("%d", code)
	}
}

// TestThePingerSignsOutADeviceTheRegistryNoLongerHolds: a revocation whose Changed never reached the session is caught within one ping,
// though the device sends nothing but its ping acks.
func TestThePingerSignsOutADeviceTheRegistryNoLongerHolds(t *testing.T) {
	b := newBed(t, func(c *Config) { c.Timings.Ping = 100 * time.Millisecond }) // the acks stay under 20 messages a second
	ada := b.add("u-ada")
	b.add("u-cy")
	b.push(domain)
	c, _ := b.connect(ada)
	ada.state = "signed_out"
	b.put(domain) // no Changed
	for {
		m := c.recv()
		if m.Type == "ping" {
			c.send(protocol.Ack{Ack: m.ID, OK: true, Result: protocol.Empty{}})
			continue
		}
		if m.Type != "signed_out" || m.Body.(protocol.SignedOut).Reason != "signed_out" {
			t.Fatalf("%+v", m)
		}
		break
	}
	if code := c.closed(); code != protocol.CloseSignedOut {
		t.Fatalf("%d", code)
	}
	if e := b.engine.snapshot(); len(e.handled) != 0 || fmt.Sprint(e.revoked) != fmt.Sprint([]string{ada.id}) {
		t.Fatalf("%+v", e)
	}
}
