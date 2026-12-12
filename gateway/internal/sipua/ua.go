// Package sipua is vox-gateway's SIP user agent towards FreeSWITCH (docs/A1-PLAN.md §10.5, D1; SPIKES §2b): SIP over one WebSocket to
// the instance's `apps` sofia profile on 127.0.0.1, one registration per registrable device (digest with its line's credential, a stable
// Call-ID), and the dialogs of the devices' calls.
//
// Everything the gateway sends goes over that one connection (pinned): sipgo would follow FreeSWITCH's UDP Contact for in-dialog requests
// (ACK, BYE, re-INVITE), which never reach FreeSWITCH (spike 2b), so every request's transport and destination are set here, at one choke
// point, and every remote target is rewritten to the connection (pin). The connection is redialed with backoff (0.5 s to 10 s) and every
// device registered again, paced, when it comes back. Requests are built from fixed fields only; nothing a device sends becomes a header.
//
// Nothing here logs SIP text, SDP, a credential or an Authorization header (docs/A1-PLAN.md §10.8); sipgo's own lines go through the
// gateway's redacting logger at Warn and above only (log.go).
package sipua

import (
	"context"
	"errors"
	"fmt"
	"io"
	"log/slog"
	"net"
	"net/url"
	"strconv"
	"strings"
	"sync"
	"syscall"
	"time"

	"github.com/emiago/sipgo"
	"github.com/emiago/sipgo/sip"
	"github.com/gobwas/ws"
)

// ContactHost is the host of every Contact the gateway puts in a request: the gateway sits beside FreeSWITCH, and FreeSWITCH reaches the
// contact through the WebSocket the registration came over, never by this address.
const ContactHost = "127.0.0.1"

// ErrNoLink: FreeSWITCH is not reachable now.
var ErrNoLink = errors.New("sipua: no connection to FreeSWITCH")

// Config is the user agent's settings.
type Config struct {
	FSWS      string // VOX_GATEWAY_FS_WS: ws://127.0.0.1:5191
	UserAgent string // the User-Agent header: PhotonVox-gateway/<version>
	Log       *slog.Logger
	Timings   Timings
}

// Timings are the user agent's clocks (docs/A1-PLAN.md §10.5); tests shorten them.
type Timings struct {
	Expires    time.Duration // a registration's Expires (300 s)
	Refresh    time.Duration // refreshed this long after it was taken, ±10% (240 s)
	Refused    time.Duration // a registration refused with 403 is tried again after this (5 min)
	Retry      time.Duration // one that failed otherwise (no answer, 5xx) is tried again after this (30 s)
	BackoffMin time.Duration // the connection is redialed after 0.5 s,
	BackoffMax time.Duration // doubling up to 10 s
	Request    time.Duration // a request's wait for its final response (10 s)
	Pace       time.Duration // registrations start at least this far apart across the instance (20 ms: 50 a second; see pace)
	ACK        time.Duration // how long a 2xx is sent again while no ACK comes, and a re-INVITE's transaction runs at most (64 × T1 = 32 s)
	Ping       time.Duration // how long the supervisor's OPTIONS waits for FreeSWITCH's answer (5 s)
	LogEvery   time.Duration // a link that keeps failing is logged at most this often (1 min; the first failure at once)
}

func (t Timings) withDefaults() Timings {
	def := func(d *time.Duration, v time.Duration) {
		if *d == 0 {
			*d = v
		}
	}
	def(&t.Expires, 300*time.Second)
	def(&t.Refresh, 240*time.Second)
	def(&t.Refused, 5*time.Minute)
	def(&t.Retry, 30*time.Second)
	def(&t.BackoffMin, 500*time.Millisecond)
	def(&t.BackoffMax, 10*time.Second)
	def(&t.Request, 10*time.Second)
	def(&t.Pace, 20*time.Millisecond)
	def(&t.ACK, 64*sip.T1)
	def(&t.Ping, 5*time.Second)
	def(&t.LogEvery, time.Minute)
	return t
}

// Handler is what the user agent tells the gateway's calls.
type Handler interface {
	// Incoming is a new INVITE to one of the gateway's contacts. It runs on its own goroutine and owns the INVITE until it returns: it
	// must answer it (Incoming.Respond, or Incoming.Answer and then wait for the ACK) before it returns.
	Incoming(in *Incoming)
	// LinkChanged: the connection to FreeSWITCH came up or went down.
	LinkChanged(up bool)
	// RegistrationChanged: a device's registration changed state (RegState).
	RegistrationChanged(device string)
}

