// Package fakefs is a fake FreeSWITCH `apps` profile for vox-gateway's tests and vox-gateway-testbed (docs/A1-PLAN.md §10.10). It is test
// code: vox-gateway never imports it.
//
// It is a sipgo server on a loopback WebSocket, as FreeSWITCH's `ws-binding` is. It:
//   - digest-challenges REGISTER (401) and INVITE (407) against each user's password (a per-test canary), and keeps contacts by Call-ID, so
//     a re-register with the same Call-ID replaces its binding;
//   - forks a call (Originate) to every contact of a user, and cancels the losers with Reason: SIP;cause=200 when one answers; each INVITE is
//     addressed as FreeSWITCH addresses a registered contact, Request-URI and To both the contact, on its host (127.0.0.1), never the
//     domain;
//   - answers the gateway's INVITEs with canned WebRTC SDP (holding canaries for a=fingerprint, a=candidate and a=ice-pwd), puts a UDP
//     Contact in its responses and requests (the gateway must pin, spike 2b), and sends the 200 again until it is ACKed;
//   - takes REFER with and without Replaces and reports with NOTIFY sipfrag as FreeSWITCH does with the `apps` profile's
//     confirm-blind-transfer (P6c; SetConfirmBlindTransfer(false) for FreeSWITCH's default): a blind transfer reports what came of it, the
//     transferor kept, or by default 200 at once whatever comes of it, then the transferor hung up; it acts on Refer-To's user only, in the
//     call's own domain (never Refer-To's host); parks a call referred to the park code in a valet-like lot that its fake vox-agent (Agent)
//     reports in `live` (SetParkDelay makes it later), with the transferor kept and no result until the call is picked up (confirm), or
//     after the transferor's BYE (by default), and lets a pickup INVITE take it back;
//   - sends re-INVITE and BYE when a test asks, and INVITEs to any contact user (OriginateContact);
//   - can drop its connections, refuse registrations with 403, answer slowly (re-INVITEs and REFERs too, and its vox-agent: SetAgentDelay;
//     or not at all: SetAgentDown),
//     hang up as soon as its 200 is ACKed, or report two parked calls at once; it records whose call each slot holds;
//   - has its fake vox-agent report in `live` what presence reads (P11): the gateway's registrations (profile apps), a leg for each of its
//     calls (as FreeSWITCH names them: the gateway's own calls inbound, its calls to the gateway's contacts outbound, ringing until
//     answered), desk phones a test sets (SetPhones), registered on internal, idle, ringing or on a call, and outside calls ringing in on
//     a carrier's own profile (SetCarrierCalls), whose presence names the caller ID on another host (vox-agent 0.5.0's presence_in_domain).
//
// An ACK is matched by CSeq and fakefs's To tag, never by Call-ID alone, and a fork records every status it got.
//
// It never dials anything: 911 and 933 are answered like any other number, in process.
package fakefs

import (
	"context"
	"crypto/rand"
	"encoding/hex"
	"errors"
	"fmt"
	"net"
	"strconv"
	"sync"
	"sync/atomic"
	"time"

	"github.com/emiago/sipgo"
	"github.com/emiago/sipgo/sip"
	"github.com/icholy/digest"
)

// Canaries in fakefs's SDP: they reach a device in ring and answered, and must never reach a log line (docs/A1-PLAN.md §10.10 scenario 21).
const (
	FingerprintCanary = "FA:KE:FS:CA:NA:RY:00:11:22:33:44:55:66:77:88:99:AA:BB:CC:DD:EE:FF:00:11:22:33:44:55:66:77:88:99"
	CandidateCanary   = "fakefscandidatecanary"
	IcePwdCanary      = "fakefsicepwdcanary000000"
)

// UDPContact is the Contact fakefs puts in its INVITEs and 2xx: FreeSWITCH's UDP address, which the gateway must never follow.
const UDPContact = "sip:mod_sofia@10.10.0.60:5060;transport=udp"

