package main

import (
	"bufio"
	"bytes"
	"context"
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/sha256"
	"crypto/tls"
	"crypto/x509"
	"crypto/x509/pkix"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"encoding/pem"
	"errors"
	"fmt"
	"io"
	"log/slog"
	"math/big"
	"net"
	"net/http"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/coder/websocket"

	"github.com/ConnorEhrgood/photonvox/gateway/internal/admin"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/config"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/devauth"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/logx"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/protocol"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/registry"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/session"
)

const (
	instance = "3f6b2c1e-8a94-4d57-b0e3-6c2d9f1a7e48"
	secret   = "TESTONLY gateway secret for the main tests, protects nothing"
	turnSec  = "TESTONLY turn secret for the main tests, protects nothing"
	agentSec = "TESTONLY-agent-secret-for-the-main-tests-0001"
)

// gateway is a configuration on loopback with its credentials and a certificate for 127.0.0.1.
type gateway struct {
	env    []string
	creds  string
	state  string
	run    string
	pool   *x509.CertPool
	public net.Listener
	admin  net.Listener
}

func newGateway(t *testing.T) *gateway {
	t.Helper()
	g := &gateway{creds: t.TempDir(), state: t.TempDir(), run: t.TempDir()}
	key, _ := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	tmpl := &x509.Certificate{SerialNumber: big.NewInt(7), Subject: pkix.Name{CommonName: "127.0.0.1"}, IPAddresses: []net.IP{net.IPv4(127, 0, 0, 1)},
		NotBefore: time.Now().Add(-time.Hour), NotAfter: time.Now().Add(90 * 24 * time.Hour)}
	der, _ := x509.CreateCertificate(rand.Reader, tmpl, tmpl, &key.PublicKey, key)
	kder, _ := x509.MarshalPKCS8PrivateKey(key)
	os.WriteFile(filepath.Join(g.creds, "tls.crt"), pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: der}), 0o600)
	os.WriteFile(filepath.Join(g.creds, "tls.key"), pem.EncodeToMemory(&pem.Block{Type: "PRIVATE KEY", Bytes: kder}), 0o600)
	for name, v := range map[string]string{"secret": secret, "turn-secret": turnSec, "agent-secret": agentSec} {
		os.WriteFile(filepath.Join(g.creds, name), []byte(v+"\n"), 0o600)
	}
	leaf, _ := x509.ParseCertificate(der)
	g.pool = x509.NewCertPool()
	g.pool.AddCert(leaf)
	g.public, _ = net.Listen("tcp", "127.0.0.1:0")
	g.admin, _ = net.Listen("tcp", "127.0.0.1:0")
	g.env = []string{
		"VOX_GATEWAY_INSTANCE_ID=" + instance, "VOX_GATEWAY_PUBLIC_LISTEN=" + g.public.Addr().String(),
		"VOX_GATEWAY_PUBLIC_NAMES=" + g.public.Addr().String(), "VOX_GATEWAY_ADMIN_LISTEN=" + g.admin.Addr().String(),
		"VOX_GATEWAY_AGENT_URL=http://127.0.0.1:8780", "VOX_GATEWAY_TURN_URLS=turn:127.0.0.1:3478", "VOX_GATEWAY_STUN_URLS=stun:127.0.0.1:3478",
		"VOX_GATEWAY_DRAIN_MAX=2s", "STATE_DIRECTORY=" + g.state, "RUNTIME_DIRECTORY=" + g.run, "CREDENTIALS_DIRECTORY=" + g.creds,
	}
	return g
}

func TestRun(t *testing.T) {
	g := newGateway(t)
	g.public.Close()
	g.admin.Close()
	cases := []struct {
		name   string
		args   []string
		env    []string
		code   int
		stdout string
		stderr string
	}{
		{"-version", []string{"-version"}, nil, 0, "vox-gateway " + config.Version + "\n", ""},
		{"unknown flag", []string{"-nope"}, nil, 2, "", "flag provided but not defined: -nope"},
		{"extra argument", []string{"serve"}, nil, 2, "", `unexpected argument "serve"`},
		{"no configuration", nil, nil, 2, "", "VOX_GATEWAY_INSTANCE_ID is required"},
		{"-check", []string{"-check"}, g.env, 0, "the configuration is good", ""},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			var out, errOut bytes.Buffer
			if code := run(context.Background(), c.args, c.env, &out, &errOut); code != c.code {
				t.Fatalf("exit code %d, want %d (stderr %q)", code, c.code, errOut.String())
			}
			if !strings.Contains(out.String(), c.stdout) || (c.stdout == "" && out.Len() > 0) {
				t.Fatalf("stdout %q, want %q", out.String(), c.stdout)
			}
			if !strings.Contains(errOut.String(), c.stderr) {
				t.Fatalf("stderr %q does not contain %q", errOut.String(), c.stderr)
			}
			if strings.Contains(out.String()+errOut.String(), secret) {
				t.Fatal("a secret was printed")
			}
		})
	}
}