// UA is the gateway's SIP user agent.
type UA struct {
	cfg    Config
	t      Timings
	log    *slog.Logger
	h      Handler
	fsAddr string // FreeSWITCH's WS address, host:port
	fsHost string
	fsPort int

	ua  *sipgo.UserAgent
	cli *sipgo.Client
	srv *sipgo.Server

	ctx    context.Context
	cancel context.CancelFunc
	wg     sync.WaitGroup
	kick   chan struct{}

	mu         sync.Mutex
	link       bool            // connected now: FreeSWITCH answered over the connection, which is not lost since
	alive      bool            // the newest connection is open (dialed, not lost); up only once FreeSWITCH answers over it
	gen        uint64          // the connection's number: each dial gets a new one
	since      time.Time       // when link last changed
	connCtx    context.Context // canceled when the connection that is up now is lost (linkCtx)
	connCancel context.CancelFunc
	dialogs    map[string]*Dialog

	// The supervisor's failed attempts since the link was last up (linkFailed): how many, since when, and when one was last logged.
	fails     int
	failSince time.Time
	failLog   time.Time

	regMu   sync.Mutex
	regs    map[string]*reg
	queue   []string
	work    chan struct{}
	paceMu  sync.Mutex
	paceAt  time.Time
	regGen  uint64 // the connection the registrations were last sent on
	closing bool
}

// New makes the user agent and starts dialing FreeSWITCH.
func New(cfg Config, h Handler) (*UA, error) {
	u, err := url.Parse(cfg.FSWS)
	if err != nil || u.Scheme != "ws" || u.Host == "" {
		// VOX_GATEWAY_FS_WS also allows wss:// on loopback (§12.8 item 1's fallback); a pinned certificate for it is not built yet.
		return nil, fmt.Errorf("sipua: FreeSWITCH's address must be ws://host:port (wss:// needs a pinned certificate, not built)")
	}
	host, port, err := net.SplitHostPort(u.Host)
	p, perr := strconv.Atoi(port)
	if err != nil || perr != nil {
		return nil, fmt.Errorf("sipua: FreeSWITCH's address must be ws://host:port")
	}
	if cfg.Log == nil {
		cfg.Log = slog.New(slog.DiscardHandler)
	}
	sipgoLog.set(cfg.Log.Handler())
	ua := &UA{cfg: cfg, t: cfg.Timings.withDefaults(), log: cfg.Log, h: h, fsAddr: u.Host, fsHost: host, fsPort: p, kick: make(chan struct{}, 1),
		work: make(chan struct{}, 1), dialogs: map[string]*Dialog{}, regs: map[string]*reg{}}
	ua.ctx, ua.cancel = context.WithCancel(context.Background())
	wsT := &sip.TransportWS{DialerCreate: func(net.Addr) ws.Dialer {
		return ws.Dialer{Protocols: []string{"sip"}, Timeout: 5 * time.Second, NetDial: ua.netDial}
	}}
	ua.ua, err = sipgo.NewUA(sipgo.WithUserAgent(cfg.UserAgent), sipgo.WithUserAgentHostname(ContactHost),
		sipgo.WithUserAgentTransportLayerOptions(sip.WithTransportLayerTransports(sip.TransportsConfig{WS: wsT})))
	if err != nil {
		return nil, err
	}
	ua.cli, _ = sipgo.NewClient(ua.ua, sipgo.WithClientHostname(ContactHost))
	ua.cli.TxRequester = pinned{ua}
	ua.srv, _ = sipgo.NewServer(ua.ua)
	ua.serveRequests()
	ua.wg.Add(2)
	go ua.supervise()
	go ua.registrations()
	return ua, nil
}

// Close stops the user agent: no more dialing, every transaction ended, the connection closed. Registrations are not ended here
// (Shutdown does that).
func (u *UA) Close() {
	u.cancel()
	u.wg.Wait()
	u.ua.Close()
}

// Connected says the connection to FreeSWITCH is up, and since when it is up or down.
func (u *UA) Connected() (bool, time.Time) {
	u.mu.Lock()
	defer u.mu.Unlock()
	return u.link, u.since
}

// pinned is the client's only way out: every request goes to FreeSWITCH's WS address over WS, whatever its Request-URI says.
type pinned struct{ u *UA }

func (p pinned) Request(ctx context.Context, req *sip.Request) (sip.ClientTransaction, error) {
	req.SetTransport("WS")
	req.SetDestination(p.u.fsAddr)
	if req.IsAck() {
		return nil, p.u.ua.TransportLayer().WriteMsg(req)
	}
	return p.u.ua.TransactionLayer().Request(ctx, req)
}