// SDP is fakefs's WebRTC SDP (an offer in its INVITEs, an answer in its 200s). Its transport is the word FreeSWITCH's own offers have (1.11.5, seen
// on staging; 1.11.1's source says the same): RTP/SAVPF, though the audio is DTLS-SRTP.
func SDP(direction string) string {
	if direction == "" {
		direction = "sendrecv"
	}
	return "v=0\r\no=FreeSWITCH 1765000000 1765000001 IN IP4 10.10.0.60\r\ns=FreeSWITCH\r\nc=IN IP4 10.10.0.60\r\nt=0 0\r\n" +
		"m=audio 16384 RTP/SAVPF 111 101\r\na=rtpmap:111 opus/48000/2\r\na=rtpmap:101 telephone-event/8000\r\n" +
		"a=fingerprint:sha-256 " + FingerprintCanary + "\r\na=setup:actpass\r\na=ice-ufrag:fakefsufrag\r\na=ice-pwd:" + IcePwdCanary + "\r\n" +
		"a=candidate:1 1 udp 2130706431 10.10.0.60 16384 typ host " + CandidateCanary + "\r\na=rtcp-mux\r\na=" + direction + "\r\n"
}

// Behavior is how fakefs answers the gateway's INVITE to a number.
type Behavior struct {
	Status   int           // the final status: 0 or 200 answers, anything else refuses
	Delay    time.Duration // ringing (180) this long before the final status; -1 rings until canceled
	Early    bool          // 183 with SDP before the final status
	ByeOnAck bool          // hang up with BYE as soon as the gateway ACKs the 200
}

// Register is a REGISTER fakefs saw.
type Register struct {
	CallID, AOR, Contact, Source string
	Expires                      int
	Authorized                   bool // it carried a digest that matched the user's password
	Status                       int  // fakefs's final answer
	At                           time.Time
}

// Invite is an INVITE from the gateway (a device's call), as fakefs saw it.
type Invite struct {
	CallID, RURI, From, To, Contact string
	Authorized                      bool
	Body                            string
	Headers                         []string // every header line, for tests that look for one the gateway must never send
	At                              time.Time
}

// Refer is a REFER from the gateway.
type Refer struct {
	CallID, ReferTo, ReferredBy string
	Replaces                    string // the Replaces in Refer-To, unescaped, or ""
	Target                      string // Refer-To's user: all that fakefs acts on, as FreeSWITCH
	Host                        string // Refer-To's host: recorded for tests, never acted on
}

// Info is an INFO from the gateway.
type Info struct {
	CallID, ContentType, Body string
}

// Binding is a contact a user registered.
type Binding struct {
	CallID, AOR string
	Contact     sip.Uri
	Source      string // the gateway connection it came over
	Expires     time.Time
}

// FS is the fake.
type FS struct {
	URL  string // ws://127.0.0.1:<port>
	Addr string // 127.0.0.1:<port>

	ln  net.Listener
	ua  *sipgo.UserAgent
	srv *sipgo.Server
	cli *sipgo.Client

	ParkCode string // *5900

	mu          sync.Mutex
	users       map[string]string // aor → password
	nonces      map[string]bool
	bindings    map[string]*Binding // by Call-ID
	registers   []Register
	invites     []Invite
	refers      []Refer
	infos       []Info
	reinvites   []string // the SDP of each re-INVITE from the gateway
	reDelay     time.Duration
	reAcked     int // re-INVITEs whose 200 the gateway ACKed
	numbers     map[string]Behavior
	refuse      int // answer every REGISTER with this (403), or 0
	delay       time.Duration
	conns       map[net.Conn]bool
	legs        map[string]*Leg // dialogs with the gateway, by Call-ID
	lots        map[string][]Parked
	phones      map[string][]Phone  // desk phones its agent reports, by domain (SetPhones)
	carrier     map[string][]string // outside calls ringing in that its agent reports, by domain: their caller IDs (SetCarrierCalls)
	ringing     map[*Fork][2]string // forks whose INVITE is out and unanswered: their domain and extension (its agent reports them ringing)
	nextSlot    int
	parkTwice   bool
	parkDelay   time.Duration  // how long after the transferor's BYE a parked call reaches the lot
	referDelay  time.Duration  // how long a REFER waits for its answer
	referHeld   atomic.Int64   // REFERs that came while referDelay was set
	referStatus int            // what comes of a transfer: 200, a failure, or 0 for no outcome (what FreeSWITCH reports of it: onRefer)
	referFor    map[string]int // what comes of a transfer to one target, in place of referStatus
	referFinal  time.Duration  // how long after the REFER's 202 its final NOTIFY comes
	referBye    bool           // hang up the transferor before the final NOTIFY (which goes out after, its CSeq the older)
	confirm     bool           // blind transfers act as with the profile's confirm-blind-transfer (SetConfirmBlindTransfer; the default)
	agentDelay  time.Duration  // how long its vox-agent takes to answer `live` (SetAgentDelay)
	agentDown   bool           // its vox-agent answers 503 (SetAgentDown)
	closed      bool
}

