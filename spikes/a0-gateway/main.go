// Spike A0 (docs/SPIKES.md §2b): a vox-gateway prototype. Not product code.
//
// Towards FreeSWITCH it is a SIP user agent over WSS: it registers one device's contact to an extension (the credential stays here) and
// takes that registration's INVITEs. Towards the device it speaks a small JSON protocol over its own WebSocket; the device is a plain
// RTCPeerConnection, no SIP. The SDP passes through untouched: FreeSWITCH terminates the media (ICE, DTLS-SRTP, Opus), the gateway never
// sees a packet of it.
//
//	go run . -ext 9001                     (passwords from ~/.config/photonvox/spike-webrtc.env, never printed)
//
// Device protocol (one device, one call at a time; enough for the spike):
//
//	gateway -> device  {"type":"offer","id","from","sdp"}     an incoming call; the gateway has already sent 180 Ringing
//	device  -> gateway {"type":"answer","id","sdp"}           the user answered; the gateway sends 200 OK with this SDP
//	gateway -> device  {"type":"cancel","id"}                 the caller hung up or another registration (the desk phone) answered
//	device  -> gateway {"type":"call","to","sdp"}             an outgoing call with the device's offer
//	gateway -> device  {"type":"answered","id","sdp"}         ... answered by the far end
//	either way         {"type":"bye","id"}                    hang up
package main

import (
	"bufio"
	"context"
	"crypto/tls"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"log/slog"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"time"

	"github.com/coder/websocket"
	"github.com/emiago/sipgo"
	"github.com/emiago/sipgo/sip"
)

type msg struct {
	Type string `json:"type"`
	ID   string `json:"id,omitempty"`
	From string `json:"from,omitempty"`
	To   string `json:"to,omitempty"`
	SDP  string `json:"sdp,omitempty"`
	At   int64  `json:"at,omitempty"` // gateway clock, ms: for timing the device's view
}

type gateway struct {
	log      *slog.Logger
	ext      string
	domain   string
	fsAddr   string
	password string
	cli      *sipgo.Client
	contact  sip.ContactHeader
	inbound  *sipgo.DialogServerCache
	outbound *sipgo.DialogClientCache

	mu      sync.Mutex
	device  *websocket.Conn
	answers map[string]chan string // call id -> the device's answer SDP
	byes    map[string]func()      // call id -> hang up towards FreeSWITCH
}

func main() {
	ext := flag.String("ext", "9001", "extension to register the device to")
	domain := flag.String("domain", "spike.vox.test", "the extension's domain")
	fsAddr := flag.String("fs", "10.10.0.60:7443", "FreeSWITCH's WSS binding (the gateway sits beside FreeSWITCH in production: localhost)")
	listen := flag.String("listen", "127.0.0.1:8099", "the device WebSocket and the device page")
	flag.Parse()
	sip.SIPDebug = os.Getenv("SIP_DEBUG") != ""
	log := slog.New(slog.NewTextHandler(os.Stderr, &slog.HandlerOptions{Level: slog.LevelInfo}))

	pw, err := password(*ext)
	if err != nil {
		log.Error("password", "err", err)
		os.Exit(1)
	}
	// Staging's wss.pem is FreeSWITCH's self-signed install certificate. Spike only: production verifies.
	ua, _ := sipgo.NewUA(sipgo.WithUserAgent("PhotonVox-gateway-spike"), sipgo.WithUserAgenTLSConfig(&tls.Config{InsecureSkipVerify: true}))
	srv, _ := sipgo.NewServer(ua)
	cli, _ := sipgo.NewClient(ua, sipgo.WithClientHostname("gw.invalid"))
	contact := sip.ContactHeader{Address: sip.Uri{Scheme: "sip", User: "gw-" + *ext, Host: "gw.invalid", UriParams: sip.NewParams()}}
	contact.Address.UriParams.Add("transport", "ws")
	g := &gateway{log: log, ext: *ext, domain: *domain, fsAddr: *fsAddr, password: pw, cli: cli, contact: contact,
		inbound: sipgo.NewDialogServerCache(cli, contact), outbound: sipgo.NewDialogClientCache(cli, contact),
		answers: map[string]chan string{}, byes: map[string]func(){}}

	srv.OnInvite(g.onInvite)
	srv.OnAck(func(req *sip.Request, tx sip.ServerTransaction) { _ = g.inbound.ReadAck(req, tx) })
	srv.OnBye(func(req *sip.Request, tx sip.ServerTransaction) {
		if err := g.inbound.ReadBye(req, tx); err != nil {
			if err := g.outbound.ReadBye(req, tx); err != nil {
				log.Warn("bye for no dialog", "err", err)
				return
			}
		}
		g.send(msg{Type: "bye", ID: req.CallID().Value()})
		log.Info("bye from FreeSWITCH", "call", req.CallID().Value())
	})
	srv.OnOptions(func(req *sip.Request, tx sip.ServerTransaction) {
		_ = tx.Respond(sip.NewResponseFromRequest(req, 200, "OK", nil))
	})

	ctx := context.Background()
	go g.registerLoop(ctx)

	http.HandleFunc("/device", g.serveDevice)
	http.HandleFunc("/", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "text/html")
		fmt.Fprint(w, "<!doctype html><title>device</title>")
	})
	log.Info("device socket", "listen", *listen)
	if err := http.ListenAndServe(*listen, nil); err != nil {
		log.Error("listen", "err", err)
	}
}

