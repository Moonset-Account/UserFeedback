package prefixbeam_test

import (
	"encoding/json"
	"fmt"
	"math/rand"
	"strings"
	"testing"

	pb "prefixbeam"
)

// runIncremental feeds every frame to one long-lived session and returns the
// per-frame trace (equivalent to Decode for a deterministic kernel).
func runIncremental(t *testing.T, cfg pb.Config, frames []pb.Frame) []pb.FrameResult {
	t.Helper()
	s, err := pb.NewSessionWithID("incremental", cfg)
	if err != nil {
		t.Fatalf("NewSession: %v", err)
	}
	out := make([]pb.FrameResult, 0, len(frames))
	for i, f := range frames {
		res, err := s.ProcessFrame(f)
		if err != nil {
			t.Fatalf("ProcessFrame %d: %v", i, err)
		}
		out = append(out, res)
	}
	if got := s.Trace(); !pb.TraceEqual(got, out) {
		t.Fatal("session Trace() copy diverged from returned results")
	}
	return out
}

// runMigrationChain models the service re-batching a session: after processing
// frame index i marked in cutSet, the session is migrated to a brand-new
// batch (Handoff) and the last confirmed frame is replayed there. The
// returned slice has exactly one result per input frame: the result produced
// by the session that processed the frame originally; replay results are
// asserted equal to the originals at every cut.
func runMigrationChain(t *testing.T, cfg pb.Config, frames []pb.Frame, cutSet map[int]bool) []pb.FrameResult {
	t.Helper()
	sess, err := pb.NewSessionWithID("chain", cfg)
	if err != nil {
		t.Fatalf("NewSession: %v", err)
	}
	assembled := make([]pb.FrameResult, 0, len(frames))
	for i, f := range frames {
		res, err := sess.ProcessFrame(f)
		if err != nil {
			t.Fatalf("process frame %d: %v", i, err)
		}
		assembled = append(assembled, res)

		if cutSet[i] {
			departingBeam := sess.Beam()
			h, err := sess.Handoff()
			if err != nil {
				t.Fatalf("Handoff at frame %d: %v", i, err)
			}
			ns, replay, err := pb.ReplayHandoff(h)
			if err != nil {
				t.Fatalf("ReplayHandoff at frame %d: %v", i, err)
			}
			if !pb.BeamEqual(replay.Beam, res.Beam) {
				t.Fatalf("replay at frame %d beam differs from the original result\n"+
					"replay:\n%s\noriginal:\n%s", i,
					beamDump(replay.Beam, cfg.Table), beamDump(res.Beam, cfg.Table))
			}
			if !pb.BeamEqual(ns.Beam(), departingBeam) {
				t.Fatalf("restored session beam at frame %d differs from departing beam", i)
			}
			if ns.FrameCount() != i+1 {
				t.Fatalf("restored FrameCount=%d want %d", ns.FrameCount(), i+1)
			}
			if ns.ReplayPending() {
				t.Fatalf("replay flag still pending after ReplayLast")
			}
			sess = ns
		}
	}
	return assembled
}

func assertTraceMatchesOneShot(t *testing.T, label string, got, want []pb.FrameResult, table pb.SymbolTable) {
	t.Helper()
	if len(got) != len(want) {
		t.Fatalf("%s: trace length %d != one-shot %d", label, len(got), len(want))
	}
	for i := range want {
		if got[i].FrameIndex != want[i].FrameIndex {
			t.Fatalf("%s frame %d: FrameIndex %d != %d", label, i, got[i].FrameIndex, want[i].FrameIndex)
		}
		if !pb.BeamEqual(got[i].Beam, want[i].Beam) {
			t.Fatalf("%s: frame %d beam diverges from one-shot\n--- one-shot ---\n%s\n--- %s ---\n%s",
				label, i, beamDump(want[i].Beam, table), label, beamDump(got[i].Beam, table))
		}
	}
}

// splitSameLabelFrames is the prompt's motivating interleaving: a label run
// is split by a batch boundary, and in one variant a blank sits exactly at
// the boundary so the repeated label may or may not extend the prefix
// depending on the blank/non-blank state.
func splitSameLabelFrames() []pb.Frame {
	const n = 3
	return []pb.Frame{
		oneHotFrame(n, 2), // 0: b
		oneHotFrame(n, 1), // 1: a
		oneHotFrame(n, 1), // 2: a
		oneHotFrame(n, 1), // 3: a
		oneHotFrame(n, 0), // 4: blank  <- migration cut here (last confirmed frame is blank)
		oneHotFrame(n, 1), // 5: a
		oneHotFrame(n, 1), // 6: a
		oneHotFrame(n, 1), // 7: a
		oneHotFrame(n, 0), // 8: blank
	}
}

