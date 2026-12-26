package fcm

import (
	"context"
	"crypto"
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/rsa"
	"crypto/sha256"
	"crypto/x509"
	"encoding/base64"
	"encoding/json"
	"encoding/pem"
	"fmt"
	"io"
	"log/slog"
	"math/big"
	"net/http"
	"net/http/httptest"
	"net/url"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/ConnorEhrgood/photonvox/gateway/internal/logx"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/push"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/registry"
)

// ---- a test service account, and a fake token endpoint and FCM ----

const (
	testToken  = "TESTONLY-fcm-token:APA91bTESTONLYnotARealRegistrationToken0001"
	otherToken = "TESTONLY-fcm-token:APA91bTESTONLYnotARealRegistrationToken0002"
	device     = "6a9e2f14-3b7c-4d18-a5e0-9c4b2d7f1e36"
	callID     = "4f1c2b7e-9a3d-4e58-b6c0-1d2e3f4a5b6c"
	// accessCanary is the access token the fake endpoint hands out: it must never reach a log line.
	accessCanary = "TESTONLY.access.token.canary."
	tokenURI     = "https://oauth2.example.test/token" // the account's own token_uri: the JWT's audience, never dialed
)

var (
	keyOnce sync.Once
	rsaKey  *rsa.PrivateKey
)

func testKey(t testing.TB) *rsa.PrivateKey {
	t.Helper()
	keyOnce.Do(func() {
		var err error
		if rsaKey, err = rsa.GenerateKey(rand.Reader, 2048); err != nil {
			panic(err)
		}
	})
	return rsaKey
}

func pemOf(t testing.TB, typ string, der []byte) string {
	t.Helper()
	return string(pem.EncodeToMemory(&pem.Block{Type: typ, Bytes: der}))
}

func accountJSON(t testing.TB, mutate func(map[string]any)) []byte {
	t.Helper()
	der, err := x509.MarshalPKCS8PrivateKey(testKey(t))
	if err != nil {
		t.Fatal(err)
	}
	m := map[string]any{"type": "service_account", "project_id": "photonvox-test", "private_key_id": "key-id-0001",
		"private_key": pemOf(t, "PRIVATE KEY", der), "client_email": "vox-gateway@photonvox-test.iam.gserviceaccount.com",
		"client_id": "1234567890", "token_uri": tokenURI}
	if mutate != nil {
		mutate(m)
	}
	b, _ := json.Marshal(m)
	return b
}

func account(t testing.TB) *Account {
	t.Helper()
	a, err := ParseAccount(accountJSON(t, nil))
	if err != nil {
		t.Fatal(err)
	}
	return a
}

// request is what the fake servers saw.
type request struct {
	Path, Authorization, ContentType, ContentLength string
	Form                                            map[string][]string
	Body                                            []byte
}

// fake is the token endpoint and FCM in one httptest server: /token and /v1/projects/.../messages:send.
type fake struct {
	t       *testing.T
	srv     *httptest.Server
	mu      sync.Mutex
	tokens  []request
	sends   []request
	issued  atomic.Int64
	tokenFn func(n int, w http.ResponseWriter, r *http.Request) bool // true: handled (a failure)
	sendFn  func(n int, w http.ResponseWriter, r *http.Request) bool
	expires int
}

func newFake(t *testing.T) *fake {
	f := &fake{t: t, expires: 3600}
	f.srv = httptest.NewServer(http.HandlerFunc(f.serve))
	t.Cleanup(f.srv.Close)
	return f
}

func (f *fake) serve(w http.ResponseWriter, r *http.Request) {
	body, _ := io.ReadAll(r.Body)
	q := request{Path: r.URL.Path, Authorization: r.Header.Get("Authorization"), ContentType: r.Header.Get("Content-Type"), Body: body}
	if r.URL.Path == "/token" {
		q.Form, _ = url.ParseQuery(string(body))
		f.mu.Lock()
		f.tokens = append(f.tokens, q)
		n := len(f.tokens)
		f.mu.Unlock()
		if f.tokenFn != nil && f.tokenFn(n, w, r) {
			return
		}
		id := f.issued.Add(1)
		json.NewEncoder(w).Encode(map[string]any{"access_token": fmt.Sprintf("%s%d", accessCanary, id), "expires_in": f.expires, "token_type": "Bearer"})
		return
	}
	f.mu.Lock()
	f.sends = append(f.sends, q)
	n := len(f.sends)
	f.mu.Unlock()
	if f.sendFn != nil && f.sendFn(n, w, r) {
		return
	}
	w.Write([]byte(`{"name":"projects/photonvox-test/messages/0:1700000000000000%1"}`))
}

func (f *fake) requests() (tokens, sends []request) {
	f.mu.Lock()
	defer f.mu.Unlock()
	return append([]request(nil), f.tokens...), append([]request(nil), f.sends...)
}

// clock is a settable time.
type clock struct {
	mu sync.Mutex
	t  time.Time
}

func (c *clock) now() time.Time { c.mu.Lock(); defer c.mu.Unlock(); return c.t }
func (c *clock) add(d time.Duration) {
	c.mu.Lock()
	c.t = c.t.Add(d)
	c.mu.Unlock()
}

