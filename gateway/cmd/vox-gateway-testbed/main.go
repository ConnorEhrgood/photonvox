// vox-gateway-testbed: vox-gateway and a fake FreeSWITCH in one process on 127.0.0.1, for @photonvox/calling's end-to-end test
// (docs/A1-PLAN.md §11.6, P7; packages/calling/vitest.testbed.ts starts it). Tests only: it is never shipped or installed.
//
//	vox-gateway-testbed -device <device_id>=<SPKI base64url> [-device ...] [-answer 9196] [-refuse 9005550100]
//	                    [-colleague <ext>[=ringing|on_call] ...] [-log warn]
//
// It registers each device, active, on one line (extension 201 in testbed.vox.test), accepting any P-256 key, the contract's TEST-ONLY
// device key included (a real gateway may refuse that key; the testbed must not). It listens with TLS on 127.0.0.1 (a self-signed
// certificate for 127.0.0.1, written to a temporary PEM file), and once it accepts connects prints one line on stdout:
//
//	VOX_TESTBED {"url": "wss://127.0.0.1:<port>/v1/device", "ca": "<PEM path>", "answer": "9196", "refuse": "9005550100",
//	             "extension": "201", "colleagues": ["202"]}
//
// It announces presence (P11): fakefs's vox-agent reports the device's registration and calls as FreeSWITCH would, and each -colleague as
// a desk phone on the same domain, idle, or with a call ringing it or that it is on.
//
// fakefs answers every number dialed (the answer number among them) with canned SDP. Its blind transfers act as FreeSWITCH's do with the
// profile setting confirm-blind-transfer, which the `apps` profile does not set yet (docs/A1-PLAN.md §12.8 item 19): it reports 200 for a
// transfer to any number but the refuse number, which it reports refused (403, as FreeSWITCH reports a transfer its dial plan refuses)
// with the call kept, and after a 200 it keeps the transferor's call for the gateway to hang up. FreeSWITCH's default would report 200
// for the refuse number too (the gateway's transfer_test.go holds that case). SIGTERM or SIGINT stops it and removes its files. The
// gateway's own log lines go to stderr.
package main

import (
	"context"
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/tls"
	"crypto/x509"
	"crypto/x509/pkix"
	"encoding/hex"
	"encoding/json"
	"encoding/pem"
	"errors"
	"flag"
	"fmt"
	"io"
	"log/slog"
	"math/big"
	"net"
	"net/http"
	"os"
	"os/signal"
	"path/filepath"
	"regexp"
	"strings"
	"syscall"
	"time"

	"github.com/ConnorEhrgood/photonvox/gateway/internal/agentclient"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/calls"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/devauth"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/fakefs"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/limits"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/logx"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/presence"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/protocol"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/registry"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/session"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/sipua"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/status"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/turn"
)

// The testbed's phone system: fixed, and nothing like a real one.
const (
	instance    = "00000000-0000-4000-8000-0000000000a1"
	phoneSystem = "00000000-0000-4000-8000-0000000000a2"
	tenant      = "00000000-0000-4000-8000-0000000000a3"
	domain      = "testbed.vox.test"
	extension   = "201"
)

var (
	reUUID      = regexp.MustCompile(`^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$`)
	reColleague = regexp.MustCompile(`^[1-8][0-9]{1,4}$`) // the contract's extension
)

type devices []string

func (d *devices) String() string     { return strings.Join(*d, ",") }
func (d *devices) Set(v string) error { *d = append(*d, v); return nil }

func main() {
	ctx, stop := signal.NotifyContext(context.Background(), syscall.SIGINT, syscall.SIGTERM)
	code := run(ctx, os.Args[1:], os.Stdout, os.Stderr)
	stop()
	os.Exit(code)
}

