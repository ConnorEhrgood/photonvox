package admin

// Ported from agent/tests/test_vox_agent.py (the signature, replay and body rules), plus the gateway's own routes against
// contract/gateway/v1.

import (
	"bufio"
	"bytes"
	"context"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"io"
	"log/slog"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/ConnorEhrgood/photonvox/gateway/internal/registry"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/status"
	"github.com/santhosh-tekuri/jsonschema/v6"
)

var gatewayDir = filepath.Join("..", "..", "..", "contract", "gateway", "v1")

const (
	instance = "3f6b2c1e-8a94-4d57-b0e3-6c2d9f1a7e48"
	secret   = "photonvox gateway v1 TEST-ONLY secret, protects nothing"
	previous = "photonvox gateway v1 TEST-ONLY previous secret, protects nothing"
	other    = "photonvox gateway v1 TEST-ONLY other secret, protects nothing"
)

type vectors struct {
	Secrets    map[string]string `json:"secrets"`
	Signatures []struct {
		Secret, Method, Path, Body, N, Header string
		T                                     int64
	} `json:"signatures"`
	Implausible []struct {
		Why    string `json:"why"`
		Now    int64  `json:"now"`
		Header string `json:"header"`
	} `json:"implausible"`
	Plausible []struct {
		Why    string `json:"why"`
		Now    int64  `json:"now"`
		Header string `json:"header"`
	} `json:"plausible"`
}

func load(t testing.TB) vectors {
	t.Helper()
	raw, err := os.ReadFile(filepath.Join(gatewayDir, "vectors.json"))
	if err != nil {
		t.Fatal(err)
	}
	var v vectors
	if err := json.Unmarshal(raw, &v); err != nil {
		t.Fatal(err)
	}
	return v
}

func TestTheSignatureVectors(t *testing.T) {
	v := load(t)
	for _, c := range v.Signatures {
		if got := Sign(v.Secrets[c.Secret], c.Method, c.Path, []byte(c.Body), c.T, c.N); got != c.Header {
			t.Errorf("%s %s: %s", c.Method, c.Path, got)
		}
		h, ok := ParseSignature(c.Header, time.Unix(c.T, 0))
		if !ok || !Verify([]string{other, v.Secrets[c.Secret]}, h, c.Method, c.Path, []byte(c.Body)) {
			t.Errorf("%s %s: not verified", c.Method, c.Path)
		}
		if Verify([]string{other}, h, c.Method, c.Path, []byte(c.Body)) || Verify([]string{v.Secrets[c.Secret]}, h, "POST", c.Path, []byte(c.Body)) {
			t.Errorf("%s %s: verified with another secret or method", c.Method, c.Path)
		}
	}
	for _, c := range v.Implausible {
		if _, ok := ParseSignature(c.Header, time.Unix(c.Now, 0)); ok {
			t.Errorf("%s: plausible", c.Why)
		}
	}
	for _, c := range v.Plausible {
		if _, ok := ParseSignature(c.Header, time.Unix(c.Now, 0)); !ok {
			t.Errorf("%s: not plausible", c.Why)
		}
	}
	now := time.Unix(1765900000, 0)
	for _, h := range []string{"t=1765900000,n=00112233445566778899aabb,v1=x,t=1765900000", "t=1765900000,n=00112233445566778899aabb,v1",
		"t=1765900000,n=00112233445566778899aabb,v1=x,"} {
		if _, ok := ParseSignature(h, now); ok {
			t.Errorf("%q: plausible", h)
		}
	}
	// The fraction of a second counts, as vox_agent compares time.time().
	if _, ok := ParseSignature("t=1765900000,n=00112233445566778899aabb,v1=x", now.Add(300*time.Second+time.Millisecond)); ok {
		t.Error("300.001 s old is plausible")
	}
}

func TestTheReplayWindowForgetsOldNonces(t *testing.T) {
	var r Replay
	t0 := time.Unix(1000, 0)
	if !r.First("a", t0) || r.First("a", t0) || !r.Seen("a") {
		t.Fatal("a nonce is single use")
	}
	later := t0.Add((2*SkewS + 1) * time.Second)
	if !r.First("b", later) || !r.First("a", later) {
		t.Fatal("a nonce older than the window is forgotten")
	}
}