type rig struct {
	*Sender
	f     *fake
	clock *clock
	logs  *strings.Builder
	waits []time.Duration
	mu    sync.Mutex
}

func (r *rig) slept() []time.Duration {
	r.mu.Lock()
	defer r.mu.Unlock()
	return append([]time.Duration(nil), r.waits...)
}

type lockedBuilder struct {
	mu sync.Mutex
	b  strings.Builder
}

func (l *lockedBuilder) Write(p []byte) (int, error) {
	l.mu.Lock()
	defer l.mu.Unlock()
	return l.b.Write(p)
}
func (l *lockedBuilder) String() string { l.mu.Lock(); defer l.mu.Unlock(); return l.b.String() }

func newRig(t *testing.T, mutate func(*Config)) (*rig, *lockedBuilder) {
	t.Helper()
	f := newFake(t)
	logs := &lockedBuilder{}
	r := &rig{f: f, clock: &clock{t: time.Date(2026, 12, 20, 12, 0, 0, 0, time.UTC)}}
	cfg := Config{Account: account(t), Endpoint: f.srv.URL, TokenURL: f.srv.URL + "/token", Log: logx.New(logs, slog.LevelDebug), Now: r.clock.now,
		Sleep: func(ctx context.Context, d time.Duration) bool {
			r.mu.Lock()
			r.waits = append(r.waits, d)
			r.mu.Unlock()
			return ctx.Err() == nil
		}}
	if mutate != nil {
		mutate(&cfg)
	}
	s, err := New(cfg)
	if err != nil {
		t.Fatal(err)
	}
	r.Sender = s
	return r, logs
}

func target(token string) push.Target {
	return push.Target{Device: device, Push: registry.Push{Kind: "fcm", Token: registry.NewPushToken(token)}}
}

func ring() push.Call {
	return push.Call{ID: callID, Number: "+15551234567", Name: "Ada Park", TTL: 30 * time.Second}
}

// ---- the account ----

func TestAnAccountIsReadFromTheKeyFileGoogleGives(t *testing.T) {
	a := account(t)
	if a.ProjectID != "photonvox-test" || a.ClientEmail != "vox-gateway@photonvox-test.iam.gserviceaccount.com" || a.TokenURI != tokenURI || a.keyID != "key-id-0001" {
		t.Fatalf("%+v", a)
	}
	// A PKCS #1 key is read too.
	a, err := ParseAccount(accountJSON(t, func(m map[string]any) {
		m["private_key"] = pemOf(t, "RSA PRIVATE KEY", x509.MarshalPKCS1PrivateKey(testKey(t)))
	}))
	if err != nil || a.key.N.Cmp(testKey(t).N) != 0 {
		t.Fatalf("%v", err)
	}
}

func TestEachProblemWithTheKeyFileIsNamedAndNeverQuotesIt(t *testing.T) {
	ec, _ := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	ecDER, _ := x509.MarshalPKCS8PrivateKey(ec)
	secret := "BEGINSECRETMATERIAL"
	cases := []struct {
		name string
		raw  []byte
		want string
	}{
		{"not json", []byte("{" + secret), "is not JSON"},
		{"too large", []byte(strings.Repeat("x", MaxAccountBytes+1)), "too large"},
		{"a user's credentials", accountJSON(t, func(m map[string]any) { m["type"] = "authorized_user" }), "not a service account"},
		{"project", accountJSON(t, func(m map[string]any) { m["project_id"] = "Bad_Project" }), "project_id"},
		{"short project", accountJSON(t, func(m map[string]any) { m["project_id"] = "abc" }), "project_id"},
		{"email", accountJSON(t, func(m map[string]any) { m["client_email"] = "not an email" }), "client_email"},
		{"key id", accountJSON(t, func(m map[string]any) { m["private_key_id"] = "has space" }), "private_key_id"},
		{"token uri http", accountJSON(t, func(m map[string]any) { m["token_uri"] = "http://oauth2.example.test/token" }), "token_uri"},
		{"token uri junk", accountJSON(t, func(m map[string]any) { m["token_uri"] = "https://[::1" }), "token_uri"},
		{"token uri user", accountJSON(t, func(m map[string]any) { m["token_uri"] = "https://u:p@oauth2.example.test/token" }), "token_uri"},
		{"token uri fragment", accountJSON(t, func(m map[string]any) { m["token_uri"] = "https://oauth2.example.test/token#x" }), "token_uri"},
		{"token uri empty", accountJSON(t, func(m map[string]any) { m["token_uri"] = "" }), "token_uri"},
		{"no pem", accountJSON(t, func(m map[string]any) { m["private_key"] = secret }), "not PEM"},
		{"an ec key", accountJSON(t, func(m map[string]any) { m["private_key"] = pemOf(t, "PRIVATE KEY", ecDER) }), "not an RSA key"},
		{"garbage in pem", accountJSON(t, func(m map[string]any) { m["private_key"] = pemOf(t, "PRIVATE KEY", []byte(secret)) }), "cannot be read"},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			a, err := ParseAccount(c.raw)
			if a != nil || err == nil || !strings.Contains(err.Error(), c.want) || strings.Contains(err.Error(), secret) {
				t.Fatalf("%v, %v", a, err)
			}
		})
	}
}