func TestRunRefusesACertificateThatDoesNotLoad(t *testing.T) {
	g := newGateway(t)
	os.WriteFile(filepath.Join(g.creds, "tls.key"), []byte("garbage"), 0o600)
	var out, errOut bytes.Buffer
	if code := run(context.Background(), []string{"-check"}, g.env, &out, &errOut); code != 2 || !strings.Contains(errOut.String(), "TLS") {
		t.Fatalf("%d %q", code, errOut.String())
	}
}

func TestRunWhenItCannotListen(t *testing.T) {
	g := newGateway(t) // its listeners hold both ports
	var out, errOut bytes.Buffer
	if code := run(context.Background(), nil, g.env, &out, &errOut); code != 1 || !strings.Contains(out.String(), "cannot listen for the admin API") {
		t.Fatalf("%d %q", code, out.String())
	}
	g.admin.Close()
	out.Reset()
	if code := run(context.Background(), nil, g.env, &out, &errOut); code != 1 || !strings.Contains(out.String(), "cannot listen for devices") {
		t.Fatalf("%d %q", code, out.String())
	}
}

// waitFor waits up to 5 s for the log to hold want.
func waitFor(t *testing.T, logs *syncBuffer, want string) {
	t.Helper()
	deadline := time.Now().Add(5 * time.Second)
	for !strings.Contains(logs.String(), want) {
		if time.Now().After(deadline) {
			t.Fatalf("the log never held %s", want)
		}
		time.Sleep(10 * time.Millisecond)
	}
}

type syncBuffer struct {
	mu  sync.Mutex
	buf bytes.Buffer
}

func (b *syncBuffer) Write(p []byte) (int, error) {
	b.mu.Lock()
	defer b.mu.Unlock()
	return b.buf.Write(p)
}
func (b *syncBuffer) String() string { b.mu.Lock(); defer b.mu.Unlock(); return b.buf.String() }