// New starts fakefs on a loopback port.
func New() (*FS, error) { return NewAt("127.0.0.1:0") }

// NewAt starts fakefs on addr (a test of a gateway that dialed that address before anything listened there).
func NewAt(addr string) (*FS, error) {
	ln, err := net.Listen("tcp", addr)
	if err != nil {
		return nil, err
	}
	fs := &FS{Addr: ln.Addr().String(), ParkCode: "*5900", users: map[string]string{}, nonces: map[string]bool{}, bindings: map[string]*Binding{},
		numbers: map[string]Behavior{}, conns: map[net.Conn]bool{}, legs: map[string]*Leg{}, lots: map[string][]Parked{}, phones: map[string][]Phone{},
		carrier: map[string][]string{}, ringing: map[*Fork][2]string{}, nextSlot: 5901,
		referStatus: 200, confirm: true}
	fs.URL = "ws://" + fs.Addr
	fs.ln = &tracking{Listener: ln, fs: fs}
	fs.ua, _ = sipgo.NewUA(sipgo.WithUserAgent("FreeSWITCH-fakefs"), sipgo.WithUserAgentHostname("127.0.0.1"))
	fs.srv, _ = sipgo.NewServer(fs.ua)
	fs.cli, _ = sipgo.NewClient(fs.ua, sipgo.WithClientHostname("10.10.0.60"))
	fs.srv.OnRegister(fs.onRegister)
	fs.srv.OnInvite(fs.onInvite)
	fs.srv.OnAck(fs.onAck)
	fs.srv.OnBye(fs.onBye)
	fs.srv.OnInfo(fs.onInfo)
	fs.srv.OnRefer(fs.onRefer)
	fs.srv.OnOptions(func(req *sip.Request, tx sip.ServerTransaction) { reply(tx, req, 200, "OK") })
	go fs.srv.ServeWS(fs.ln)
	return fs, nil
}

// Close stops fakefs.
func (fs *FS) Close() {
	fs.mu.Lock()
	fs.closed = true
	fs.mu.Unlock()
	fs.ln.Close()
	fs.DropConnections()
	fs.ua.Close()
}

type tracking struct {
	net.Listener
	fs *FS
}

func (l *tracking) Accept() (net.Conn, error) {
	c, err := l.Listener.Accept()
	if err != nil {
		return nil, err
	}
	l.fs.mu.Lock()
	l.fs.conns[c] = true
	l.fs.mu.Unlock()
	return c, nil
}

// DropConnections closes every connection the gateway opened, as a FreeSWITCH restart would. Bindings are kept: the gateway's re-register
// with the same Call-ID must replace each, never add one.
func (fs *FS) DropConnections() {
	fs.mu.Lock()
	conns := fs.conns
	fs.conns = map[net.Conn]bool{}
	fs.mu.Unlock()
	for c := range conns {
		c.Close()
	}
}

// AddUser makes an extension fakefs authenticates, with its SIP password.
func (fs *FS) AddUser(domain, ext, password string) {
	fs.mu.Lock()
	defer fs.mu.Unlock()
	fs.users[ext+"@"+domain] = password
}

// SetBehavior sets how fakefs answers calls to number.
func (fs *FS) SetBehavior(number string, b Behavior) {
	fs.mu.Lock()
	defer fs.mu.Unlock()
	fs.numbers[number] = b
}

