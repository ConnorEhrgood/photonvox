// Package fakedevice is an app device that speaks contract/calling/v1 to vox-gateway, for the gateway's tests, vox-gateway-testbed's
// checks and L2's swarm of 200 devices (docs/A1-PLAN.md §10.10, §14 L2 #16). It is test code: vox-gateway never imports it.
//
// It proves its key as an app does (P1363 over the connect string, with the host of the URL it dials), acks every message the gateway
// sends that is acked (a reoffer with an answer SDP), records every frame it receives (for the canary sweep), and hands the rest to the
// test in order.
package fakedevice

import (
	"context"
	"crypto/ecdsa"
	"crypto/rand"
	"crypto/sha256"
	"encoding/base64"
	"errors"
	"fmt"
	"net"
	"net/http"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"time"

	"github.com/coder/websocket"

	"github.com/ConnorEhrgood/photonvox/gateway/internal/devauth"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/protocol"
)

// SDP is the fake device's SDP (an offer in call and reoffer, an answer in answer), with its own canaries for the log sweep. It has the
// form a real app's has, so it passes the gateway's check (package sdp), which hands the canaries on to fakefs.
func SDP(direction string) string {
	if direction == "" {
		direction = "sendrecv"
	}
	return "v=0\r\no=- 4611731400430051336 2 IN IP4 127.0.0.1\r\ns=-\r\nt=0 0\r\nm=audio 9 UDP/TLS/RTP/SAVPF 111\r\nc=IN IP4 0.0.0.0\r\n" +
		"a=rtpmap:111 opus/48000/2\r\na=fingerprint:sha-256 " + FingerprintCanary + "\r\na=setup:actpass\r\na=ice-ufrag:devufrag\r\n" +
		"a=ice-pwd:" + IcePwdCanary + "\r\na=candidate:" + CandidateCanary + " 1 udp 2122260223 192.168.1.20 50000 typ host\r\na=" +
		direction + "\r\n"
}

// AnswerSDP is the fake device's answer to an offer. As every browser's, it repeats the transport the offer names (RFC 8829, 5.3.1).
func AnswerSDP(offer, direction string) string {
	answer := strings.Replace(SDP(direction), "a=setup:actpass", "a=setup:active", 1)
	if _, m, ok := strings.Cut(offer, "\r\nm=audio "); ok {
		if f := strings.Fields(m); len(f) > 1 {
			answer = strings.Replace(answer, "UDP/TLS/RTP/SAVPF", f[1], 1)
		}
	}
	return answer
}

// The fake device's SDP canaries.
const (
	FingerprintCanary = "DE:F1:CE:CA:FA:12:00:11:22:33:44:55:66:77:88:99:AA:BB:CC:DD:EE:FF:00:11:22:33:44:55:66:77:88:99"
	CandidateCanary   = "devicecandidatecanary"
	IcePwdCanary      = "deviceicepwdcanary000000"
)

// Options is how a device connects.
type Options struct {
	URL        string // wss://host:port/v1/device (ws:// on an httptest server)
	Host       string // the connect string's host; default: the URL's (devauth.Host)
	DeviceID   string
	Key        *ecdsa.PrivateKey
	Platform   string // default browser
	Resume     []string
	HTTPClient *http.Client // a TLS client that trusts the gateway's certificate
	LocalAddr  string       // the address to dial from (a swarm spreads over 127.0.1.x: the gateway allows 20 sockets per address)
	Header     http.Header
	// Reoffer answers the gateway's reoffer{remote}; default: the fake SDP, the direction mirrored. ok false acks an error.
	Reoffer func(protocol.Reoffer) (sdp string, ok bool)
}

// Device is one connected (or refused) device.
type Device struct {
	o     Options
	conn  *websocket.Conn
	Hello protocol.Hello
	Ready protocol.Ready

	seq     atomic.Int64
	mu      sync.Mutex
	pending map[string]chan protocol.Ack
	frames  []string
	sent    []protocol.Message // the requests Request sent, in order
	inbox   chan protocol.Message
	done    chan struct{}
	code    websocket.StatusCode
}

// RefusedError is a connect the gateway refused with a close code.
type RefusedError struct{ Code websocket.StatusCode }

func (e *RefusedError) Error() string {
	return fmt.Sprintf("fakedevice: the connect was refused with %d", e.Code)
}

