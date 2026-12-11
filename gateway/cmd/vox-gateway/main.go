// vox-gateway: the PhotonVox app's calling gateway, one beside each FreeSWITCH instance (docs/ARCHITECTURE.md §18a, docs/A1-PLAN.md §10).
//
// P0 is a skeleton: it prints its version and exits. The service itself comes in P5 and P6.
//
//	vox-gateway            prints "vox-gateway <version>"
//	vox-gateway -version   the same
package main

import (
	"flag"
	"fmt"
	"io"
	"os"

	"github.com/ConnorEhrgood/photonvox/gateway/internal/config"
)

func main() {
	os.Exit(run(os.Args[1:], os.Stdout, os.Stderr))
}

// run is main without the process: it returns the exit code, so it can be tested.
func run(args []string, stdout, stderr io.Writer) int {
	fs := flag.NewFlagSet("vox-gateway", flag.ContinueOnError)
	fs.SetOutput(stderr)
	fs.Bool("version", false, "print the version and exit")
	if err := fs.Parse(args); err != nil {
		return 2
	}
	if fs.NArg() > 0 {
		fmt.Fprintf(stderr, "vox-gateway: unexpected argument %q\n", fs.Arg(0))
		return 2
	}
	fmt.Fprintf(stdout, "vox-gateway %s\n", config.Version)
	return 0
}
