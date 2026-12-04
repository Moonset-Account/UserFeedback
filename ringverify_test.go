package ringverify

import (
	"errors"
	"fmt"
	"math/rand"
	"testing"
	"time"
)

// ---------- test helpers ----------

func mustBits(t *testing.T, s string) []Bit {
	t.Helper()
	b := make([]Bit, len(s))
	for i, c := range s {
		switch c {
		case '0':
			b[i] = White
		case '1':
			b[i] = Black
		default:
			t.Fatalf("bad bit string %q at %d", s, i)
		}
	}
	return b
}

func makeHeads(n int, angleAt func(i int) int, costAt func(i int) int) []Head {
	hs := make([]Head, n)
	for i := 0; i < n; i++ {
		hs[i] = Head{Index: i, Angle: angleAt(i), Cost: costAt(i)}
	}
	return hs
}

func seqList(p *Plan) []int {
	hs := p.SelectedHeads()
	out := make([]int, len(hs))
	for i, h := range hs {
		out[i] = h.Index
	}
	return out
}

func equalInts(a, b []int) bool {
	if len(a) != len(b) {
		return false
	}
	for i := range a {
		if a[i] != b[i] {
			return false
		}
	}
	return true
}

func equalStrings(a, b []string) bool {
	if len(a) != len(b) {
		return false
	}
	for i := range a {
		if a[i] != b[i] {
			return false
		}
	}
	return true
}

func equalBits(a, b []Bit) bool {
	if len(a) != len(b) {
		return false
	}
	for i := range a {
		if a[i] != b[i] {
			return false
		}
	}
	return true
}

// directSeparates is an independent semantic oracle: it builds the actual
// projected reading vectors for every module/deviation hypothesis and checks
// every cross-module pair has at least `need` differing coordinates. Unlike
// the solver it never uses the precomputed diff-mask constraints.
func directSeparates(mods []Module, heads []Head, order []int, mask uint64, devs []int, need int) bool {
	n := len(mods[0].Mark)
	type hypothesis struct {
		mod int
		vec []Bit
	}
	hyps := make([]hypothesis, 0, len(mods)*len(devs))
	for mi, m := range mods {
		for _, d := range devs {
			row := make([]Bit, 0)
			for rank, hi := range order {
				if mask&(uint64(1)<<uint(rank)) == 0 {
					continue
				}
				row = append(row, m.Mark[normalizeIndex(heads[hi].Angle+d, n)])
			}
			hyps = append(hyps, hypothesis{mod: mi, vec: row})
		}
	}
	for i := 0; i < len(hyps); i++ {
		for j := i + 1; j < len(hyps); j++ {
			if hyps[i].mod == hyps[j].mod {
				continue
			}
			diff := 0
			for k := range hyps[i].vec {
				if hyps[i].vec[k] != hyps[j].vec[k] {
					diff++
				}
			}
			if diff < need {
				return false
			}
		}
	}
	return true
}

// bruteSolve enumerates every subset with the independent semantic oracle
// and applies the same (cost, Index-list lex) comparator as the solver.
func bruteSolve(mods []Module, heads []Head, tol int, need int) (uint64, int, bool) {
	devs := DeviationSet(tol)
	k := len(heads)
	order := make([]int, k)
	for i := range order {
		order[i] = i // tests assign Index == slice position
	}
	bestMask := uint64(0)
	bestCost := 1 << 30
	found := false
	for subset := 0; subset < 1<<k; subset++ {
		mask := uint64(subset)
		if !directSeparates(mods, heads, order, mask, devs, need) {
			continue
		}
		cost := 0
		for rank, hi := range order {
			if mask&(uint64(1)<<uint(rank)) != 0 {
				cost += heads[hi].Cost
			}
		}
		if !found || cost < bestCost || (cost == bestCost && lexIndexLess(mask, bestMask, k)) {
			found = true
			bestMask = mask
			bestCost = cost
		}
	}
	return bestMask, bestCost, found
}

