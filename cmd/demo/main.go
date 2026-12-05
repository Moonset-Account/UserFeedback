// Command demo runs a fixed, synthetic acceptance scenario through the
// overloadwatch library and prints the extremes plus a tick-by-tick
// reproduction of a fully missed combination.
//
// It touches no network, no real account and no external system; every input
// is constructed in code.
package main

import (
	"fmt"
	"os"
)

func main() {
	if err := Run(os.Stdout, DemoConfig()); err != nil {
		fmt.Fprintf(os.Stderr, "demo: %v\n", err)
		os.Exit(1)
	}
}
