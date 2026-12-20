package fcm

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"strings"
	"time"
)

// An access token is renewed once it has less than refreshBefore left (it lasts an hour), so no push waits for one: Run does it in the
// background, and a push that finds it too old does it first.
const refreshBefore = 10 * time.Minute

// maxTokenAnswer bounds what the token endpoint's answer may be.
const maxTokenAnswer = 16 << 10

// accessToken is a token good for pushes until exp - refreshBefore. It never prints.
type accessToken struct {
	v   string
	exp time.Time
}

// current is the cached token when it is still good at now, else "".
func (s *Sender) current(now time.Time) string {
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.tok.v != "" && now.Add(refreshBefore).Before(s.tok.exp) {
		return s.tok.v
	}
	return ""
}

// token is a good access token: the cached one, or a new one. `bad` is a token the push service just refused (401): when another push
// has already replaced it, that replacement is used instead of another exchange.
func (s *Sender) token(ctx context.Context, bad string) (string, error) {
	if v := s.current(s.now()); v != "" && v != bad {
		return v, nil
	}
	s.refreshMu.Lock() // one exchange at a time: the pushes that wait for it use its result
	defer s.refreshMu.Unlock()
	if v := s.current(s.now()); v != "" && v != bad {
		return v, nil
	}
	tok, err := s.exchange(ctx)
	if err != nil {
		return "", err
	}
	s.mu.Lock()
	s.tok = tok
	s.mu.Unlock()
	s.refreshed.Add(1)
	s.log.Info("a push access token was obtained", "event", "push_token_refreshed", "valid_s", int(tok.exp.Sub(s.now()).Seconds()))
	return tok.v, nil
}

// exchange trades a signed JWT for an access token at the account's token URI (or the Sender's override, for tests).
func (s *Sender) exchange(ctx context.Context) (accessToken, error) {
	jwt, err := s.cfg.Account.assertion(s.now())
	if err != nil {
		return accessToken{}, errors.New("the push access token's request could not be signed")
	}
	form := url.Values{"grant_type": {"urn:ietf:params:oauth:grant-type:jwt-bearer"}, "assertion": {jwt}}
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, s.tokenURL, strings.NewReader(form.Encode()))
	if err != nil {
		return accessToken{}, errors.New("the push token URL is not a URL")
	}
	req.Header.Set("Content-Type", "application/x-www-form-urlencoded")
	res, err := s.cfg.HTTP.Do(req)
	if err != nil {
		return accessToken{}, fmt.Errorf("the push token endpoint could not be reached: %w", errNetwork(err))
	}
	defer res.Body.Close()
	body, _ := io.ReadAll(io.LimitReader(res.Body, maxTokenAnswer))
	if res.StatusCode != http.StatusOK {
		// Google's error answers name the problem (invalid_grant: a key that was deleted) and never the key; only the status is kept.
		return accessToken{}, fmt.Errorf("the push token endpoint answered %d", res.StatusCode)
	}
	var out struct {
		AccessToken string `json:"access_token"`
		ExpiresIn   int64  `json:"expires_in"`
		TokenType   string `json:"token_type"`
	}
	if json.Unmarshal(body, &out) != nil || out.AccessToken == "" || out.ExpiresIn <= 0 || !strings.EqualFold(out.TokenType, "Bearer") {
		return accessToken{}, errors.New("the push token endpoint's answer is not an access token")
	}
	return accessToken{v: out.AccessToken, exp: s.now().Add(time.Duration(out.ExpiresIn) * time.Second)}, nil
}

// errNetwork is a transport error without the URL it names (a *url.Error holds the request's URL, and Go prints it).
func errNetwork(err error) error {
	var ue *url.Error
	if errors.As(err, &ue) {
		return ue.Err
	}
	return err
}

// Run keeps the access token fresh until ctx ends: it is obtained at once (so the first push finds one) and renewed whenever less than
// refreshBefore is left, checked every minute. A failure is logged and tried again a minute later; pushes meanwhile try for themselves.
func (s *Sender) Run(ctx context.Context) {
	t := time.NewTicker(s.cfg.RunEvery)
	defer t.Stop()
	for {
		if s.current(s.now()) == "" {
			if _, err := s.token(ctx, ""); err != nil {
				s.log.Warn("a push access token could not be obtained", "event", "push_token_failed", "err", err)
			}
		}
		select {
		case <-ctx.Done():
			return
		case <-t.C:
		}
	}
}
