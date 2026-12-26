package fcm

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log/slog"
	"net/http"
	"strconv"
	"sync"
	"sync/atomic"
	"time"

	"github.com/ConnorEhrgood/photonvox/gateway/internal/push"
)

// Endpoint is FCM's HTTP v1 host; the request is POST <Endpoint>/v1/projects/<project_id>/messages:send.
const Endpoint = "https://fcm.googleapis.com"

// Config is what a Sender needs. Endpoint and TokenURL are the production hosts unless a test points them at its own server (they are not
// settings: nothing in the environment can send a device's token anywhere else).
type Config struct {
	Account  *Account
	Endpoint string           // default Endpoint
	TokenURL string           // default Account.TokenURI
	HTTP     *http.Client     // default: a client with a 10 s timeout and no redirects followed
	Log      *slog.Logger     // default: discards
	Now      func() time.Time // default time.Now
	// Sleep waits d or until ctx ends (false). Default: a timer. Tests record the waits and return at once.
	Sleep func(ctx context.Context, d time.Duration) bool
	// Backoff are the waits before each new attempt after a 5xx, a 429 or a connection failure: len(Backoff)+1 attempts at most. Default 200 ms
	// and 600 ms (the call is ringing: a push that takes seconds is no use). A Retry-After longer than MaxRetryAfter is not waited for.
	Backoff       []time.Duration
	MaxRetryAfter time.Duration // default 2 s
	RunEvery      time.Duration // how often Run looks at the access token; default a minute
}

// Sender sends pushes through FCM. It is safe for concurrent use.
type Sender struct {
	cfg      Config
	log      *slog.Logger
	url      string // the messages:send URL
	tokenURL string

	mu        sync.Mutex // guards tok and bad
	tok       accessToken
	refreshMu sync.Mutex      // one token exchange at a time
	bad       map[string]bool // device id + token hash that the push service no longer knows

	sent, canceled, failed, retried, invalid, refreshed atomic.Int64
}

// New makes a Sender for an account.
func New(cfg Config) (*Sender, error) {
	if cfg.Account == nil || cfg.Account.key == nil {
		return nil, errors.New("fcm: a service account is required")
	}
	if cfg.Endpoint == "" {
		cfg.Endpoint = Endpoint
	}
	if cfg.HTTP == nil {
		cfg.HTTP = &http.Client{Timeout: 10 * time.Second, CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}
	}
	if cfg.Now == nil {
		cfg.Now = time.Now
	}
	if cfg.Sleep == nil {
		cfg.Sleep = sleep
	}
	if cfg.Backoff == nil {
		cfg.Backoff = []time.Duration{200 * time.Millisecond, 600 * time.Millisecond}
	}
	if cfg.MaxRetryAfter == 0 {
		cfg.MaxRetryAfter = 2 * time.Second
	}
	if cfg.RunEvery == 0 {
		cfg.RunEvery = time.Minute
	}
	log := cfg.Log
	if log == nil {
		log = slog.New(slog.DiscardHandler)
	}
	s := &Sender{cfg: cfg, log: log, url: cfg.Endpoint + "/v1/projects/" + cfg.Account.ProjectID + "/messages:send", tokenURL: cfg.TokenURL,
		bad: map[string]bool{}}
	if s.tokenURL == "" {
		s.tokenURL = cfg.Account.TokenURI
	}
	return s, nil
}

func (s *Sender) now() time.Time { return s.cfg.Now() }

func sleep(ctx context.Context, d time.Duration) bool {
	t := time.NewTimer(d)
	defer t.Stop()
	select {
	case <-t.C:
		return true
	case <-ctx.Done():
		return false
	}
}

// badKey names a device's token for the set of tokens FCM no longer knows: the device and a digest of the token, so a rotated token is a new one.
func badKey(t push.Target) string { return t.Device + "/" + t.Push.Token.Hash() }