func assertWitnessGenuine(t *testing.T, lib *Library, w *Collision) {
	t.Helper()
	if w == nil {
		t.Fatal("expected non-nil collision witness")
	}
	k := len(lib.order)
	if len(w.ReadA) != k || len(w.ReadB) != k {
		t.Fatalf("witness readings length %d/%d, want %d candidate heads", len(w.ReadA), len(w.ReadB), k)
	}
	if !equalBits(w.ReadA, w.ReadB) {
		t.Fatalf("witness readings are not equal: A=%v B=%v", w.ReadA, w.ReadB)
	}
	// Recompute the equal readings from scratch over the candidate angles.
	var ma, mb []Bit
	for _, m := range lib.modules {
		if m.ID == w.ModuleA {
			ma = m.Mark
		}
		if m.ID == w.ModuleB {
			mb = m.Mark
		}
	}
	if ma == nil || mb == nil {
		t.Fatalf("witness module IDs not found: %q %q", w.ModuleA, w.ModuleB)
	}
	for rank, hi := range lib.order {
		angle := lib.heads[hi].Angle
		gotA := ma[normalizeIndex(angle+w.DevA, lib.N)]
		gotB := mb[normalizeIndex(angle+w.DevB, lib.N)]
		if gotA != w.ReadA[rank] || gotB != w.ReadB[rank] || gotA != gotB {
			t.Fatalf("witness recompute mismatch at rank %d: stored=%v/%v recomputed=%d/%d",
				rank, w.ReadA[rank], w.ReadB[rank], gotA, gotB)
		}
	}
	// Projecting the witnessed collision onto EVERY head subset must keep the
	// pair indistinguishable at the reported stops.
	for subset := 0; subset < 1<<k; subset++ {
		var ra, rb []Bit
		for rank := 0; rank < k; rank++ {
			if subset&(1<<rank) != 0 {
				ra = append(ra, w.ReadA[rank])
				rb = append(rb, w.ReadB[rank])
			}
		}
		if !equalBits(ra, rb) {
			t.Fatalf("witness collision broken for subset mask %b", subset)
		}
	}
}

// ---------- normal scenario + equal-cost tie break ----------

func TestHandCrafted_TieBreakByAngleIndex(t *testing.T) {
	// N=4, tol=0 (exact stop). Three modules need at least two heads because
	// one binary cell only yields two values.
	mods := []Module{
		{ID: "A-white", Mark: mustBits(t, "0000")},
		{ID: "B-black", Mark: mustBits(t, "1111")},
		{ID: "C-alt", Mark: mustBits(t, "0101")},
	}
	hs := makeHeads(4, func(i int) int { return i }, func(i int) int { return 1 })
	lib, err := NewLibrary(mods, hs, 0)
	if err != nil {
		t.Fatalf("NewLibrary: %v", err)
	}
	res, err := lib.Solve()
	if err != nil {
		t.Fatalf("Solve: %v", err)
	}
	if !res.Feasible || res.Plan == nil {
		t.Fatalf("expected feasible plan, result=%s", res.String())
	}
	if got, want := seqList(res.Plan), []int{0, 1}; !equalInts(got, want) {
		t.Fatalf("tie winner sequences = %v, want %v", got, want)
	}
	if res.MinCost != 2 || res.Plan.Cost() != 2 {
		t.Fatalf("cost = result %d / plan %d, want 2", res.MinCost, res.Plan.Cost())
	}
	if !directSeparates(mods, hs, lib.order, res.Plan.Mask(), lib.DeviationSet(), 1) {
		t.Fatal("selected plan does not independently separate all modules at tol=0")
	}
	// Full (no unknown) observations must identify every module exactly.
	for _, m := range mods {
		vec, err := res.Plan.ExpectedReading(m.ID, 0)
		if err != nil {
			t.Fatalf("ExpectedReading %s: %v", m.ID, err)
		}
		out := res.Plan.IdentifyVector(vec)
		if !out.IsUnique() || out.ModuleID != m.ID {
			t.Fatalf("IdentifyVector(%s, %v) = %+v, want unique %s", m.ID, vec, out, m.ID)
		}
	}
}

func TestHandCrafted_MinCostOverridesAngleOrder(t *testing.T) {
	mods := []Module{
		{ID: "A-white", Mark: mustBits(t, "0000")},
		{ID: "B-black", Mark: mustBits(t, "1111")},
		{ID: "C-alt", Mark: mustBits(t, "0101")},
	}
	costs := []int{100, 1, 1, 100}
	hs := makeHeads(4, func(i int) int { return i }, func(i int) int { return costs[i] })
	lib, err := NewLibrary(mods, hs, 0)
	if err != nil {
		t.Fatal(err)
	}
	res, err := lib.Solve()
	if err != nil {
		t.Fatal(err)
	}
	if !res.Feasible {
		t.Fatalf("expected feasible: %s", res.String())
	}
	if got, want := seqList(res.Plan), []int{1, 2}; !equalInts(got, want) {
		t.Fatalf("cheap combination = %v, want %v (cost %d)", got, want, res.MinCost)
	}
	if res.MinCost != 2 {
		t.Fatalf("min cost = %d, want 2", res.MinCost)
	}
}

// ---------- unknown head interleaving and reread ----------