func TestAnAccountNeverPrints(t *testing.T) {
	a := account(t)
	var logs strings.Builder
	slog.New(slog.NewJSONHandler(&logs, nil)).Info("x", "account", a)
	j, _ := json.Marshal(map[string]any{"a": a})
	for _, s := range []string{fmt.Sprint(a), fmt.Sprintf("%v %+v %#v %s", a, a, a, a), logs.String(), string(j)} {
		if strings.Contains(s, "BEGIN") || strings.Contains(s, "photonvox-test") || !strings.Contains(s, "[redacted]") {
			t.Errorf("%s", s)
		}
	}
}

// ---- the JWT ----

func decodeJWT(t *testing.T, jwt string) (header, claims map[string]any, signed string, sig []byte) {
	t.Helper()
	parts := strings.Split(jwt, ".")
	if len(parts) != 3 {
		t.Fatalf("%q", jwt)
	}
	dec := func(s string, v any) {
		b, err := base64.RawURLEncoding.DecodeString(s)
		if err != nil || json.Unmarshal(b, v) != nil {
			t.Fatalf("part %q: %v", s, err)
		}
	}
	dec(parts[0], &header)
	dec(parts[1], &claims)
	sig, err := base64.RawURLEncoding.DecodeString(parts[2])
	if err != nil {
		t.Fatal(err)
	}
	return header, claims, parts[0] + "." + parts[1], sig
}

func checkJWT(t *testing.T, jwt string, iat time.Time) {
	t.Helper()
	header, claims, signed, sig := decodeJWT(t, jwt)
	if header["alg"] != "RS256" || header["typ"] != "JWT" || header["kid"] != "key-id-0001" || len(header) != 3 {
		t.Errorf("header %v", header)
	}
	want := map[string]any{"iss": "vox-gateway@photonvox-test.iam.gserviceaccount.com", "scope": "https://www.googleapis.com/auth/firebase.messaging",
		"aud": tokenURI, "iat": float64(iat.Unix()), "exp": float64(iat.Add(time.Hour).Unix())}
	for k, v := range want {
		if claims[k] != v {
			t.Errorf("claim %s: %v, want %v", k, claims[k], v)
		}
	}
	if len(claims) != len(want) {
		t.Errorf("claims %v", claims)
	}
	digest := sha256.Sum256([]byte(signed))
	if err := rsa.VerifyPKCS1v15(&testKey(t).PublicKey, crypto.SHA256, digest[:], sig); err != nil {
		t.Errorf("the signature does not verify: %v", err)
	}
}

func TestTheAssertionIsAnRS256JWTWithTheAccountsClaims(t *testing.T) {
	now := time.Date(2026, 12, 20, 12, 0, 0, 0, time.UTC)
	jwt, err := account(t).assertion(now)
	if err != nil {
		t.Fatal(err)
	}
	checkJWT(t, jwt, now)
}

func TestAKeyTooSmallToSignIsAnErrorNotAPanic(t *testing.T) {
	a := account(t)
	small := &Account{ProjectID: a.ProjectID, ClientEmail: a.ClientEmail, TokenURI: a.TokenURI,
		key: &rsa.PrivateKey{PublicKey: rsa.PublicKey{N: big.NewInt(3233), E: 17}, D: big.NewInt(2753)}}
	if _, err := small.assertion(time.Now()); err == nil {
		t.Skip("this Go signs with a key that small")
	}
	r, _ := newRig(t, func(c *Config) { c.Account = small })
	if _, err := r.token(context.Background(), ""); err == nil || !strings.Contains(err.Error(), "could not be signed") {
		t.Fatalf("%v", err)
	}
}

// ---- the access token ----

func TestTheTokenIsExchangedForTheSignedAssertionAndKeptUntilShortlyBeforeItEnds(t *testing.T) {
	r, logs := newRig(t, nil)
	ctx := context.Background()
	tok, err := r.token(ctx, "")
	if err != nil || tok != accessCanary+"1" {
		t.Fatalf("%q %v", tok, err)
	}
	tokens, _ := r.f.requests()
	if len(tokens) != 1 || tokens[0].ContentType != "application/x-www-form-urlencoded" {
		t.Fatalf("%+v", tokens)
	}
	form := tokens[0].Form
	if form["grant_type"][0] != "urn:ietf:params:oauth:grant-type:jwt-bearer" || len(form) != 2 {
		t.Fatalf("%v", form)
	}
	checkJWT(t, form["assertion"][0], r.clock.now())
	// Kept: no second exchange for 49 minutes (an hour less the ten minutes it is renewed before).
	r.clock.add(49 * time.Minute)
	if tok, _ := r.token(ctx, ""); tok != accessCanary+"1" {
		t.Fatalf("renewed too early: %q", tok)
	}
	r.clock.add(2 * time.Minute)
	if tok, _ := r.token(ctx, ""); tok != accessCanary+"2" {
		t.Fatalf("not renewed: %q", tok)
	}
	if n, _ := r.f.requests(); len(n) != 2 || r.Stats().TokenRefresh != 2 {
		t.Fatalf("%d exchanges, stats %+v", len(n), r.Stats())
	}
	if strings.Contains(logs.String(), accessCanary) || strings.Contains(logs.String(), "BEGIN") || strings.Contains(logs.String(), "assertion") {
		t.Fatalf("a token reached the log:\n%s", logs.String())
	}
}

