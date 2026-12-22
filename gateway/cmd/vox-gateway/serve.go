package main

import (
	"context"
	"crypto/rand"
	"crypto/tls"
	"errors"
	"log/slog"
	"net"
	"net/http"
	"net/netip"
	"path/filepath"
	"time"

	"github.com/ConnorEhrgood/photonvox/gateway/internal/admin"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/agentclient"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/calls"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/config"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/limits"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/presence"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/push"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/push/fcm"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/registry"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/session"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/sipua"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/status"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/turn"
)

// Intervals of the gateway's own housekeeping.
var (
	heartbeatEvery = 5 * time.Second  // /run/vox-gateway/status.json (§10.8)
	certEvery      = 60 * time.Second // the TLS pair is read again when it changed (§10.2)
	pruneEvery     = time.Minute      // forget refilled limit counts
)

// serve runs the gateway on the two listeners until ctx ends, then drains (§10.9): new sockets get 503 and idle sessions going_away; it
// waits for calls up to DRAIN_MAX, keeping the admin API up so a revocation still lands, unregisters every device, then closes both
// listeners. The SIP side (internal/calls over internal/sipua, P6) dials FreeSWITCH's apps profile from the start; presence
// (internal/presence, P11) polls vox-agent only while a device watches.
func serve(ctx context.Context, cfg *config.Config, cert *config.Certificate, log *slog.Logger, adminLn, publicLn net.Listener) error {
	started := time.Now()
	store, err := registry.Load(registry.Config{Dir: cfg.StateDir, InstanceID: cfg.InstanceID, Secrets: cfg.Secrets(), MaxSilence: cfg.MaxSilence})
	if err != nil {
		adminLn.Close()
		publicLn.Close()
		return err
	}
	counters := &status.Counters{}
	minter := &turn.Minter{Secret: cfg.TURNSecret.Reveal(), TTL: cfg.TURNTTL, STUN: cfg.STUNURLs, TURN: cfg.TURNURLs, Random: rand.Reader,
		Issued: func() { counters.TURNIssued.Add(time.Now()) }}
	callLimits := limits.NewCallLimits(limits.NewEmergency(cfg.Emergency))
	agent := &agentclient.Client{URL: cfg.AgentURL, Secret: cfg.AgentSecret.Reveal()}
	// Push (A3): with the FCM service account credential the gateway wakes an Android device whose app is closed; without it, none (D16).
	var pusher push.Pusher = push.NoPush{}
	var fcmSender *fcm.Sender
	if cfg.FCMAccount != nil {
		if fcmSender, err = fcm.New(fcm.Config{Account: cfg.FCMAccount, Log: log}); err != nil {
			adminLn.Close()
			publicLn.Close()
			return err
		}
		pusher = fcmSender
	}
	engine, err := calls.New(calls.Config{ParkCode: cfg.ParkCode, PickupTemplate: cfg.PickupCode,
		SIP: sipua.Config{FSWS: cfg.FSWS, UserAgent: "PhotonVox-gateway/" + config.Version, Log: log}},
		calls.Deps{Store: store, Limits: callLimits, ICE: minter.ICE, Agent: agent, Pusher: pusher, Log: log, Now: time.Now})
	if err != nil {
		adminLn.Close()
		publicLn.Close()
		return err
	}
	// Presence (P11): colleagues' states from the same agent, polled only while a device watches; the hub hands it presence_watch and
	// presence_unwatch, and the call engine everything else.
	pres := presence.New(presence.Config{}, presence.Deps{Agent: agent, Log: log, Now: time.Now})
	defer pres.Close()
	hub := session.NewHub(session.Config{Names: cfg.PublicNames, Origins: cfg.Origins, MaxSessions: cfg.MaxSessions, Features: Features()},
		session.Deps{Store: store, Engine: presence.Engine{Engine: engine, Presence: pres}, ICE: minter.ICE, Log: log, Counters: counters,
			Now: time.Now, Random: rand.Reader})
	engine.SetHub(hub)
	engine.SyncPush("") // the devices the registry wakes by push are registered with FreeSWITCH before any of them connects
	statusNow := func() status.Status {
		now := time.Now()
		domains, devices, lines := store.Counts()
		fs, callCounts := engine.Status()
		return status.Status{
			Version: config.Version, StartedAt: started.UTC().Format(status.TimeLayout), InstanceID: cfg.InstanceID, Draining: hub.Draining(),
			Registry: status.Registry{Domains: domains, Devices: devices, Lines: lines, Stale: store.Stale(now), LastAdminContact: status.Time(store.LastContact())},
			FS:       fs, Calls: callCounts,
			Sessions: hub.Sessions(), Security: counters.Security(now), TURN: status.TURN{Issued5m: counters.TURNIssued.Count(now)},
			TLS: status.TLS{NotAfter: cert.NotAfter().UTC().Format(status.TimeLayout)}, Presence: pres.Status(), Push: engine.PushStatus(),
		}
	}
	adminSrv := &http.Server{
		Handler: &admin.Server{Secrets: cfg.Secrets(), Store: store, Changed: func(d string) { go hub.Changed(d) }, Status: statusNow,
			Seen: hub.Seen, NoWake: engine.Unwakeable, Version: config.Version, Now: time.Now, Log: log},
		ReadHeaderTimeout: 5 * time.Second, ReadTimeout: time.Minute, WriteTimeout: time.Minute, MaxHeaderBytes: 16 << 10,
		ErrorLog: slog.NewLogLogger(log.Handler(), slog.LevelWarn), Protocols: http1Only(),
	}
	mux := http.NewServeMux()
	mux.Handle("GET /v1/device", hub)
	publicSrv := &http.Server{
		Handler: mux, TLSConfig: &tls.Config{GetCertificate: cert.GetCertificate, MinVersion: tls.VersionTLS12},
		ReadHeaderTimeout: 10 * time.Second, MaxHeaderBytes: 16 << 10, ErrorLog: slog.NewLogLogger(log.Handler(), slog.LevelDebug),
		Protocols: http1Only(), // WebSockets upgrade over HTTP/1.1; offering nothing else keeps the HTTP/2 server off the public port
	}
	// The public port before the upgrade (P12 security review, 2026-12-12). The hub's caps per address and in all apply only once a socket
	// is upgraded, so:
	//   - no keep-alive: the port's only use is one upgrade per connection, which is hijacked (net/http keeps a 101's Connection:
	//     Upgrade); any other answer (a 404, a 400 for a missing subprotocol) closes its connection instead of leaving it idle;
	//   - a connection's TLS handshake and request header are bounded by ReadHeaderTimeout (10 s);
	//   - and at most session.PendingPerIP connections from one address (an IPv6 /64), session.PendingTotal in all, are held until they
	//     upgrade or close: more are closed at accept, before their handshake (limits.Listener). Without that cap one address could open
	//     thousands of silent connections in a second (about 12 KB each) and hold each for those 10 s, past MemoryMax or LimitNOFILE.
	publicSrv.SetKeepAlivesEnabled(false)
	refusedLog := limits.NewBuckets(limits.Every(1, time.Minute)) // one log line a minute per address refused at accept
	pending := limits.NewListener(publicLn, session.PendingPerIP, session.PendingTotal, func(ip netip.Addr) {
		if refusedLog.Allow(limits.IPKey(ip), time.Now()) {
			log.Warn("connection refused before the upgrade", "event", "connection_refused", "ip", ip.String(),
				"why", "too many connections not yet upgraded")
		}
	})
	publicSrv.ConnState = func(c net.Conn, s http.ConnState) {
		if s == http.StateHijacked {
			pending.Upgraded(c)
		}
	}
	errs := make(chan error, 2)
	go func() { errs <- adminSrv.Serve(adminLn) }()
	go func() { errs <- publicSrv.ServeTLS(pending, "", "") }()
	background, stopBackground := context.WithCancel(context.Background())
	defer stopBackground()
	if fcmSender != nil {
		go fcmSender.Run(background) // the access token is obtained now and kept fresh, so the first push does not wait for one
	}
	go cert.Watch(background, certEvery, func(changed bool, err error) {
		if err != nil {
			log.Warn("the TLS certificate did not reload", "event", "tls_reload_failed", "err", err)
		} else {
			log.Info("the TLS certificate reloaded", "event", "tls_reloaded", "not_after", cert.NotAfter().UTC().Format(status.TimeLayout))
		}
	})
	go status.Heartbeat(background, filepath.Join(cfg.RuntimeDir, "status.json"), heartbeatEvery, statusNow, func(err error) {
		log.Warn("the status file was not written", "event", "heartbeat_failed", "err", err)
	})
	prune := pruneEvery
	go func() {
		t := time.NewTicker(prune)
		defer t.Stop()
		for {
			select {
			case <-background.Done():
				return
			case <-t.C:
				hub.Prune()
				callLimits.Prune(time.Now())
				refusedLog.Prune(time.Now())
			}
		}
	}()
	d, devices, _ := store.Counts()
	log.Info("serving", "event", "start", "version", config.Version, "instance_id", cfg.InstanceID, "admin", adminLn.Addr().String(),
		"public", publicLn.Addr().String(), "domains", d, "devices", devices, "ready", store.Ready(), "push", pusher.Stats().Enabled)

	var failed error
	select {
	case <-ctx.Done():
	case failed = <-errs:
		log.Error("a listener stopped", "event", "listener_failed", "err", failed)
	}
	// The drain (§10.9): new sockets 503, idle sessions going_away, INVITEs to devices 480, new calls but emergency calls refused; calls
	// are waited for up to DRAIN_MAX, then whatever is left but an emergency call is ended and every device unregistered, paced.
	drain, cancel := context.WithTimeout(context.Background(), cfg.DrainMax)
	hub.Drain(drain)
	engine.Shutdown(drain)
	cancel()
	shut, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	publicSrv.Shutdown(shut)
	adminSrv.Shutdown(shut)
	status.Write(filepath.Join(cfg.RuntimeDir, "status.json"), statusNow())
	log.Info("stopped", "event", "stop")
	if failed != nil && !errors.Is(failed, http.ErrServerClosed) {
		return failed
	}
	return nil
}

// Features are what the gateway announces in hello: the call engine's (hold, dtmf, transfer, park) and presence's (P11: presence; P6c:
// presence_stale).
func Features() []string { return append(calls.Features(), presence.Features()...) }

// http1Only is HTTP/1.1 alone, for both listeners.
func http1Only() *http.Protocols {
	p := new(http.Protocols)
	p.SetHTTP1(true)
	return p
}
