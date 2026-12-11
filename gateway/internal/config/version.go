// Package config holds vox-gateway's settings and the refusal rules for them (docs/A1-PLAN.md §10.2). P0 adds only the version.
package config

// Version is the commit the binary was built from, set at link time:
//
//	go build -ldflags "-X github.com/ConnorEhrgood/photonvox/gateway/internal/config.Version=<sha>" ./cmd/vox-gateway
//
// A binary built without it says "dev".
var Version = "dev"