// RefuseRegistrations answers every REGISTER with status (403), or normally again with 0.
func (fs *FS) RefuseRegistrations(status int) {
	fs.mu.Lock()
	defer fs.mu.Unlock()
	fs.refuse = status
}

// SetDelay makes fakefs answer the gateway's REGISTERs and INVITEs this much later.
func (fs *FS) SetDelay(d time.Duration) {
	fs.mu.Lock()
	defer fs.mu.Unlock()
	fs.delay = d
}

// SetReinviteDelay makes fakefs answer the gateway's re-INVITEs this much later.
func (fs *FS) SetReinviteDelay(d time.Duration) {
	fs.mu.Lock()
	defer fs.mu.Unlock()
	fs.reDelay = d
}

// ReinvitesAcked is how many of fakefs's 200s to the gateway's re-INVITEs the gateway ACKed.
func (fs *FS) ReinvitesAcked() int {
	fs.mu.Lock()
	defer fs.mu.Unlock()
	return fs.reAcked
}

// ParkTwice makes the next park put two calls in the lot at once (the gateway must then answer slot null).
func (fs *FS) ParkTwice() {
	fs.mu.Lock()
	defer fs.mu.Unlock()
	fs.parkTwice = true
}

// SetParkDelay makes a parked call reach the lot this long after fakefs hung up the transferor (0: at once, still after the BYE).
func (fs *FS) SetParkDelay(d time.Duration) {
	fs.mu.Lock()
	defer fs.mu.Unlock()
	fs.parkDelay = d
}

// SetReferDelay makes each REFER wait this long before fakefs looks for its dialog and answers (481 when a BYE ended it meanwhile).
func (fs *FS) SetReferDelay(d time.Duration) {
	fs.mu.Lock()
	defer fs.mu.Unlock()
	fs.referDelay = d
}

// ReferHeld is how many REFERs came while a SetReferDelay was set (each is waiting, or was).
func (fs *FS) ReferHeld() int { return int(fs.referHeld.Load()) }

// SetReferResult sets what comes of a transfer (200 by default): 200 the target answers, a failure status (403 the dial plan refuses
// it, 486 busy...), or 0 no outcome at all (a dial plan that ends in hangup, as the locked block route does). What fakefs reports of it is
// FreeSWITCH's:
//   - an attended transfer (Refer-To with Replaces): this status in the final NOTIFY (FreeSWITCH reports its own 200, or 403 when it
//     refuses the replace), then, after a 200, both calls hung up; 0 sends no final NOTIFY;
//   - a blind transfer, as with the `apps` profile's confirm-blind-transfer (the default since P6c): this status, or no final NOTIFY for 0,
//     and the transferor never hung up;
//   - a blind transfer after SetConfirmBlindTransfer(false), as FreeSWITCH's default (sofia.c, sofia_handle_sip_i_refer): 200 the moment
//     the transferee is handed to the dial plan, before the dial plan runs, then the transferor hung up, whatever this says: a target the
//     engine refuses still reads as done (L2's proof 13 before P6c).
func (fs *FS) SetReferResult(status int) {
	fs.mu.Lock()
	defer fs.mu.Unlock()
	fs.referStatus = status
}

// SetConfirmBlindTransfer says whether blind transfers act as FreeSWITCH's do with the profile setting confirm-blind-transfer (or the
// channel variable confirm_blind_transfer), which the `apps` profile sets since P6c (engine/apps_profile.py): on, the default, the final
// NOTIFY reports what came of the transfer (SetReferResult; none when the dial plan ends in hangup), and the transferor is parked
// (park_timeout 600 s, which fakefs does not model), never hung up, whatever the result: after a 200 RFC 5589 §6.1 has the transferor
// hang up, and after a failure FreeSWITCH gives it the transferee back. A park is a blind transfer whose dial plan never bridges
// (valet_park holds the call): no result until the call is picked up (FreeSWITCH says 200 when the transferee is bridged), the
// transferor parked meanwhile. Off is FreeSWITCH's default: 200 at once, then the transferor hung up (sofia.c, mod_sofia.c,
// switch_core_session.c of FreeSWITCH 1.10.12).
func (fs *FS) SetConfirmBlindTransfer(on bool) {
	fs.mu.Lock()
	defer fs.mu.Unlock()
	fs.confirm = on
}