// ---- the server ----

type fixture struct {
	srv     *Server
	store   *registry.Store
	url     string
	dir     string
	changed []string
	log     *bytes.Buffer
	mu      sync.Mutex
}

func newFixture(t *testing.T) *fixture {
	t.Helper()
	f := &fixture{dir: t.TempDir(), log: &bytes.Buffer{}}
	store, err := registry.Load(registry.Config{Dir: f.dir, InstanceID: instance, Secrets: []string{secret, previous}, MaxSilence: time.Hour})
	if err != nil {
		t.Fatal(err)
	}
	f.store = store
	f.srv = &Server{Secrets: []string{secret, previous}, Store: store, Version: "a1b2c3d", Now: time.Now,
		Log:     slog.New(slog.NewJSONHandler(&lockedWriter{w: f.log, mu: &f.mu}, nil)),
		Changed: func(d string) { f.mu.Lock(); f.changed = append(f.changed, d); f.mu.Unlock() },
		Status: func() status.Status {
			return status.Status{Version: "a1b2c3d", StartedAt: "2026-12-15T14:03:11.402Z", InstanceID: instance,
				FS: status.FS{Since: "2026-12-15T14:03:11.402Z"}, TLS: status.TLS{NotAfter: "2027-03-15T00:00:00.000Z"}}
		},
		Seen: func() map[string]string {
			return map[string]string{"6a9e2f14-3b7c-4d18-a5e0-9c4b2d7f1e36": "2026-12-15T14:03:11.402Z"}
		},
		NoWake: func() []string { return []string{"6a9e2f14-3b7c-4d18-a5e0-9c4b2d7f1e36"} },
	}
	ts := httptest.NewServer(f.srv)
	t.Cleanup(ts.Close)
	f.url = ts.URL
	return f
}

type lockedWriter struct {
	w  io.Writer
	mu *sync.Mutex
}

func (l *lockedWriter) Write(b []byte) (int, error) {
	l.mu.Lock()
	defer l.mu.Unlock()
	return l.w.Write(b)
}

func nonce() string {
	b := make([]byte, 12)
	rand.Read(b)
	return hex.EncodeToString(b)
}

// call sends a request signed with secret (sig "" signs it now with a fresh nonce; "-" sends none).
func (f *fixture) call(t *testing.T, method, path string, body []byte, sig string) (int, map[string]any) {
	t.Helper()
	if sig == "" {
		sig = Sign(secret, method, path, body, time.Now().Unix(), nonce())
	}
	req, _ := http.NewRequest(method, f.url+path, bytes.NewReader(body))
	if sig != "-" {
		req.Header.Set(SignatureHeader, sig)
	}
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()
	var out map[string]any
	raw, _ := io.ReadAll(resp.Body)
	if err := json.Unmarshal(raw, &out); err != nil {
		t.Fatalf("%s %s: %d %q is not JSON", method, path, resp.StatusCode, raw)
	}
	if resp.Header.Get("Content-Type") != "application/json" {
		t.Fatalf("content type %q", resp.Header.Get("Content-Type"))
	}
	return resp.StatusCode, out
}