// Connect dials, proves the key and waits for ready. A refusal is a *RefusedError with its close code (4401, 4410, 4429...).
func Connect(ctx context.Context, o Options) (*Device, error) {
	d, err := Dial(ctx, o)
	if err != nil {
		return nil, err
	}
	host := o.Host
	if host == "" {
		if host, err = devauth.Host(o.URL); err != nil {
			d.Close()
			return nil, err
		}
	}
	platform := o.Platform
	if platform == "" {
		platform = "browser"
	}
	a, err := d.Request(ctx, protocol.Connect{DeviceID: o.DeviceID, Sig: Sign(o.Key, o.DeviceID, d.Hello.Nonce, host), Platform: platform,
		AppVersion: "0.1.0", Resume: o.Resume})
	if err != nil {
		code, cerr := d.Closed(ctx)
		if cerr == nil {
			return nil, &RefusedError{Code: code}
		}
		d.Close()
		return nil, err
	}
	ready, ok := a.Result.(protocol.Ready)
	if !a.OK || !ok {
		d.Close()
		return nil, fmt.Errorf("fakedevice: connect acked %+v", a)
	}
	d.Ready = ready
	return d, nil
}

// Dial opens a socket and reads hello, without connecting.
func Dial(ctx context.Context, o Options) (*Device, error) {
	dctx, cancel := context.WithTimeout(ctx, 5*time.Second)
	defer cancel()
	client := o.HTTPClient
	if o.LocalAddr != "" {
		dialer := &net.Dialer{LocalAddr: &net.TCPAddr{IP: net.ParseIP(o.LocalAddr)}}
		tr := &http.Transport{DialContext: dialer.DialContext}
		if o.HTTPClient != nil {
			if base, ok := o.HTTPClient.Transport.(*http.Transport); ok {
				tr.TLSClientConfig = base.TLSClientConfig
			}
		}
		client = &http.Client{Transport: tr}
	}
	conn, _, err := websocket.Dial(dctx, o.URL, &websocket.DialOptions{Subprotocols: []string{protocol.Subprotocol}, HTTPClient: client,
		HTTPHeader: o.Header})
	if err != nil {
		return nil, err
	}
	conn.SetReadLimit(1 << 20)
	d := &Device{o: o, conn: conn, pending: map[string]chan protocol.Ack{}, inbox: make(chan protocol.Message, 1024), done: make(chan struct{})}
	first := make(chan protocol.Message, 1)
	go d.read(first)
	select {
	case m := <-first:
		hello, ok := m.Body.(protocol.Hello)
		if !ok {
			d.Close()
			return nil, fmt.Errorf("fakedevice: the first frame is %s", m.Type)
		}
		d.Hello = hello
		return d, nil
	case <-d.done:
		return nil, &RefusedError{Code: d.code}
	case <-dctx.Done():
		d.Close()
		return nil, dctx.Err()
	}
}

// Sign is the connect proof: ECDSA P-256 over the connect string, P1363 r‖s (each padded to 32 bytes), base64url.
func Sign(key *ecdsa.PrivateKey, deviceID, nonce, host string) string {
	digest := sha256.Sum256(devauth.ConnectString(deviceID, nonce, host))
	r, s, err := ecdsa.Sign(rand.Reader, key, digest[:])
	if err != nil {
		panic(err)
	}
	return base64.RawURLEncoding.EncodeToString(append(r.FillBytes(make([]byte, 32)), s.FillBytes(make([]byte, 32))...))
}

func (d *Device) read(first chan protocol.Message) {
	defer close(d.done)
	for {
		_, frame, err := d.conn.Read(context.Background())
		if err != nil {
			d.mu.Lock()
			d.code = websocket.CloseStatus(err)
			for _, ch := range d.pending {
				close(ch)
			}
			d.pending = map[string]chan protocol.Ack{}
			d.mu.Unlock()
			return
		}
		d.mu.Lock()
		d.frames = append(d.frames, string(frame))
		d.mu.Unlock()
		m, err := protocol.Decode(frame, protocol.ToDevice)
		if err != nil {
			d.conn.Close(protocol.CloseBadMessage, "a frame the device refuses")
			return
		}
		if first != nil {
			first <- m
			first = nil
			continue
		}
		if a, ok := m.Body.(protocol.Ack); ok {
			d.mu.Lock()
			ch := d.pending[a.Ack]
			delete(d.pending, a.Ack)
			d.mu.Unlock()
			if ch != nil {
				ch <- a
			}
			continue
		}
		switch b := m.Body.(type) {
		case protocol.SignedOut, protocol.GoingAway, protocol.Hello:
		case protocol.Reoffer:
			answer := d.o.Reoffer
			if answer == nil {
				answer = Mirror
			}
			if sdp, ok := answer(b); ok {
				d.ack(m.ID, protocol.SDPResult{SDP: sdp}, nil)
			} else {
				d.ack(m.ID, nil, &protocol.Error{Code: protocol.ErrNotAllowed, Detail: "The device refused the offer."})
			}
		default:
			d.ack(m.ID, protocol.Empty{}, nil)
		}
		select {
		case d.inbox <- m:
		default: // a test that stopped reading
		}
	}
}

