package config

import "testing"

func TestVersionDefaultsToDev(t *testing.T) {
	if Version != "dev" {
		t.Fatalf("Version = %q without -ldflags, want %q", Version, "dev")
	}
}