// Can: the target's kind is fcm, it has a token, and FCM has not said it no longer knows that token.
func (s *Sender) Can(t push.Target) bool {
	if t.Push.Kind != "fcm" || t.Push.Token.Empty() {
		return false
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	return !s.bad[badKey(t)]
}

// Ring sends the incoming-call push: a high-priority data message (t, c, n, name) whose time to live is the ring time and whose collapse key
// is the call, so a cancel sent for it replaces it in the push service when the device has not been reached yet.
func (s *Sender) Ring(ctx context.Context, t push.Target, c push.Call) error {
	err := s.send(ctx, t, c.ID, c.Data(), c.TTL)
	if err == nil {
		s.sent.Add(1)
	}
	return err
}

// cancelTTL is how long a cancel is kept for a device that cannot be reached: a call that ended is worth telling a little later, not for long.
const cancelTTL = time.Minute

// Cancel sends the cancel push for a call that ended before the device answered it (the app dismisses the call it showed).
func (s *Sender) Cancel(ctx context.Context, t push.Target, callID string, why push.Reason) error {
	err := s.send(ctx, t, callID, push.CancelData(callID, why), cancelTTL)
	if err == nil {
		s.canceled.Add(1)
	}
	return err
}

// signedOutTTL is how long the word that a device was signed out waits for a phone that is switched off: as long as FCM keeps a message at all.
const signedOutTTL = 28 * 24 * time.Hour

// SignedOut tells a device that is not connected that it was signed out.
func (s *Sender) SignedOut(ctx context.Context, t push.Target) error {
	return s.send(ctx, t, push.KindSignedOut, push.SignedOutData(), signedOutTTL)
}

// Stats are the counters since the start.
func (s *Sender) Stats() push.Stats {
	return push.Stats{Enabled: true, Sent: s.sent.Load(), Canceled: s.canceled.Load(), Failed: s.failed.Load(), Retried: s.retried.Load(),
		InvalidTokens: s.invalid.Load(), TokenRefresh: s.refreshed.Load()}
}

// message is the request body: https://firebase.google.com/docs/reference/fcm/rest/v1/projects.messages
type message struct {
	Message struct {
		Token   string            `json:"token"`
		Data    map[string]string `json:"data"`
		Android struct {
			Priority    string `json:"priority"`
			TTL         string `json:"ttl"`
			CollapseKey string `json:"collapse_key"`
		} `json:"android"`
	} `json:"message"`
}

func body(token, collapse string, data map[string]string, ttl time.Duration) []byte {
	var m message
	m.Message.Token, m.Message.Data = token, data
	m.Message.Android.Priority, m.Message.Android.CollapseKey = "HIGH", collapse
	m.Message.Android.TTL = strconv.FormatInt(int64(ttl/time.Second), 10) + "s"
	b, _ := json.Marshal(m)
	return b
}

// send makes the request, with the retries and the 401's one new token. The failure it returns is one of push's errors; what it logs names
// the call, the device and a digest of the token, never the token or the message.
func (s *Sender) send(ctx context.Context, t push.Target, collapse string, data map[string]string, ttl time.Duration) error {
	if !s.Can(t) {
		return push.ErrNoPush
	}
	payload := body(t.Push.Token.Reveal(), collapse, data, max(ttl, time.Second))
	start := s.now()
	var bad string // the access token FCM refused, once
	for attempt := 0; ; attempt++ {
		var wait time.Duration
		bearer, err := s.token(ctx, bad)
		if err == nil {
			if wait, err = s.once(ctx, bearer, payload); err == nil {
				s.log.Info("a push was sent", "event", "push_sent", "kind", data["t"], "call", collapse, "device", shortDevice(t.Device),
					"push_ref", t.Push.Token.Hash(), "attempts", attempt+1, "took_ms", s.now().Sub(start).Milliseconds())
				return nil
			}
			if errors.Is(err, errUnauthorized) && bad == "" {
				bad, attempt = bearer, attempt-1 // a new access token, at once, and not counted against the backoff
				continue
			}
		} else {
			err = fmt.Errorf("%w: %v", errRetry, err) // no access token just now: as any failure of the push service
		}
		if !errors.Is(err, errRetry) || attempt >= len(s.cfg.Backoff) || wait > s.cfg.MaxRetryAfter {
			return s.failedFor(t, collapse, data, err)
		}
		s.retried.Add(1)
		if !s.cfg.Sleep(ctx, max(wait, s.cfg.Backoff[attempt])) {
			return s.failedFor(t, collapse, data, ctx.Err())
		}
	}
}

func shortDevice(id string) string {
	if len(id) > 8 {
		return id[:8]
	}
	return id
}

// failedFor counts and logs a push that failed for good, and answers the error the engine reads.
func (s *Sender) failedFor(t push.Target, collapse string, data map[string]string, err error) error {
	s.failed.Add(1)
	out := push.ErrUnavailable
	switch {
	case errors.Is(err, errUnregistered):
		out = push.ErrTokenInvalid
		s.mu.Lock()
		s.bad[badKey(t)] = true
		s.mu.Unlock()
		s.invalid.Add(1)
	case errors.Is(err, errRejected), errors.Is(err, errUnauthorized):
		out = push.ErrRejected
	}
	s.log.Warn("a push failed", "event", "push_failed", "kind", data["t"], "call", collapse, "device", shortDevice(t.Device), "push_ref", t.Push.Token.Hash(),
		"why", out.Error(), "detail", err.Error())
	return out
}

// How one attempt ended.
var (
	errRetry        = errors.New("the push service did not take the message just now") // 5xx, 429, no answer
	errUnauthorized = errors.New("the push service did not accept the access token")   // 401: a new one, once
	errUnregistered = errors.New("the push service does not know the token")           // 404 UNREGISTERED
	errRejected     = errors.New("the push service refused the message")               // 400, 403 and the rest
)

// once makes one attempt. wait is the push service's Retry-After for a retryable failure.
func (s *Sender) once(ctx context.Context, bearer string, payload []byte) (wait time.Duration, err error) {
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, s.url, bytes.NewReader(payload))
	if err != nil {
		return 0, fmt.Errorf("%w: the request could not be made", errRejected)
	}
	req.Header.Set("Authorization", "Bearer "+bearer)
	req.Header.Set("Content-Type", "application/json; charset=UTF-8")
	res, err := s.cfg.HTTP.Do(req)
	if err != nil {
		return 0, fmt.Errorf("%w: %v", errRetry, errNetwork(err))
	}
	defer res.Body.Close()
	answer, _ := io.ReadAll(io.LimitReader(res.Body, 64<<10))
	if res.StatusCode == http.StatusOK {
		return 0, nil
	}
	reason := fcmErrorCode(answer)
	switch {
	case res.StatusCode == http.StatusUnauthorized:
		return 0, fmt.Errorf("%w: %d", errUnauthorized, res.StatusCode)
	case res.StatusCode == http.StatusNotFound || reason == "UNREGISTERED":
		return 0, fmt.Errorf("%w: %d %s", errUnregistered, res.StatusCode, reason)
	case res.StatusCode == http.StatusTooManyRequests || res.StatusCode >= 500:
		return retryAfter(res.Header.Get("Retry-After"), s.now()), fmt.Errorf("%w: %d %s", errRetry, res.StatusCode, reason)
	}
	return 0, fmt.Errorf("%w: %d %s", errRejected, res.StatusCode, reason)
}

// fcmErrorCode is the FCM error code of an error answer ({"error": {"status": "NOT_FOUND", "details": [{"errorCode": "UNREGISTERED"}]}}), or
// the status when it names none, or "".
func fcmErrorCode(answer []byte) string {
	var e struct {
		Error struct {
			Status  string `json:"status"`
			Details []struct {
				ErrorCode string `json:"errorCode"`
			} `json:"details"`
		} `json:"error"`
	}
	if json.Unmarshal(answer, &e) != nil {
		return ""
	}
	for _, d := range e.Error.Details {
		if d.ErrorCode != "" {
			return d.ErrorCode
		}
	}
	return e.Error.Status
}

// retryAfter reads a Retry-After header: whole seconds, or an HTTP date; 0 when there is none (or it is not either).
func retryAfter(v string, now time.Time) time.Duration {
	if n, err := strconv.Atoi(v); err == nil && n >= 0 {
		return time.Duration(n) * time.Second
	}
	if at, err := http.ParseTime(v); err == nil {
		return max(at.Sub(now), 0)
	}
	return 0
}

var _ push.Pusher = (*Sender)(nil)