func TestUnsignedWronglySignedStaleFutureAndReplayedRequestsAreRefused(t *testing.T) {
	f := newFixture(t)
	now := time.Now().Unix()
	cases := map[string]string{
		"nonsense":                "nonsense",
		"unsigned":                "-",
		"another secret":          Sign(other, "GET", "/v1/status", nil, now, nonce()),
		"400 s old":               Sign(secret, "GET", "/v1/status", nil, now-400, nonce()),
		"400 s ahead":             Sign(secret, "GET", "/v1/status", nil, now+400, nonce()),
		"signed for POST":         Sign(secret, "POST", "/v1/status", nil, now, nonce()),
		"signed for another path": Sign(secret, "GET", "/v1/registry", nil, now, nonce()),
		"a nonce that is not hex": Sign(secret, "GET", "/v1/status", nil, now, "zz"),
		"no nonce":                strings.Replace(Sign(secret, "GET", "/v1/status", nil, now, nonce()), ",n=", ",x=", 1),
	}
	for name, sig := range cases {
		if code, body := f.call(t, "GET", "/v1/status", nil, sig); code != 401 || body["error"] == nil {
			t.Errorf("%s: %d %v", name, code, body)
		}
	}
	sig := Sign(secret, "GET", "/v1/status", nil, now, nonce())
	if code, _ := f.call(t, "GET", "/v1/status", nil, sig); code != 200 {
		t.Fatalf("signed: %d", code)
	}
	if code, _ := f.call(t, "GET", "/v1/status", nil, sig); code != 401 {
		t.Fatalf("the same signature twice: %d", code)
	}
	if code, _ := f.call(t, "GET", "/v1/status", nil, Sign(previous, "GET", "/v1/status", nil, now, nonce())); code != 200 {
		t.Fatalf("the previous secret during a rotation: %d", code)
	}
	if !f.store.LastContact().After(time.Now().Add(-time.Minute)) {
		t.Fatal("an authenticated request is an admin contact")
	}
}

func TestTwoIdenticalRequestsInTheSameSecondAreBothAccepted(t *testing.T) {
	f := newFixture(t)
	now := time.Now().Unix()
	for range 2 {
		if code, _ := f.call(t, "GET", "/v1/registry", nil, Sign(secret, "GET", "/v1/registry", nil, now, nonce())); code != 200 {
			t.Fatal(code)
		}
	}
}

func TestUnknownRoutes(t *testing.T) {
	f := newFixture(t)
	for _, c := range []struct{ method, path string }{{"GET", "/v1/nothing"}, {"POST", "/v1/registry"}, {"GET", "/v1/registry/"},
		{"PUT", "/v1/registry/"}, {"GET", "/v1/status?x=1"}, {"POST", "/healthz"}, {"GET", "/v1/registry/a1.vox.test"}} {
		if code, _ := f.call(t, c.method, c.path, nil, ""); code != 404 {
			t.Errorf("%s %s: %d", c.method, c.path, code)
		}
	}
}

// raw sends a request whose body never comes: an answer proves the server did not wait for it.
func (f *fixture) raw(t *testing.T, method, path, length, sig string) int {
	t.Helper()
	conn, err := net.Dial("tcp", strings.TrimPrefix(f.url, "http://"))
	if err != nil {
		t.Fatal(err)
	}
	defer conn.Close()
	conn.SetDeadline(time.Now().Add(5 * time.Second))
	fmt.Fprintf(conn, "%s %s HTTP/1.1\r\nHost: gw\r\nContent-Length: %s\r\n", method, path, length)
	if sig != "" {
		fmt.Fprintf(conn, "%s: %s\r\n", SignatureHeader, sig)
	}
	fmt.Fprint(conn, "\r\n")
	resp, err := http.ReadResponse(bufio.NewReader(conn), nil)
	if err != nil {
		t.Fatalf("%s %s: no answer without the body: %v", method, path, err)
	}
	return resp.StatusCode
}