// run is main without the process, so it can be tested.
func run(ctx context.Context, args []string, stdout, stderr io.Writer) int {
	fl := flag.NewFlagSet("vox-gateway-testbed", flag.ContinueOnError)
	fl.SetOutput(stderr)
	var devs devices
	fl.Var(&devs, "device", "a device to register, as <device_id>=<SPKI base64url> (repeatable; at least one)")
	answer := fl.String("answer", "9196", "the number the device is told fakefs answers")
	refuse := fl.String("refuse", "9005550100", "the number fakefs reports a transfer to as refused (403)")
	var mates devices
	fl.Var(&mates, "colleague", "a desk phone on the line's domain for presence, as <extension>[=ringing|on_call] (repeatable)")
	level := fl.String("log", "warn", "the gateway's log level on stderr: debug, info, warn or error")
	if err := fl.Parse(args); err != nil {
		return 2
	}
	lv, err := logx.ParseLevel(*level)
	if err != nil || len(devs) == 0 || fl.NArg() > 0 {
		fmt.Fprintln(stderr, "vox-gateway-testbed: usage: -device <device_id>=<SPKI base64url> [-device ...] [-answer 9196] [-refuse 9005550100] "+
			"[-colleague <ext>[=ringing|on_call] ...] [-log warn]")
		return 2
	}
	var phones []fakefs.Phone
	colleagues := []string{}
	for _, m := range mates {
		ext, call, _ := strings.Cut(m, "=")
		if !reColleague.MatchString(ext) || ext == extension || (call != "" && call != "ringing" && call != "on_call") {
			fmt.Fprintf(stderr, "vox-gateway-testbed: -colleague %q is not <extension other than %s>[=ringing|on_call]\n", m, extension)
			return 2
		}
		phones = append(phones, fakefs.Phone{Extension: ext, Call: call})
		colleagues = append(colleagues, ext)
	}
	keys := map[string]string{}
	for _, d := range devs {
		id, spki, ok := strings.Cut(d, "=")
		if _, perr := devauth.ParseSPKI(spki); !ok || !reUUID.MatchString(id) || perr != nil {
			fmt.Fprintf(stderr, "vox-gateway-testbed: -device %q is not <lower-case UUID>=<P-256 SPKI base64url>\n", d)
			return 2
		}
		keys[id] = spki
	}
	tb, err := start(keys, *refuse, phones, logx.New(stderr, lv))
	if err != nil {
		fmt.Fprintf(stderr, "vox-gateway-testbed: %v\n", err)
		return 1
	}
	defer tb.close()
	line, _ := json.Marshal(map[string]any{"url": tb.url, "ca": tb.ca, "answer": *answer, "refuse": *refuse, "extension": extension,
		"colleagues": colleagues})
	fmt.Fprintf(stdout, "VOX_TESTBED %s\n", line)
	<-ctx.Done()
	return 0
}

type testbed struct {
	dir    string
	url    string
	ca     string
	fs     *fakefs.FS
	agent  *http.Server
	public *http.Server
	hub    *session.Hub
	engine *calls.Engine
	pres   *presence.Hub
}

func secret() string {
	b := make([]byte, 24)
	rand.Read(b)
	return hex.EncodeToString(b)
}