func password(ext string) (string, error) {
	home, _ := os.UserHomeDir()
	f, err := os.Open(filepath.Join(home, ".config/photonvox/spike-webrtc.env"))
	if err != nil {
		return "", err
	}
	defer f.Close()
	s := bufio.NewScanner(f)
	for s.Scan() {
		if k, v, ok := strings.Cut(s.Text(), "="); ok && k == "SPIKE_"+ext+"_PASSWORD" {
			return v, nil
		}
	}
	return "", fmt.Errorf("no password for %s", ext)
}

func (g *gateway) fsRequest(method sip.RequestMethod, ruri sip.Uri) *sip.Request {
	req := sip.NewRequest(method, ruri)
	req.SetTransport("WSS")
	req.SetDestination(g.fsAddr)
	return req
}

// registerLoop keeps the device's registration alive at FreeSWITCH: in production the gateway does this for every enrolled device, so
// the phone holds no connection in the background (ARCHITECTURE §18a).
func (g *gateway) registerLoop(ctx context.Context) {
	for {
		t0 := time.Now()
		ruri := sip.Uri{Scheme: "sip", Host: g.domain}
		req := g.fsRequest(sip.REGISTER, ruri)
		req.AppendHeader(&sip.ToHeader{Address: sip.Uri{Scheme: "sip", User: g.ext, Host: g.domain}})
		req.AppendHeader(&sip.FromHeader{Address: sip.Uri{Scheme: "sip", User: g.ext, Host: g.domain}, Params: tag()})
		req.AppendHeader(&g.contact)
		req.AppendHeader(sip.NewHeader("Expires", "600"))
		res, err := g.cli.Do(ctx, req, sipgo.ClientRequestRegisterBuild)
		if err == nil && (res.StatusCode == 401 || res.StatusCode == 407) {
			res, err = g.cli.DoDigestAuth(ctx, req, res, sipgo.DigestAuth{Username: g.ext, Password: g.password})
		}
		switch {
		case err != nil:
			g.log.Error("register", "err", err)
		case res.StatusCode != 200:
			g.log.Error("register", "status", res.StatusCode)
		default:
			g.log.Info("registered", "ext", g.ext, "ms", time.Since(t0).Milliseconds())
		}
		select {
		case <-ctx.Done():
			return
		case <-time.After(300 * time.Second):
		}
	}
}

// onInvite is an incoming call for the device: 180 at once (the caller hears ringing, the desk phone rings in parallel), the offer to the
// device, then whichever comes first: the device's answer (200 OK), a CANCEL (the caller gave up, or the desk phone answered), or no answer.
func (g *gateway) onInvite(req *sip.Request, tx sip.ServerTransaction) {
	t0 := time.Now()
	id := req.CallID().Value()
	dlg, err := g.inbound.ReadInvite(req, tx)
	if err != nil {
		g.log.Error("read invite", "err", err)
		return
	}
	g.pin(dlg.InviteRequest.Contact())
	_ = dlg.Respond(180, "Ringing", nil)
	g.log.Info("invite", "call", id, "from", req.From().Address.User, "webrtc_offer", strings.Contains(string(req.Body()), "UDP/TLS/RTP/SAVPF"))
	answer := make(chan string, 1)
	g.mu.Lock()
	g.answers[id] = answer
	dev := g.device
	g.mu.Unlock()
	defer func() { g.mu.Lock(); delete(g.answers, id); g.mu.Unlock() }()
	if dev == nil {
		_ = dlg.Respond(480, "Device not connected", nil) // production: push the device and hold the call (decision 22)
		return
	}
	g.send(msg{Type: "offer", ID: id, From: req.From().Address.User, SDP: string(req.Body()), At: time.Now().UnixMilli()})

	select {
	case sdp := <-answer:
		if err := dlg.RespondSDP([]byte(sdp)); err != nil {
			g.log.Error("200 OK", "err", err)
			return
		}
		g.log.Info("answered by the device", "call", id, "ms_since_invite", time.Since(t0).Milliseconds())
		g.mu.Lock()
		g.byes[id] = func() { g.log.Info("bye from the device", "call", id, "err", dlg.Bye(context.Background())) }
		g.mu.Unlock()
	case <-tx.Done():
		g.log.Info("cancelled before the device answered (caller hung up or another registration answered)", "call", id, "ms_since_invite", time.Since(t0).Milliseconds())
		g.send(msg{Type: "cancel", ID: id})
	case <-time.After(60 * time.Second):
		_ = dlg.Respond(408, "No answer", nil)
		g.send(msg{Type: "cancel", ID: id})
	}
}

