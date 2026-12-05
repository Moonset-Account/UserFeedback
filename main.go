package labelcheck

import (
	"encoding/json"
	"fmt"
	"io"
	"os"
)

// Main is the reusable CLI entry point. It reads a problem JSON file, solves
// it, and writes either a human-readable summary or (with -json) the JSON
// report. It returns an exit code so it can be exercised directly from tests.
//
// Exit codes: 0 success, 1 solve error, 2 usage error, 3 read/parse error.
func Main(args []string, stdout, stderr io.Writer) int {
	jsonOut := false
	var path string
	for _, a := range args {
		switch a {
		case "-json":
			jsonOut = true
		default:
			if path != "" {
				fmt.Fprintln(stderr, "usage: labelcheck [-json] <problem.json>")
				return 2
			}
			path = a
		}
	}
	if path == "" {
		fmt.Fprintln(stderr, "usage: labelcheck [-json] <problem.json>")
		return 2
	}
	data, err := os.ReadFile(path)
	if err != nil {
		fmt.Fprintf(stderr, "read: %v\n", err)
		return 3
	}
	p, err := ProblemFromJSON(data)
	if err != nil {
		fmt.Fprintf(stderr, "parse: %v\n", err)
		return 3
	}
	rep, err := Solve(p)
	if err != nil {
		fmt.Fprintf(stderr, "solve: %v\n", err)
		return 1
	}
	if jsonOut {
		enc := json.NewEncoder(stdout)
		enc.SetIndent("", "  ")
		if err := enc.Encode(rep); err != nil {
			fmt.Fprintf(stderr, "encode: %v\n", err)
			return 1
		}
		return 0
	}
	fmt.Fprint(stdout, rep.String())
	return 0
}
