package prefixbeam_test

import (
	"math/big"
	"testing"

	pb "prefixbeam"
)

func TestAccessorsAndClones(t *testing.T) {
	table := pb.SymbolTable{Symbols: []string{"-", "a", "b"}, BlankID: 0}

	if got := table.LabelIDs(); len(got) != 2 || got[0] != 1 || got[1] != 2 {
		t.Fatalf("LabelIDs = %v want [1 2]", got)
	}
	if table.Name(2) != "b" {
		t.Fatalf("Name(2) = %q want b", table.Name(2))
	}
	if err := (pb.SymbolTable{}).Validate(); err == nil {
		t.Error("empty symbol table should fail validation")
	}
	if err := (pb.SymbolTable{Symbols: []string{"a"}, BlankID: 3}).Validate(); err == nil {
		t.Error("blank id out of range should fail validation")
	}

	p := pb.Prefix{IDs: []int{1, 2}}
	cp := p.Clone()
	cp.IDs[0] = 99
	if p.IDs[0] != 1 {
		t.Fatal("Prefix.Clone must be a deep copy")
	}
	if p.String() != "[1 2]" || p.Format(table, "|") != "a|b" || (pb.Prefix{}).Format(table, "|") != "" {
		t.Fatalf("prefix rendering wrong: %q %q %q", p.String(), p.Format(table, "|"), (pb.Prefix{}).Format(table, "|"))
	}

	f := weightsFrame(1, 2, 3)
	fc := f.Clone()
	fc.Probs[0].SetInt64(42)
	if f.Probs[0].Cmp(big.NewRat(1, 6)) != 0 {
		t.Fatal("Frame.Clone must copy rational values independently")
	}

	beam := pb.InitialBeam()
	if beam.Len() != 1 {
		t.Fatalf("InitialBeam Len = %d want 1", beam.Len())
	}
	if _, ok := beam.Get(9, 9); ok {
		t.Error("Get should miss unknown prefix")
	}
	ranked := beam.RankedPrefixes()
	if len(ranked) != 1 || len(ranked[0].IDs) != 0 {
		t.Fatalf("RankedPrefixes = %+v", ranked)
	}
	best, ok := beam.Best()
	if !ok || best.Weight.Blank.Cmp(big.NewRat(1, 1)) != 0 {
		t.Fatal("InitialBeam.Best wrong")
	}
	var empty pb.Beam
	if _, ok := empty.Best(); ok {
		t.Error("Best on empty beam should return false")
	}
}

func TestComparisonHelpersDetectDifferences(t *testing.T) {
	a := pb.Beam{Entries: []pb.BeamEntry{{
		Prefix: pb.Prefix{IDs: []int{1}},
		Weight: pb.Weight{Blank: pb.Rat(1, 2), NonBlank: pb.Rat(1, 2)},
	}}}
	b := pb.Beam{Entries: []pb.BeamEntry{{
		Prefix: pb.Prefix{IDs: []int{1}},
		Weight: pb.Weight{Blank: pb.Rat(1, 2), NonBlank: pb.Rat(1, 3)},
	}}}
	if pb.BeamEqual(a, b) {
		t.Error("BeamEqual should detect weight difference")
	}
	if pb.BeamEqual(a, pb.Beam{}) {
		t.Error("BeamEqual should detect length difference")
	}
	if !pb.WeightEqual(a.Entries[0].Weight, a.Entries[0].Weight) {
		t.Error("WeightEqual identical should be true")
	}
	if pb.RatEqual(nil, big.NewRat(1, 1)) {
		t.Error("RatEqual(nil, non-nil) should be false")
	}
	t1 := []pb.FrameResult{{FrameIndex: 0, Beam: a}}
	t2 := []pb.FrameResult{{FrameIndex: 1, Beam: a}}
	if pb.TraceEqual(t1, t2) {
		t.Error("TraceEqual should detect FrameIndex difference")
	}
	if pb.ConfigsEqual(pb.Config{Table: pb.SymbolTable{Symbols: []string{"-", "a"}, BlankID: 0}, K: 1},
		pb.Config{Table: pb.SymbolTable{Symbols: []string{"-", "a"}, BlankID: 0}, K: 2}) {
		t.Error("ConfigsEqual should detect K difference")
	}
	if pb.ConfigsEqual(cfgOf("-", "a"), cfgOf("-", "b")) {
		t.Error("ConfigsEqual should detect symbol difference")
	}
}

func cfgOf(names ...string) pb.Config {
	blank := 0
	for i, n := range names {
		if n == "-" {
			blank = i
		}
	}
	return pb.Config{Table: pb.SymbolTable{Symbols: names, BlankID: blank}, K: 1}
}

func TestRatConstructorsAndPanics(t *testing.T) {
	if pb.MustRat("2/4").Cmp(pb.Rat(1, 2)) != 0 {
		t.Fatal("MustRat/ParseRat mismatch")
	}
	if _, err := pb.ParseRat("not-a-rational"); err == nil {
		t.Error("ParseRat invalid string should error")
	}
	defer func() {
		if r := recover(); r == nil {
			t.Error("Rat(1,0) should panic")
		}
	}()
	_ = pb.Rat(1, 0)
}

