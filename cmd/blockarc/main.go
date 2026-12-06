// Command blockarc reads one 512-byte-block forensic archive sample and prints
// its provenance report. With -summary it prints a compact human-readable
// review; otherwise it prints indented JSON (the same *blockarc.Report that
// the library returns).
//
// Exit status:
//
//	0  read completed (a truncated archive is still a completed report;
//	   inspect the "truncated" and "unbound_extensions" fields)
//	1  hard format/IO error
//	2  bad command-line usage
package main

import (
	"encoding/json"
	"flag"
	"fmt"
	"os"
	"sort"
	"strings"

	"blockarc"
)

func main() {
	input := flag.String("input", "", "path to the 512-byte-block archive sample")
	summary := flag.Bool("summary", false, "print a human-readable forensic summary")
	flag.Parse()

	if *input == "" || flag.NArg() != 0 {
		fmt.Fprintln(os.Stderr, "usage: blockarc -input <archive-path> [-summary]")
		os.Exit(2)
	}

	rep, err := blockarc.ReadFile(*input)
	if err != nil {
		fmt.Fprintf(os.Stderr, "blockarc: %v\n", err)
		os.Exit(1)
	}

	if *summary {
		printSummary(rep)
		return
	}

	enc := json.NewEncoder(os.Stdout)
	enc.SetIndent("", "  ")
	if err := enc.Encode(rep); err != nil {
		fmt.Fprintf(os.Stderr, "blockarc: encode report: %v\n", err)
		os.Exit(1)
	}
}

func printSummary(r *blockarc.Report) {
	fmt.Printf("Exhibit:        %s\n", r.ExhibitID)
	fmt.Printf("Bytes read:     %d\n", r.BytesRead)
	fmt.Printf("End marker:      %v\n", r.EndMarker)
	fmt.Printf("Truncated:       %v\n", r.Truncated)
	fmt.Printf("Confirmed members: %d\n", len(r.Members))

	for _, m := range r.Members {
		fmt.Printf("\n  [#%d] name=%q\n", m.Index, m.Name)
		fmt.Printf("       size=%d (header %d)  time=%s (header epoch %d)\n",
			m.Size, m.HeaderSize, m.ModTime.UTC().Format("2006-01-02T15:04:05Z"),
			m.HeaderModTime.Unix())
		fmt.Printf("       header range  [%d, %d)  (block %d)\n",
			m.HeaderRange.Start, m.HeaderRange.End, m.HeaderOffset/blockarc.BlockSize+1)
		fmt.Printf("       content range [%d, %d)  (%d bytes)\n",
			m.ContentRange.Start, m.ContentRange.End, m.ContentRange.Length())
		fmt.Printf("       record range  [%d, %d)\n", m.RecordRange.Start, m.RecordRange.End)
		fmt.Printf("       field provenance (final value <- physical source):\n")
		for _, o := range m.Origins {
			where := sourceLabel(o)
			val := o.Value
			if runes := []rune(val); len(runes) > 60 {
				val = string(runes[:57]) + "..."
			}
			val = strings.ReplaceAll(val, "\n", `\n`)
			val = strings.ReplaceAll(val, "\t", `\t`)
			fmt.Printf("         - %-9s = %q\n", o.Field, val)
			fmt.Printf("             <- %s @offset %d", where, o.FieldOffset)
			if o.RecordLength > 0 {
				fmt.Printf(" (declared record %d bytes, entry #%d of extension seq %d, key %q)",
					o.RecordLength, o.EntryIndex, o.ExtensionSeq, o.OriginalKey)
			}
			fmt.Println()
		}
		if len(m.Extra) > 0 {
			keys := make([]string, 0, len(m.Extra))
			for k := range m.Extra {
				keys = append(keys, k)
			}
			sort.Strings(keys)
			fmt.Printf("       extension key/values:\n")
			for _, k := range keys {
				v := strings.ReplaceAll(m.Extra[k], "\n", `\n`)
				fmt.Printf("         %s = %s\n", k, v)
			}
		}
	}

	if len(r.GlobalExtensions) > 0 {
		fmt.Printf("\nGlobal extension blocks (all parsed): %d\n", len(r.GlobalExtensions))
		for _, g := range r.GlobalExtensions {
			fmt.Printf("  seq %d header=[%d,%d) payload=[%d,%d) entries=%d applied-to=%d complete=%v\n",
				g.Sequence, g.HeaderRange.Start, g.HeaderRange.End,
				g.PayloadRange.Start, g.PayloadRange.End, len(g.Entries),
				g.AppliedMemberCount, g.Complete)
		}
	}

	if len(r.Unbound) > 0 {
		fmt.Printf("\nUnbound extensions (%d, listed separately, never carried to another exhibit):\n", len(r.Unbound))
		for _, u := range r.Unbound {
			fmt.Printf("  - reason=%s kind=%s offset=%d\n    %s\n", u.Reason, u.Kind, u.Offset, u.Detail)
			if u.Block != nil {
				for _, e := range u.Block.Entries {
					v := strings.ReplaceAll(e.Value, "\n", `\n`)
					fmt.Printf("      entry #%d @%d len=%d key=%q value=%q\n", e.Index, e.RecordOffset, e.RecordLength, e.Key, v)
				}
			}
		}
	}

	for _, w := range r.Warnings {
		fmt.Printf("\nWarning: %s\n", w)
	}
}

func sourceLabel(o blockarc.FieldOrigin) string {
	switch o.Kind {
	case blockarc.OriginNormalHeader:
		return "normal 512-byte header"
	case blockarc.OriginGlobalExt:
		return "global extension record"
	case blockarc.OriginLocalExt:
		return "local extension record"
	default:
		return string(o.Kind)
	}
}
