// Command prefixbeam-demo runs a small synthetic CTC prefix beam decoding
// scenario: a label run is split across a batch migration boundary, the last
// confirmed frame is replayed in a new batch, and the migrated trace is
// compared frame by frame against a single-pass decode.
//
// Run from the module root:
//
//	go run ./cmd/prefixbeam-demo
package main

import (
	"fmt"
	"math/big"
	"os"

	pb "prefixbeam"
)

func main() {
	// Vocabulary order is the tie-break order: blank "-" first, then "a", "b".
	cfg := pb.Config{
		Table: pb.SymbolTable{Symbols: []string{"-", "a", "b"}, BlankID: 0},
		K:     4,
	}

	// Synthetic frames as exact rationals. The sequence is
	//   b | a a a | (blank 3/4, a 1/4) | a a a | blank
	// The CTC reduction maps the one-hot runs to the prefix "baa": the blank
	// mass at frame 4 separates the two runs of the same label "a". Frame 4
	// is the last confirmed frame at the migration cut and carries a mixed
	// rational distribution so both ending-state weights are exercised.
	frames := []pb.Frame{
		oneHot(3, 2),                       // 0: b
		oneHot(3, 1),                       // 1: a
		oneHot(3, 1),                       // 2: a
		oneHot(3, 1),                       // 3: a
		frame([]string{"3/4", "1/4", "0"}), // 4: mixed blank/a (migration cut)
		oneHot(3, 1),                       // 5: a
		oneHot(3, 1),                       // 6: a
		oneHot(3, 1),                       // 7: a
		frame([]string{"1", "0", "0"}),     // 8: blank
	}

	oneShot, err := pb.Decode(cfg, frames)
	if err != nil {
		fatal(err)
	}

	fmt.Println("== one-shot decode: per-frame ranked beam ==")
	for _, res := range oneShot {
		fmt.Printf("frame %d:\n", res.FrameIndex)
		for rank, e := range res.Beam.Entries {
			fmt.Printf("  #%d %-8s blank=%-8s nonblank=%-8s total=%s\n",
				rank+1,
				e.Prefix.Format(cfg.Table, ""),
				e.Weight.Blank.RatString(),
				e.Weight.NonBlank.RatString(),
				e.Weight.Total().RatString())
		}
	}
	best, _ := oneShot[len(oneShot)-1].Beam.Best()
	fmt.Printf("final prefix: %q  total weight: %s\n\n",
		best.Prefix.Format(cfg.Table, ""), best.Weight.Total().RatString())

	// --- Migrate after frame 4 (the mixed blank/a frame) and replay it. ---
	sess, err := pb.NewSessionWithID("demo-session", cfg)
	if err != nil {
		fatal(err)
	}
	var migrated []pb.FrameResult
	for i := 0; i <= 4; i++ {
		res, err := sess.ProcessFrame(frames[i])
		if err != nil {
			fatal(err)
		}
		migrated = append(migrated, res)
	}
	handoff, err := sess.Handoff()
	if err != nil {
		fatal(err)
	}
	newSess, replay, err := pb.ReplayHandoff(handoff)
	if err != nil {
		fatal(err)
	}
	fmt.Printf("migration: replayed frame %d in a new batch; replay matches original: %v\n",
		replay.FrameIndex, pb.BeamEqual(replay.Beam, oneShot[4].Beam))
	migrated[4] = replay // the replay is the same frame result

	for i := 5; i < len(frames); i++ {
		res, err := newSess.ProcessFrame(frames[i])
		if err != nil {
			fatal(err)
		}
		migrated = append(migrated, res)
	}

	if pb.TraceEqual(migrated, oneShot) {
		fmt.Println("migration+replay trace: IDENTICAL prefixes and rational weights at every frame")
	} else {
		fmt.Println("migration+replay trace: MISMATCH")
		os.Exit(1)
	}

	// Show the handoff payload is an ordinary value that can be serialized.
	fmt.Printf("handoff: session=%q lastFrameIndex=%d confirmed=%d checkpointEntries=%d\n",
		handoff.SessionID, handoff.LastFrameIndex, handoff.ConfirmedCount,
		len(handoff.Checkpoint.Entries))
}

func frame(strings []string) pb.Frame {
	probs := make([]*big.Rat, len(strings))
	for i, s := range strings {
		probs[i] = pb.MustRat(s)
	}
	return pb.Frame{Probs: probs}
}

func oneHot(n, id int) pb.Frame {
	probs := make([]*big.Rat, n)
	for i := range probs {
		probs[i] = pb.Rat(0, 1)
	}
	probs[id] = pb.Rat(1, 1)
	return pb.Frame{Probs: probs}
}

func fatal(err error) {
	fmt.Fprintln(os.Stderr, "error:", err)
	os.Exit(1)
}