func TestABodyIsReadOnlyWithACurrentSignatureForARouteAndSmall(t *testing.T) {
	f := newFixture(t)
	now := time.Now().Unix()
	put := "/v1/registry/a1.vox.test"
	if code := f.raw(t, "PUT", put, "1000", ""); code != 401 {
		t.Errorf("unsigned: %d", code)
	}
	if code := f.raw(t, "PUT", put, "1000", Sign(secret, "PUT", put, nil, now-400, nonce())); code != 401 {
		t.Errorf("stale: %d", code)
	}
	used := Sign(secret, "GET", "/v1/registry", nil, now, nonce())
	f.call(t, "GET", "/v1/registry", nil, used)
	if code := f.raw(t, "PUT", put, "1000", strings.Replace(used, "t=", "t=", 1)); code != 401 {
		t.Errorf("a used nonce: %d", code)
	}
	if code := f.raw(t, "POST", "/v1/nothing", "1000", Sign(secret, "POST", "/v1/nothing", nil, now, nonce())); code != 404 {
		t.Errorf("no such route: %d", code)
	}
	if code := f.raw(t, "PUT", put, fmt.Sprint(MaxBody+1), Sign(secret, "PUT", put, nil, now, nonce())); code != 413 {
		t.Errorf("over 16 MiB: %d", code)
	}
	for _, length := range []string{"-5", "lots"} {
		if code := f.raw(t, "PUT", put, length, Sign(secret, "PUT", put, nil, now, nonce())); code != 400 {
			t.Errorf("Content-Length %s: %d", length, code)
		}
	}
}

func TestAChunkedBodyOverTheLimitIsRefused(t *testing.T) {
	f := newFixture(t)
	path := "/v1/registry/a1.vox.test"
	big := bytes.Repeat([]byte("A"), MaxBody+1)
	req, _ := http.NewRequest("PUT", f.url+path, io.MultiReader(bytes.NewReader(big))) // no length: chunked
	req.Header.Set(SignatureHeader, Sign(secret, "PUT", path, big, time.Now().Unix(), nonce()))
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatal(err)
	}
	resp.Body.Close()
	if resp.StatusCode != 413 {
		t.Fatalf("%d", resp.StatusCode)
	}
}

func TestABodyThatFailsMidwayIsRefused(t *testing.T) {
	f := newFixture(t)
	path := "/v1/registry/a1.vox.test"
	req := httptest.NewRequest("PUT", path, io.MultiReader(strings.NewReader("{"), errReader{}))
	req.Header.Set(SignatureHeader, Sign(secret, "PUT", path, nil, time.Now().Unix(), nonce()))
	w := httptest.NewRecorder()
	f.srv.ServeHTTP(w, req)
	if w.Code != 400 {
		t.Fatalf("%d", w.Code)
	}
}

type errReader struct{}

func (errReader) Read([]byte) (int, error) { return 0, fmt.Errorf("connection reset") }

// schema validates an answer against contract/gateway/v1.
func schema(t *testing.T, file, def string, doc any) {
	t.Helper()
	base := "https://vox.photonind.com/contract/gateway/v1/"
	c := jsonschema.NewCompiler()
	c.DefaultDraft(jsonschema.Draft2020)
	for _, f := range []string{"registry.schema.json", "envelope.schema.json", "status.schema.json"} {
		fh, _ := os.Open(filepath.Join(gatewayDir, f))
		v, _ := jsonschema.UnmarshalJSON(fh)
		fh.Close()
		c.AddResource(base+f, v)
	}
	loc := base + file
	if def != "" {
		loc += "#/$defs/" + def
	}
	s, err := c.Compile(loc)
	if err != nil {
		t.Fatal(err)
	}
	b, _ := json.Marshal(doc)
	inst, _ := jsonschema.UnmarshalJSON(bytes.NewReader(b))
	if err := s.Validate(inst); err != nil {
		t.Errorf("%s %s: %s: %v", file, def, b, err)
	}
}

