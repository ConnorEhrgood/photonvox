package session

// The urgent lane (docs/A1-PLAN.md P6c): an emergency call's requests never wait behind the device's other requests, which the worker
// handles one at a time; every other request keeps the device's order. Before P6c a 911 call sent while a transfer or a park waited on
// FreeSWITCH waited behind it, up to 9 s (P6b's caveat, A1-PLAN §12.8 item 19).

import (
	"fmt"
	"slices"
	"sync"
	"testing"
	"time"

	"github.com/ConnorEhrgood/photonvox/gateway/internal/protocol"
)

// acks reads frames until it has the acks of every id in want, and gives the ids in the order their acks came.
func (c *client) acks(want ...string) []string {
	c.t.Helper()
	var got []string
	for len(got) < len(want) {
		if a, ok := c.recv().Body.(protocol.Ack); ok && slices.Contains(want, a.Ack) {
			got = append(got, a.Ack)
		}
	}
	return got
}

// blocker holds every request the fake engine is given for one call until released, and records what each lane handled, in order.
type blocker struct {
	mu      sync.Mutex
	held    string
	release chan struct{}
	order   []string // "<type> <call id>" as Handle took them
	stuck   chan struct{}
}

func newBlocker(b *bed, held string) *blocker {
	bl := &blocker{held: held, release: make(chan struct{}), stuck: make(chan struct{}, 8)}
	b.engine.setHandle(func(s *Session, m protocol.Message) (protocol.AckResult, *protocol.Error) {
		bl.mu.Lock()
		bl.order = append(bl.order, m.Type+" "+protocol.CallOf(m.Body))
		bl.mu.Unlock()
		if protocol.CallOf(m.Body) == bl.held {
			bl.stuck <- struct{}{}
			<-bl.release
		}
		if _, ok := m.Body.(protocol.Park); ok {
			return protocol.ParkResult{}, nil
		}
		return nil, nil
	})
	return bl
}

func (bl *blocker) handled() []string {
	bl.mu.Lock()
	defer bl.mu.Unlock()
	return append([]string(nil), bl.order...)
}

func TestAnEmergencyCallNeverWaitsBehindTheDevicesOtherRequests(t *testing.T) {
	for _, held := range []protocol.Body{
		protocol.Transfer{CallID: newID(), To: "202"}, // a transfer waiting for its result
		protocol.Park{CallID: newID()},                // a park looking at the lot
		protocol.Reoffer{CallID: newID(), SDP: "v=0\r\n", Purpose: "hold"},
		protocol.Pickup{CallID: newID(), Slot: "5901", SDP: "v=0\r\n"}, // a read of vox-agent first
	} {
		t.Run(held.MessageType(), func(t *testing.T) {
			b := newBed(t, func(c *Config) {
				c.Features = []string{protocol.FeatureHold, protocol.FeatureTransfer, protocol.FeaturePark}
			})
			ada := b.add("u-ada")
			b.push(domain)
			c, _ := b.connect(ada)
			bl := newBlocker(b, protocol.CallOf(held))
			first := c.send(held)
			<-bl.stuck
			// Behind it on the worker: an ordinary call's bye. Beside it: the 911 call, then its own bye.
			other := newID()
			ordinary := c.send(protocol.Bye{CallID: other})
			emergency := newID()
			sent := time.Now()
			call := c.send(protocol.Call{CallID: emergency, To: "911", SDP: "v=0\r\n"})
			bye := c.send(protocol.Bye{CallID: emergency})
			if got := c.acks(call, bye); fmt.Sprint(got) != fmt.Sprint([]string{call, bye}) {
				t.Fatalf("acks %v", got)
			}
			if took := time.Since(sent); took > time.Second {
				t.Fatalf("the 911 call's acks took %v", took)
			}
			if got := bl.handled(); fmt.Sprint(got) != fmt.Sprint([]string{held.MessageType() + " " + protocol.CallOf(held),
				"call " + emergency, "bye " + emergency}) {
				t.Fatalf("handled %v while the %s waited", got, held.MessageType())
			}
			close(bl.release)
			if got := c.acks(first, ordinary); fmt.Sprint(got) != fmt.Sprint([]string{first, ordinary}) {
				t.Fatalf("the worker's acks %v", got)
			}
			// The engine was asked about each request that names a call, and only those, at most once each.
			if asked := b.engine.snapshot().asked; fmt.Sprint(asked) != fmt.Sprint([]string{protocol.CallOf(held), other, emergency}) {
				t.Fatalf("asked %v", asked)
			}
		})
	}
}

