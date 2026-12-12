package fakefs

import (
	"context"
	"testing"
	"time"

	"github.com/emiago/sipgo"
	"github.com/emiago/sipgo/sip"
)

// final waits for a transaction's final response.
func final(t *testing.T, tx sip.ClientTransaction) *sip.Response {
	t.Helper()
	for {
		select {
		case res := <-tx.Responses():
			if !res.IsProvisional() {
				return res
			}
		case <-tx.Done():
			t.Fatalf("no final response: %v", tx.Err())
		case <-time.After(5 * time.Second):
			t.Fatal("no final response in time")
		}
	}
}

// ack is an ACK for res, the response to inv.
func ack(inv *sip.Request, res *sip.Response, addr string) *sip.Request {
	a := sip.NewRequest(sip.ACK, *inv.Recipient.Clone())
	a.SetTransport("WS")
	a.SetDestination(addr)
	a.AppendHeader(sip.HeaderClone(inv.From()))
	a.AppendHeader(sip.HeaderClone(res.To()))
	a.AppendHeader(sip.HeaderClone(inv.CallID()))
	a.AppendHeader(&sip.CSeqHeader{SeqNo: res.CSeq().SeqNo, MethodName: sip.ACK})
	mf := sip.MaxForwardsHeader(70)
	a.AppendHeader(&mf)
	a.SetBody(nil)
	return a
}

// Only the ACK of the 200 acks a leg: not the ACK of the 407 before it, which shares its Call-ID and may come once the authorized INVITE
// made the leg (review 2026-12-12: matched by Call-ID alone, Leg.Acked could close without the gateway ever ACKing the 200).
func TestOnlyTheACKOfThe200AcksTheLeg(t *testing.T) {
	fs, err := New()
	if err != nil {
		t.Fatal(err)
	}
	defer fs.Close()
	const domain, password = "a1.vox.test", "TESTONLYfakefsCanaryPassword-0042"
	fs.AddUser(domain, "201", password)
	ua, err := sipgo.NewUA(sipgo.WithUserAgentHostname("127.0.0.1"))
	if err != nil {
		t.Fatal(err)
	}
	defer ua.Close()
	cli, err := sipgo.NewClient(ua, sipgo.WithClientHostname("127.0.0.1"))
	if err != nil {
		t.Fatal(err)
	}
	inv := sip.NewRequest(sip.INVITE, sip.Uri{Scheme: "sip", User: "9196", Host: domain})
	inv.SetTransport("WS")
	inv.SetDestination(fs.Addr)
	from := &sip.FromHeader{Address: sip.Uri{Scheme: "sip", User: "201", Host: domain}, Params: sip.NewParams()}
	from.Params.Add("tag", "gwtag")
	inv.AppendHeader(from)
	inv.AppendHeader(&sip.ToHeader{Address: sip.Uri{Scheme: "sip", User: "9196", Host: domain}})
	cid := sip.CallIDHeader("strict-ack@test")
	inv.AppendHeader(&cid)
	inv.AppendHeader(&sip.CSeqHeader{SeqNo: 1, MethodName: sip.INVITE})
	inv.AppendHeader(&sip.ContactHeader{Address: sip.Uri{Scheme: "sip", User: "pv-test", Host: "127.0.0.1"}})
	inv.AppendHeader(sip.NewHeader("Content-Type", "application/sdp"))
	inv.SetBody([]byte(SDP("")))
	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()
	tx, err := cli.TransactionRequest(ctx, inv.Clone())
	if err != nil {
		t.Fatal(err)
	}
	challenge := final(t, tx)
	tx.Terminate()
	if challenge.StatusCode != 407 {
		t.Fatalf("got %d, want 407", challenge.StatusCode)
	}
	authed := inv.Clone()
	tx, err = cli.TransactionDigestAuth(ctx, authed, challenge, sipgo.DigestAuth{Username: "201", Password: password})
	if err != nil {
		t.Fatal(err)
	}
	ok := final(t, tx)
	defer tx.Terminate()
	if ok.StatusCode != 200 {
		t.Fatalf("got %d, want 200", ok.StatusCode)
	}
	leg := fs.Leg("strict-ack@test")
	if leg == nil {
		t.Fatal("no leg")
	}
	// The 407's ACK, late: CSeq 1, the 407's To.
	if err := cli.WriteRequest(ack(inv, challenge, fs.Addr)); err != nil {
		t.Fatal(err)
	}
	select {
	case <-leg.Acked():
		t.Fatal("the 407's ACK acked the 200")
	case <-time.After(300 * time.Millisecond):
	}
	// The 200's ACK.
	if err := cli.WriteRequest(ack(authed, ok, fs.Addr)); err != nil {
		t.Fatal(err)
	}
	select {
	case <-leg.Acked():
	case <-time.After(5 * time.Second):
		t.Fatal("the 200's ACK did not ack the leg")
	}
}