func TestAnAccessTokenTheServiceRefusedIsReplacedOnceNotByEveryCaller(t *testing.T) {
	r, _ := newRig(t, nil)
	ctx := context.Background()
	first, _ := r.token(ctx, "")
	second, err := r.token(ctx, first) // FCM said 401 to `first`
	if err != nil || second == first {
		t.Fatalf("%q %q %v", first, second, err)
	}
	if again, _ := r.token(ctx, first); again != second { // another push that also got 401 for `first` uses the replacement
		t.Fatalf("exchanged again: %q", again)
	}
	if n, _ := r.f.requests(); len(n) != 2 {
		t.Fatalf("%d exchanges", len(n))
	}
}

func TestPushesThatFindNoTokenShareOneExchange(t *testing.T) {
	r, _ := newRig(t, nil)
	r.f.tokenFn = func(int, http.ResponseWriter, *http.Request) bool { time.Sleep(50 * time.Millisecond); return false }
	var wg sync.WaitGroup
	for range 8 {
		wg.Add(1)
		go func() {
			defer wg.Done()
			if tok, err := r.token(context.Background(), ""); err != nil || tok != accessCanary+"1" {
				t.Errorf("%q %v", tok, err)
			}
		}()
	}
	wg.Wait()
	if n, _ := r.f.requests(); len(n) != 1 {
		t.Fatalf("%d exchanges for 8 pushes", len(n))
	}
}

func TestEachWayTheTokenEndpointCanFail(t *testing.T) {
	cases := []struct {
		name string
		fn   func(int, http.ResponseWriter, *http.Request) bool
		want string
	}{
		{"an error answer", func(_ int, w http.ResponseWriter, _ *http.Request) bool {
			w.WriteHeader(400)
			w.Write([]byte(`{"error":"invalid_grant","error_description":"Invalid JWT Signature BEGINSECRET"}`))
			return true
		}, "answered 400"},
		{"not json", func(_ int, w http.ResponseWriter, _ *http.Request) bool { w.Write([]byte("<html>")); return true }, "not an access token"},
		{"no token", func(_ int, w http.ResponseWriter, _ *http.Request) bool {
			w.Write([]byte(`{"expires_in":3600,"token_type":"Bearer"}`))
			return true
		}, "not an access token"},
		{"no lifetime", func(_ int, w http.ResponseWriter, _ *http.Request) bool {
			w.Write([]byte(`{"access_token":"x","token_type":"Bearer"}`))
			return true
		}, "not an access token"},
		{"another type", func(_ int, w http.ResponseWriter, _ *http.Request) bool {
			w.Write([]byte(`{"access_token":"x","expires_in":3600,"token_type":"MAC"}`))
			return true
		}, "not an access token"},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			r, logs := newRig(t, nil)
			r.f.tokenFn = c.fn
			_, err := r.token(context.Background(), "")
			if err == nil || !strings.Contains(err.Error(), c.want) || strings.Contains(err.Error(), "BEGINSECRET") {
				t.Fatalf("%v", err)
			}
			if got := r.Ring(context.Background(), target(testToken), ring()); got != push.ErrUnavailable {
				t.Fatalf("a push without an access token: %v", got)
			}
			if _, sends := r.f.requests(); len(sends) != 0 || strings.Contains(logs.String(), "BEGINSECRET") {
				t.Fatalf("%d sends; %s", len(sends), logs.String())
			}
		})
	}
}

func TestATokenEndpointThatIsDownOrNotAURLIsAnError(t *testing.T) {
	r, _ := newRig(t, nil)
	r.f.srv.Close()
	if _, err := r.token(context.Background(), ""); err == nil || !strings.Contains(err.Error(), "could not be reached") {
		t.Fatalf("%v", err)
	}
	r, _ = newRig(t, func(c *Config) { c.TokenURL = "http://[::1" })
	if _, err := r.token(context.Background(), ""); err == nil || !strings.Contains(err.Error(), "not a URL") {
		t.Fatalf("%v", err)
	}
}

