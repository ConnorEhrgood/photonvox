package session

import (
	"fmt"
	"testing"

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
	ada, cy := b.add("u-ada"), b.add("u-cy")
	b.push(domain)
	c, _ := b.connect(ada)
	ada.state = "signed_out"
	// The store changes, and no Changed call comes (a push whose reconcile has not run yet): the next request finds it.
	b.put(domain)
	_ = cy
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