// start runs fakefs, its fake vox-agent and the gateway, with the devices registered, and returns once the gateway accepts connects.
func start(keys map[string]string, refuse string, phones []fakefs.Phone, log *slog.Logger) (*testbed, error) {
	dir, err := os.MkdirTemp("", "vox-gateway-testbed-")
	if err != nil {
		return nil, err
	}
	tb := &testbed{dir: dir}
	ok := false
	defer func() {
		if !ok {
			tb.close()
		}
	}()
	credential, gwSecret, agentSecret, turnSecret := secret(), secret(), secret(), secret()
	if tb.fs, err = fakefs.New(); err != nil {
		return nil, err
	}
	tb.fs.AddUser(domain, extension, credential)
	tb.fs.SetConfirmBlindTransfer(true) // so a refused transfer reaches the device; see the package's doc
	tb.fs.SetReferResultFor(refuse, 403)
	tb.fs.SetPhones(domain, phones)
	agentLn, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		return nil, err
	}
	tb.agent = &http.Server{Handler: tb.fs.Agent(agentSecret), ReadHeaderTimeout: 5 * time.Second}
	go tb.agent.Serve(agentLn)

	// The registry, sealed and put as vox-api would push it.
	store, err := registry.Load(registry.Config{Dir: filepath.Join(dir, "state"), InstanceID: instance, Secrets: []string{gwSecret},
		MaxSilence: 168 * time.Hour})
	if err != nil {
		return nil, err
	}
	var devs []any
	for id, spki := range keys {
		devs = append(devs, map[string]any{"id": id, "user": "u-testbed", "platform": "browser", "public_key": spki, "wake": "none",
			"state": "active"})
	}
	const rev = 1
	snap, _ := json.Marshal(map[string]any{"schema": registry.Schema, "instance_id": instance, "phone_system_id": phoneSystem, "tenant_id": tenant,
		"domain": domain, "revision": rev, "issued_at": protocolTime(time.Now()), "status": "active",
		"lines":   []any{map[string]any{"user": "u-testbed", "extension": extension, "name": "Testbed", "ring": "everywhere", "credential": credential}},
		"devices": devs})
	sealed, err := registry.Seal(gwSecret, instance, domain, rev, snap, rand.Reader)
	if err != nil {
		return nil, err
	}
	env, _ := json.Marshal(map[string]any{"instance_id": instance, "revision": rev, "sealed": sealed})
	if a := store.Put(domain, env); a.Status != 200 {
		return nil, fmt.Errorf("the registry was refused: %s %s", a.Field, a.Error)
	}
	store.Contact(time.Now())

	// The public listener, TLS with a certificate for 127.0.0.1 that is its own CA.
	cert, pemPath, err := certificate(dir)
	if err != nil {
		return nil, err
	}
	tb.ca = pemPath
	ln, err := tls.Listen("tcp", "127.0.0.1:0", &tls.Config{Certificates: []tls.Certificate{cert}, MinVersion: tls.VersionTLS12})
	if err != nil {
		return nil, err
	}
	name := ln.Addr().String()
	tb.url = "wss://" + name + "/v1/device"

	minter := &turn.Minter{Secret: turnSecret, TTL: 4 * time.Hour, STUN: []string{"stun:127.0.0.1:3478"}, Random: rand.Reader}
	agent := &agentclient.Client{URL: "http://" + agentLn.Addr().String(), Secret: agentSecret}
	tb.engine, err = calls.New(calls.Config{ParkCode: "*5900", PickupTemplate: "*{slot}",
		SIP: sipua.Config{FSWS: tb.fs.URL, UserAgent: "PhotonVox-gateway/testbed", Log: log}},
		calls.Deps{Store: store, Limits: limits.NewCallLimits(limits.NewEmergency(nil)), ICE: minter.ICE, Agent: agent, Log: log})
	if err != nil {
		ln.Close()
		return nil, err
	}
	// Presence as vox-gateway runs it, but polled every 250 ms so a test sees a change at once.
	tb.pres = presence.New(presence.Config{Poll: 250 * time.Millisecond}, presence.Deps{Agent: agent, Log: log})
	tb.hub = session.NewHub(session.Config{Names: []string{name}, MaxSessions: 100, Features: append(calls.Features(), protocol.FeaturePresence)},
		session.Deps{Store: store, Engine: presence.Engine{Engine: tb.engine, Presence: tb.pres}, ICE: minter.ICE, Log: log, Counters: &status.Counters{},
			Now: time.Now, Random: rand.Reader})
	tb.engine.SetHub(tb.hub)
	mux := http.NewServeMux()
	mux.Handle("GET /v1/device", tb.hub)
	tb.public = &http.Server{Handler: mux, ReadHeaderTimeout: 10 * time.Second}
	go tb.public.Serve(ln)
	for deadline := time.Now().Add(10 * time.Second); ; {
		if up, _ := tb.engine.UA().Connected(); up {
			break
		}
		if time.Now().After(deadline) {
			return nil, errors.New("the gateway never reached fakefs")
		}
		time.Sleep(10 * time.Millisecond)
	}
	ok = true
	return tb, nil
}

func (tb *testbed) close() {
	if tb.public != nil {
		ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
		tb.hub.Drain(ctx)
		tb.engine.Shutdown(ctx)
		cancel()
		tb.public.Close()
	}
	if tb.pres != nil {
		tb.pres.Close()
	}
	if tb.agent != nil {
		tb.agent.Close()
	}
	if tb.fs != nil {
		tb.fs.Close()
	}
	os.RemoveAll(tb.dir)
}

// certificate makes a self-signed P-256 certificate for 127.0.0.1 and writes it (its own CA) to dir/ca.pem.
func certificate(dir string) (tls.Certificate, string, error) {
	key, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil {
		return tls.Certificate{}, "", err
	}
	tmpl := &x509.Certificate{SerialNumber: big.NewInt(time.Now().UnixNano()), Subject: pkix.Name{CommonName: "vox-gateway-testbed"},
		IPAddresses: []net.IP{net.IPv4(127, 0, 0, 1)}, NotBefore: time.Now().Add(-time.Hour), NotAfter: time.Now().Add(24 * time.Hour),
		KeyUsage: x509.KeyUsageDigitalSignature | x509.KeyUsageCertSign, ExtKeyUsage: []x509.ExtKeyUsage{x509.ExtKeyUsageServerAuth},
		BasicConstraintsValid: true, IsCA: true}
	der, err := x509.CreateCertificate(rand.Reader, tmpl, tmpl, &key.PublicKey, key)
	if err != nil {
		return tls.Certificate{}, "", err
	}
	path := filepath.Join(dir, "ca.pem")
	if err := os.WriteFile(path, pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: der}), 0o600); err != nil {
		return tls.Certificate{}, "", err
	}
	return tls.Certificate{Certificate: [][]byte{der}, PrivateKey: key}, path, nil
}

func protocolTime(t time.Time) string { return t.UTC().Format(registry.TimeLayout) }