func TestRunObtainsTheTokenAtOnceAndRenewsItBeforeItEnds(t *testing.T) {
	r, logs := newRig(t, func(c *Config) { c.RunEvery = 5 * time.Millisecond })
	r.f.expires = 1200 // twenty minutes: renewed once ten are gone
	ctx, cancel := context.WithCancel(context.Background())
	done := make(chan struct{})
	go func() { r.Run(ctx); close(done) }()
	waitFor(t, func() bool { return r.Stats().TokenRefresh == 1 }) // kept, not just asked for: the clock moves only now
	r.clock.add(11 * time.Minute)
	waitFor(t, func() bool { return r.Stats().TokenRefresh == 2 })
	cancel()
	<-done
	// A failing endpoint is logged and tried again; Run goes on.
	r2, logs2 := newRig(t, func(c *Config) { c.RunEvery = 5 * time.Millisecond })
	r2.f.tokenFn = func(n int, w http.ResponseWriter, _ *http.Request) bool {
		if n == 1 {
			w.WriteHeader(500)
			return true
		}
		return false
	}
	ctx2, cancel2 := context.WithCancel(context.Background())
	done2 := make(chan struct{})
	go func() { r2.Run(ctx2); close(done2) }()
	waitFor(t, func() bool { n, _ := r2.f.requests(); return len(n) >= 2 })
	cancel2()
	<-done2
	if !strings.Contains(logs2.String(), "push_token_failed") || strings.Contains(logs.String(), accessCanary) || strings.Contains(logs2.String(), accessCanary) {
		t.Fatalf("%s", logs2.String())
	}
}

func waitFor(t *testing.T, cond func() bool) {
	t.Helper()
	deadline := time.Now().Add(5 * time.Second)
	for !cond() {
		if time.Now().After(deadline) {
			t.Fatal("never")
		}
		time.Sleep(2 * time.Millisecond)
	}
}

// ---- sending ----

func TestACallPushIsAHighPriorityDataMessageWithTheCallAsItsCollapseKey(t *testing.T) {
	r, logs := newRig(t, nil)
	if err := r.Ring(context.Background(), target(testToken), ring()); err != nil {
		t.Fatal(err)
	}
	_, sends := r.f.requests()
	if len(sends) != 1 {
		t.Fatalf("%d sends", len(sends))
	}
	s := sends[0]
	if s.Path != "/v1/projects/photonvox-test/messages:send" || s.Authorization != "Bearer "+accessCanary+"1" || s.ContentType != "application/json; charset=UTF-8" {
		t.Fatalf("%s %q %q", s.Path, s.Authorization, s.ContentType)
	}
	var got map[string]any
	if err := json.Unmarshal(s.Body, &got); err != nil {
		t.Fatal(err)
	}
	want := map[string]any{"message": map[string]any{
		"token":   testToken,
		"data":    map[string]any{"t": "call", "c": callID, "n": "+15551234567", "name": "Ada Park"},
		"android": map[string]any{"priority": "HIGH", "ttl": "30s", "collapse_key": callID},
	}}
	if fmt.Sprint(got) != fmt.Sprint(want) {
		t.Fatalf("\n%v\nwant\n%v", got, want)
	}
	if st := r.Stats(); !st.Enabled || st.Sent != 1 || st.Failed != 0 || st.Canceled != 0 {
		t.Fatalf("%+v", st)
	}
	l := logs.String()
	if !strings.Contains(l, `"event":"push_sent"`) || !strings.Contains(l, callID) || !strings.Contains(l, "6a9e2f14") ||
		!strings.Contains(l, target(testToken).Push.Token.Hash()) {
		t.Fatalf("the log line is missing what it should name:\n%s", l)
	}
	for _, never := range []string{testToken, accessCanary, "Ada Park", "15551234567", device} {
		if strings.Contains(l, never) {
			t.Errorf("a log line holds %q:\n%s", never, l)
		}
	}
}

func TestACancelPushReplacesTheCallsMessageAndStaysAMinute(t *testing.T) {
	r, _ := newRig(t, nil)
	if err := r.Cancel(context.Background(), target(testToken), callID, push.Answered); err != nil {
		t.Fatal(err)
	}
	_, sends := r.f.requests()
	var got map[string]map[string]any
	json.Unmarshal(sends[0].Body, &got)
	android := got["message"]["android"].(map[string]any)
	if fmt.Sprint(got["message"]["data"]) != fmt.Sprint(map[string]any{"t": "cancel", "c": callID, "r": "answered"}) || android["collapse_key"] != callID ||
		android["priority"] != "HIGH" || android["ttl"] != "60s" {
		t.Fatalf("%v", got)
	}
	if st := r.Stats(); st.Canceled != 1 || st.Sent != 0 {
		t.Fatalf("%+v", st)
	}
}

func TestTheWordThatADeviceWasSignedOutWaitsFourWeeksForThePhone(t *testing.T) {
	r, _ := newRig(t, nil)
	if err := r.SignedOut(context.Background(), target(testToken)); err != nil {
		t.Fatal(err)
	}
	_, sends := r.f.requests()
	var got map[string]map[string]any
	json.Unmarshal(sends[0].Body, &got)
	android := got["message"]["android"].(map[string]any)
	if fmt.Sprint(got["message"]["data"]) != fmt.Sprint(map[string]any{"t": "signed_out"}) || android["priority"] != "HIGH" || android["ttl"] != "2419200s" {
		t.Fatalf("%v", got)
	}
	if st := r.Stats(); st.Canceled != 0 || st.Sent != 0 {
		t.Fatalf("%+v", st) // neither a call nor a cancel
	}
}

func TestAShortTimeToLiveIsAtLeastASecond(t *testing.T) {
	r, _ := newRig(t, nil)
	c := ring()
	c.TTL = 0
	r.Ring(context.Background(), target(testToken), c)
	_, sends := r.f.requests()
	if !strings.Contains(string(sends[0].Body), `"ttl":"1s"`) {
		t.Fatalf("%s", sends[0].Body)
	}
}