// TestServeEndToEnd: vox-api pushes a registry through the admin API, a device connects over TLS and is told its line, the status and
// heartbeat answer, a sign-out push reaches the open session, and SIGTERM drains and stops.
func TestServeEndToEnd(t *testing.T) {
	g := newGateway(t)
	heartbeatEvery, certEvery, pruneEvery = 20*time.Millisecond, 20*time.Millisecond, 20*time.Millisecond
	cfg, err := config.Load(g.env)
	if err != nil {
		t.Fatal(err)
	}
	cert, _ := config.LoadCertificate(cfg.TLSCert, cfg.TLSKey)
	logs := &syncBuffer{}
	ctx, stop := context.WithCancel(context.Background())
	done := make(chan error, 1)
	go func() { done <- serve(ctx, cfg, cert, logx.New(logs, slog.LevelDebug), g.admin, g.public) }()
	adminURL := "http://" + g.admin.Addr().String()

	call := func(method, path string, body []byte) (int, map[string]any) {
		t.Helper()
		req, _ := http.NewRequest(method, adminURL+path, bytes.NewReader(body))
		n := make([]byte, 12)
		rand.Read(n)
		req.Header.Set(admin.SignatureHeader, admin.Sign(secret, method, path, body, time.Now().Unix(), hex.EncodeToString(n)))
		resp, err := http.DefaultClient.Do(req)
		if err != nil {
			t.Fatal(err)
		}
		defer resp.Body.Close()
		var out map[string]any
		json.NewDecoder(resp.Body).Decode(&out)
		return resp.StatusCode, out
	}
	// The registry: one device with a key the test holds.
	key, _ := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	spki, _ := x509.MarshalPKIXPublicKey(&key.PublicKey)
	device := "6a9e2f14-3b7c-4d18-a5e0-9c4b2d7f1e36"
	push := func(rev int64, state string) {
		t.Helper()
		dev := map[string]any{"id": device, "user": "u-ada", "platform": "browser", "public_key": base64.RawURLEncoding.EncodeToString(spki), "state": state}
		lines := []any{}
		if state == "active" {
			dev["wake"] = "none"
			lines = append(lines, map[string]any{"user": "u-ada", "extension": "201", "name": "Ada Park", "ring": "everywhere",
				"credential": "TESTONLYcanaryPassword0042"})
		} else {
			dev["until"] = "2099-01-01T00:00:00.000Z"
		}
		snap, _ := json.Marshal(map[string]any{"schema": registry.Schema, "instance_id": instance, "phone_system_id": instance,
			"tenant_id": instance, "domain": "a1.vox.test", "revision": rev, "issued_at": "2026-12-15T14:03:11.402Z", "status": "active",
			"lines": lines, "devices": []any{dev}})
		sealed, _ := registry.Seal(secret, instance, "a1.vox.test", rev, snap, rand.Reader)
		body, _ := json.Marshal(map[string]any{"instance_id": instance, "revision": rev, "sealed": sealed})
		if code, out := call("PUT", "/v1/registry/a1.vox.test", body); code != 200 {
			t.Fatalf("push: %d %v", code, out)
		}
	}
	push(1, "active")

	// A device connects over TLS, with the certificate's pool, and signs for the public name.
	dial := func() *websocket.Conn {
		t.Helper()
		client := &http.Client{Transport: &http.Transport{TLSClientConfig: &tls.Config{RootCAs: g.pool}}}
		dctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
		defer cancel()
		conn, _, err := websocket.Dial(dctx, "wss://"+g.public.Addr().String()+"/v1/device",
			&websocket.DialOptions{Subprotocols: []string{protocol.Subprotocol}, HTTPClient: client})
		if err != nil {
			t.Fatal(err)
		}
		return conn
	}
	read := func(conn *websocket.Conn) protocol.Message {
		t.Helper()
		rctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
		defer cancel()
		_, frame, err := conn.Read(rctx)
		if err != nil {
			t.Fatalf("read: %v", err)
		}
		if strings.Contains(string(frame), "TESTONLYcanaryPassword0042") {
			t.Fatal("a frame holds the SIP password")
		}
		m, err := protocol.Decode(frame, protocol.ToDevice)
		if err != nil {
			t.Fatal(err)
		}
		return m
	}
	connect := func(conn *websocket.Conn) protocol.Message {
		t.Helper()
		hello := read(conn).Body.(protocol.Hello)
		digest := sha256.Sum256(devauth.ConnectString(device, hello.Nonce, g.public.Addr().String()))
		r, s, _ := ecdsa.Sign(rand.Reader, key, digest[:])
		sig := base64.RawURLEncoding.EncodeToString(append(r.FillBytes(make([]byte, 32)), s.FillBytes(make([]byte, 32))...))
		frame, _ := protocol.Encode(protocol.Message{ID: "m-1", TS: protocol.Timestamp(time.Now()),
			Body: protocol.Connect{DeviceID: device, Sig: sig, Platform: "browser", AppVersion: "0.1.0"}}, protocol.ToGateway)
		conn.Write(context.Background(), websocket.MessageText, frame)
		return read(conn)
	}
	conn := dial()
	ready := connect(conn).Body.(protocol.Ack).Result.(protocol.Ready)
	if ready.Line.Extension != "201" || ready.Line.Reason != "engine_unavailable" || len(ready.ICE.Servers) != 2 {
		t.Fatalf("ready %+v", ready)
	}
	// Presence is announced (P11) and reaches internal/presence: no vox-agent answers here, so the watch is refused with a retry.
	if !slices.Contains(ready.Features, protocol.FeaturePresence) || !slices.Equal(ready.Features, Features()) {
		t.Fatalf("features %v", ready.Features)
	}
	watch, _ := protocol.Encode(protocol.Message{ID: "m-2", TS: protocol.Timestamp(time.Now()), Body: protocol.PresenceWatch{}}, protocol.ToGateway)
	conn.Write(context.Background(), websocket.MessageText, watch)
	if a := read(conn).Body.(protocol.Ack); a.OK || a.Error.Code != protocol.ErrEngineUnavailable || a.Error.RetryAfterMS != 2000 {
		t.Fatalf("presence_watch %+v", a)
	}

	// The device port speaks HTTP/1.1 only: a client that offers HTTP/2 first still gets HTTP/1.1.
	h2 := &http.Client{Transport: &http.Transport{TLSClientConfig: &tls.Config{RootCAs: g.pool}, ForceAttemptHTTP2: true}}
	if resp, err := h2.Get("https://" + g.public.Addr().String() + "/v1/device"); err != nil || resp.ProtoMajor != 1 {
		t.Fatalf("%v %v", err, resp)
	}

	code, st := call("GET", "/v1/status", nil)
	if code != 200 || st["sessions"] != float64(1) || st["registry"].(map[string]any)["devices"] != float64(1) ||
		st["turn"].(map[string]any)["issued_5m"] != float64(1) || st["registry"].(map[string]any)["stale"] != false ||
		fmt.Sprint(st["presence"]) != "map[last_poll_ok:<nil> watchers:0]" {
		t.Fatalf("status %d %v", code, st)
	}
	if code, seen := call("GET", "/v1/devices/seen", nil); code != 200 || seen[device] == nil {
		t.Fatalf("seen %v", seen)
	}
	if code, no := call("GET", "/v1/devices/unwakeable", nil); code != 200 || fmt.Sprint(no["devices"]) != "[]" {
		t.Fatalf("unwakeable %v", no)
	}
	deadline := time.Now().Add(5 * time.Second)
	for {
		b, _ := os.ReadFile(filepath.Join(g.run, "status.json"))
		var hb map[string]any
		if json.Unmarshal(b, &hb) == nil && hb["sessions"] == float64(1) {
			break
		}
		if time.Now().After(deadline) {
			t.Fatalf("heartbeat %s", b)
		}
		time.Sleep(10 * time.Millisecond)
	}

	// A renewed certificate is taken without a restart; a broken one is reported and the old one kept.
	future := time.Now().Add(time.Minute)
	os.Chtimes(filepath.Join(g.creds, "tls.crt"), future, future)
	waitFor(t, logs, `"event":"tls_reloaded"`)
	os.WriteFile(filepath.Join(g.creds, "tls.key"), []byte("garbage"), 0o600)
	waitFor(t, logs, `"event":"tls_reload_failed"`)
	os.RemoveAll(g.run) // the heartbeat cannot be written: reported
	waitFor(t, logs, `"event":"heartbeat_failed"`)
	os.Mkdir(g.run, 0o700)

	// Signed out in vox-api: the push reaches the open session within the second.
	push(2, "signed_out")
	m := read(conn)
	for m.Type != "signed_out" {
		m = read(conn)
	}
	if _, _, err := conn.Read(context.Background()); websocket.CloseStatus(err) != protocol.CloseSignedOut {
		t.Fatalf("close %v", err)
	}

	// SIGTERM: a connected device gets going_away; the gateway stops cleanly.
	push(3, "active")
	conn = dial()
	connect(conn)
	stop()
	for m := read(conn); m.Type != "going_away"; m = read(conn) {
	}
	if err := <-done; err != nil {
		t.Fatal(err)
	}
	if _, err := http.Get(adminURL + "/healthz"); err == nil {
		t.Fatal("the admin API is still up")
	}
	b, _ := os.ReadFile(filepath.Join(g.run, "status.json"))
	if !strings.Contains(string(b), `"draining":true`) {
		t.Fatalf("the last heartbeat says draining: %s", b)
	}

	// A restart with vox-api away: the registry is served from disk, with no push, and the last contact is remembered.
	g.admin, _ = net.Listen("tcp", g.admin.Addr().String())
	g.public, err = net.Listen("tcp", g.public.Addr().String())
	if err != nil {
		t.Skipf("the public port was not free again: %v", err)
	}
	ctx, stop = context.WithCancel(context.Background())
	go func() { done <- serve(ctx, cfg, cert, logx.New(logs, slog.LevelDebug), g.admin, g.public) }()
	conn = dial()
	// Not registry_stale: the connect comes before any admin request since the restart, so the contact was kept on disk.
	if ready := connect(conn).Body.(protocol.Ack).Result.(protocol.Ready); ready.Line.Extension != "201" || ready.Line.Reason != "engine_unavailable" {
		t.Fatalf("after a restart: %+v", ready)
	}
	stop()
	if err := <-done; err != nil {
		t.Fatal(err)
	}
	out := logs.String()
	for _, want := range []string{`"event":"start"`, `"event":"connected"`, `"event":"signed_out"`, `"event":"drain_start"`, `"event":"stop"`,
		`"service":"vox-gateway"`} {
		if !strings.Contains(out, want) {
			t.Errorf("the log has no %s", want)
		}
	}
	for _, canary := range []string{"TESTONLYcanaryPassword0042", secret, turnSec, agentSec, string(spki[:10])} {
		if strings.Contains(out, canary) {
			t.Errorf("the log holds %q", canary)
		}
	}
}