// SetAgentDelay makes its vox-agent answer `live` this long after the request (a slow or hung agent; a request given up meanwhile gets
// nothing).
func (fs *FS) SetAgentDelay(d time.Duration) {
	fs.mu.Lock()
	defer fs.mu.Unlock()
	fs.agentDelay = d
}

// SetAgentDown makes its vox-agent answer every request 503 (a vox-agent restarting or broken) until it is set off again.
func (fs *FS) SetAgentDown(down bool) {
	fs.mu.Lock()
	defer fs.mu.Unlock()
	fs.agentDown = down
}

// SetReferResultFor sets what comes of a transfer to target (as SetReferResult, for that target only).
func (fs *FS) SetReferResultFor(target string, status int) {
	fs.mu.Lock()
	defer fs.mu.Unlock()
	if fs.referFor == nil {
		fs.referFor = map[string]int{}
	}
	fs.referFor[target] = status
}

// SetReferFinalDelay makes a REFER's final NOTIFY come this long after its 202 (a target that rings first, confirm-blind-transfer).
func (fs *FS) SetReferFinalDelay(d time.Duration) {
	fs.mu.Lock()
	defer fs.mu.Unlock()
	fs.referFinal = d
}

// SetReferByeFirst makes fakefs hang up the transferor before it sends a REFER's final NOTIFY, whatever that says. The NOTIFY is made
// first, so its CSeq is the older: the gateway gets them in the order sipgo's goroutines happen to take FreeSWITCH's back-to-back NOTIFY
// and BYE.
func (fs *FS) SetReferByeFirst(on bool) {
	fs.mu.Lock()
	defer fs.mu.Unlock()
	fs.referBye = on
}

// Bindings are the contacts registered to ext@domain now.
func (fs *FS) Bindings(aor string) []Binding {
	fs.mu.Lock()
	defer fs.mu.Unlock()
	var out []Binding
	for _, b := range fs.bindings {
		if b.AOR == aor && time.Now().Before(b.Expires) {
			out = append(out, *b)
		}
	}
	return out
}

// AllBindings is every binding fakefs holds now.
func (fs *FS) AllBindings() []Binding {
	fs.mu.Lock()
	defer fs.mu.Unlock()
	var out []Binding
	for _, b := range fs.bindings {
		if time.Now().Before(b.Expires) {
			out = append(out, *b)
		}
	}
	return out
}

// Registers is every REGISTER fakefs saw.
func (fs *FS) Registers() []Register {
	fs.mu.Lock()
	defer fs.mu.Unlock()
	return append([]Register(nil), fs.registers...)
}

// Invites is every INVITE (not re-INVITE) the gateway sent.
func (fs *FS) Invites() []Invite {
	fs.mu.Lock()
	defer fs.mu.Unlock()
	return append([]Invite(nil), fs.invites...)
}

// Refers is every REFER the gateway sent.
func (fs *FS) Refers() []Refer {
	fs.mu.Lock()
	defer fs.mu.Unlock()
	return append([]Refer(nil), fs.refers...)
}

// Infos is every INFO the gateway sent.
func (fs *FS) Infos() []Info {
	fs.mu.Lock()
	defer fs.mu.Unlock()
	return append([]Info(nil), fs.infos...)
}

// Reinvites is the SDP of every re-INVITE the gateway sent.
func (fs *FS) Reinvites() []string {
	fs.mu.Lock()
	defer fs.mu.Unlock()
	return append([]string(nil), fs.reinvites...)
}

// Leg is a dialog fakefs holds with the gateway: a call the gateway placed (fakefs answered it) or one fakefs placed to a contact.
func (fs *FS) Leg(callID string) *Leg {
	fs.mu.Lock()
	defer fs.mu.Unlock()
	return fs.legs[callID]
}

// Legs is every dialog fakefs holds now.
func (fs *FS) Legs() []*Leg {
	fs.mu.Lock()
	defer fs.mu.Unlock()
	out := make([]*Leg, 0, len(fs.legs))
	for _, l := range fs.legs {
		out = append(out, l)
	}
	return out
}

