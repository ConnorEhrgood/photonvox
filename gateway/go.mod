module github.com/ConnorEhrgood/photonvox/gateway

// Built with Go 1.27.5 at ~/.local/go1.27.5 (docs/A1-PLAN.md D18, raised 2026-12-12 for GO-2026-7052 and GO-2026-7038); `make test-gateway` checks it and sets GOTOOLCHAIN=local.
go 1.27

// The versions spike 2b proved (docs/SPIKES.md §2b). coder/websocket serves the devices (internal/session, P5); sipgo is the SIP user
// agent towards FreeSWITCH (internal/sipua, P6). gobwas/ws is sipgo's WebSocket transport, raised by P6 from sipgo's v1.3.2 to v1.5.0 for
// GO-2026-6940 (an unbounded allocation from a peer-declared frame length; govulncheck found it reachable), and to v1.6.1 on 2026-12-23 (December audit
// DEP-9: GO-2026-7150, in compression, which is not used); sipua also names its dialer, so
// it sees the connection to FreeSWITCH drop. google/uuid makes call ids (sipgo's own choice). icholy/digest answers FreeSWITCH's
// challenges inside sipgo, and checks them in internal/fakefs (tests and vox-gateway-testbed only).
require (
	github.com/coder/websocket v1.8.16
	github.com/emiago/sipgo v1.7.5
	github.com/gobwas/ws v1.6.1
	github.com/google/uuid v1.6.0
	github.com/icholy/digest v1.2.0
	// Tests only (docs/A1-PLAN.md P1, §17 item 15): internal/protocol's contract tests check contract/*/v1 with an independent JSON Schema
	// validator. No package the binary is built from imports it.
	github.com/santhosh-tekuri/jsonschema/v6 v6.0.3
)

require (
	github.com/gobwas/httphead v0.1.0 // indirect
	golang.org/x/sync v0.25.0 // indirect
	golang.org/x/text v0.45.0 // indirect
)