func TestIdentify_UnknownAtCriticalHeadReturnsReread(t *testing.T) {
	mods := []Module{
		{ID: "A-white", Mark: mustBits(t, "0000")},
		{ID: "B-black", Mark: mustBits(t, "1111")},
		{ID: "C-alt", Mark: mustBits(t, "0101")},
	}
	costs := []int{100, 1, 1, 100}
	hs := makeHeads(4, func(i int) int { return i }, func(i int) int { return costs[i] })
	lib, _ := NewLibrary(mods, hs, 0)
	res, err := lib.Solve()
	if err != nil || !res.Feasible {
		t.Fatalf("solve: err=%v feasible=%v", err, res.Feasible)
	}
	plan := res.Plan
	if got := seqList(plan); !equalInts(got, []int{1, 2}) {
		t.Fatalf("plan = %v, want [1 2]", got)
	}
	vecC, err := plan.ExpectedReading("C-alt", 0)
	if err != nil {
		t.Fatal(err)
	}
	// Sanity: complete vector identifies C.
	if out := plan.IdentifyVector(vecC); !out.IsUnique() || out.ModuleID != "C-alt" {
		t.Fatalf("full C observation -> %+v", out)
	}

	// Unknown at sequence 1 (the angle-1 head): only angle-2 bit survives,
	// where A and C both read white -> ambiguity [A-white, C-alt].
	out := plan.Identify([]Reading{
		{Seq: 1, Unknown: true},
		{Seq: 2, Value: vecC[1]}, // vec aligned with selected [1,2]; index 1 is seq 2
	})
	if out.Status != StatusReread || out.Reason != ReasonAmbiguous {
		t.Fatalf("unknown seq1 outcome = %+v, want reread/ambiguous", out)
	}
	if !equalStrings(out.Candidates, []string{"A-white", "C-alt"}) {
		t.Fatalf("candidates = %v, want [A-white C-alt]", out.Candidates)
	}
	if out.UnknownSeq == nil || *out.UnknownSeq != 1 {
		t.Fatalf("UnknownSeq = %v, want pointer to 1", out.UnknownSeq)
	}

	// Unknown at sequence 2: only angle-1 bit survives, where B and C both
	// read black -> ambiguity [B-black, C-alt].
	out2 := plan.Identify([]Reading{
		{Seq: 1, Value: vecC[0]},
		{Seq: 2, Unknown: true},
	})
	if out2.Status != StatusReread || out2.Reason != ReasonAmbiguous {
		t.Fatalf("unknown seq2 outcome = %+v, want reread/ambiguous", out2)
	}
	if !equalStrings(out2.Candidates, []string{"B-black", "C-alt"}) {
		t.Fatalf("candidates = %v, want [B-black C-alt]", out2.Candidates)
	}
	if out2.UnknownSeq == nil || *out2.UnknownSeq != 2 {
		t.Fatalf("UnknownSeq = %v, want pointer to 2", out2.UnknownSeq)
	}
}

func TestProperty_SharedDeviationAndUnknownInterleaving(t *testing.T) {
	const n = 8
	mods := []Module{
		{ID: "M1", Mark: mustBits(t, "11001010")},
		{ID: "M2", Mark: mustBits(t, "10110011")},
		{ID: "M3", Mark: mustBits(t, "01101100")},
		{ID: "M4", Mark: mustBits(t, "00110101")},
	}
	hs := makeHeads(n, func(i int) int { return i }, func(i int) int { return 1 + i%3 })
	lib, err := NewLibrary(mods, hs, 1)
	if err != nil {
		t.Fatal(err)
	}
	res, err := lib.Solve()
	if err != nil {
		t.Fatal(err)
	}
	if !res.Feasible {
		t.Fatalf("expected feasible plan, got witness: %s", res.Witness.Describe())
	}
	plan := res.Plan
	if !directSeparates(mods, hs, lib.order, plan.Mask(), lib.DeviationSet(), 1) {
		t.Fatal("solved plan fails independent separation oracle")
	}
	t.Logf("interleaving instance selected sequences %v cost %d", seqList(plan), plan.Cost())

	seqs := plan.SelectedSequences()
	for _, m := range mods {
		for _, d := range lib.DeviationSet() {
			vec, err := plan.ExpectedReading(m.ID, d)
			if err != nil {
				t.Fatal(err)
			}
			// Full observation: unique and correct; the true shared deviation
			// must appear among the consistent hypotheses.
			out := plan.IdentifyVector(vec)
			if !out.IsUnique() || out.ModuleID != m.ID {
				t.Fatalf("full obs module %s d=%d -> %+v", m.ID, d, out)
			}
			trueDeviationListed := false
			for _, mt := range out.Matches {
				if mt.ModuleID == m.ID && mt.Deviation == d {
					trueDeviationListed = true
				}
				if mt.ModuleID != m.ID {
					t.Fatalf("unique outcome contains match for other module %q", mt.ModuleID)
				}
			}
			if !trueDeviationListed {
				t.Fatalf("true deviation d=%d not listed in matches for %s: %+v", d, m.ID, out.Matches)
			}

			// Interleave one marked unknown at every selected head position.
			for u := range seqs {
				readings := make([]Reading, len(seqs))
				for i, seq := range seqs {
					if i == u {
						readings[i] = Reading{Seq: seq, Unknown: true}
					} else {
						readings[i] = Reading{Seq: seq, Value: vec[i]}
					}
				}
				o := plan.Identify(readings)
				switch {
				case o.IsUnique():
					if o.ModuleID != m.ID {
						t.Fatalf("unknown@seq%d for true %s d=%d returned wrong unique %q", seqs[u], m.ID, d, o.ModuleID)
					}
				case o.Status == StatusReread && o.Reason == ReasonAmbiguous:
					found := false
					for _, c := range o.Candidates {
						if c == m.ID {
							found = true
						}
					}
					if !found {
						t.Fatalf("unknown@seq%d for true %s d=%d: true module missing from candidates %v",
							seqs[u], m.ID, d, o.Candidates)
					}
				default:
					t.Fatalf("unknown@seq%d for true %s d=%d: unexpected outcome %+v", seqs[u], m.ID, d, o)
				}
			}
		}
	}
}