func fcmError(w http.ResponseWriter, status int, grpc, code string) {
	w.WriteHeader(status)
	details := ""
	if code != "" {
		details = fmt.Sprintf(`,"details":[{"@type":"type.googleapis.com/google.firebase.fcm.v1.FcmError","errorCode":%q}]`, code)
	}
	fmt.Fprintf(w, `{"error":{"code":%d,"message":"x","status":%q%s}}`, status, grpc, details)
}

func TestAServerErrorIsTriedAgainAfterTheBackoff(t *testing.T) {
	r, _ := newRig(t, nil)
	r.f.sendFn = func(n int, w http.ResponseWriter, _ *http.Request) bool {
		if n <= 2 {
			fcmError(w, 503, "UNAVAILABLE", "UNAVAILABLE")
			return true
		}
		return false
	}
	if err := r.Ring(context.Background(), target(testToken), ring()); err != nil {
		t.Fatal(err)
	}
	if w := r.slept(); len(w) != 2 || w[0] != 200*time.Millisecond || w[1] != 600*time.Millisecond {
		t.Fatalf("waits %v", w)
	}
	if st := r.Stats(); st.Sent != 1 || st.Retried != 2 || st.Failed != 0 {
		t.Fatalf("%+v", st)
	}
}

func TestAServerThatKeepsFailingGivesUpAfterThreeAttempts(t *testing.T) {
	r, logs := newRig(t, nil)
	r.f.sendFn = func(_ int, w http.ResponseWriter, _ *http.Request) bool {
		fcmError(w, 500, "INTERNAL", "")
		return true
	}
	if err := r.Ring(context.Background(), target(testToken), ring()); err != push.ErrUnavailable {
		t.Fatalf("%v", err)
	}
	if _, sends := r.f.requests(); len(sends) != 3 {
		t.Fatalf("%d attempts", len(sends))
	}
	if st := r.Stats(); st.Failed != 1 || st.Retried != 2 || st.Sent != 0 || st.InvalidTokens != 0 {
		t.Fatalf("%+v", st)
	}
	if !r.Can(target(testToken)) {
		t.Fatal("a server error is not the token's fault")
	}
	if !strings.Contains(logs.String(), `"event":"push_failed"`) || strings.Contains(logs.String(), testToken) {
		t.Fatalf("%s", logs.String())
	}
}

func TestATooManyRequestsAnswerIsWaitedOutWithinTheCap(t *testing.T) {
	r, _ := newRig(t, nil)
	r.f.sendFn = func(n int, w http.ResponseWriter, _ *http.Request) bool {
		if n == 1 {
			w.Header().Set("Retry-After", "1")
			fcmError(w, 429, "RESOURCE_EXHAUSTED", "QUOTA_EXCEEDED")
			return true
		}
		return false
	}
	if err := r.Ring(context.Background(), target(testToken), ring()); err != nil {
		t.Fatal(err)
	}
	if w := r.slept(); len(w) != 1 || w[0] != time.Second {
		t.Fatalf("waits %v", w)
	}
}

func TestARetryAfterLongerThanTheCapIsNotWaitedFor(t *testing.T) {
	r, _ := newRig(t, nil)
	r.f.sendFn = func(_ int, w http.ResponseWriter, _ *http.Request) bool {
		w.Header().Set("Retry-After", "120")
		fcmError(w, 429, "RESOURCE_EXHAUSTED", "QUOTA_EXCEEDED")
		return true
	}
	if err := r.Ring(context.Background(), target(testToken), ring()); err != push.ErrUnavailable {
		t.Fatalf("%v", err)
	}
	if _, sends := r.f.requests(); len(sends) != 1 || len(r.slept()) != 0 {
		t.Fatalf("%d attempts, waits %v", len(sends), r.slept())
	}
}

func TestRetryAfterIsSecondsOrADate(t *testing.T) {
	now := time.Date(2026, 12, 20, 12, 0, 0, 0, time.UTC)
	for v, want := range map[string]time.Duration{"": 0, "3": 3 * time.Second, "0": 0, "-1": 0, "soon": 0,
		now.Add(5 * time.Second).Format(http.TimeFormat): 5 * time.Second, now.Add(-time.Hour).Format(http.TimeFormat): 0} {
		if got := retryAfter(v, now); got != want {
			t.Errorf("%q: %v, want %v", v, got, want)
		}
	}
}

func TestAConnectionFailureIsTriedAgainAndThenGivenUp(t *testing.T) {
	r, logs := newRig(t, nil)
	if _, err := r.token(context.Background(), ""); err != nil {
		t.Fatal(err)
	}
	r.url = "http://127.0.0.1:1/v1/projects/photonvox-test/messages:send" // nothing listens
	if err := r.Ring(context.Background(), target(testToken), ring()); err != push.ErrUnavailable {
		t.Fatalf("%v", err)
	}
	if st := r.Stats(); st.Retried != 2 || st.Failed != 1 || len(r.slept()) != 2 {
		t.Fatalf("%+v %v", st, r.slept())
	}
	if strings.Contains(logs.String(), testToken) || strings.Contains(logs.String(), accessCanary) {
		t.Errorf("%s", logs.String())
	}
}

