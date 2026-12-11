package main

import (
	"bytes"
	"strings"
	"testing"

	"github.com/ConnorEhrgood/photonvox/gateway/internal/config"
)

func TestRun(t *testing.T) {
	cases := []struct {
		name   string
		args   []string
		code   int
		stdout string
		stderr string
	}{
		{"no arguments", nil, 0, "vox-gateway " + config.Version + "\n", ""},
		{"-version", []string{"-version"}, 0, "vox-gateway " + config.Version + "\n", ""},
		{"unknown flag", []string{"-nope"}, 2, "", "flag provided but not defined: -nope"},
		{"extra argument", []string{"serve"}, 2, "", `unexpected argument "serve"`},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			var out, errOut bytes.Buffer
			if code := run(c.args, &out, &errOut); code != c.code {
				t.Fatalf("exit code %d, want %d (stderr %q)", code, c.code, errOut.String())
			}
			if out.String() != c.stdout {
				t.Fatalf("stdout %q, want %q", out.String(), c.stdout)
			}
			if !strings.Contains(errOut.String(), c.stderr) {
				t.Fatalf("stderr %q does not contain %q", errOut.String(), c.stderr)
			}
		})
	}
}