func (fs *FS) wait() {
	fs.mu.Lock()
	d := fs.delay
	fs.mu.Unlock()
	if d > 0 {
		time.Sleep(d)
	}
}

func reply(tx sip.ServerTransaction, req *sip.Request, code int, reason string, hdrs ...sip.Header) {
	res := sip.NewResponseFromRequest(req, code, reason, nil)
	for _, h := range hdrs {
		res.AppendHeader(h)
	}
	_ = tx.Respond(res)
}

func header(m sip.Message, name string) string {
	if hs := m.GetHeaders(name); len(hs) > 0 {
		return hs[0].Value()
	}
	return ""
}

func random(n int) string {
	b := make([]byte, n)
	rand.Read(b)
	return hex.EncodeToString(b)
}

// ---- digest ----

// challenge is a fresh digest challenge for domain (realm auto_to, as the apps profile's challenge-realm).
func (fs *FS) challenge(domain string) *digest.Challenge {
	n := random(16)
	fs.mu.Lock()
	fs.nonces[n] = true
	fs.mu.Unlock()
	return &digest.Challenge{Realm: domain, Nonce: n, Algorithm: "MD5", QOP: []string{"auth"}}
}

// authorized checks a request's Authorization (or Proxy-Authorization) against the user's password: the username must be ext, the
// realm the domain, the nonce one fakefs gave, and the response right.
func (fs *FS) authorized(req *sip.Request, hdr, ext, domain string) bool {
	v := header(req, hdr)
	if v == "" {
		return false
	}
	cred, err := digest.ParseCredentials(v)
	if err != nil {
		return false
	}
	fs.mu.Lock()
	pw, known := fs.users[ext+"@"+domain]
	fresh := fs.nonces[cred.Nonce]
	fs.mu.Unlock()
	if !known || !fresh || cred.Username != ext || cred.Realm != domain {
		return false
	}
	want, err := digest.Digest(&digest.Challenge{Realm: domain, Nonce: cred.Nonce, Algorithm: "MD5", QOP: []string{"auth"}},
		digest.Options{Method: string(req.Method), URI: cred.URI, Username: ext, Password: pw, Count: cred.Nc, Cnonce: cred.Cnonce})
	return err == nil && want.Response == cred.Response
}

// ---- REGISTER ----

func (fs *FS) onRegister(req *sip.Request, tx sip.ServerTransaction) {
	fs.wait()
	to := req.To()
	if to == nil || req.CallID() == nil || req.Contact() == nil {
		reply(tx, req, 400, "Bad Request")
		return
	}
	ext, domain := to.Address.User, to.Address.Host
	expires := 3600
	if v := header(req, "Expires"); v != "" {
		expires, _ = strconv.Atoi(v)
	}
	rec := Register{CallID: req.CallID().Value(), AOR: ext + "@" + domain, Contact: req.Contact().Address.String(), Source: req.Source(),
		Expires: expires, At: time.Now()}
	// Each REGISTER is recorded before it is answered, so a test that saw the answer's effect also sees the record.
	record := func(status int) {
		rec.Status = status
		fs.mu.Lock()
		fs.registers = append(fs.registers, rec)
		fs.mu.Unlock()
	}
	fs.mu.Lock()
	refuse := fs.refuse
	fs.mu.Unlock()
	if refuse != 0 {
		record(refuse)
		reply(tx, req, refuse, "Forbidden")
		return
	}
	if !fs.authorized(req, "Authorization", ext, domain) {
		if header(req, "Authorization") != "" {
			record(403)
			reply(tx, req, 403, "Forbidden")
			return
		}
		record(401)
		reply(tx, req, 401, "Unauthorized", sip.NewHeader("WWW-Authenticate", fs.challenge(domain).String()))
		return
	}
	rec.Authorized = true
	record(200)
	fs.mu.Lock()
	if expires == 0 {
		delete(fs.bindings, rec.CallID)
	} else {
		fs.bindings[rec.CallID] = &Binding{CallID: rec.CallID, AOR: rec.AOR, Contact: *req.Contact().Address.Clone(), Source: req.Source(),
			Expires: time.Now().Add(time.Duration(expires) * time.Second)}
	}
	fs.mu.Unlock()
	res := sip.NewResponseFromRequest(req, 200, "OK", nil)
	if expires > 0 {
		c := req.Contact().Clone()
		c.Params = sip.NewParams()
		c.Params.Add("expires", strconv.Itoa(expires))
		res.AppendHeader(c)
	}
	_ = tx.Respond(res)
}