// Mirror answers an offer with the fake SDP, its direction mirrored (sendonly → recvonly).
func Mirror(r protocol.Reoffer) (string, bool) {
	dir := "sendrecv"
	for _, l := range []struct{ in, out string }{{"a=sendonly", "recvonly"}, {"a=recvonly", "sendonly"}, {"a=inactive", "inactive"}} {
		if strings.Contains(r.SDP, l.in) {
			dir = l.out
		}
	}
	return SDP(dir), true
}

func (d *Device) ack(id string, result protocol.AckResult, perr *protocol.Error) {
	a := protocol.Ack{Ack: id, OK: perr == nil, Result: result, Error: perr}
	if perr != nil {
		a.Result = nil
	}
	d.write(d.nextID(), a)
}

func (d *Device) nextID() string { return "d-" + strconv.FormatInt(d.seq.Add(1), 10) }

func (d *Device) write(id string, body protocol.Body) error {
	frame, err := protocol.Encode(protocol.Message{ID: id, TS: protocol.Timestamp(time.Now()), Body: body}, protocol.ToGateway)
	if err != nil {
		return err
	}
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	return d.conn.Write(ctx, websocket.MessageText, frame)
}

// ErrClosed: the socket closed before the ack came.
var ErrClosed = errors.New("fakedevice: the socket closed")

// Request sends a message and waits for its ack.
func (d *Device) Request(ctx context.Context, body protocol.Body) (protocol.Ack, error) {
	id := d.nextID()
	ch := make(chan protocol.Ack, 1)
	d.mu.Lock()
	d.pending[id] = ch
	d.sent = append(d.sent, protocol.Message{ID: id, Type: body.MessageType(), Body: body})
	d.mu.Unlock()
	if err := d.write(id, body); err != nil {
		return protocol.Ack{}, err
	}
	ctx, cancel := context.WithTimeout(ctx, 12*time.Second)
	defer cancel()
	select {
	case a, ok := <-ch:
		if !ok {
			return protocol.Ack{}, ErrClosed
		}
		return a, nil
	case <-ctx.Done():
		return protocol.Ack{}, ctx.Err()
	}
}

// Sent is every request Request sent, in order (a test matches the gateway's acks to them by id).
func (d *Device) Sent() []protocol.Message {
	d.mu.Lock()
	defer d.mu.Unlock()
	return append([]protocol.Message(nil), d.sent...)
}

// Raw writes a frame as it is (a test of what the gateway refuses).
func (d *Device) Raw(frame []byte) error {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	return d.conn.Write(ctx, websocket.MessageText, frame)
}

// Next is the next message of type typ the gateway sent (skipping others), or an error when ctx ends or the socket closes first.
func (d *Device) Next(ctx context.Context, typ string) (protocol.Message, error) {
	ctx, cancel := context.WithTimeout(ctx, 10*time.Second)
	defer cancel()
	for {
		select {
		case m := <-d.inbox:
			if m.Type == typ {
				return m, nil
			}
		case <-ctx.Done():
			return protocol.Message{}, fmt.Errorf("fakedevice: no %s: %w", typ, ctx.Err())
		case <-d.done:
			select {
			case m := <-d.inbox:
				if m.Type == typ {
					return m, nil
				}
				continue
			default:
			}
			return protocol.Message{}, fmt.Errorf("fakedevice: no %s: %w", typ, ErrClosed)
		}
	}
}

// Frames is every frame the device received, as text.
func (d *Device) Frames() []string {
	d.mu.Lock()
	defer d.mu.Unlock()
	return append([]string(nil), d.frames...)
}

// Closed waits for the socket to close and gives its close code.
func (d *Device) Closed(ctx context.Context) (websocket.StatusCode, error) {
	ctx, cancel := context.WithTimeout(ctx, 10*time.Second)
	defer cancel()
	select {
	case <-d.done:
		d.mu.Lock()
		defer d.mu.Unlock()
		return d.code, nil
	case <-ctx.Done():
		return 0, ctx.Err()
	}
}

// Close closes the socket (the device goes away).
func (d *Device) Close() {
	d.conn.Close(websocket.StatusNormalClosure, "")
}

// Drop closes the socket without a handshake (the device's network went away).
func (d *Device) Drop() { d.conn.CloseNow() }
