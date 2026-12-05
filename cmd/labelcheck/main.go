package main

import (
	"os"

	"labelcheck"
)

func main() {
	os.Exit(labelcheck.Main(os.Args[1:], os.Stdout, os.Stderr))
}