// ---------- no-solution witnesses with periodic symmetric markers ----------

func TestNoSolution_IdenticalPeriodicMarkers(t *testing.T) {
	const n = 8
	mods := []Module{
		{ID: "SYM-A", Mark: mustBits(t, "01010101")}, // period 2 rotational symmetry
		{ID: "SYM-B", Mark: mustBits(t, "01010101")}, // same registered marker
	}
	hs := makeHeads(n, func(i int) int { return i }, func(i int) int { return 1 })
	lib, err := NewLibrary(mods, hs, 1)
	if err != nil {
		t.Fatal(err)
	}
	res, err := lib.Solve()
	if err != nil {
		t.Fatal(err)
	}
	if res.Feasible {
		t.Fatalf("identical periodic markers must be infeasible, plan=%v", seqList(res.Plan))
	}
	w := res.Witness
	if w == nil {
		t.Fatal("expected collision witness")
	}
	if w.ModuleA != "SYM-A" || w.ModuleB != "SYM-B" {
		t.Fatalf("witness modules = %q/%q", w.ModuleA, w.ModuleB)
	}
	if w.DiffMask != 0 || !w.RingLevel {
		t.Fatalf("expected zero diff mask and ring-level symmetry, got mask=%b ring=%v", w.DiffMask, w.RingLevel)
	}
	t.Logf("witness: %s", w.Describe())
	assertWitnessGenuine(t, lib, w)

	// The independent brute-force oracle must also find no feasible subset.
	if _, _, feasible := bruteSolve(mods, hs, 1, 1); feasible {
		t.Fatal("brute oracle unexpectedly found a separating subset")
	}
}

func TestNoSolution_ShiftedPeriodicMarkersDifferentStops(t *testing.T) {
	const n = 8
	// B is A shifted by one cell: B[x] == A[(x+1) mod 8]. Both have period 4.
	mods := []Module{
		{ID: "PHASE-A", Mark: mustBits(t, "00110011")},
		{ID: "PHASE-B", Mark: mustBits(t, "01100110")},
	}
	hs := makeHeads(n, func(i int) int { return i }, func(i int) int { return 1 })
	lib, err := NewLibrary(mods, hs, 1) // D = {-1,0,1}; shift difference 1 is reachable
	if err != nil {
		t.Fatal(err)
	}
	res, err := lib.Solve()
	if err != nil {
		t.Fatal(err)
	}
	if res.Feasible {
		t.Fatalf("phase-shifted periodic pair within tolerance must be infeasible")
	}
	w := res.Witness
	if w == nil {
		t.Fatal("expected witness")
	}
	// Deterministic enumeration order (dA ascending, dB ascending) reaches the
	// collision at dA=0, dB=-1: A[k+0] == B[k-1] == A[k].
	if w.DevA != 0 || w.DevB != -1 {
		t.Fatalf("witness stops = (%d,%d), want (0,-1); %s", w.DevA, w.DevB, w.Describe())
	}
	assertWitnessGenuine(t, lib, w)

	// With zero tolerance the same two markers ARE separable by some heads,
	// confirming the failure is driven by the allowed stop deviations.
	lib0, err := NewLibrary(mods, hs, 0)
	if err != nil {
		t.Fatal(err)
	}
	res0, err := lib0.Solve()
	if err != nil {
		t.Fatal(err)
	}
	if !res0.Feasible {
		t.Fatalf("tol=0 should separate the phase-shifted pair: %s", res0.Witness.Describe())
	}
	if !directSeparates(mods, hs, lib0.order, res0.Plan.Mask(), lib0.DeviationSet(), 1) {
		t.Fatal("tol=0 plan fails oracle")
	}
}