func TestPushesAndReadsAnswerAsTheContractSays(t *testing.T) {
	f := newFixture(t)
	envelope, _ := os.ReadFile(filepath.Join(gatewayDir, "samples", "envelope.1.json"))
	path := "/v1/registry/a1.vox.test"
	code, body := f.call(t, "PUT", path, envelope, "")
	if code != 200 || body["revision"] != float64(1765483200123) {
		t.Fatalf("%d %v", code, body)
	}
	schema(t, "envelope.schema.json", "put_answer", body)
	if len(f.changed) != 1 || f.changed[0] != "a1.vox.test" {
		t.Fatalf("changed %v", f.changed)
	}
	if code, body := f.call(t, "PUT", path, envelope, ""); code != 200 || len(f.changed) != 1 {
		t.Fatalf("the same body again: %d %v, changed %v", code, body, f.changed)
	}
	code, body = f.call(t, "DELETE", path, []byte(`{"instance_id":"`+instance+`","revision":1765483200123}`), "")
	if code != 409 || body["current"] != float64(1765483200123) {
		t.Fatalf("%d %v", code, body)
	}
	schema(t, "envelope.schema.json", "conflict_answer", body)
	for _, c := range []struct {
		method, path, body string
		code               int
	}{
		{"PUT", path, `{"instance_id":"00000000-0000-4000-8000-000000000000","revision":9,"sealed":"` + strings.Repeat("A", 40) + `"}`, 403},
		{"PUT", path, `{"instance_id":"` + instance + `","revision":1765483200999,"sealed":"` + strings.Repeat("A", 40) + `"}`, 400},
		{"PUT", "/v1/registry/A1.vox.test", string(envelope), 400},
		{"DELETE", "/v1/registry/a%2F.vox.test", `{}`, 400},
	} {
		code, body := f.call(t, c.method, c.path, []byte(c.body), "")
		if code != c.code {
			t.Errorf("%s %s: %d %v", c.method, c.path, code, body)
		}
		schema(t, "envelope.schema.json", "error_answer", body)
	}
	code, body = f.call(t, "GET", "/v1/registry", nil, "")
	if code != 200 || body["domains"].(map[string]any)["a1.vox.test"] != float64(1765483200123) {
		t.Fatalf("%d %v", code, body)
	}
	schema(t, "envelope.schema.json", "registry_answer", body)
	code, body = f.call(t, "GET", "/v1/devices/seen", nil, "")
	if code != 200 {
		t.Fatal(code)
	}
	schema(t, "envelope.schema.json", "seen_answer", body)
	code, body = f.call(t, "GET", "/v1/devices/unwakeable", nil, "")
	if code != 200 || len(body["devices"].([]any)) != 1 {
		t.Fatal(code, body)
	}
	schema(t, "envelope.schema.json", "unwakeable_answer", body)
	code, body = f.call(t, "GET", "/v1/status", nil, "")
	if code != 200 {
		t.Fatal(code)
	}
	schema(t, "status.schema.json", "", body)
	code, body = f.call(t, "DELETE", path, []byte(`{"instance_id":"`+instance+`","revision":1765483200124}`), "")
	if code != 200 || len(f.changed) != 2 {
		t.Fatalf("%d %v %v", code, body, f.changed)
	}
	f.mu.Lock()
	logged := f.log.String()
	f.mu.Unlock()
	for _, want := range []string{`"event":"registry_put"`, `"event":"registry_delete"`, `"status":409`, `"status":403`} {
		if !strings.Contains(logged, want) {
			t.Errorf("the log has no %s", want)
		}
	}
	var env struct{ Sealed string }
	json.Unmarshal(envelope, &env)
	if strings.Contains(logged, "TESTONLYnotApassword0001") || strings.Contains(logged, env.Sealed[:40]) {
		t.Error("the log holds the registry")
	}
}

func TestAPushThatCannotBeKeptIsAnError(t *testing.T) {
	f := newFixture(t)
	envelope, _ := os.ReadFile(filepath.Join(gatewayDir, "samples", "envelope.1.json"))
	os.Chmod(filepath.Join(f.dir, "registry"), 0o500)
	os.Chmod(f.dir, 0o500)
	t.Cleanup(func() { os.Chmod(f.dir, 0o700); os.Chmod(filepath.Join(f.dir, "registry"), 0o700) })
	code, body := f.call(t, "PUT", "/v1/registry/a1.vox.test", envelope, "")
	if code != 500 || body["error"] != "the registry could not be written to disk" || len(f.changed) != 0 {
		t.Fatalf("%d %v", code, body)
	}
	f.mu.Lock()
	defer f.mu.Unlock()
	if !strings.Contains(f.log.String(), `"event":"contact_not_kept"`) || !strings.Contains(f.log.String(), `"level":"ERROR"`) {
		t.Fatalf("log: %s", f.log.String())
	}
}

