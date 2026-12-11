module github.com/ConnorEhrgood/photonvox/gateway

// Built with the suite's pinned Go 1.27.4 at ~/.local/go (docs/A1-PLAN.md D18); `make test-gateway` checks it and sets GOTOOLCHAIN=local.
go 1.27

// The versions spike 2b proved (docs/SPIKES.md §2b). Required ahead of use: nothing imports them until P5 and P6, so `go mod tidy` drops them
// until then.
require (
	github.com/coder/websocket v1.8.16
	github.com/emiago/sipgo v1.7.5
)