func TestSplitSameLabelAcrossMigration(t *testing.T) {
	cfg := testConfig(0, 4, "-", "a", "b")
	frames := splitSameLabelFrames()

	reference, err := pb.Decode(cfg, frames)
	if err != nil {
		t.Fatal(err)
	}
	best, ok := reference[len(reference)-1].Beam.Best()
	if !ok {
		t.Fatal("empty reference beam")
	}
	// Collapse-first reduction of b|aaa|-|aaa|-  =>  b a a = "baa".
	if !pb.PrefixEqual(best.Prefix, pb.Prefix{IDs: []int{2, 1, 1}}) {
		t.Fatalf("one-shot final prefix = %s (%s), want [b a a]",
			best.Prefix.String(), best.Prefix.Format(cfg.Table, "|"))
	}
	// The last frame is blank, so the unit mass is held in the Blank bucket
	// (the prefix itself is unchanged by the final blank emission).
	if best.Weight.Total().Cmp(mustRat(t, "1")) != 0 || best.Weight.Blank.Cmp(mustRat(t, "1")) != 0 {
		t.Fatalf("final weights blank=%s nonblank=%s total=%s, want blank=1 total=1",
			best.Weight.Blank.RatString(), best.Weight.NonBlank.RatString(), best.Weight.Total().RatString())
	}

	modes := map[string]map[int]bool{
		"no-migration":       {},
		"cut-at-blank-4":     {4: true},
		"cut-before-blank-3": {3: true},
		"cut-inside-run-6":   {6: true},
		"cuts-1-4-7":         {1: true, 4: true, 7: true},
		"every-frame":        allIndices(len(frames)),
	}
	for name, cuts := range modes {
		t.Run(name, func(t *testing.T) {
			inc := runIncremental(t, cfg, frames)
			assertTraceMatchesOneShot(t, "incremental", inc, reference, cfg.Table)

			chain := runMigrationChain(t, cfg, frames, cuts)
			assertTraceMatchesOneShot(t, name, chain, reference, cfg.Table)

			// Every frame's ranked prefix/weight sequence must be identical,
			// not only the final result.
			for i := range reference {
				if !pb.BeamEqual(chain[i].Beam, reference[i].Beam) {
					t.Fatalf("frame %d not identical", i)
				}
			}
		})
	}
}

func allIndices(n int) map[int]bool {
	m := make(map[int]bool, n)
	for i := 0; i < n; i++ {
		m[i] = true
	}
	return m
}

func TestWeightedScenarioAllModesFrameByFrame(t *testing.T) {
	cfg := testConfig(0, 3, "-", "a", "b")
	frames := []pb.Frame{
		weightsFrame(1, 2, 3),
		weightsFrame(2, 1, 1),
		weightsFrame(1, 1, 1),
		weightsFrame(3, 1, 2),
		weightsFrame(1, 4, 1),
		weightsFrame(2, 2, 1),
		weightsFrame(1, 1, 3),
		weightsFrame(5, 1, 2),
	}
	reference, err := pb.Decode(cfg, frames)
	if err != nil {
		t.Fatal(err)
	}
	assertTraceMatchesOneShot(t, "incremental", runIncremental(t, cfg, frames), reference, cfg.Table)

	for _, cuts := range []map[int]bool{
		{0: true},
		{3: true},
		{0: true, 3: true, 7: true},
		allIndices(len(frames)),
	} {
		chain := runMigrationChain(t, cfg, frames, cuts)
		assertTraceMatchesOneShot(t, fmt.Sprintf("cuts=%v", cuts), chain, reference, cfg.Table)
	}
}

