// Command busreplay replays a synthetic JSON Script through the committer
// package and prints the commit sequence, first visible exception and
// peripheral access records. It is an offline verification driver only:
// all inputs are local synthetic scenarios and no bus/device is contacted.
package main

import (
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"os"

	"buscommitter"
)

func main() {
	os.Exit(execute(os.Args[1:], os.Stdout, os.Stderr))
}

// execute runs the CLI with the given arguments and writes reports to out /
// diagnostics to errOut. It returns the process exit code. It is split from
// main so the CLI behavior is covered by ordinary Go tests.
func execute(args []string, out, errOut io.Writer) int {
	fs := flag.NewFlagSet("busreplay", flag.ContinueOnError)
	fs.SetOutput(errOut)
	scenarioPath := fs.String("scenario", "", "path to a JSON replay Script")
	asJSON := fs.Bool("json", false, "print the full Result as indented JSON")
	if err := fs.Parse(args); err != nil {
		return 2
	}

	if *scenarioPath == "" {
		fmt.Fprintln(errOut, "usage: busreplay -scenario <script.json> [-json]")
		return 2
	}

	raw, err := os.ReadFile(*scenarioPath)
	if err != nil {
		fmt.Fprintf(errOut, "busreplay: read scenario %q: %v\n", *scenarioPath, err)
		return 1
	}

	var script committer.Script
	if err := json.Unmarshal(raw, &script); err != nil {
		fmt.Fprintf(errOut, "busreplay: parse scenario %q: %v\n", *scenarioPath, err)
		return 1
	}

	report, err := committer.RunScript(script)
	if err != nil {
		fmt.Fprintf(errOut, "busreplay: replay failed: %v\n", err)
		if report != nil {
			printHuman(out, report.Result)
		}
		return 1
	}

	res := report.Result
	if *asJSON {
		enc := json.NewEncoder(out)
		enc.SetIndent("", "  ")
		enc.SetEscapeHTML(false)
		if err := enc.Encode(res); err != nil {
			fmt.Fprintf(errOut, "busreplay: encode result: %v\n", err)
			return 1
		}
		return 0
	}
	printHuman(out, res)
	return 0
}

func printHuman(out io.Writer, res committer.Result) {
	fmt.Fprintf(out, "== commit sequence (%d) ==\n", len(res.CommitSequence))
	for _, c := range res.CommitSequence {
		line := fmt.Sprintf("  seq=%-3d op=%-12s outcome=%s", c.Seq, c.Op, c.Outcome)
		if c.Redirect {
			line += " branch_redirect=true"
		}
		if c.Periph != nil {
			line += fmt.Sprintf(" periph=%s addr=0x%x value=0x%x", c.Periph.Kind, c.Periph.Addr, c.Periph.Value)
		}
		if c.Fault != nil {
			line += fmt.Sprintf(" fault=%s(%s) req=%s", c.Fault.Code, c.Fault.Message, c.FaultRequestID)
		}
		fmt.Fprintln(out, line)
	}

	fmt.Fprintf(out, "== flushed (%d) ==\n", len(res.Flushed))
	for _, f := range res.Flushed {
		line := fmt.Sprintf("  seq=%-3d reason=%-18s by_seq=%d slot=%d gen=%d", f.Seq, f.Reason, f.BySeq, f.Slot, f.Generation)
		if f.DiscardedFault != nil {
			line += fmt.Sprintf(" discarded_fault=%s", f.DiscardedFault.Code)
		}
		fmt.Fprintln(out, line)
	}

	fmt.Fprintf(out, "== peripheral access records (%d) ==\n", len(res.Peripherals))
	for _, p := range res.Peripherals {
		fmt.Fprintf(out, "  #%d seq=%-3d %-5s addr=0x%-6x value=0x%x device_after=0x%x cleared=%v\n",
			p.Order, p.Seq, p.Kind, p.Addr, p.Value, p.DeviceAfter, p.ClearedRegs)
	}

	fmt.Fprintf(out, "== ignored completion events (%d) ==\n", len(res.Ignored))
	for _, ig := range res.Ignored {
		fmt.Fprintf(out, "  #%d request=%-6s reason=%-20s gen=%d %s\n", ig.Order, ig.RequestID, ig.Reason, ig.Generation, ig.Detail)
	}

	if res.FirstException != nil {
		fe := res.FirstException
		fmt.Fprintf(out, "== first visible exception: seq=%d op=%s req=%s code=%s ==\n",
			fe.Seq, fe.Op, fe.RequestID, fe.Fault.Code)
	} else {
		fmt.Fprintln(out, "== first visible exception: none ==")
	}

	fmt.Fprintf(out, "== final register state: %v ==\n", res.Registers)
	fmt.Fprintf(out, "== final device state: %v ==\n", res.Device)
	fmt.Fprintf(out, "submitted=%d committed=%d flushed=%d stopped=%t\n",
		res.Submitted, res.CommittedCount, res.FlushedCount, res.Stopped)
}