// ---- the connection ----

// netDial dials FreeSWITCH for sipgo's WS transport and watches the connection, so its loss is seen at once. The link is not up yet: a
// TCP connect alone (a hung sofia, the wrong port) proves nothing; up does it when FreeSWITCH answers.
func (u *UA) netDial(ctx context.Context, network, addr string) (net.Conn, error) {
	c, err := (&net.Dialer{Timeout: 5 * time.Second}).DialContext(ctx, network, addr)
	if err != nil {
		return nil, err
	}
	u.mu.Lock()
	u.gen++
	gen := u.gen
	u.alive = true
	u.mu.Unlock()
	return &watched{Conn: c, lost: func() { u.lost(gen) }}, nil
}

// up marks the link up once FreeSWITCH answered over the newest connection (the supervisor's OPTIONS); it says whether the link is up.
func (u *UA) up() bool {
	u.mu.Lock()
	if !u.alive || u.link {
		up := u.link
		u.mu.Unlock()
		return up
	}
	u.link, u.since = true, time.Now()
	u.connCtx, u.connCancel = context.WithCancel(u.ctx)
	fails, since := u.fails, u.failSince
	u.fails, u.failSince, u.failLog = 0, time.Time{}, time.Time{}
	u.mu.Unlock()
	if fails > 0 {
		u.log.Info("connected to FreeSWITCH", "event", "fs_connected", "fs", u.fsAddr, "after_failures", fails,
			"down_s", int(time.Since(since).Seconds()))
	} else {
		u.log.Info("connected to FreeSWITCH", "event", "fs_connected", "fs", u.fsAddr)
	}
	go u.h.LinkChanged(true)
	return true
}

// linkCtx is the context of the connection that is up: it is canceled when that connection is lost. A request sent on it then fails at
// once rather than waiting out Timings.Request for an answer the drop swallowed (a REGISTER whose 200 was lost would hold its device's
// registration back by 10 s after the connection came back). Before the first connection it is the user agent's own.
func (u *UA) linkCtx() context.Context {
	u.mu.Lock()
	defer u.mu.Unlock()
	if u.connCtx == nil {
		return u.ctx
	}
	return u.connCtx
}

// lost is the connection gen's end: a read failed, or it was closed.
func (u *UA) lost(gen uint64) {
	u.mu.Lock()
	if u.gen == gen {
		u.alive = false
	}
	changed := u.gen == gen && u.link
	if changed {
		u.link, u.since = false, time.Now()
		u.connCancel()
	}
	u.mu.Unlock()
	if !changed || u.ctx.Err() != nil { // closing: the gateway let it go
		return
	}
	u.log.Warn("the connection to FreeSWITCH was lost", "event", "fs_lost")
	u.regsLost()
	u.poke()
	go u.h.LinkChanged(false)
}

type watched struct {
	net.Conn
	once sync.Once
	lost func()
}

func (c *watched) Read(b []byte) (int, error) {
	n, err := c.Conn.Read(b)
	if err != nil {
		c.once.Do(c.lost)
	}
	return n, err
}

func (c *watched) Close() error {
	c.once.Do(c.lost)
	return c.Conn.Close()
}

func (u *UA) poke() {
	select {
	case u.kick <- struct{}{}:
	default:
	}
}

// supervise keeps the connection up: while it is down it dials (an OPTIONS to FreeSWITCH) with backoff; each time a new connection is
// up, every registration is sent again, paced.
func (u *UA) supervise() {
	defer u.wg.Done()
	backoff := u.t.BackoffMin
	for {
		u.mu.Lock()
		up, gen := u.link, u.gen
		u.mu.Unlock()
		if !up {
			if err := u.ping(); err != nil {
				u.linkFailed(err)
				select {
				case <-u.ctx.Done():
					return
				case <-time.After(backoff):
				}
				backoff = min(2*backoff, u.t.BackoffMax)
			}
			continue
		}
		backoff = u.t.BackoffMin
		u.regMu.Lock()
		fresh := u.regGen != gen
		u.regGen = gen
		u.regMu.Unlock()
		if fresh {
			u.registerAll()
		}
		select {
		case <-u.ctx.Done():
			return
		case <-u.kick:
		}
	}
}

// errNotUp: FreeSWITCH answered, but over a connection lost since.
var errNotUp = errors.New("sipua: the connection was lost as FreeSWITCH answered")