func TestNoSolution_MissingDiscriminatingAngle(t *testing.T) {
	const n = 8
	mods := []Module{
		{ID: "ALL-WHITE", Mark: mustBits(t, "00000000")},
		{ID: "ONE-BLACK-AT-5", Mark: mustBits(t, "00000100")},
	}
	// Only angles 0..3 are installable; the sole difference is at slot 5.
	hs := makeHeads(4, func(i int) int { return i }, func(i int) int { return 1 })
	lib, err := NewLibrary(mods, hs, 0)
	if err != nil {
		t.Fatal(err)
	}
	res, err := lib.Solve()
	if err != nil {
		t.Fatal(err)
	}
	if res.Feasible {
		t.Fatal("missing discriminating angle must yield no solution")
	}
	w := res.Witness
	if w == nil {
		t.Fatal("expected witness")
	}
	if w.RingLevel {
		t.Fatal("witness should not be ring-level: the full rings differ at slot 5")
	}
	if w.DevA != 0 || w.DevB != 0 {
		t.Fatalf("tol=0 witness stops should be (0,0), got (%d,%d)", w.DevA, w.DevB)
	}
	assertWitnessGenuine(t, lib, w)
}

// ---------- exact solver vs independent brute force on synthetic data ----------

func TestSolver_RandomParityWithBruteForce(t *testing.T) {
	rng := rand.New(rand.NewSource(48054001))
	for iter := 0; iter < 300; iter++ {
		n := 4 + rng.Intn(5) // 4..8 (tol always < n)
		m := 2 + rng.Intn(3) // 2..4 modules
		k := 1 + rng.Intn(9) // 1..9 candidate heads
		tol := rng.Intn(3)   // 0..2

		mods := make([]Module, m)
		for i := range mods {
			mark := make([]Bit, n)
			for j := range mark {
				mark[j] = Bit(rng.Intn(2))
			}
			mods[i] = Module{ID: fmt.Sprintf("M%d", i), Mark: mark}
		}
		hs := make([]Head, k)
		for i := range hs {
			hs[i] = Head{Index: i, Angle: rng.Intn(n), Cost: 1 + rng.Intn(5)}
		}

		lib, err := NewLibrary(mods, hs, tol)
		if err != nil {
			t.Fatalf("iter %d NewLibrary: %v", iter, err)
		}
		res, err := lib.Solve()
		if err != nil {
			t.Fatalf("iter %d Solve: %v", iter, err)
		}
		bMask, bCost, bFeas := bruteSolve(mods, hs, tol, 1)
		if res.Feasible != bFeas {
			t.Fatalf("iter %d feasibility mismatch: solver=%v brute=%v\nmods=%v heads=%v tol=%d",
				iter, res.Feasible, bFeas, dumpMods(mods), hs, tol)
		}
		if !bFeas {
			if res.Witness == nil {
				t.Fatalf("iter %d infeasible but no witness", iter)
			}
			assertWitnessGenuine(t, lib, res.Witness)
			continue
		}
		if res.Plan.Mask() != bMask || res.MinCost != bCost {
			t.Fatalf("iter %d optimum mismatch:\n solver mask=%b cost=%d seq=%v\n brute  mask=%b cost=%d\nmods=%v\nheads=%v tol=%d",
				iter, res.Plan.Mask(), res.MinCost, seqList(res.Plan), bMask, bCost, dumpMods(mods), hs, tol)
		}
		if !directSeparates(mods, hs, lib.order, res.Plan.Mask(), lib.DeviationSet(), 1) {
			t.Fatalf("iter %d solver plan fails oracle", iter)
		}
	}
}

func TestSolver_RobustRandomParityAndUnknownSafety(t *testing.T) {
	rng := rand.New(rand.NewSource(99173))
	for iter := 0; iter < 120; iter++ {
		n := 5 + rng.Intn(4) // 5..8
		m := 2 + rng.Intn(2) // 2..3
		k := 2 + rng.Intn(7) // 2..8
		tol := rng.Intn(2)   // 0..1

		mods := make([]Module, m)
		for i := range mods {
			mark := make([]Bit, n)
			for j := range mark {
				mark[j] = Bit(rng.Intn(2))
			}
			mods[i] = Module{ID: fmt.Sprintf("R%d", i), Mark: mark}
		}
		hs := make([]Head, k)
		for i := range hs {
			hs[i] = Head{Index: i, Angle: rng.Intn(n), Cost: 1 + rng.Intn(4)}
		}
		lib, err := NewLibrary(mods, hs, tol)
		if err != nil {
			t.Fatal(err)
		}
		res, err := lib.SolveWithOptions(SolveOptions{UnknownRobust: true})
		if err != nil {
			t.Fatal(err)
		}
		bMask, bCost, bFeas := bruteSolve(mods, hs, tol, 2)
		if res.Feasible != bFeas {
			t.Fatalf("robust iter %d feasibility mismatch solver=%v brute=%v", iter, res.Feasible, bFeas)
		}
		if !bFeas {
			if res.Witness == nil {
				t.Fatalf("robust iter %d expected witness", iter)
			}
			continue
		}
		if res.Plan.Mask() != bMask || res.MinCost != bCost {
			t.Fatalf("robust iter %d mismatch solver mask=%b cost=%d brute mask=%b cost=%d",
				iter, res.Plan.Mask(), res.MinCost, bMask, bCost)
		}
		// A robust plan must stay uniquely correct even with any one selected
		// head marked unknown, for every module and every allowed stop.
		seqs := res.Plan.SelectedSequences()
		for _, mod := range mods {
			for _, d := range lib.DeviationSet() {
				vec, err := res.Plan.ExpectedReading(mod.ID, d)
				if err != nil {
					t.Fatal(err)
				}
				for u := range seqs {
					readings := make([]Reading, len(seqs))
					for i, seq := range seqs {
						if i == u {
							readings[i] = Reading{Seq: seq, Unknown: true}
						} else {
							readings[i] = Reading{Seq: seq, Value: vec[i]}
						}
					}
					o := res.Plan.Identify(readings)
					if !o.IsUnique() || o.ModuleID != mod.ID {
						t.Fatalf("robust iter %d module %s d=%d unknown seq %d -> %+v",
							iter, mod.ID, d, seqs[u], o)
					}
				}
			}
		}
	}
}