// A call the engine holds as an emergency call (one a newer session resumed, whose call message the session never saw): its requests take
// the urgent lane too.
func TestAResumedEmergencyCallsRequestsTakeTheUrgentLane(t *testing.T) {
	b := newBed(t, func(c *Config) { c.Features = []string{protocol.FeatureHold, protocol.FeaturePark} })
	ada := b.add("u-ada")
	b.push(domain)
	resumed := newID()
	b.engine.setUrgent(resumed)
	c, _ := b.connect(ada, resumed)
	parked := newID()
	bl := newBlocker(b, parked)
	park := c.send(protocol.Park{CallID: parked})
	<-bl.stuck
	ice := c.send(protocol.ICERequest{}) // names no call: the worker's, behind the park
	reoffer := c.send(protocol.Reoffer{CallID: resumed, SDP: "v=0\r\n", Purpose: "ice_restart"})
	bye := c.send(protocol.Bye{CallID: resumed})
	if got := c.acks(reoffer, bye); fmt.Sprint(got) != fmt.Sprint([]string{reoffer, bye}) {
		t.Fatalf("acks %v", got)
	}
	close(bl.release)
	if got := c.acks(park, ice); fmt.Sprint(got) != fmt.Sprint([]string{park, ice}) {
		t.Fatalf("the worker's acks %v", got)
	}
	// Asked once about the resumed call: its bye followed its reoffer onto the urgent lane without asking.
	if asked := b.engine.snapshot().asked; fmt.Sprint(asked) != fmt.Sprint([]string{parked, resumed}) {
		t.Fatalf("asked %v", asked)
	}
}

// Every other request keeps the device's order on the worker, one at a time, whatever waits.
func TestOrdinaryRequestsKeepTheirOrder(t *testing.T) {
	b := newBed(t, func(c *Config) {
		c.Features = []string{protocol.FeatureHold, protocol.FeatureTransfer, protocol.FeaturePark}
	})
	ada := b.add("u-ada")
	b.push(domain)
	c, _ := b.connect(ada)
	one, two := newID(), newID()
	bl := newBlocker(b, one)
	sent := []protocol.Body{
		protocol.Transfer{CallID: one, To: "202"},
		protocol.Bye{CallID: one},
		protocol.Call{CallID: two, To: "203", SDP: "v=0\r\n"},
		protocol.Park{CallID: two},
		protocol.ICERequest{},
		protocol.Call{CallID: newID(), To: "9911", SDP: "v=0\r\n"}, // not the fake engine's emergency number: ordinary here
		protocol.Bye{CallID: two},
	}
	var ids, want []string
	for _, body := range sent {
		ids = append(ids, c.send(body))
		if _, ice := body.(protocol.ICERequest); !ice { // the session answers ice itself, in its turn
			want = append(want, body.MessageType()+" "+protocol.CallOf(body))
		}
	}
	<-bl.stuck
	time.Sleep(50 * time.Millisecond) // the rest are read and queued
	if got := bl.handled(); len(got) != 1 {
		t.Fatalf("handled %v while the first waited", got)
	}
	close(bl.release)
	if got := c.acks(ids...); fmt.Sprint(got) != fmt.Sprint(ids) {
		t.Fatalf("acks %v, sent %v", got, ids)
	}
	if got := bl.handled(); fmt.Sprint(got) != fmt.Sprint(want) {
		t.Fatalf("handled %v, want %v", got, want)
	}
}

// The urgent lane remembers the newest RememberedUrgent calls: an older one's requests are judged by the engine again.
func TestTheUrgentLaneRemembersTheNewestCalls(t *testing.T) {
	b := newBed(t)
	ada := b.add("u-ada")
	b.push(domain)
	c, _ := b.connect(ada)
	b.engine.setHandle(func(*Session, protocol.Message) (protocol.AckResult, *protocol.Error) { return nil, nil })
	var calls []string
	for range RememberedUrgent + 1 {
		id := newID()
		calls = append(calls, id)
		c.ackFor(c.send(protocol.Call{CallID: id, To: "911", SDP: "v=0\r\n"}))
		time.Sleep(60 * time.Millisecond) // under the session's message rate
	}
	c.ackFor(c.send(protocol.Bye{CallID: calls[len(calls)-1]}))
	c.ackFor(c.send(protocol.Bye{CallID: calls[0]}))
	asked := b.engine.snapshot().asked
	if len(asked) != RememberedUrgent+2 || asked[len(asked)-1] != calls[0] || slices.Contains(asked[:len(asked)-1], "") {
		t.Fatalf("asked %d times, last %q", len(asked), asked[len(asked)-1])
	}
}