// ---- legs ----

// Leg is one dialog with the gateway.
type Leg struct {
	fs       *FS
	CallID   string
	Domain   string
	FromGW   bool   // the gateway placed it
	Number   string // what the gateway dialed (FromGW), or the user called
	local    sip.Uri
	localTag string
	remote   sip.Uri
	source   string // the gateway's connection

	mu        sync.Mutex
	remoteTag string
	target    sip.Uri // the gateway's Contact
	cseq      uint32
	inviteSeq uint32                   // the CSeq of the gateway's INVITE fakefs answered with 200 (FromGW)
	acks      map[uint32]chan struct{} // re-INVITE ACKs awaited, by CSeq
	acked     chan struct{}
	ackOnce   sync.Once
	ended     chan struct{}
	endOnce   sync.Once
	byeFromGW bool
}

// Ended is closed when the leg ends (a BYE either way).
func (l *Leg) Ended() <-chan struct{} { return l.ended }

// ByGateway says the gateway sent the BYE.
func (l *Leg) ByGateway() bool {
	l.mu.Lock()
	defer l.mu.Unlock()
	return l.byeFromGW
}

// Acked is closed when the gateway ACKed the 200 to its INVITE (that CSeq, fakefs's To tag).
func (l *Leg) Acked() <-chan struct{} { return l.acked }

func (l *Leg) end(byGW bool) {
	l.endOnce.Do(func() {
		l.mu.Lock()
		l.byeFromGW = byGW
		l.mu.Unlock()
		close(l.ended)
		l.fs.mu.Lock()
		if l.fs.legs[l.CallID] == l {
			delete(l.fs.legs, l.CallID)
		}
		l.fs.mu.Unlock()
	})
}

// newLeg makes a leg; the caller sets its tags, target and CSeq, then adds it (addLeg), so the SIP goroutines that find it see it whole.
func (fs *FS) newLeg(callID, domain string, fromGW bool, number string, local, remote sip.Uri, source string) *Leg {
	return &Leg{fs: fs, CallID: callID, Domain: domain, FromGW: fromGW, Number: number, local: local, localTag: random(8), remote: remote,
		source: source, acked: make(chan struct{}), ended: make(chan struct{}), cseq: 100}
}

func (fs *FS) addLeg(l *Leg) {
	fs.mu.Lock()
	fs.legs[l.CallID] = l
	fs.mu.Unlock()
}

// request is a request fakefs sends inside the leg, to the gateway's connection.
func (l *Leg) request(method sip.RequestMethod, body string) *sip.Request {
	l.mu.Lock()
	l.cseq++
	seq, target, rtag := l.cseq, l.target, l.remoteTag
	l.mu.Unlock()
	req := sip.NewRequest(method, *target.Clone())
	req.SetTransport("WS")
	req.SetDestination(l.source)
	req.AppendHeader(&sip.FromHeader{Address: *l.local.Clone(), Params: params("tag", l.localTag)})
	req.AppendHeader(&sip.ToHeader{Address: *l.remote.Clone(), Params: params("tag", rtag)})
	cid := sip.CallIDHeader(l.CallID)
	req.AppendHeader(&cid)
	req.AppendHeader(&sip.CSeqHeader{SeqNo: seq, MethodName: method})
	req.AppendHeader(udpContact())
	if body != "" {
		req.AppendHeader(sip.NewHeader("Content-Type", "application/sdp"))
	}
	req.SetBody([]byte(body))
	return req
}

func params(k, v string) sip.HeaderParams {
	p := sip.NewParams()
	p.Add(k, v)
	return p
}