func dumpMods(mods []Module) []string {
	out := make([]string, len(mods))
	for i, m := range mods {
		out[i] = fmt.Sprintf("%s=%s", m.ID, bitsToString(m.Mark))
	}
	return out
}

func bitsToString(b []Bit) string {
	s := make([]byte, len(b))
	for i, x := range b {
		if x == Black {
			s[i] = '1'
		} else {
			s[i] = '0'
		}
	}
	return string(s)
}

// ---------- edge cases and input validation ----------

func TestSingleModule_EmptyCombinationIsOptimal(t *testing.T) {
	mods := []Module{{ID: "ONLY", Mark: mustBits(t, "1010")}}
	hs := makeHeads(4, func(i int) int { return i }, func(i int) int { return 3 })
	lib, err := NewLibrary(mods, hs, 1)
	if err != nil {
		t.Fatal(err)
	}
	res, err := lib.Solve()
	if err != nil {
		t.Fatal(err)
	}
	if !res.Feasible || res.Plan == nil {
		t.Fatalf("expected feasible: %s", res.String())
	}
	if len(res.Plan.SelectedHeads()) != 0 || res.MinCost != 0 {
		t.Fatalf("single module should need zero heads, got %v cost %d", seqList(res.Plan), res.MinCost)
	}
	out := res.Plan.Identify(nil)
	if !out.IsUnique() || out.ModuleID != "ONLY" {
		t.Fatalf("empty plan identify(nil) = %+v", out)
	}
}

func TestIdentify_ProtocolAndDefensiveCases(t *testing.T) {
	mods := []Module{
		{ID: "A", Mark: mustBits(t, "0000")},
		{ID: "B", Mark: mustBits(t, "1111")},
		{ID: "C", Mark: mustBits(t, "0101")},
	}
	hs := makeHeads(4, func(i int) int { return i }, func(i int) int { return 1 })
	lib, _ := NewLibrary(mods, hs, 0)
	res, _ := lib.Solve()
	plan := res.Plan // [0,1]

	if o := plan.Identify([]Reading{{Seq: 0, Value: White}, {Seq: 0, Value: Black}}); o.Reason != ReasonDuplicateReading {
		t.Fatalf("duplicate seq reason = %q", o.Reason)
	}
	if o := plan.Identify([]Reading{{Seq: 2, Value: White}, {Seq: 0, Value: White}, {Seq: 1, Value: White}}); o.Reason != ReasonUnknownHead {
		t.Fatalf("unselected seq reason = %q", o.Reason)
	}
	if o := plan.Identify([]Reading{{Seq: 0, Value: Bit(2)}, {Seq: 1, Value: White}}); o.Reason != ReasonBadReading {
		t.Fatalf("bad bit reason = %q", o.Reason)
	}
	if o := plan.Identify([]Reading{{Seq: 0, Unknown: true}, {Seq: 1, Unknown: true}}); o.Reason != ReasonTooManyUnknown {
		t.Fatalf("two unknowns reason = %q", o.Reason)
	}
	if o := plan.IdentifyVector([]Bit{White}); o.Reason != ReasonBadLength {
		t.Fatalf("bad vector length reason = %q", o.Reason)
	}
	var nilPlan *Plan
	if o := nilPlan.Identify(nil); o.Reason != ReasonNilPlan {
		t.Fatalf("nil plan reason = %q", o.Reason)
	}
	// Contradictory known readings (no hypothesis): build a vector that no
	// module produces for the selected pair.
	if o := plan.Identify([]Reading{{Seq: 0, Value: Black}, {Seq: 1, Value: White}}); o.Reason != ReasonNoMatch {
		t.Fatalf("contradictory observation reason = %q, outcome %+v", o.Reason, o)
	}
}

