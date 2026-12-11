module github.com/ConnorEhrgood/photonvox/gateway

// Built with the suite's pinned Go 1.27.4 at ~/.local/go (docs/A1-PLAN.md D18); `make test-gateway` checks it and sets GOTOOLCHAIN=local.
go 1.27

// The versions spike 2b proved (docs/SPIKES.md §2b). coder/websocket serves the devices (internal/session, P5). sipgo is required ahead
// of use for P6's internal/sipua: nothing imports it yet, so `go mod tidy` would drop it; do not run tidy before P6.
require (
	github.com/coder/websocket v1.8.16
	github.com/emiago/sipgo v1.7.5
)

// Tests only (docs/A1-PLAN.md P1, §17 item 15): internal/protocol's contract tests check contract/*/v1 with an independent JSON Schema
// validator. No package the binary is built from imports it.
require github.com/santhosh-tekuri/jsonschema/v6 v6.0.3

require golang.org/x/text v0.14.0 // indirect