func udpContact() *sip.ContactHeader {
	var u sip.Uri
	sip.ParseUri(UDPContact, &u)
	return &sip.ContactHeader{Address: u}
}

// do sends a request in the leg and waits for its final response.
func (l *Leg) do(ctx context.Context, req *sip.Request) (*sip.Response, error) {
	ctx, cancel := context.WithTimeout(ctx, 10*time.Second)
	defer cancel()
	tx, err := l.fs.cli.TransactionRequest(ctx, req, sipgo.ClientRequestAddVia)
	if err != nil {
		return nil, err
	}
	defer tx.Terminate()
	for {
		select {
		case res := <-tx.Responses():
			if !res.IsProvisional() {
				return res, nil
			}
		case <-tx.Done():
			return nil, errors.Join(errors.New("fakefs: no answer"), tx.Err())
		case <-ctx.Done():
			return nil, ctx.Err()
		}
	}
}

// Bye hangs the leg up from FreeSWITCH's side.
func (l *Leg) Bye() error {
	res, err := l.do(context.Background(), l.request(sip.BYE, ""))
	l.end(false)
	if err != nil {
		return err
	}
	if res.StatusCode != 200 {
		return fmt.Errorf("fakefs: BYE got %d", res.StatusCode)
	}
	return nil
}

// Reinvite sends a re-INVITE with sdp (FreeSWITCH's own offer; "" sends none) and returns the gateway's answer.
func (l *Leg) Reinvite(sdp string) (int, string, error) {
	req := l.request(sip.INVITE, sdp)
	res, err := l.do(context.Background(), req)
	if err != nil {
		return 0, "", err
	}
	if res.IsSuccess() {
		ack := l.request(sip.ACK, "")
		ack.CSeq().SeqNo = req.CSeq().SeqNo
		l.mu.Lock()
		l.cseq = req.CSeq().SeqNo
		l.mu.Unlock()
		_ = l.fs.cli.WriteRequest(ack, sipgo.ClientRequestAddVia)
	}
	return res.StatusCode, string(res.Body()), nil
}

// notify sends a NOTIFY of the REFER whose CSeq is id, with a sipfrag (a transfer's progress or result).
func (l *Leg) notify(id uint32, status int, reason string, terminated bool) error {
	_, err := l.do(context.Background(), l.notifyRequest(id, status, reason, terminated))
	return err
}

// notifyRequest is a NOTIFY of the REFER whose CSeq is id, as FreeSWITCH writes one: Event: refer;id=<id>, a sipfrag body, and
// Subscription-State terminated on the last. Its CSeq is taken when it is made.
func (l *Leg) notifyRequest(id uint32, status int, reason string, terminated bool) *sip.Request {
	req := l.request(sip.NOTIFY, "")
	req.AppendHeader(sip.NewHeader("Event", "refer;id="+strconv.FormatUint(uint64(id), 10)))
	state := "active;expires=60"
	if terminated {
		state = "terminated;reason=noresource"
	}
	req.AppendHeader(sip.NewHeader("Subscription-State", state))
	req.AppendHeader(sip.NewHeader("Content-Type", "message/sipfrag;version=2.0"))
	req.SetBody([]byte("SIP/2.0 " + strconv.Itoa(status) + " " + reason + "\r\n"))
	return req
}

// Prepare makes a request in the leg, taking its CSeq now, for Send to send later: a test sends two in the other order than they were
// made (sipgo's goroutines may hand them to the gateway that way). body is an SDP or "".
func (l *Leg) Prepare(method sip.RequestMethod, body string) *sip.Request {
	return l.request(method, body)
}

// Send sends a request Prepare made and gives its final status. A BYE sent so does not end the leg.
func (l *Leg) Send(req *sip.Request) (int, error) {
	res, err := l.do(context.Background(), req)
	if err != nil {
		return 0, err
	}
	return res.StatusCode, nil
}

// LocalTag is fakefs's own tag in the leg's dialog.
func (l *Leg) LocalTag() string { return l.localTag }

// RemoteTag is the gateway's tag in the leg's dialog.
func (l *Leg) RemoteTag() string {
	l.mu.Lock()
	defer l.mu.Unlock()
	return l.remoteTag
}