// TestBatchRebatchingInterleavingAndReordering exercises the service model:
// two sessions share a batch with interleaved frames; one session is migrated
// mid-stream to a new batch and replayed; the other is migrated later. A
// third chunked re-batching rearranges assignment boundaries. Every session
// trace must equal its single-pass Decode trace frame by frame.
func TestBatchRebatchingInterleavingAndReordering(t *testing.T) {
	cfg := testConfig(0, 3, "-", "a", "b")
	s1 := []pb.Frame{
		weightsFrame(1, 2, 3),
		weightsFrame(2, 1, 1),
		oneHotFrame(3, 1),
		weightsFrame(1, 1, 1), // last confirmed frame of batch A for s1
		weightsFrame(3, 1, 2),
		oneHotFrame(3, 0),
		weightsFrame(1, 4, 1),
	}
	s2 := []pb.Frame{
		weightsFrame(1, 1, 1),
		weightsFrame(0, 1, 2),
		weightsFrame(2, 2, 1),
	}
	ref1, err := pb.Decode(cfg, s1)
	if err != nil {
		t.Fatal(err)
	}
	ref2, err := pb.Decode(cfg, s2)
	if err != nil {
		t.Fatal(err)
	}

	batchA := pb.NewBatch(cfg)
	if _, err := batchA.Add("s1"); err != nil {
		t.Fatal(err)
	}
	if _, err := batchA.Add("s2"); err != nil {
		t.Fatal(err)
	}
	if _, err := batchA.Add("s1"); err == nil {
		t.Fatal("duplicate session add should fail")
	}

	var trace1 []pb.FrameResult
	for i := 0; i < 4; i++ { // interleave s1 and s2 frames
		r, err := batchA.Process("s1", s1[i])
		if err != nil {
			t.Fatal(err)
		}
		trace1 = append(trace1, r)
		if i < len(s2) {
			if _, err := batchA.Process("s2", s2[i]); err != nil {
				t.Fatal(err)
			}
		}
	}
	if batchA.Len() != 2 {
		t.Fatalf("batchA len = %d want 2", batchA.Len())
	}

	// Migrate s1 out of batch A into a brand-new batch B.
	h1, err := batchA.Migrate("s1")
	if err != nil {
		t.Fatal(err)
	}
	if batchA.Has("s1") {
		t.Fatal("migrated session must be removed from source batch")
	}
	if _, err := batchA.Migrate("s1"); err == nil {
		t.Fatal("migrating unknown session should fail")
	}

	batchB := pb.NewBatch(cfg)
	s1b, err := batchB.Adopt(h1)
	if err != nil {
		t.Fatal(err)
	}
	replay1, err := s1b.ReplayLast()
	if err != nil {
		t.Fatal(err)
	}
	if !pb.BeamEqual(replay1.Beam, ref1[3].Beam) {
		t.Fatalf("batch replay of s1 frame 3 diverges:\n%s", beamDump(replay1.Beam, cfg.Table))
	}
	for i := 4; i < len(s1); i++ {
		r, err := batchB.Process("s1", s1[i])
		if err != nil {
			t.Fatal(err)
		}
		trace1 = append(trace1, r)
	}
	assertTraceMatchesOneShot(t, "batch-A+B s1", trace1, ref1, cfg.Table)

	// s2 stayed in batch A and its trace is untouched by s1 migration.
	s2Session, ok := batchA.Session("s2")
	if !ok {
		t.Fatal("s2 missing from batchA")
	}
	assertTraceMatchesOneShot(t, "batch-A s2", s2Session.Trace(), ref2, cfg.Table)

	// Migrate s2 to batch C and replay its last confirmed frame.
	h2, err := batchA.Migrate("s2")
	if err != nil {
		t.Fatal(err)
	}
	batchC := pb.NewBatch(cfg)
	s2c, err := batchC.Adopt(h2)
	if err != nil {
		t.Fatal(err)
	}
	replay2, err := s2c.ReplayLast()
	if err != nil {
		t.Fatal(err)
	}
	if !pb.BeamEqual(replay2.Beam, ref2[len(s2)-1].Beam) {
		t.Fatal("s2 replay diverged from one-shot last frame")
	}
	if batchA.Len() != 0 {
		t.Fatalf("batchA should be empty after both migrations, got %d", batchA.Len())
	}

	// Configuration mismatch across batches must be rejected.
	otherCfg := testConfig(0, 9, "-", "a", "b")
	batchD := pb.NewBatch(otherCfg)
	if _, err := batchD.Adopt(h1); err == nil {
		t.Fatal("adopting handoff with mismatched K should fail")
	}
	// Adopting into a batch that already has the id must fail.
	if _, err := batchB.Adopt(h1); err == nil {
		t.Fatal("duplicate adoption should fail")
	}
	if _, err := batchB.Process("ghost", s1[0]); err == nil {
		t.Fatal("processing unknown session should fail")
	}
}

// TestChunkedReorderingAcrossThreeBatches rearranges the same ordered frame
// stream across three independently created batches with migration+replay at
// two boundaries and compares the assembled trace to one-shot.
func TestChunkedReorderingAcrossThreeBatches(t *testing.T) {
	cfg := testConfig(1, 5, "a", "-", "b") // blank in the middle of the order
	frames := []pb.Frame{
		weightsFrame(2, 1, 3),
		oneHotFrame(3, 0),
		weightsFrame(1, 1, 1),
		oneHotFrame(3, 1),
		weightsFrame(4, 2, 1),
		oneHotFrame(3, 2),
		weightsFrame(1, 3, 2),
		weightsFrame(2, 2, 2),
	}
	ref, err := pb.Decode(cfg, frames)
	if err != nil {
		t.Fatal(err)
	}

	// Chunk boundaries after frames 2 and 5 (last processed indices).
	boundaries := map[int]bool{2: true, 5: true}
	chain := runMigrationChain(t, cfg, frames, boundaries)
	assertTraceMatchesOneShot(t, "three-batch chunks", chain, ref, cfg.Table)
}