func TestNewLibrary_Validation(t *testing.T) {
	validMods := []Module{{ID: "M", Mark: mustBits(t, "0101")}}
	validHeads := makeHeads(2, func(i int) int { return i }, func(i int) int { return 1 })

	cases := []struct {
		name    string
		mods    []Module
		heads   []Head
		tol     int
		wantErr error
	}{
		{"no modules", nil, validHeads, 0, ErrInvalidInput},
		{"empty id", []Module{{ID: "", Mark: mustBits(t, "01")}}, validHeads[:0], 0, ErrInvalidInput},
		{"duplicate id", []Module{{ID: "X", Mark: mustBits(t, "01")}, {ID: "X", Mark: mustBits(t, "10")}}, validHeads[:0], 0, ErrInvalidInput},
		{"empty marker", []Module{{ID: "X"}}, validHeads[:0], 0, ErrInvalidInput},
		{"length mismatch", []Module{{ID: "X", Mark: mustBits(t, "01")}, {ID: "Y", Mark: mustBits(t, "011")}}, validHeads[:0], 0, ErrInvalidInput},
		{"bad bit", []Module{{ID: "X", Mark: []Bit{0, 2}}}, validHeads[:0], 0, ErrInvalidInput},
		{"negative tol", validMods, validHeads, -1, ErrInvalidInput},
		{"tol >= N", validMods, validHeads, 4, ErrInvalidInput},
		{"duplicate head seq", validMods, []Head{{Index: 0, Angle: 0, Cost: 1}, {Index: 0, Angle: 1, Cost: 1}}, 0, ErrInvalidInput},
		{"negative head index", validMods, []Head{{Index: -1, Angle: 0, Cost: 1}}, 0, ErrInvalidInput},
		{"angle out of range", validMods, []Head{{Index: 0, Angle: 4, Cost: 1}}, 0, ErrInvalidInput},
		{"negative cost", validMods, []Head{{Index: 0, Angle: 0, Cost: -1}}, 0, ErrInvalidInput},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			_, err := NewLibrary(tc.mods, tc.heads, tc.tol)
			if !errors.Is(err, tc.wantErr) {
				t.Fatalf("NewLibrary error = %v, want errors.Is %v", err, tc.wantErr)
			}
		})
	}

	tooMany := make([]Head, MaxHeads+1)
	for i := range tooMany {
		tooMany[i] = Head{Index: i, Angle: i % 4, Cost: 1}
	}
	if _, err := NewLibrary(validMods, tooMany, 0); !errors.Is(err, ErrTooManyHeads) {
		t.Fatalf("65 heads error = %v, want ErrTooManyHeads", err)
	}
}

func TestDegreeSlotHelpers(t *testing.T) {
	if got := SlotFromDegrees(0, 8); got != 0 {
		t.Fatalf("0deg -> slot %d", got)
	}
	if got := SlotFromDegrees(45, 8); got != 1 {
		t.Fatalf("45deg -> slot %d, want 1", got)
	}
	if got := SlotFromDegrees(90, 8); got != 2 {
		t.Fatalf("90deg -> slot %d, want 2", got)
	}
	if got := SlotFromDegrees(180, 8); got != 4 {
		t.Fatalf("180deg -> slot %d, want 4", got)
	}
	if got := SlotFromDegrees(360, 8); got != 0 {
		t.Fatalf("360deg -> slot %d, want 0", got)
	}
	if got := SlotFromDegrees(-45, 8); got != 7 {
		t.Fatalf("-45deg -> slot %d, want 7", got)
	}
	if d := DegreesFromSlot(2, 8); d != 90 {
		t.Fatalf("slot2 -> %v degrees, want 90", d)
	}
}

func TestSolve_DeterministicAcrossRuns(t *testing.T) {
	mods := []Module{
		{ID: "M1", Mark: mustBits(t, "11001010")},
		{ID: "M2", Mark: mustBits(t, "10110011")},
		{ID: "M3", Mark: mustBits(t, "01101100")},
	}
	hs := makeHeads(8, func(i int) int { return (i * 3) % 8 }, func(i int) int { return 1 + (i*7)%5 })
	lib, err := NewLibrary(mods, hs, 2)
	if err != nil {
		t.Fatal(err)
	}
	first, err := lib.Solve()
	if err != nil || !first.Feasible {
		t.Fatalf("first solve err=%v feasible=%v", err, first != nil && first.Feasible)
	}
	for i := 0; i < 5; i++ {
		again, err := lib.Solve()
		if err != nil {
			t.Fatal(err)
		}
		if again.Plan.Mask() != first.Plan.Mask() || again.MinCost != first.MinCost {
			t.Fatalf("run %d non-deterministic: mask %b/%b cost %d/%d",
				i, again.Plan.Mask(), first.Plan.Mask(), again.MinCost, first.MinCost)
		}
	}
}