func TestBatchAccessorsAndAdoptionEdges(t *testing.T) {
	cfg := testConfig(0, 2, "-", "a")
	b := pb.NewBatch(cfg)
	if !pb.ConfigsEqual(b.Config(), cfg) || b.Len() != 0 {
		t.Fatal("NewBatch accessors wrong")
	}
	if _, err := b.Add(""); err == nil {
		t.Error("Add with empty id should fail")
	}
	badCfg := pb.Config{Table: pb.SymbolTable{Symbols: []string{"-", "a"}, BlankID: 0}, K: 0}
	if _, err := pb.NewBatch(badCfg).Add("x"); err == nil {
		t.Error("Add with invalid config should fail")
	}
	if _, ok := b.Session("missing"); ok {
		t.Error("Session missing should return false")
	}
	if _, err := b.Adopt(pb.Handoff{SessionID: ""}); err == nil {
		t.Error("Adopt with empty SessionID should fail")
	}
	if _, err := b.Process("nobody", weightsFrame(1, 1)); err == nil {
		t.Error("Process unknown session should fail")
	}
	if _, err := b.Migrate("nobody"); err == nil {
		t.Error("Migrate unknown session should fail")
	}
}

func TestHandoffValidationBranches(t *testing.T) {
	cfg := testConfig(0, 2, "-", "a", "b")
	frame := weightsFrame(1, 1, 1)

	base := func() pb.Handoff {
		return pb.Handoff{
			SessionID:      "s",
			Config:         cfg,
			Checkpoint:     pb.InitialBeam(),
			LastFrame:      frame,
			LastFrameIndex: 0,
			ConfirmedCount: 1,
		}
	}

	h := base()
	if err := h.Validate(); err != nil {
		t.Fatalf("valid handoff rejected: %v", err)
	}

	h = base()
	h.LastFrameIndex = -1
	if h.Validate() == nil {
		t.Error("negative LastFrameIndex should fail")
	}

	h = base()
	h.ConfirmedCount = 5
	if h.Validate() == nil {
		t.Error("inconsistent count should fail")
	}

	h = base()
	h.LastFrame = pb.Frame{Probs: []*big.Rat{pb.Rat(1, 1)}} // wrong length
	if h.Validate() == nil {
		t.Error("bad LastFrame dimension should fail")
	}

	h = base()
	h.Checkpoint = pb.Beam{Entries: []pb.BeamEntry{{
		Prefix: pb.Prefix{IDs: []int{1}},
		Weight: pb.Weight{Blank: nil, NonBlank: pb.Rat(1, 1)},
	}}}
	if h.Validate() == nil {
		t.Error("nil checkpoint weight should fail")
	}

	h = base()
	h.Checkpoint = pb.Beam{Entries: []pb.BeamEntry{{
		Prefix: pb.Prefix{IDs: []int{0}}, // blank id inside a prefix
		Weight: pb.Weight{Blank: pb.Rat(0, 1), NonBlank: pb.Rat(1, 1)},
	}}}
	if h.Validate() == nil {
		t.Error("blank id in checkpoint prefix should fail")
	}

	badCfgHandoff := base()
	badCfgHandoff.Config.K = 0
	if _, _, err := pb.ReplayHandoff(badCfgHandoff); err == nil {
		t.Error("ReplayHandoff with invalid config should fail")
	}
}

// TestImmediateReMigrationChaining verifies that a session restored and
// replayed in batch B can itself be handed off immediately (checkpoint is
// the pre-replay frontier) and replayed again in batch C, staying identical
// to the one-shot trace. This exercises chained migrations at the same
// boundary as well as continued processing afterwards.
func TestImmediateReMigrationChaining(t *testing.T) {
	cfg := testConfig(0, 3, "-", "a", "b")
	frames := []pb.Frame{
		weightsFrame(1, 2, 1),
		oneHotFrame(3, 1),
		weightsFrame(2, 1, 1),
		oneHotFrame(3, 0),
		weightsFrame(1, 1, 2),
	}
	ref, err := pb.Decode(cfg, frames)
	if err != nil {
		t.Fatal(err)
	}

	// Batch A processes frames 0..2 and migrates after frame index 2.
	batchA := pb.NewBatch(cfg)
	sA, err := batchA.Add("chain")
	if err != nil {
		t.Fatal(err)
	}
	var assembled []pb.FrameResult
	for i := 0; i <= 2; i++ {
		r, err := sA.ProcessFrame(frames[i])
		if err != nil {
			t.Fatal(err)
		}
		assembled = append(assembled, r)
	}
	hA, err := batchA.Migrate("chain")
	if err != nil {
		t.Fatal(err)
	}

	// Batch B adopts and replays frame 2, then immediately migrates again
	// without processing a new frame.
	batchB := pb.NewBatch(cfg)
	sB, err := batchB.Adopt(hA)
	if err != nil {
		t.Fatal(err)
	}
	rpB, err := sB.ReplayLast()
	if err != nil {
		t.Fatal(err)
	}
	if !pb.BeamEqual(rpB.Beam, ref[2].Beam) {
		t.Fatal("first replay diverged")
	}
	hB, err := sB.Handoff()
	if err != nil {
		t.Fatalf("immediate re-handoff after replay failed: %v", err)
	}
	if hB.LastFrameIndex != 2 || hB.ConfirmedCount != 3 {
		t.Fatalf("re-handoff indices wrong: %+v", hB)
	}

	// Batch C adopts the second handoff and replays frame 2 once more.
	batchC := pb.NewBatch(cfg)
	sC, err := batchC.Adopt(hB)
	if err != nil {
		t.Fatal(err)
	}
	rpC, err := sC.ReplayLast()
	if err != nil {
		t.Fatal(err)
	}
	if !pb.BeamEqual(rpC.Beam, ref[2].Beam) {
		t.Fatal("second chained replay diverged")
	}
	if !pb.BeamEqual(sC.Beam(), sB.Beam()) {
		t.Fatal("chained restored beams differ")
	}

	// Continue in batch C with frames 3..4.
	for i := 3; i < len(frames); i++ {
		r, err := batchC.Process("chain", frames[i])
		if err != nil {
			t.Fatal(err)
		}
		assembled = append(assembled, r)
	}
	assertTraceMatchesOneShot(t, "chained re-migration", assembled, ref, cfg.Table)
}