// ping sends OPTIONS to FreeSWITCH (dialing it when no connection is open): any answer means the link is up.
func (u *UA) ping() error {
	if u.ctx.Err() != nil {
		return u.ctx.Err()
	}
	ctx, cancel := context.WithTimeout(u.ctx, u.t.Ping)
	defer cancel()
	req := u.newRequest(sip.OPTIONS, sip.Uri{Scheme: "sip", Host: u.fsHost, Port: u.fsPort})
	req.AppendHeader(&sip.FromHeader{Address: sip.Uri{Scheme: "sip", User: "vox-gateway", Host: ContactHost}, Params: tagParams(newTag())})
	req.AppendHeader(&sip.ToHeader{Address: sip.Uri{Scheme: "sip", Host: u.fsHost, Port: u.fsPort}})
	if _, err := u.cli.Do(ctx, req); err != nil {
		return err
	}
	if !u.up() {
		return errNotUp
	}
	return nil
}

// linkFailed logs the supervisor's failed attempt to reach FreeSWITCH: the first at once, then at most one line per Timings.LogEvery, each
// with the attempts failed since the link was last up. Without it a link that never came up was silent: on CT 610 the staging guard
// dropped the gateway's packets to 127.0.0.1:5091 and nothing said so (SPIKES §2f). The line names FreeSWITCH's address, a short reason
// and the error's text: an OPTIONS carries no credential, and the text goes through logx's redaction all the same.
func (u *UA) linkFailed(err error) {
	if u.ctx.Err() != nil { // closing: the gateway let it go
		return
	}
	now := time.Now()
	u.mu.Lock()
	u.fails++
	if u.failSince.IsZero() {
		u.failSince = now
	}
	due := u.failLog.IsZero() || now.Sub(u.failLog) >= u.t.LogEvery
	if due {
		u.failLog = now
	}
	fails, since := u.fails, u.failSince
	u.mu.Unlock()
	if !due {
		return
	}
	text := err.Error()
	if len(text) > 200 {
		text = text[:200]
	}
	u.log.Warn("FreeSWITCH cannot be reached", "event", "fs_unreachable", "fs", u.fsAddr, "reason", failReason(err), "error", text,
		"failures", fails, "down_s", int(now.Sub(since).Seconds()))
}

// failReason is why an attempt to reach FreeSWITCH failed, in a word: refused (nothing listens there), timeout (no answer: a firewall
// that drops the packets, a hung sofia), reset (the connection was cut), lost (cut as FreeSWITCH answered), or error.
func failReason(err error) string {
	var ne net.Error
	switch {
	case errors.Is(err, errNotUp):
		return "lost"
	case errors.Is(err, syscall.ECONNREFUSED):
		return "refused"
	case errors.Is(err, context.DeadlineExceeded), errors.As(err, &ne) && ne.Timeout():
		return "timeout"
	case errors.Is(err, syscall.ECONNRESET), errors.Is(err, syscall.EPIPE), errors.Is(err, io.EOF), errors.Is(err, net.ErrClosed):
		return "reset"
	}
	return "error"
}

// newRequest is a request towards FreeSWITCH with what every one carries.
func (u *UA) newRequest(method sip.RequestMethod, ruri sip.Uri) *sip.Request {
	req := sip.NewRequest(method, ruri)
	req.SetTransport("WS")
	req.SetDestination(u.fsAddr)
	if u.cfg.UserAgent != "" {
		req.AppendHeader(sip.NewHeader("User-Agent", u.cfg.UserAgent))
	}
	return req
}

// contact is the device's Contact: <sip:pv-<device id hex>@127.0.0.1;transport=ws>.
func contact(user string) *sip.ContactHeader {
	c := &sip.ContactHeader{Address: sip.Uri{Scheme: "sip", User: user, Host: ContactHost, UriParams: sip.NewParams()}}
	c.Address.UriParams.Add("transport", "ws")
	return c
}

// ContactUser is a device's contact user: pv- and the device id's 32 hex digits.
func ContactUser(device string) string { return "pv-" + strings.ReplaceAll(device, "-", "") }

// DeviceOf is the device id a contact user names, or "" when it names none.
func DeviceOf(user string) string {
	h, ok := strings.CutPrefix(user, "pv-")
	if !ok || len(h) != 32 {
		return ""
	}
	for i := 0; i < len(h); i++ {
		if !(h[i] >= '0' && h[i] <= '9' || h[i] >= 'a' && h[i] <= 'f') {
			return ""
		}
	}
	return h[:8] + "-" + h[8:12] + "-" + h[12:16] + "-" + h[16:20] + "-" + h[20:]
}

