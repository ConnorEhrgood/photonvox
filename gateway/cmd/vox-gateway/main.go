// vox-gateway: the PhotonVox app's calling gateway, one beside each FreeSWITCH instance (docs/ARCHITECTURE.md §18a, docs/A1-PLAN.md §10).
//
//	vox-gateway            serves: devices on VOX_GATEWAY_PUBLIC_LISTEN (wss://), vox-api on VOX_GATEWAY_ADMIN_LISTEN
//	vox-gateway -check     checks the configuration and credentials, then exits (0 when they are good)
//	vox-gateway -version   prints "vox-gateway <version>"
//
// Settings come from the environment (/etc/vox-gateway.env), credentials from systemd's LoadCredential= (internal/config). SIGTERM or
// SIGINT drains (§10.9) and exits 0. P5 built the core; the SIP side (P6: internal/calls over internal/sipua) is the hub's session.Engine.
package main

import (
	"context"
	"flag"
	"fmt"
	"io"
	"net"
	"os"
	"os/signal"
	"syscall"

	"github.com/ConnorEhrgood/photonvox/gateway/internal/config"
	"github.com/ConnorEhrgood/photonvox/gateway/internal/logx"
)

func main() {
	ctx, stop := signal.NotifyContext(context.Background(), syscall.SIGINT, syscall.SIGTERM)
	code := run(ctx, os.Args[1:], os.Environ(), os.Stdout, os.Stderr)
	stop()
	os.Exit(code)
}

// run is main without the process: it returns the exit code, so it can be tested.
func run(ctx context.Context, args, environ []string, stdout, stderr io.Writer) int {
	fs := flag.NewFlagSet("vox-gateway", flag.ContinueOnError)
	fs.SetOutput(stderr)
	version := fs.Bool("version", false, "print the version and exit")
	check := fs.Bool("check", false, "check the configuration and credentials, then exit")
	if err := fs.Parse(args); err != nil {
		return 2
	}
	if fs.NArg() > 0 {
		fmt.Fprintf(stderr, "vox-gateway: unexpected argument %q\n", fs.Arg(0))
		return 2
	}
	if *version {
		fmt.Fprintf(stdout, "vox-gateway %s\n", config.Version)
		return 0
	}
	cfg, err := config.Load(environ)
	if err != nil {
		fmt.Fprintf(stderr, "vox-gateway: the configuration is refused:\n%v\n", err)
		return 2
	}
	cert, err := config.LoadCertificate(cfg.TLSCert, cfg.TLSKey)
	if err != nil {
		fmt.Fprintf(stderr, "vox-gateway: %v\n", err)
		return 2
	}
	if *check {
		fmt.Fprintf(stdout, "vox-gateway %s: the configuration is good\n", config.Version)
		return 0
	}
	log := logx.New(stdout, cfg.LogLevel)
	admin, err := net.Listen("tcp", cfg.AdminListen)
	if err != nil {
		log.Error("cannot listen for the admin API", "event", "listen_failed", "err", err)
		return 1
	}
	public, err := net.Listen("tcp", cfg.PublicListen)
	if err != nil {
		admin.Close()
		log.Error("cannot listen for devices", "event", "listen_failed", "err", err)
		return 1
	}
	if err := serve(ctx, cfg, cert, log, admin, public); err != nil {
		log.Error("stopped", "event", "stopped", "err", err)
		return 1
	}
	return 0
}