func TestHealthAndReadiness(t *testing.T) {
	f := newFixture(t)
	for _, c := range []struct {
		path   string
		code   int
		status string
	}{{"/healthz", 200, "up"}, {"/readyz", 200, "ready"}} {
		code, body := f.call(t, "GET", c.path, nil, "-")
		if code != c.code || body["status"] != c.status || body["version"] != "a1b2c3d" {
			t.Errorf("%s: %d %v", c.path, code, body)
		}
		schema(t, "status.schema.json", "health", body)
	}
	// A domain file that does not open: not ready until a push replaces it.
	dir := t.TempDir()
	os.MkdirAll(filepath.Join(dir, "registry"), 0o700)
	os.WriteFile(filepath.Join(dir, "registry", "a1.vox.test.json"), []byte("not json"), 0o600)
	f.srv.Store, _ = registry.Load(registry.Config{Dir: dir, InstanceID: instance, Secrets: []string{secret}})
	code, body := f.call(t, "GET", "/readyz", nil, "-")
	if code != 503 || body["status"] != "not_ready" {
		t.Fatalf("%d %v", code, body)
	}
	schema(t, "status.schema.json", "health", body)
}

// FuzzSignatureHeader: ParseSignature never panics; what it accepts is current, its nonce is lower-case hex, and its parts read back
// the same from the header made of them.
func FuzzSignatureHeader(f *testing.F) {
	v := load(f)
	for _, c := range v.Signatures {
		f.Add(c.Header, c.T)
	}
	for _, c := range v.Implausible {
		f.Add(c.Header, c.Now)
	}
	for _, c := range v.Plausible {
		f.Add(c.Header, c.Now)
	}
	f.Fuzz(func(t *testing.T, header string, now int64) {
		h, ok := ParseSignature(header, time.Unix(now, 0))
		if !ok {
			return
		}
		if h.T < now-SkewS || h.T > now+SkewS || !reNonce.MatchString(h.Nonce) {
			t.Fatalf("accepted %q at %d", header, now)
		}
		again, ok := ParseSignature(fmt.Sprintf("t=%d,n=%s,v1=%s", h.T, h.Nonce, h.MAC), time.Unix(now, 0))
		if !ok || again != h {
			t.Fatalf("%q does not read back", header)
		}
	})
}

// TestEachRouteHasItsOwnBodyCap: a GET carries no body and a DELETE at most 4 KiB, refused before a byte is read; only a PUT may carry
// 16 MiB.
func TestEachRouteHasItsOwnBodyCap(t *testing.T) {
	f := newFixture(t)
	now := time.Now().Unix()
	del := "/v1/registry/a1.vox.test"
	for _, c := range []struct{ method, path, length string }{{"GET", "/v1/status", "1"}, {"GET", "/v1/devices/seen", "16777216"},
		{"DELETE", del, fmt.Sprint(MaxDeleteBody + 1)}} {
		if code := f.raw(t, c.method, c.path, c.length, Sign(secret, c.method, c.path, nil, now, nonce())); code != 413 {
			t.Errorf("%s %s with %s bytes: %d", c.method, c.path, c.length, code)
		}
	}
	// No length given (chunked): refused at the first byte past the cap.
	for _, c := range []struct {
		method, path string
		body         []byte
		want         string
	}{{"GET", "/v1/registry", []byte("{}"), "this request carries no body"},
		{"DELETE", del, bytes.Repeat([]byte(" "), MaxDeleteBody+1), "the body is larger than 4 KiB"}} {
		req := httptest.NewRequest(c.method, c.path, io.MultiReader(bytes.NewReader(c.body)))
		req.Header.Set(SignatureHeader, Sign(secret, c.method, c.path, c.body, now, nonce()))
		w := httptest.NewRecorder()
		f.srv.ServeHTTP(w, req)
		if w.Code != 413 || !strings.Contains(w.Body.String(), c.want) {
			t.Errorf("%s %s: %d %s", c.method, c.path, w.Code, w.Body)
		}
	}
	if code, body := f.call(t, "DELETE", del, []byte(`{"instance_id":"`+instance+`","revision":5}`), ""); code != 200 {
		t.Fatalf("a DELETE under the cap: %d %v", code, body)
	}
}