// pin points a remote target at the gateway's own connection (spike 2b): FreeSWITCH's Contact in a call over WebSocket is its UDP address.
func (u *UA) pin(c *sip.ContactHeader) sip.Uri {
	t := sip.Uri{Scheme: "sip", Host: u.fsHost, Port: u.fsPort, UriParams: sip.NewParams()}
	if c != nil {
		t.User = c.Address.User
	}
	t.UriParams.Add("transport", "ws")
	return t
}

func tagParams(tag string) sip.HeaderParams {
	p := sip.NewParams()
	p.Add("tag", tag)
	return p
}

func newTag() string { return sip.GenerateTagN(16) }

// ---- requests from FreeSWITCH ----

func (u *UA) serveRequests() {
	u.srv.OnInvite(u.onInvite)
	u.srv.OnAck(u.onAck)
	u.srv.OnOptions(func(req *sip.Request, tx sip.ServerTransaction) { respond(tx, req, 200, "OK") })
	for _, m := range []sip.RequestMethod{sip.BYE, sip.INFO, sip.NOTIFY, sip.REFER, sip.UPDATE, sip.MESSAGE, sip.PRACK} {
		u.srv.OnRequest(m, u.inDialog)
	}
	u.srv.OnCancel(func(req *sip.Request, tx sip.ServerTransaction) {
		respond(tx, req, 481, "Call/Transaction Does Not Exist") // a CANCEL that matched an INVITE never reaches here
	})
	u.srv.OnNoRoute(func(req *sip.Request, tx sip.ServerTransaction) { respond(tx, req, 405, "Method Not Allowed") })
}

func respond(tx sip.ServerTransaction, req *sip.Request, code int, reason string) {
	_ = tx.Respond(sip.NewResponseFromRequest(req, code, reason, nil))
}

func (u *UA) dialog(callID string) *Dialog {
	u.mu.Lock()
	defer u.mu.Unlock()
	return u.dialogs[callID]
}

func (u *UA) keep(d *Dialog) {
	u.mu.Lock()
	defer u.mu.Unlock()
	u.dialogs[d.CallID] = d
}

func (u *UA) forget(d *Dialog) {
	u.mu.Lock()
	defer u.mu.Unlock()
	if u.dialogs[d.CallID] == d {
		delete(u.dialogs, d.CallID)
	}
}

// Dialogs is how many dialogs the user agent holds (tests: none is left behind).
func (u *UA) Dialogs() int {
	u.mu.Lock()
	defer u.mu.Unlock()
	return len(u.dialogs)
}

func (u *UA) onInvite(req *sip.Request, tx sip.ServerTransaction) {
	to, cid := req.To(), req.CallID()
	if to == nil || cid == nil || req.From() == nil || req.CSeq() == nil {
		respond(tx, req, 400, "Bad Request")
		return
	}
	if _, inDialog := to.Params.Get("tag"); inDialog {
		u.inDialog(req, tx)
		return
	}
	if req.Contact() == nil {
		respond(tx, req, 400, "Bad Request")
		return
	}
	in := newIncoming(u, req, tx)
	if in == nil {
		return // the transaction ended before it could be watched
	}
	u.h.Incoming(in)
}

func (u *UA) onAck(req *sip.Request, _ sip.ServerTransaction) {
	if cid := req.CallID(); cid != nil && req.CSeq() != nil {
		if d := u.dialog(cid.Value()); d != nil {
			d.acked(req.CSeq().SeqNo)
		}
	}
}

// inDialog hands a request inside a dialog to the dialog's handler; anything else gets 481.
func (u *UA) inDialog(req *sip.Request, tx sip.ServerTransaction) {
	cid := req.CallID()
	var d *Dialog
	if cid != nil {
		d = u.dialog(cid.Value())
	}
	if d == nil || !d.matches(req) {
		respond(tx, req, 481, "Call/Transaction Does Not Exist")
		return
	}
	// sipgo hands each request its own goroutine, so two that FreeSWITCH sent back to back may be handled in either order, such as a
	// transfer's last NOTIFY and its BYE of the transferor (P6b). Only a re-INVITE older than the newest request is refused (RFC 3261
	// §12.2.2's 500), since it would undo a newer offer; any other request is taken whatever its order, and never lowers the CSeq kept.
	if !d.inOrder(req.CSeq().SeqNo) && req.Method == sip.INVITE {
		respond(tx, req, 500, "Server Internal Error")
		return
	}
	r := &Request{Method: string(req.Method), d: d, req: req, tx: tx}
	h := d.handler()
	if h == nil {
		respond(tx, req, 481, "Call/Transaction Does Not Exist")
		return
	}
	h(r)
	if !r.responded {
		r.Respond(500, "Server Internal Error")
	}
}