// call places the device's outgoing call: the device's offer goes to FreeSWITCH as the extension, authenticated by the gateway.
func (g *gateway) call(m msg) {
	ctx := context.Background()
	t0 := time.Now()
	to := sip.Uri{Scheme: "sip", User: m.To, Host: g.domain}
	req := g.fsRequest(sip.INVITE, to)
	req.AppendHeader(&sip.FromHeader{Address: sip.Uri{Scheme: "sip", User: g.ext, Host: g.domain}, Params: tag()})
	req.AppendHeader(&sip.ToHeader{Address: to})
	req.AppendHeader(sip.NewHeader("Content-Type", "application/sdp"))
	req.SetBody([]byte(m.SDP))
	dlg, err := g.outbound.WriteInvite(ctx, req)
	if err != nil {
		g.log.Error("invite", "err", err)
		g.send(msg{Type: "bye", ID: m.ID})
		return
	}
	id := req.CallID().Value()
	wctx, cancel := context.WithTimeout(ctx, 30*time.Second)
	defer cancel()
	err = dlg.WaitAnswer(wctx, sipgo.AnswerOptions{Username: g.ext, Password: g.password, OnResponse: func(res *sip.Response) error {
		if res.IsSuccess() {
			g.pin(res.Contact())
		}
		return nil
	}})
	g.log.Info("wait answer done", "err", err, "ms", time.Since(t0).Milliseconds())
	if err != nil {
		g.log.Error("no answer", "err", err)
		g.send(msg{Type: "bye", ID: m.ID})
		return
	}
	_ = dlg.Ack(ctx)
	g.log.Info("outgoing call answered", "to", m.To, "ms", time.Since(t0).Milliseconds())
	g.mu.Lock()
	g.byes[id] = func() { g.log.Info("bye from the device", "call", id, "err", dlg.Bye(context.Background())) }
	g.mu.Unlock()
	g.send(msg{Type: "answered", ID: id, SDP: string(dlg.InviteResponse.Body())})
}

func (g *gateway) serveDevice(w http.ResponseWriter, r *http.Request) {
	c, err := websocket.Accept(w, r, &websocket.AcceptOptions{InsecureSkipVerify: true}) // spike: the device page is on this origin
	if err != nil {
		return
	}
	g.mu.Lock()
	g.device = c
	g.mu.Unlock()
	g.log.Info("device connected") // production: device-key signed connect (decision 26)
	defer func() { g.mu.Lock(); g.device = nil; g.mu.Unlock(); g.log.Info("device gone") }()
	for {
		_, b, err := c.Read(r.Context())
		if err != nil {
			return
		}
		var m msg
		if json.Unmarshal(b, &m) != nil {
			continue
		}
		switch m.Type {
		case "answer":
			g.mu.Lock()
			ch := g.answers[m.ID]
			g.mu.Unlock()
			if ch != nil {
				ch <- m.SDP
			}
		case "call":
			go g.call(m)
		case "bye":
			g.log.Info("device hangs up", "call", m.ID)
			g.mu.Lock()
			bye := g.byes[m.ID]
			delete(g.byes, m.ID)
			g.mu.Unlock()
			if bye != nil {
				bye()
			}
		}
	}
}

func (g *gateway) send(m msg) {
	g.mu.Lock()
	c := g.device
	g.mu.Unlock()
	if c == nil {
		return
	}
	b, _ := json.Marshal(m)
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	if err := c.Write(ctx, websocket.MessageText, b); err != nil && !errors.Is(err, context.Canceled) {
		g.log.Warn("device write", "err", err)
	}
}

func tag() sip.HeaderParams {
	p := sip.NewParams()
	p.Add("tag", sip.GenerateTagN(10))
	return p
}

// pin points FreeSWITCH's Contact back down the gateway's own WSS connection. FreeSWITCH advertises its UDP address in the Contact of a
// call it receives or sends over WebSocket (sip:...@10.10.0.60:5060;transport=udp); a browser client ignores that and sends everything on its
// one socket, and so must the gateway: ACK, BYE and every other in-dialog request go to FreeSWITCH over WSS.
func (g *gateway) pin(c *sip.ContactHeader) {
	if c == nil {
		return
	}
	host, port, _ := strings.Cut(g.fsAddr, ":")
	c.Address.Host = host
	fmt.Sscan(port, &c.Address.Port)
	c.Address.UriParams = sip.NewParams()
	c.Address.UriParams.Add("transport", "wss")
}