func TestServeStopsWhenAListenerFails(t *testing.T) {
	g := newGateway(t)
	cfg, _ := config.Load(g.env)
	cert, _ := config.LoadCertificate(cfg.TLSCert, cfg.TLSKey)
	g.admin.Close() // Serve fails at once
	err := serve(context.Background(), cfg, cert, logx.New(io.Discard, slog.LevelInfo), g.admin, g.public)
	if err == nil {
		t.Fatal("no error")
	}
}

func TestServeWithAStateDirectoryItCannotUse(t *testing.T) {
	g := newGateway(t)
	cfg, _ := config.Load(g.env)
	cert, _ := config.LoadCertificate(cfg.TLSCert, cfg.TLSKey)
	f := filepath.Join(t.TempDir(), "file")
	os.WriteFile(f, nil, 0o600)
	cfg.StateDir = f
	if err := serve(context.Background(), cfg, cert, logx.New(io.Discard, slog.LevelInfo), g.admin, g.public); err == nil {
		t.Fatal("served without a registry")
	}
	if _, err := net.Dial("tcp", g.admin.Addr().String()); err == nil {
		t.Fatal("the listeners are closed")
	}
}

// The public port holds no idle connection (P12 security review, 2026-12-12). Its per-address and total caps are the hub's, applied once a
// socket is upgraded; a request that is not an upgrade (a 404, a 400 for a missing subprotocol) never reaches them. With HTTP keep-alive and
// no idle timeout, anyone could open such connections and leave them idle for ever, until the gateway ran out of file descriptors
// (LimitNOFILE) or memory (MemoryMax), and new devices could not connect. Every answer that is not an upgrade closes its connection.
func TestThePublicPortKeepsNoIdleConnection(t *testing.T) {
	g := newGateway(t)
	cfg, err := config.Load(g.env)
	if err != nil {
		t.Fatal(err)
	}
	cert, _ := config.LoadCertificate(cfg.TLSCert, cfg.TLSKey)
	ctx, stop := context.WithCancel(context.Background())
	done := make(chan error, 1)
	go func() { done <- serve(ctx, cfg, cert, logx.New(io.Discard, slog.LevelInfo), g.admin, g.public) }()
	defer func() {
		stop()
		<-done
	}()
	for _, req := range []string{
		"GET /nothing-here HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n",                                                      // 404
		"GET /v1/device HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n",                                                         // 400: no subprotocol
		"GET /v1/device HTTP/1.1\r\nHost: 127.0.0.1\r\nSec-WebSocket-Protocol: " + protocol.Subprotocol + "\r\n\r\n", // no upgrade
	} {
		conn, err := tls.Dial("tcp", g.public.Addr().String(), &tls.Config{RootCAs: g.pool})
		if err != nil {
			t.Fatal(err)
		}
		if _, err := io.WriteString(conn, req); err != nil {
			t.Fatal(err)
		}
		conn.SetReadDeadline(time.Now().Add(5 * time.Second))
		br := bufio.NewReader(conn)
		resp, err := http.ReadResponse(br, nil)
		if err != nil {
			t.Fatalf("%q: %v", req, err)
		}
		io.Copy(io.Discard, resp.Body)
		resp.Body.Close()
		if resp.StatusCode < 400 {
			t.Fatalf("%q: %d", req, resp.StatusCode)
		}
		// The server closes the connection after its answer: the next read ends at once, not at the deadline.
		conn.SetReadDeadline(time.Now().Add(3 * time.Second))
		if _, err := br.ReadByte(); err == nil || errors.Is(err, os.ErrDeadlineExceeded) {
			t.Fatalf("%q: the connection stayed open after a %d (%v)", req, resp.StatusCode, err)
		}
		conn.Close()
	}
}