func TestA401GetsOneNewAccessTokenAtOnce(t *testing.T) {
	r, _ := newRig(t, nil)
	r.f.sendFn = func(n int, w http.ResponseWriter, _ *http.Request) bool {
		if n == 1 {
			fcmError(w, 401, "UNAUTHENTICATED", "")
			return true
		}
		return false
	}
	if err := r.Ring(context.Background(), target(testToken), ring()); err != nil {
		t.Fatal(err)
	}
	tokens, sends := r.f.requests()
	if len(tokens) != 2 || len(sends) != 2 || sends[0].Authorization != "Bearer "+accessCanary+"1" || sends[1].Authorization != "Bearer "+accessCanary+"2" {
		t.Fatalf("%d exchanges, sends %+v", len(tokens), sends)
	}
	if len(r.slept()) != 0 || r.Stats().Retried != 0 {
		t.Fatalf("a new access token is not a backoff: %v", r.slept())
	}
}

func TestA401ThatNothingFixesIsARejectionNotALoop(t *testing.T) {
	r, _ := newRig(t, nil)
	r.f.sendFn = func(_ int, w http.ResponseWriter, _ *http.Request) bool {
		fcmError(w, 401, "UNAUTHENTICATED", "")
		return true
	}
	if err := r.Ring(context.Background(), target(testToken), ring()); err != push.ErrRejected {
		t.Fatalf("%v", err)
	}
	if tokens, sends := r.f.requests(); len(tokens) != 2 || len(sends) != 2 {
		t.Fatalf("%d exchanges, %d sends", len(tokens), len(sends))
	}
}

func TestATokenFCMNoLongerKnowsIsDroppedAndOnlyThatToken(t *testing.T) {
	for name, fn := range map[string]func(http.ResponseWriter){
		"the error code": func(w http.ResponseWriter) { fcmError(w, 404, "NOT_FOUND", "UNREGISTERED") },
		"the status":     func(w http.ResponseWriter) { fcmError(w, 404, "NOT_FOUND", "") },
		"the code alone": func(w http.ResponseWriter) { fcmError(w, 400, "INVALID_ARGUMENT", "UNREGISTERED") },
	} {
		t.Run(name, func(t *testing.T) {
			r, logs := newRig(t, nil)
			r.f.sendFn = func(_ int, w http.ResponseWriter, _ *http.Request) bool { fn(w); return true }
			if !r.Can(target(testToken)) {
				t.Fatal("cannot at first")
			}
			if err := r.Ring(context.Background(), target(testToken), ring()); err != push.ErrTokenInvalid {
				t.Fatalf("%v", err)
			}
			if r.Can(target(testToken)) || !r.Can(target(otherToken)) {
				t.Fatal("the dropped token, and only it, is no longer offered")
			}
			other := target(testToken)
			other.Device = "d4e8a2c6-0b9f-4e13-a7d5-2c6e8b0f4a19"
			if !r.Can(other) {
				t.Fatal("another device with the same token string is its own question") // a token is a device's
			}
			if st := r.Stats(); st.InvalidTokens != 1 || st.Failed != 1 {
				t.Fatalf("%+v", st)
			}
			// Once dropped, nothing more is sent for it, and a cancel for it is no push.
			before, _ := r.f.requests()
			_ = before
			if err := r.Cancel(context.Background(), target(testToken), callID, push.Gone); err != push.ErrNoPush {
				t.Fatalf("%v", err)
			}
			if _, sends := r.f.requests(); len(sends) != 1 || strings.Contains(logs.String(), testToken) {
				t.Fatalf("%d sends", len(sends))
			}
		})
	}
}

func TestAMalformedOrForbiddenRequestIsRejectedAtOnceWithoutRetries(t *testing.T) {
	for _, status := range []int{400, 403, 418} {
		r, _ := newRig(t, nil)
		r.f.sendFn = func(_ int, w http.ResponseWriter, _ *http.Request) bool {
			fcmError(w, status, "INVALID_ARGUMENT", "SENDER_ID_MISMATCH")
			return true
		}
		if err := r.Ring(context.Background(), target(testToken), ring()); err != push.ErrRejected {
			t.Fatalf("%d: %v", status, err)
		}
		if _, sends := r.f.requests(); len(sends) != 1 || !r.Can(target(testToken)) {
			t.Fatalf("%d: %d attempts", status, len(sends))
		}
	}
	r, _ := newRig(t, nil)
	r.f.sendFn = func(_ int, w http.ResponseWriter, _ *http.Request) bool {
		w.WriteHeader(400)
		w.Write([]byte("not json"))
		return true
	}
	if err := r.Ring(context.Background(), target(testToken), ring()); err != push.ErrRejected {
		t.Fatalf("%v", err)
	}
}