func TestSolver_LargerScaleSmoke(t *testing.T) {
	const n = 12
	mods := []Module{
		{ID: "L1", Mark: mustBits(t, "110010101100")},
		{ID: "L2", Mark: mustBits(t, "101100110101")},
		{ID: "L3", Mark: mustBits(t, "011011001010")},
		{ID: "L4", Mark: mustBits(t, "001101011100")},
	}
	hs := makeHeads(16, func(i int) int { return (i * 5) % n }, func(i int) int { return 1 + i%6 })
	lib, err := NewLibrary(mods, hs, 2)
	if err != nil {
		t.Fatal(err)
	}
	start := time.Now()
	res, err := lib.Solve()
	elapsed := time.Since(start)
	if err != nil {
		t.Fatal(err)
	}
	if !res.Feasible {
		t.Fatalf("larger instance unexpectedly infeasible: %s", res.Witness.Describe())
	}
	if !directSeparates(mods, hs, lib.order, res.Plan.Mask(), lib.DeviationSet(), 1) {
		t.Fatal("larger plan fails oracle")
	}
	t.Logf("K=16 M=4 N=12 tol=2: selected %v cost %d in %v", seqList(res.Plan), res.MinCost, elapsed)
}

// TestQuickstartExample mirrors the README quick-start so the documented
// public API is guaranteed to compile and behave as documented.
func TestQuickstartExample(t *testing.T) {
	modules := []Module{
		{ID: "module-alpha", Mark: mustBits(t, "0000")},
		{ID: "module-beta", Mark: mustBits(t, "1111")},
		{ID: "module-gamma", Mark: mustBits(t, "0101")},
	}
	heads := []Head{
		{Index: 0, Angle: SlotFromDegrees(0, 4), Cost: 1, Name: "north"},
		{Index: 1, Angle: SlotFromDegrees(90, 4), Cost: 1, Name: "east"},
		{Index: 2, Angle: SlotFromDegrees(180, 4), Cost: 1, Name: "south"},
		{Index: 3, Angle: SlotFromDegrees(270, 4), Cost: 1, Name: "west"},
	}
	lib, err := NewLibrary(modules, heads, 0)
	if err != nil {
		t.Fatal(err)
	}
	result, err := lib.Solve()
	if err != nil {
		t.Fatal(err)
	}
	if !result.Feasible {
		t.Fatalf("quickstart solve infeasible: %s", result.Witness.Describe())
	}
	plan := result.Plan
	if got := plan.SelectedSequences(); !equalInts(got, []int{0, 1}) {
		t.Fatalf("quickstart selection = %v, want [0 1]", got)
	}

	// Actual observation: east head (Index 1) reads black for module-gamma
	// (pattern 0101 at slot 1 = 1); north head (Index 0) reads white (slot 0 = 0).
	out := plan.Identify([]Reading{
		{Seq: 0, Value: White},
		{Seq: 1, Value: Black},
	})
	if !out.IsUnique() || out.ModuleID != "module-gamma" {
		t.Fatalf("quickstart identify = %+v", out)
	}

	// A marked unknown at the east head leaves only the north bit, which
	// cannot separate alpha (all white) from gamma (slot 0 white): reread.
	recheck := plan.Identify([]Reading{
		{Seq: 0, Value: White},
		{Seq: 1, Unknown: true},
	})
	if recheck.Status != StatusReread || !equalStrings(recheck.Candidates, []string{"module-alpha", "module-gamma"}) {
		t.Fatalf("quickstart unknown recheck = %+v", recheck)
	}
}

// TestIdentify_HandComputedShiftedReadings builds observations with test-side
// explicit ring indexing for nonzero shared deviations (not via the library's
// ExpectedReading helper) and verifies the public Identify entry still returns
// the correct unique module. This pins the shared-rotation sign convention
// end to end through the decoder.
func TestIdentify_HandComputedShiftedReadings(t *testing.T) {
	mods := []Module{
		{ID: "M1", Mark: mustBits(t, "11001010")},
		{ID: "M2", Mark: mustBits(t, "10110011")},
		{ID: "M3", Mark: mustBits(t, "01101100")},
		{ID: "M4", Mark: mustBits(t, "00110101")},
	}
	hs := makeHeads(8, func(i int) int { return i }, func(i int) int { return 1 + i%3 })
	lib, err := NewLibrary(mods, hs, 1)
	if err != nil {
		t.Fatal(err)
	}
	res, err := lib.Solve()
	if err != nil || !res.Feasible {
		t.Fatalf("solve err=%v feasible=%v", err, res != nil && res.Feasible)
	}
	plan := res.Plan
	for _, d := range []int{-1, 0, 1} {
		readings := make([]Reading, 0, len(plan.SelectedHeads()))
		for _, h := range plan.SelectedHeads() {
			idx := h.Angle + d
			idx %= 8
			if idx < 0 {
				idx += 8
			}
			readings = append(readings, Reading{Seq: h.Index, Value: mods[0].Mark[idx]})
		}
		out := plan.Identify(readings)
		if !out.IsUnique() || out.ModuleID != "M1" {
			t.Fatalf("hand-built d=%d readings %v -> %+v, want unique M1", d, readings, out)
		}
	}
}
