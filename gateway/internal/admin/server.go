package admin

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"log/slog"
	"net/http"
	"strings"
	"time"

	"github.com/ConnorEhrgood/photonvox/gateway/internal/registry"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/status"
)

// MaxBody is the largest request body: a PUT of every snapshot the schema accepts fits (contract/gateway/v1 README "Size").
const MaxBody = 16 << 20

// SignatureHeader carries the request's signature.
const SignatureHeader = "X-PhotonVox-Signature"

// Server is the admin API's handler.
type Server struct {
	Secrets []string        // the secret, then the previous one during a rotation
	Store   *registry.Store // PUT and DELETE go here
	Changed func(domain string)
	Status  func() status.Status
	Seen    func() map[string]string
	Version string
	Now     func() time.Time
	Log     *slog.Logger

	replay Replay
}

// route is one signed route: its method and its path, or a path prefix ending in / for the domain routes.
type route struct {
	method, path string
	serve        func(s *Server, w http.ResponseWriter, target string, body []byte)
}

var routes = []route{
	{http.MethodPut, "/v1/registry/", (*Server).put},
	{http.MethodDelete, "/v1/registry/", (*Server).delete},
	{http.MethodGet, "/v1/registry", func(s *Server, w http.ResponseWriter, _ string, _ []byte) {
		answer(w, 200, map[string]any{"domains": s.Store.Revisions()})
	}},
	{http.MethodGet, "/v1/status", func(s *Server, w http.ResponseWriter, _ string, _ []byte) { answer(w, 200, s.Status()) }},
	{http.MethodGet, "/v1/devices/seen", func(s *Server, w http.ResponseWriter, _ string, _ []byte) { answer(w, 200, s.Seen()) }},
}

func find(method, target string) *route {
	for i, r := range routes {
		prefix := strings.HasSuffix(r.path, "/")
		if r.method == method && (!prefix && target == r.path || prefix && strings.HasPrefix(target, r.path) && len(target) > len(r.path)) {
			return &routes[i]
		}
	}
	return nil
}

// ServeHTTP answers one admin request. The signature is checked against the request target exactly as sent (vox-api signs the path it
// requests, and the admin API uses no query strings). In order: the header (401), a nonce already used (401) and the route (404), all
// before the body is read; then the size (413), the MAC (401), and the route's own checks.
func (s *Server) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	now := s.Now()
	target := r.RequestURI
	if r.Method == http.MethodGet && (target == "/healthz" || target == "/readyz") {
		h := status.Health{Status: "up", Version: s.Version}
		code := 200
		if target == "/readyz" {
			h.Status = "ready"
			if !s.Store.Ready() {
				h.Status, code = "not_ready", 503
			}
		}
		answer(w, code, h)
		return
	}
	// Refused before the body is read: the connection closes after the answer, so net/http does not wait to drain a body.
	h, ok := ParseSignature(r.Header.Get(SignatureHeader), now)
	if !ok || s.replay.Seen(h.Nonce) {
		w.Header().Set("Connection", "close")
		refuse(w, 401, "the request is not signed, or not signed now")
		return
	}
	rt := find(r.Method, target)
	if rt == nil {
		w.Header().Set("Connection", "close")
		refuse(w, 404, "there is no such route")
		return
	}
	if r.ContentLength > MaxBody {
		w.Header().Set("Connection", "close")
		refuse(w, 413, "the body is larger than 16 MiB")
		return
	}
	body, err := io.ReadAll(http.MaxBytesReader(w, r.Body, MaxBody))
	if err != nil {
		if errors.As(err, new(*http.MaxBytesError)) {
			refuse(w, 413, "the body is larger than 16 MiB")
		} else {
			refuse(w, 400, "the body could not be read")
		}
		return
	}
	if !Verify(s.Secrets, h, r.Method, target, body) || !s.replay.First(h.Nonce, now) {
		refuse(w, 401, "the request is not signed, or not signed now")
		return
	}
	if err := s.Store.Contact(now); err != nil {
		s.Log.Warn("the last admin contact was not kept", "event", "contact_not_kept", "err", err)
	}
	rt.serve(s, w, target, body)
}

func (s *Server) put(w http.ResponseWriter, target string, body []byte) {
	domain := strings.TrimPrefix(target, "/v1/registry/")
	s.applied(w, "put", domain, s.Store.Put(domain, body))
}

func (s *Server) delete(w http.ResponseWriter, target string, body []byte) {
	domain := strings.TrimPrefix(target, "/v1/registry/")
	s.applied(w, "delete", domain, s.Store.Delete(domain, body))
}

// applied answers a PUT or DELETE and, when the registry changed, has open sessions checked again (revocation within seconds).
func (s *Server) applied(w http.ResponseWriter, what, domain string, a registry.Answer) {
	switch a.Status {
	case 200:
		answer(w, 200, map[string]int64{"revision": a.Revision})
	case 409:
		answer(w, 409, map[string]int64{"current": a.Revision})
	default:
		refuse(w, a.Status, a.Error)
	}
	level := slog.LevelInfo
	if a.Status >= 500 {
		level = slog.LevelError
	} else if a.Status != 200 {
		level = slog.LevelWarn
	}
	if registry.ValidDomain(domain) {
		s.Log.Log(context.Background(), level, "registry "+what, "event", "registry_"+what, "domain", domain, "status", a.Status, "revision", a.Revision,
			"field", a.Field, "changed", a.Changed)
	} else {
		s.Log.Log(context.Background(), level, "registry "+what, "event", "registry_"+what, "status", a.Status, "field", a.Field)
	}
	if a.Changed {
		s.Changed(domain)
	}
}

func answer(w http.ResponseWriter, code int, v any) {
	b, _ := json.Marshal(v) // every answer is plain data
	w.Header().Set("Content-Type", "application/json")
	w.Header().Set("Cache-Control", "no-store")
	w.WriteHeader(code)
	w.Write(b)
}

func refuse(w http.ResponseWriter, code int, sentence string) {
	answer(w, code, map[string]string{"error": sentence})
}