func TestACanceledContextStopsTheWaitForARetry(t *testing.T) {
	ctx, cancel := context.WithCancel(context.Background())
	r, _ := newRig(t, nil)
	r.f.sendFn = func(_ int, w http.ResponseWriter, _ *http.Request) bool {
		cancel()
		fcmError(w, 503, "UNAVAILABLE", "")
		return true
	}
	if err := r.Ring(ctx, target(testToken), ring()); err != push.ErrUnavailable {
		t.Fatalf("%v", err)
	}
	if _, sends := r.f.requests(); len(sends) != 1 {
		t.Fatalf("%d attempts", len(sends))
	}
}

func TestTheAccessTokenFailingIsRetriedAsAnyFailureAndStopsWithTheContext(t *testing.T) {
	r, _ := newRig(t, nil)
	r.f.tokenFn = func(n int, w http.ResponseWriter, _ *http.Request) bool {
		if n <= 1 {
			w.WriteHeader(503)
			return true
		}
		return false
	}
	if err := r.Ring(context.Background(), target(testToken), ring()); err != nil {
		t.Fatal(err)
	}
	if st := r.Stats(); st.Retried != 1 || st.Sent != 1 {
		t.Fatalf("%+v", st)
	}
	ctx, cancel := context.WithCancel(context.Background())
	r2, _ := newRig(t, nil)
	r2.f.tokenFn = func(_ int, w http.ResponseWriter, _ *http.Request) bool { cancel(); w.WriteHeader(503); return true }
	if err := r2.Ring(ctx, target(testToken), ring()); err != push.ErrUnavailable {
		t.Fatalf("%v", err)
	}
}

func TestOnlyAnFCMTargetWithATokenCanBePushed(t *testing.T) {
	r, _ := newRig(t, nil)
	for _, tg := range []push.Target{{Device: device}, {Device: device, Push: registry.Push{Kind: "apns", Token: registry.NewPushToken(testToken)}},
		{Device: device, Push: registry.Push{Kind: "fcm"}}} {
		if r.Can(tg) || r.Ring(context.Background(), tg, ring()) != push.ErrNoPush || r.Cancel(context.Background(), tg, callID, push.Gone) != push.ErrNoPush {
			t.Fatalf("%+v", tg)
		}
	}
	if _, sends := r.f.requests(); len(sends) != 0 || r.Stats().Failed != 0 {
		t.Fatalf("%d sends, %+v", len(sends), r.Stats())
	}
}

func TestARequestThatCannotBeMadeIsRejected(t *testing.T) {
	r, _ := newRig(t, func(c *Config) { c.Endpoint = "http://[::1" })
	if err := r.Ring(context.Background(), target(testToken), ring()); err != push.ErrRejected {
		t.Fatalf("%v", err)
	}
}

func TestNewNeedsAnAccountAndFillsInTheProductionDefaults(t *testing.T) {
	if _, err := New(Config{}); err == nil {
		t.Fatal("no account")
	}
	if _, err := New(Config{Account: &Account{}}); err == nil {
		t.Fatal("an account that was not read")
	}
	s, err := New(Config{Account: account(t)})
	if err != nil {
		t.Fatal(err)
	}
	if s.url != "https://fcm.googleapis.com/v1/projects/photonvox-test/messages:send" || s.tokenURL != tokenURI || s.cfg.HTTP.Timeout != 10*time.Second ||
		s.cfg.MaxRetryAfter != 2*time.Second || s.cfg.RunEvery != time.Minute || len(s.cfg.Backoff) != 2 || s.now().IsZero() {
		t.Fatalf("%+v", s)
	}
	// The client never follows a redirect (the bearer token would go with it), and the real sleep sleeps and stops with its context.
	if err := s.cfg.HTTP.CheckRedirect(nil, nil); err != http.ErrUseLastResponse {
		t.Fatalf("%v", err)
	}
	if !s.cfg.Sleep(context.Background(), time.Millisecond) {
		t.Fatal("did not sleep")
	}
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	if s.cfg.Sleep(ctx, time.Hour) {
		t.Fatal("slept through a canceled context")
	}
}

func TestANetworkErrorLosesTheURLItNames(t *testing.T) {
	inner := fmt.Errorf("connection refused")
	if got := errNetwork(&url.Error{Op: "Post", URL: "https://fcm.googleapis.com/v1/projects/p/messages:send?key=SECRET", Err: inner}); got != inner {
		t.Fatalf("%v", got)
	}
	if got := errNetwork(inner); got != inner {
		t.Fatalf("%v", got)
	}
}

func TestFCMErrorCodes(t *testing.T) {
	for in, want := range map[string]string{
		"": "", "junk": "", `{}`: "", `{"error":{"status":"NOT_FOUND"}}`: "NOT_FOUND",
		`{"error":{"status":"NOT_FOUND","details":[{"@type":"x"},{"errorCode":"UNREGISTERED"}]}}`: "UNREGISTERED",
	} {
		if got := fcmErrorCode([]byte(in)); got != want {
			t.Errorf("%q: %q, want %q", in, got, want)
		}
	}
}

func TestADeviceIsNamedByItsFirstEightDigitsAndAShortIdWhole(t *testing.T) {
	if shortDevice(device) != "6a9e2f14" || shortDevice("abc") != "abc" {
		t.Fatal(shortDevice(device))
	}
}
