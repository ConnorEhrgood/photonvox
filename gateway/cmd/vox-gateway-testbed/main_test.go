package main

import (
	"bufio"
	"bytes"
	"context"
	"crypto/ecdsa"
	"crypto/tls"
	"crypto/x509"
	"encoding/base64"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"os"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/ConnorEhrgood/photonvox/gateway/internal/fakedevice"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/protocol"
)

// The contract's TEST-ONLY device key and its device id (contract/calling/v1/vectors.json), as P7's e2e test uses them.
func testKey(t *testing.T) (string, string, *ecdsa.PrivateKey) {
	t.Helper()
	raw, err := os.ReadFile("../../../contract/calling/v1/vectors.json")
	if err != nil {
		t.Fatal(err)
	}
	var v struct {
		Keys struct {
			Device struct{ PKCS8, SPKI string } `json:"device"`
		} `json:"keys"`
		Signatures []struct {
			Fields struct {
				DeviceID string `json:"device_id"`
			} `json:"fields"`
		} `json:"signatures"`
	}
	if err := json.Unmarshal(raw, &v); err != nil {
		t.Fatal(err)
	}
	der, _ := base64.RawURLEncoding.DecodeString(v.Keys.Device.PKCS8)
	key, err := x509.ParsePKCS8PrivateKey(der)
	if err != nil {
		t.Fatal(err)
	}
	return v.Signatures[0].Fields.DeviceID, v.Keys.Device.SPKI, key.(*ecdsa.PrivateKey)
}

type lockedBuffer struct {
	mu sync.Mutex
	b  bytes.Buffer
}

func (l *lockedBuffer) Write(p []byte) (int, error) {
	l.mu.Lock()
	defer l.mu.Unlock()
	return l.b.Write(p)
}
func (l *lockedBuffer) String() string { l.mu.Lock(); defer l.mu.Unlock(); return l.b.String() }

// TestTestbed is what P7's e2e test does, from Go: start, read VOX_TESTBED, connect with the TEST-ONLY key over TLS trusting the printed
// CA, call the answer number, get answered, have a transfer to the refuse number refused (403) with the call kept, hang up; then SIGTERM
// (the context) stops it.
func TestTestbed(t *testing.T) {
	id, spki, key := testKey(t)
	pr, pw := io.Pipe()
	stderr := &lockedBuffer{}
	ctx, stop := context.WithCancel(context.Background())
	done := make(chan int, 1)
	go func() {
		done <- run(ctx, []string{"-device", id + "=" + spki, "-colleague", "202", "-colleague", "203=on_call"}, pw, stderr)
		pw.Close()
	}()
	line, err := bufio.NewReader(pr).ReadString('\n')
	if err != nil {
		t.Fatalf("%v (stderr %s)", err, stderr.String())
	}
	go io.Copy(io.Discard, pr)
	payload, ok := strings.CutPrefix(strings.TrimSpace(line), "VOX_TESTBED ")
	if !ok {
		t.Fatalf("first line %q", line)
	}
	var info struct {
		URL, CA, Answer, Refuse, Extension string
		Colleagues                         []string
	}
	if err := json.Unmarshal([]byte(payload), &info); err != nil || info.Answer != "9196" || info.Refuse != "9005550100" ||
		!strings.HasPrefix(info.URL, "wss://127.0.0.1:") || info.Extension != "201" || strings.Join(info.Colleagues, ",") != "202,203" {
		t.Fatalf("%v %+v", err, info)
	}
	pem, err := os.ReadFile(info.CA)
	if err != nil {
		t.Fatal(err)
	}
	pool := x509.NewCertPool()
	pool.AppendCertsFromPEM(pem)
	client := &http.Client{Transport: &http.Transport{TLSClientConfig: &tls.Config{RootCAs: pool}}}
	d, err := fakedevice.Connect(context.Background(), fakedevice.Options{URL: info.URL, DeviceID: id, Key: key, HTTPClient: client})
	if err != nil {
		t.Fatal(err)
	}
	if d.Ready.Line.State != "ready" || d.Ready.Line.Extension != "201" {
		t.Fatalf("line %+v", d.Ready.Line)
	}
	// Presence: the device's own line once registered, and the colleagues' desk phones.
	var snap protocol.PresenceSnapshot
	for deadline := time.Now().Add(10 * time.Second); ; time.Sleep(100 * time.Millisecond) {
		a, err := d.Request(context.Background(), protocol.PresenceWatch{})
		if err != nil {
			t.Fatal(err)
		}
		if a.OK {
			snap = a.Result.(protocol.PresenceSnapshot)
			if len(snap.States) == 3 {
				break
			}
		}
		if time.Now().After(deadline) {
			t.Fatalf("presence_watch: %+v %+v", a, snap)
		}
	}
	if fmt.Sprintf("%s %s %s %s", snap.States[0].Extension, snap.States[0].State, snap.States[1].State, snap.States[2].State) != "201 available available on_call" {
		t.Fatalf("snapshot %+v", snap)
	}
	callID := "0b6c2a1e-5d3f-4e8a-9b7c-1d2e3f4a5b6c"
	a, err := d.Request(context.Background(), protocol.Call{CallID: callID, To: info.Answer, SDP: fakedevice.SDP("")})
	if err != nil || !a.OK {
		t.Fatalf("%v %+v", err, a)
	}
	if m, err := d.Next(context.Background(), "answered"); err != nil || m.Body.(protocol.Answered).CallID != callID {
		t.Fatalf("%v %+v", err, m)
	}
	// The device's own extension is on a call now (fakefs's agent lists the gateway's call as FreeSWITCH would).
	if m, err := d.Next(context.Background(), "presence"); err != nil || fmt.Sprint(m.Body.(protocol.Presence).Changes[0].Extension,
		m.Body.(protocol.Presence).Changes[0].State) != "201on_call" {
		t.Fatalf("%v %+v", err, m)
	}
	a, err = d.Request(context.Background(), protocol.Transfer{CallID: callID, To: info.Refuse})
	if err != nil || a.OK || a.Error.Code != protocol.ErrNotAllowed || a.Error.SIPStatus != 403 {
		t.Fatalf("transfer to the refuse number: %v %+v %+v", err, a, a.Error)
	}
	if a, err := d.Request(context.Background(), protocol.Bye{CallID: callID, Reason: "hung_up"}); err != nil || !a.OK {
		t.Fatalf("%v %+v", err, a)
	}
	d.Close()
	stop()
	select {
	case code := <-done:
		if code != 0 {
			t.Fatalf("exit %d", code)
		}
	case <-time.After(10 * time.Second):
		t.Fatal("it did not stop")
	}
	if _, err := os.Stat(info.CA); !os.IsNotExist(err) {
		t.Fatal("its files were left behind")
	}
}

func TestTestbedRefusesBadArguments(t *testing.T) {
	id, spki, _ := testKey(t)
	dev := id + "=" + spki
	for _, args := range [][]string{nil, {"-device", "nope"}, {"-device", "6a9e2f14-3b7c-4d18-a5e0-9c4b2d7f1e36=AAAA"}, {"-log", "loud"},
		{"-nope"}, {"-device", dev, "-colleague", "201"}, {"-device", dev, "-colleague", "9001x"}, {"-device", dev, "-colleague", "202=busy"}} {
		var out, errOut bytes.Buffer
		if code := run(context.Background(), args, &out, &errOut); code != 2 || out.Len() > 0 {
			t.Fatalf("%v: %d %q", args, code, out.String())
		}
	}
}