// gated is a request body that blocks until release is closed, counting reads.
type gated struct {
	release <-chan struct{}
	reads   atomic.Int32
}

func (g *gated) Read([]byte) (int, error) {
	g.reads.Add(1)
	<-g.release
	return 0, io.ErrUnexpectedEOF
}

// TestAdminRequestsAreBoundedInNumberAndPutsAreReadOneAtATime: an unauthenticated client with plausible headers cannot make the gateway
// hold many large bodies. A PUT's body is read only when no other PUT is being read; at most 16 requests are served at once, and the 17th
// is refused before anything is read.
func TestAdminRequestsAreBoundedInNumberAndPutsAreReadOneAtATime(t *testing.T) {
	f := newFixture(t)
	path := "/v1/registry/a1.vox.test"
	release := make(chan struct{})
	putReq := func(ctx context.Context, body *gated) *http.Request {
		req := httptest.NewRequestWithContext(ctx, "PUT", path, body)
		req.ContentLength = 1 << 20
		req.Header.Set(SignatureHeader, Sign(secret, "PUT", path, nil, time.Now().Unix(), nonce()))
		return req
	}
	var wg sync.WaitGroup
	codes := make(chan int, MaxConcurrent)
	serve := func(req *http.Request) {
		wg.Add(1)
		go func() {
			defer wg.Done()
			w := httptest.NewRecorder()
			f.srv.ServeHTTP(w, req)
			codes <- w.Code
		}()
	}
	first := &gated{release: release}
	serve(putReq(context.Background(), first))
	waitFor(t, "the first PUT is being read", func() bool { return first.reads.Load() > 0 })

	// A PUT whose client gives up while it waits its turn is refused, unread.
	gone, cancel := context.WithCancel(context.Background())
	cancel()
	quitter := &gated{release: release}
	w := httptest.NewRecorder()
	f.srv.ServeHTTP(w, putReq(gone, quitter))
	if w.Code != 503 || quitter.reads.Load() != 0 {
		t.Fatalf("a PUT whose client left: %d, %d reads", w.Code, quitter.reads.Load())
	}

	waiting := make([]*gated, MaxConcurrent-1)
	for i := range waiting {
		waiting[i] = &gated{release: release}
		serve(putReq(context.Background(), waiting[i]))
	}
	waitFor(t, "16 requests in flight", func() bool { return f.srv.busy.Load() == MaxConcurrent })
	for i, g := range waiting {
		if g.reads.Load() != 0 {
			t.Fatalf("PUT %d was read while another PUT's body was", i+2)
		}
	}
	req := httptest.NewRequest("GET", "/v1/status", nil)
	req.Header.Set(SignatureHeader, Sign(secret, "GET", "/v1/status", nil, time.Now().Unix(), nonce()))
	w = httptest.NewRecorder()
	f.srv.ServeHTTP(w, req)
	if w.Code != 503 || w.Header().Get("Connection") != "close" {
		t.Fatalf("the 17th request: %d", w.Code)
	}

	close(release)
	wg.Wait()
	close(codes)
	for code := range codes {
		if code != 400 { // each body ended early
			t.Errorf("%d", code)
		}
	}
	for i, g := range waiting {
		if g.reads.Load() == 0 {
			t.Errorf("PUT %d never had its turn", i+2)
		}
	}
	if code, _ := f.call(t, "GET", "/v1/status", nil, ""); code != 200 || f.srv.busy.Load() != 0 {
		t.Fatalf("served again: %d", code)
	}
}

// waitFor waits up to 5 s for cond.
func waitFor(t *testing.T, what string, cond func() bool) {
	t.Helper()
	deadline := time.Now().Add(5 * time.Second)
	for !cond() {
		if time.Now().After(deadline) {
			t.Fatalf("never: %s", what)
		}
		time.Sleep(2 * time.Millisecond)
	}
}