// TestHandoffJSONRoundTrip verifies migration payloads survive a textual
// boundary (e.g. serialized between service batches) with exact rationals.
func TestHandoffJSONRoundTrip(t *testing.T) {
	cfg := testConfig(1, 2, "a", "-", "b")
	frames := []pb.Frame{
		weightsFrame(3, 1, 2),
		weightsFrame(1, 1, 1),
		oneHotFrame(3, 0),
		weightsFrame(2, 5, 3),
		oneHotFrame(3, 1),
		weightsFrame(7, 1, 2),
	}
	ref, err := pb.Decode(cfg, frames)
	if err != nil {
		t.Fatal(err)
	}
	s, err := pb.NewSessionWithID("json-session", cfg)
	if err != nil {
		t.Fatal(err)
	}
	for i := 0; i < 4; i++ {
		if _, err := s.ProcessFrame(frames[i]); err != nil {
			t.Fatal(err)
		}
	}
	h, err := s.Handoff()
	if err != nil {
		t.Fatal(err)
	}
	data, err := json.Marshal(h)
	if err != nil {
		t.Fatalf("marshal handoff: %v", err)
	}
	if !strings.Contains(string(data), "/") {
		t.Fatalf("expected exact rational text in JSON, got %s", data)
	}

	var h2 pb.Handoff
	if err := json.Unmarshal(data, &h2); err != nil {
		t.Fatalf("unmarshal handoff: %v\njson: %s", err, data)
	}
	if !pb.ConfigsEqual(h2.Config, cfg) || h2.SessionID != "json-session" {
		t.Fatalf("round-tripped handoff metadata wrong: %+v", h2)
	}
	ns, replay, err := pb.ReplayHandoff(h2)
	if err != nil {
		t.Fatalf("ReplayHandoff after JSON: %v", err)
	}
	if !pb.BeamEqual(replay.Beam, ref[3].Beam) {
		t.Fatal("JSON-roundtripped replay beam diverged")
	}
	if !pb.BeamEqual(ns.Beam(), s.Beam()) {
		t.Fatal("JSON-roundtripped restored beam diverged from departing beam")
	}
	for i := 4; i < len(frames); i++ {
		r, err := ns.ProcessFrame(frames[i])
		if err != nil {
			t.Fatal(err)
		}
		if !pb.BeamEqual(r.Beam, ref[i].Beam) {
			t.Fatalf("post-JSON frame %d diverged", i)
		}
	}
}

// TestRandomizedModesEquivalence fuzzes deterministic synthetic segments with
// small beams (active pruning and tie opportunities) and random migration
// cuts. All execution modes must agree frame by frame.
func TestRandomizedModesEquivalence(t *testing.T) {
	rng := rand.New(rand.NewSource(48391001))
	for iter := 0; iter < 80; iter++ {
		nSym := 2 + rng.Intn(4) // 2..5 vocabulary entries
		blankID := rng.Intn(nSym)
		names := make([]string, nSym)
		for i := range names {
			if i == blankID {
				names[i] = "-"
			} else {
				names[i] = "L" + fmt.Sprintf("%02d", i)
			}
		}
		k := 1 + rng.Intn(6) // 1..6
		cfg := testConfig(blankID, k, names...)
		T := 1 + rng.Intn(14) // 1..14 frames
		frames := make([]pb.Frame, T)
		for j := range frames {
			w := make([]int64, nSym)
			for i := range w {
				w[i] = int64(1 + rng.Intn(12)) // coarse weights -> exact ties
			}
			frames[j] = weightsFrame(w...)
		}

		ref, err := pb.Decode(cfg, frames)
		if err != nil {
			t.Fatalf("iter %d Decode: %v", iter, err)
		}
		inc := runIncremental(t, cfg, frames)
		if !pb.TraceEqual(inc, ref) {
			t.Fatalf("iter %d (nSym=%d blank=%d K=%d T=%d): incremental mismatch",
				iter, nSym, blankID, k, T)
		}

		cuts := map[int]bool{}
		for i := range frames {
			if rng.Intn(2) == 0 {
				cuts[i] = true
			}
		}
		chain := runMigrationChain(t, cfg, frames, cuts)
		if !pb.TraceEqual(chain, ref) {
			assertTraceMatchesOneShot(t, fmt.Sprintf("random-%d cuts", iter), chain, ref, cfg.Table)
			return
		}

		all := allIndices(T)
		chainAll := runMigrationChain(t, cfg, frames, all)
		if !pb.TraceEqual(chainAll, ref) {
			assertTraceMatchesOneShot(t, fmt.Sprintf("random-%d every-frame", iter), chainAll, ref, cfg.Table)
			return
		}
	}
}