// The public port holds at most session.PendingPerIP connections from one address that have not upgraded (P12 security review,
// 2026-12-12). Keep-alive off was not enough: every TLS connection could still wait up to ReadHeaderTimeout (10 s) for its handshake and
// request, with no cap on how many, so one address could open thousands of silent connections a second and hold them past MemoryMax or
// LimitNOFILE (the unit would then be killed, and after five kills in 300 s stay stopped). Beyond the cap a connection is closed at once,
// before its handshake; a connection that closes or upgrades gives its place back (an upgraded socket counts under the hub's caps).
func TestThePublicPortCapsConnectionsBeforeTheUpgrade(t *testing.T) {
	g := newGateway(t)
	cfg, err := config.Load(g.env)
	if err != nil {
		t.Fatal(err)
	}
	cert, _ := config.LoadCertificate(cfg.TLSCert, cfg.TLSKey)
	logs := &syncBuffer{}
	ctx, stop := context.WithCancel(context.Background())
	done := make(chan error, 1)
	go func() { done <- serve(ctx, cfg, cert, logx.New(logs, slog.LevelInfo), g.admin, g.public) }()
	var held []net.Conn
	defer func() {
		for _, c := range held {
			c.Close()
		}
		stop()
		<-done
	}()
	silent := func() net.Conn { // a connection that sends nothing, not even a TLS ClientHello
		t.Helper()
		c, err := net.Dial("tcp", g.public.Addr().String())
		if err != nil {
			t.Fatal(err)
		}
		return c
	}
	closedAtOnce := func(c net.Conn) bool { // well under ReadHeaderTimeout
		c.SetReadDeadline(time.Now().Add(3 * time.Second))
		_, err := c.Read(make([]byte, 1))
		return err != nil && !errors.Is(err, os.ErrDeadlineExceeded)
	}
	stillHeld := func(c net.Conn) bool {
		c.SetReadDeadline(time.Now().Add(200 * time.Millisecond))
		_, err := c.Read(make([]byte, 1))
		return errors.Is(err, os.ErrDeadlineExceeded)
	}
	for range session.PendingPerIP - 1 {
		held = append(held, silent())
	}
	// An upgrade from the same address while those are held: it takes the last place, and gives it back once upgraded.
	client := &http.Client{Transport: &http.Transport{TLSClientConfig: &tls.Config{RootCAs: g.pool}}}
	dctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	ws, _, err := websocket.Dial(dctx, "wss://"+g.public.Addr().String()+"/v1/device",
		&websocket.DialOptions{Subprotocols: []string{protocol.Subprotocol}, HTTPClient: client})
	cancel()
	if err != nil {
		t.Fatalf("an upgrade with %d connections held: %v", session.PendingPerIP-1, err)
	}
	defer ws.CloseNow()
	// (The client has its answer a moment before the server has noted the upgrade, on a busy machine a noticeable one: so not at the first try only.)
	last := silent()
	for until := time.Now().Add(5 * time.Second); !stillHeld(last); last = silent() {
		last.Close()
		if time.Now().After(until) {
			t.Fatal("the upgraded socket still holds a place before the upgrade")
		}
	}
	held = append(held, last)
	over := silent()
	defer over.Close()
	if !closedAtOnce(over) {
		t.Fatalf("connection %d from one address was not closed at once", session.PendingPerIP+1)
	}
	for _, c := range held {
		if !stillHeld(c) {
			t.Fatal("a connection within the cap was closed")
		}
	}
	waitFor(t, logs, `"event":"connection_refused"`)
	// One closed by its client gives its place back.
	held[0].Close()
	held = held[1:]
	var again net.Conn
	for deadline := time.Now().Add(5 * time.Second); ; {
		again = silent()
		if stillHeld(again) {
			break
		}
		again.Close()
		if time.Now().After(deadline) {
			t.Fatal("a closed connection's place was not given back")
		}
	}
	held = append(held, again)
}
