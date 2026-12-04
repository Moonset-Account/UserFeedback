package reconstruct_test

import (
	"errors"
	"math"
	"math/rand"
	"strconv"
	"testing"
	"time"

	"evidence-rebuild"
)

// ---------------------------------------------------------------------------
// Small helpers
// ---------------------------------------------------------------------------

func keyOfBits(bits []reconstruct.Bit) string {
	b := make([]byte, len(bits))
	for i, v := range bits {
		b[i] = byte('0' + int(v))
	}
	return string(b)
}

func intsOfBits(bits []reconstruct.Bit) []int {
	out := make([]int, len(bits))
	for i, v := range bits {
		out[i] = int(v)
	}
	return out
}

func eqInts(a, b []int) bool {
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

func xorRange(t []int, lo, hi int) int {
	x := 0
	for p := lo; p <= hi; p++ {
		x ^= t[p]
	}
	return x
}

func truthString(t []int) string {
	b := make([]byte, len(t))
	for i, v := range t {
		b[i] = byte('0' + v)
	}
	return string(b)
}

// ---------------------------------------------------------------------------
// Independent brute-force oracle (deliberately written without reusing the
// library's solver internals; it enumerates every assignment and evaluates
// each read/offset by direct pair scanning).
// ---------------------------------------------------------------------------

func oracleParity(groups []reconstruct.ParityGroup, bits []int) bool {
	for _, g := range groups {
		x := 0
		for _, p := range g.Positions {
			x ^= bits[p]
		}
		if x != g.Parity {
			return false
		}
	}
	return true
}

func oracleMatched(r reconstruct.Read, n, d int) int {
	m := 0
	for j := 0; j < len(r.Bits); j++ {
		p := j + d
		if p >= 0 && p < n {
			m++
		}
	}
	return m
}

func oracleReadCost(r reconstruct.Read, n int, bits []int) float64 {
	offsets := []int{-1, 0, 1}
	var cand []int
	if r.Offset != nil {
		d := *r.Offset
		if oracleMatched(r, n, d) == 0 {
			return 0 // unsuccessful pinned alignment: read unused
		}
		cand = []int{d}
	} else {
		for _, d := range offsets {
			if oracleMatched(r, n, d) > 0 {
				cand = append(cand, d)
			}
		}
	}
	best := math.Inf(1)
	for _, d := range cand {
		mismatch := 0.0
		for j := 0; j < len(r.Bits); j++ {
			p := j + d
			if p < 0 || p >= n {
				continue
			}
			if bits[p] != int(r.Bits[j]-'0') {
				mismatch += r.Weights[j]
			}
		}
		tc := mismatch + edgeCostOf(d)
		if tc < best {
			best = tc
		}
	}
	return best
}

// edgeCostOf reads the edge-cost table last installed by oracleCost. Tests
// are sequential and never run in parallel, so this holder is safe.
var oracleEdgeCosts [3]float64

func edgeCostOf(d int) float64 {
	switch d {
	case -1:
		return oracleEdgeCosts[0]
	case 0:
		return oracleEdgeCosts[1]
	default:
		return oracleEdgeCosts[2]
	}
}

func oracleCost(cfg reconstruct.Config, bits []int) float64 {
	oracleEdgeCosts = cfg.EdgeCosts
	total := 0.0
	for _, r := range cfg.Reads {
		total += oracleReadCost(r, cfg.N, bits)
	}
	return total
}

type oracleResult struct {
	feasible    bool
	best        float64
	count       int
	lexCanon    []int
	status      []reconstruct.Bit
	cond0       []float64
	cond1       []float64
	optimalKeys map[string]bool
}

func oracleRun(cfg reconstruct.Config) *oracleResult {
	n := cfg.N
	o := &oracleResult{
		status:      make([]reconstruct.Bit, n),
		cond0:       make([]float64, n),
		cond1:       make([]float64, n),
		optimalKeys: map[string]bool{},
		best:        math.Inf(1),
	}
	for p := 0; p < n; p++ {
		o.cond0[p] = math.Inf(1)
		o.cond1[p] = math.Inf(1)
	}
	for mask := 0; mask < 1<<n; mask++ {
		bits := make([]int, n)
		for p := 0; p < n; p++ {
			bits[p] = (mask >> p) & 1
		}
		if !oracleParity(cfg.Parity, bits) {
			continue
		}
		o.feasible = true
		c := oracleCost(cfg, bits)
		for p := 0; p < n; p++ {
			if bits[p] == 0 {
				o.cond0[p] = math.Min(o.cond0[p], c)
			} else {
				o.cond1[p] = math.Min(o.cond1[p], c)
			}
		}
		if c < o.best {
			o.best = c
		}
	}
	if !o.feasible {
		return o
	}
	tol := cfg.CostTolerance
	if tol <= 0 {
		tol = 1e-9
	}
	for mask := 0; mask < 1<<n; mask++ {
		bits := make([]int, n)
		for p := 0; p < n; p++ {
			bits[p] = (mask >> p) & 1
		}
		if !oracleParity(cfg.Parity, bits) {
			continue
		}
		c := oracleCost(cfg, bits)
		if math.Abs(c-o.best) > tol {
			continue
		}
		o.count++
		k := truthString(bits)
		o.optimalKeys[k] = true
		if o.lexCanon == nil || lexLess(bits, o.lexCanon) {
			o.lexCanon = append([]int(nil), bits...)
		}
	}
	for p := 0; p < n; p++ {
		forceZero := o.cond1[p] > o.best+tol
		forceOne := o.cond0[p] > o.best+tol
		switch {
		case forceZero && !forceOne:
			o.status[p] = reconstruct.BitZero
		case forceOne && !forceZero:
			o.status[p] = reconstruct.BitOne
		default:
			o.status[p] = reconstruct.Unknown
		}
	}
	return o
}

func lexLess(a, b []int) bool {
	for i := range a {
		if a[i] != b[i] {
			return a[i] < b[i]
		}
	}
	return false
}

func assertMatchesOracle(t *testing.T, cfg reconstruct.Config, res *reconstruct.Result, o *oracleResult) {
	t.Helper()
	if !o.feasible {
		t.Fatalf("oracle found no feasible assignment but Reconstruct succeeded")
	}
	if len(res.Status) != cfg.N {
		t.Fatalf("Status length %d want %d", len(res.Status), cfg.N)
	}
	for p := 0; p < cfg.N; p++ {
		if res.Status[p] != o.status[p] {
			t.Errorf("Status[%d]=%v want oracle %v", p, res.Status[p], o.status[p])
		}
	}
	if math.Abs(res.OptimalCost-o.best) > 1e-8 {
		t.Errorf("OptimalCost=%.12f want oracle %.12f", res.OptimalCost, o.best)
	}
	if res.OptimalCount != o.count {
		t.Errorf("OptimalCount=%d want oracle %d", res.OptimalCount, o.count)
	}
	if !eqInts(intsOfBits(res.Canonical.Bits), o.lexCanon) {
		t.Errorf("Canonical=%v want lex-smallest %v", intsOfBits(res.Canonical.Bits), o.lexCanon)
	}
	canonCost := oracleCost(cfg, intsOfBits(res.Canonical.Bits))
	if math.Abs(res.Canonical.Cost-canonCost) > 1e-8 {
		t.Errorf("Canonical.Cost=%.12f oracle recompute=%.12f", res.Canonical.Cost, canonCost)
	}
	if !res.Canonical.SatisfiesParity {
		t.Errorf("canonical explanation fails parity")
	}

	wantUnknown := 0
	for p := 0; p < cfg.N; p++ {
		if o.status[p] == reconstruct.Unknown {
			wantUnknown++
		}
	}
	if len(res.UnknownEvidence) != wantUnknown {
		t.Fatalf("UnknownEvidence len=%d want %d", len(res.UnknownEvidence), wantUnknown)
	}
	for _, ue := range res.UnknownEvidence {
		p := ue.Position
		if res.Status[p] != reconstruct.Unknown {
			t.Errorf("evidence for position %d which is not unknown", p)
		}
		canonV := int(res.Canonical.Bits[p])
		if int(ue.CanonicalValue) != canonV || int(ue.OppositeValue) != 1-canonV {
			t.Errorf("UE[%d] values canon=%d field=%d opp field=%d", p, canonV, ue.CanonicalValue, ue.OppositeValue)
		}
		if ue.Explanation.Bits[p] != reconstruct.Bit(ue.OppositeValue) {
			t.Errorf("UE[%d] witness bit=%v want %v", p, ue.Explanation.Bits[p], ue.OppositeValue)
		}
		if math.Abs(ue.Explanation.Cost-res.OptimalCost) > 1e-7 {
			t.Errorf("UE[%d] witness cost %.12f != optimal %.12f", p, ue.Explanation.Cost, res.OptimalCost)
		}
		if !ue.Explanation.SatisfiesParity {
			t.Errorf("UE[%d] witness fails parity", p)
		}
		cond := o.cond1[p]
		if ue.OppositeValue == reconstruct.BitZero {
			cond = o.cond0[p]
		}
		if math.Abs(cond-o.best) > 1e-9 {
			t.Errorf("UE[%d] oracle conditional cost %.12f is not optimal %.12f", p, cond, o.best)
		}
		if len(ue.Explanation.Alignments) != len(cfg.Reads) {
			t.Errorf("UE[%d] alignment count mismatch", p)
		}
	}

	seen := map[string]bool{}
	for _, ex := range res.Explanations {
		k := keyOfBits(ex.Bits)
		if seen[k] {
			t.Errorf("Explanations contains duplicate assignment %s", k)
		}
		seen[k] = true
		if !ex.SatisfiesParity {
			t.Errorf("explanation %s fails parity", k)
		}
		if len(ex.Alignments) != len(cfg.Reads) {
			t.Errorf("explanation %s has %d alignments for %d reads", k, len(ex.Alignments), len(cfg.Reads))
		}
	}
	if len(res.Explanations) == 0 {
		t.Errorf("Explanations is empty")
	}

	if res.AllOptimal != nil {
		if len(res.AllOptimal) != res.OptimalCount {
			t.Errorf("AllOptimal len=%d but count=%d (cap=%d)", len(res.AllOptimal), res.OptimalCount, cfg.MaxAllOptimal)
		}
		got := map[string]bool{}
		for _, ex := range res.AllOptimal {
			k := keyOfBits(ex.Bits)
			if got[k] {
				t.Errorf("AllOptimal duplicate %s", k)
			}
			got[k] = true
			if math.Abs(ex.Cost-res.OptimalCost) > 1e-7 {
				t.Errorf("AllOptimal %s cost %.12f != C* %.12f", k, ex.Cost, res.OptimalCost)
			}
		}
		if len(got) != len(o.optimalKeys) {
			t.Errorf("AllOptimal set size %d want oracle %d", len(got), len(o.optimalKeys))
		}
		for k := range o.optimalKeys {
			if !got[k] {
				t.Errorf("AllOptimal missing optimal assignment %s", k)
			}
		}
	}
}

// ---------------------------------------------------------------------------
// Scenario 1: normal unique recovery with fixed aligned reads
// ---------------------------------------------------------------------------

func TestUniqueNormalRecovery(t *testing.T) {
	truth := []int{1, 0, 1, 0}
	cfg := reconstruct.Config{
		N: 4,
		Reads: []reconstruct.Read{
			{Bits: truthString(truth), Weights: reconstruct.UniformWeights(4, 1), Offset: reconstruct.OffsetRef(0)},
			{Bits: truthString(truth), Weights: reconstruct.UniformWeights(4, 2), Offset: reconstruct.OffsetRef(0)},
		},
		Parity:        []reconstruct.ParityGroup{reconstruct.RangeParity(0, 3, xorRange(truth, 0, 3))},
		EdgeCosts:     [3]float64{3, 1, 2},
		MaxAllOptimal: 64,
	}
	res, err := reconstruct.Reconstruct(cfg)
	if err != nil {
		t.Fatalf("Reconstruct: %v", err)
	}
	for p, want := range truth {
		got := int(res.Status[p])
		if got != want {
			t.Errorf("Status[%d]=%d want %d", p, got, want)
		}
	}
	if !eqInts(intsOfBits(res.Canonical.Bits), truth) {
		t.Errorf("Canonical=%v want truth %v", intsOfBits(res.Canonical.Bits), truth)
	}
	if res.OptimalCount != 1 {
		t.Errorf("OptimalCount=%d want 1", res.OptimalCount)
	}
	if math.Abs(res.OptimalCost-2) > 1e-12 { // two reads * EdgeCosts[0-offset]=1
		t.Errorf("OptimalCost=%v want 2", res.OptimalCost)
	}
	if len(res.UnknownEvidence) != 0 {
		t.Errorf("expected no unknown evidence, got %d", len(res.UnknownEvidence))
	}
	if len(res.AllOptimal) != 1 {
		t.Errorf("AllOptimal len=%d want 1", len(res.AllOptimal))
	}
	for i, ac := range res.Canonical.Alignments {
		if !ac.Aligned || ac.Offset != 0 || ac.Matched != 4 || ac.Trimmed != 0 {
			t.Errorf("read %d alignment=%+v want aligned d=0 matched4 trimmed0", i, ac)
		}
		if math.Abs(ac.EdgeCost-1) > 1e-12 || math.Abs(ac.TotalCost-1) > 1e-12 || ac.MismatchCost != 0 {
			t.Errorf("read %d cost breakdown=%+v want edge1 total1 mismatch0", i, ac)
		}
	}
}

// ---------------------------------------------------------------------------
// Scenario 2: weighted conflict; zero-weight read is ignored
// ---------------------------------------------------------------------------

func TestWeightedConflictAndZeroWeights(t *testing.T) {
	cfg := reconstruct.Config{
		N: 2,
		Reads: []reconstruct.Read{
			{Bits: "00", Weights: []float64{10, 10}, Offset: reconstruct.OffsetRef(0)},
			{Bits: "11", Weights: []float64{1, 1}, Offset: reconstruct.OffsetRef(0)},
			{Bits: "11", Weights: []float64{0, 0}, Offset: reconstruct.OffsetRef(0)},
		},
		EdgeCosts: [3]float64{},
	}
	res, err := reconstruct.Reconstruct(cfg)
	if err != nil {
		t.Fatalf("Reconstruct: %v", err)
	}
	wantStatus := []reconstruct.Bit{reconstruct.BitZero, reconstruct.BitZero}
	for p := 0; p < 2; p++ {
		if res.Status[p] != wantStatus[p] {
			t.Errorf("Status[%d]=%v want %v", p, res.Status[p], wantStatus[p])
		}
	}
	if got := intsOfBits(res.Canonical.Bits); !eqInts(got, []int{0, 0}) {
		t.Errorf("Canonical=%v want [0 0]", got)
	}
	if math.Abs(res.OptimalCost-2) > 1e-12 {
		t.Errorf("OptimalCost=%v want 2 (low-weight '11' read mismatches)", res.OptimalCost)
	}
	if res.OptimalCount != 1 {
		t.Errorf("OptimalCount=%d want 1", res.OptimalCount)
	}
	// The zero-weight read must contribute nothing.
	if res.Canonical.Alignments[2].TotalCost != 0 || res.Canonical.Alignments[2].MismatchCost != 0 {
		t.Errorf("zero-weight read cost=%+v want 0", res.Canonical.Alignments[2])
	}
}

// ---------------------------------------------------------------------------
// Scenario 3: free alignment inference on a genuinely shifted read, with
// edge costs discriminating the correct offset; the uncovered leading edge
// stays unknown and the planted truth is the opposite-value witness.
// ---------------------------------------------------------------------------

func TestShiftedReadAlignmentInference(t *testing.T) {
	truth := []int{1, 0, 1, 1}
	cfg := reconstruct.Config{
		N: 4,
		Reads: []reconstruct.Read{
			// r[j] aligns to p=j+1 under d=+1; last char is the trimmed edge.
			{Bits: "0110", Weights: reconstruct.UniformWeights(4, 1)},
		},
		// d=+1 is free; the other offsets carry a large edge penalty so the
		// shifted explanation is the unique cheapest alignment family.
		EdgeCosts: [3]float64{100, 100, 0},
	}
	res, err := reconstruct.Reconstruct(cfg)
	if err != nil {
		t.Fatalf("Reconstruct: %v", err)
	}
	wantStatus := []reconstruct.Bit{reconstruct.Unknown, reconstruct.BitZero, reconstruct.BitOne, reconstruct.BitOne}
	for p := 0; p < 4; p++ {
		if res.Status[p] != wantStatus[p] {
			t.Errorf("Status[%d]=%v want %v", p, res.Status[p], wantStatus[p])
		}
	}
	// Lex-smallest optimal assignment leaves the uncovered p0 at 0.
	if got := intsOfBits(res.Canonical.Bits); !eqInts(got, []int{0, 0, 1, 1}) {
		t.Errorf("Canonical=%v want [0 0 1 1]", got)
	}
	if res.OptimalCount != 2 {
		t.Errorf("OptimalCount=%d want 2 (p0 free)", res.OptimalCount)
	}
	if math.Abs(res.OptimalCost) > 1e-12 {
		t.Errorf("OptimalCost=%v want 0", res.OptimalCost)
	}
	ac := res.Canonical.Alignments[0]
	if ac.Offset != 1 || !ac.Aligned || ac.Matched != 3 || ac.Trimmed != 1 {
		t.Errorf("alignment=%+v want d=+1 matched3 trimmed1", ac)
	}
	if len(res.UnknownEvidence) != 1 || res.UnknownEvidence[0].Position != 0 {
		t.Fatalf("expected exactly one unknown evidence at p0, got %+v", res.UnknownEvidence)
	}
	ue := res.UnknownEvidence[0]
	if ue.OppositeValue != reconstruct.BitOne {
		t.Errorf("opposite value=%v want BitOne", ue.OppositeValue)
	}
	if got := intsOfBits(ue.Explanation.Bits); !eqInts(got, truth) {
		t.Errorf("opposite witness=%v want planted truth %v", got, truth)
	}
	if math.Abs(ue.Explanation.Cost) > 1e-12 {
		t.Errorf("witness cost=%v want 0 (equivalent evidence)", ue.Explanation.Cost)
	}

	// Adding a single-bit parity pin for the uncovered position resolves it.
	cfg2 := cfg
	cfg2.Parity = []reconstruct.ParityGroup{{Positions: []int{0}, Parity: 1}}
	res2, err := reconstruct.Reconstruct(cfg2)
	if err != nil {
		t.Fatalf("Reconstruct with parity pin: %v", err)
	}
	for p, want := range truth {
		if res2.Status[p] != reconstruct.Bit(want) {
			t.Errorf("pinned Status[%d]=%v want %d", p, res2.Status[p], want)
		}
	}
	if got := intsOfBits(res2.Canonical.Bits); !eqInts(got, truth) {
		t.Errorf("pinned Canonical=%v want truth %v", got, truth)
	}
	if res2.OptimalCount != 1 || len(res2.UnknownEvidence) != 0 {
		t.Errorf("pinned: count=%d unknown=%d", res2.OptimalCount, len(res2.UnknownEvidence))
	}
}

// ---------------------------------------------------------------------------
// Scenario 4: offset edge costs trade against mismatch; exhaustive tie
// structure with deduped opposite evidence (the "interleaved alternatives").
// ---------------------------------------------------------------------------

func TestOffsetTradeoffTieStructure(t *testing.T) {
	cfg := reconstruct.Config{
		N:             3,
		Reads:         []reconstruct.Read{{Bits: "01", Weights: []float64{1, 1}}},
		EdgeCosts:     [3]float64{0, 5, 0}, // d=-1 and d=+1 free, d=0 costly
		MaxAllOptimal: 64,
	}
	res, err := reconstruct.Reconstruct(cfg)
	if err != nil {
		t.Fatalf("Reconstruct: %v", err)
	}
	if math.Abs(res.OptimalCost) > 1e-12 {
		t.Fatalf("OptimalCost=%v want 0", res.OptimalCost)
	}
	if res.OptimalCount != 5 {
		t.Fatalf("OptimalCount=%d want 5", res.OptimalCount)
	}
	wantAll := []string{"001", "100", "101", "110", "111"}
	gotAll := make([]string, 0, len(res.AllOptimal))
	for _, ex := range res.AllOptimal {
		gotAll = append(gotAll, keyOfBits(ex.Bits))
	}
	if len(gotAll) != len(wantAll) {
		t.Fatalf("AllOptimal=%v want %v", gotAll, wantAll)
	}
	for i := range wantAll {
		if gotAll[i] != wantAll[i] {
			t.Errorf("AllOptimal[%d]=%s want %s (full=%v)", i, gotAll[i], wantAll[i], gotAll)
		}
	}
	for p := 0; p < 3; p++ {
		if res.Status[p] != reconstruct.Unknown {
			t.Errorf("Status[%d]=%v want Unknown", p, res.Status[p])
		}
	}
	if got := keyOfBits(res.Canonical.Bits); got != "001" {
		t.Errorf("Canonical=%s want 001", got)
	}
	if res.Canonical.Alignments[0].Offset != 1 {
		t.Errorf("canonical offset=%d want +1", res.Canonical.Alignments[0].Offset)
	}
	// One evidence per unknown position, ascending.
	wantWitness := []string{"100", "110", "100"}
	if len(res.UnknownEvidence) != 3 {
		t.Fatalf("UnknownEvidence len=%d want 3", len(res.UnknownEvidence))
	}
	for p, wantKey := range wantWitness {
		ue := res.UnknownEvidence[p]
		if ue.Position != p {
			t.Errorf("UE[%d].Position=%d", p, ue.Position)
		}
		if got := keyOfBits(ue.Explanation.Bits); got != wantKey {
			t.Errorf("UE p%d witness=%s want %s", p, got, wantKey)
		}
		if math.Abs(ue.Explanation.Cost) > 1e-12 {
			t.Errorf("UE p%d cost=%v want 0", p, ue.Explanation.Cost)
		}
	}
	// p0 and p2 share the same witness assignment; the representative
	// Explanations slice must dedup it: canonical + {100,110} = 3.
	if len(res.Explanations) != 3 {
		keys := []string{}
		for _, ex := range res.Explanations {
			keys = append(keys, keyOfBits(ex.Bits))
		}
		t.Errorf("Explanations len=%d keys=%v want 3 ([001 100 110] deduped)", len(res.Explanations), keys)
	}
}

// ---------------------------------------------------------------------------
// Scenario 5: overlapping parity ranges jointly force bits
// ---------------------------------------------------------------------------

func TestOverlappingParityForcesBits(t *testing.T) {
	cfg := reconstruct.Config{
		N: 5,
		Reads: []reconstruct.Read{
			// p2 has zero trust; parity must resolve it via the overlap.
			{Bits: "00011", Weights: []float64{10, 10, 0, 10, 10}, Offset: reconstruct.OffsetRef(0)},
		},
		Parity: []reconstruct.ParityGroup{
			{Positions: []int{0, 1, 2}, Parity: 0},
			{Positions: []int{2, 3, 4}, Parity: 0},
		},
	}
	res, err := reconstruct.Reconstruct(cfg)
	if err != nil {
		t.Fatalf("Reconstruct: %v", err)
	}
	want := []int{0, 0, 0, 1, 1}
	for p, v := range want {
		if res.Status[p] != reconstruct.Bit(v) {
			t.Errorf("Status[%d]=%v want %d", p, res.Status[p], v)
		}
	}
	if got := intsOfBits(res.Canonical.Bits); !eqInts(got, want) {
		t.Errorf("Canonical=%v want %v", got, want)
	}
	if res.OptimalCount != 1 {
		t.Errorf("count=%d want 1", res.OptimalCount)
	}

	// Chain of overlapping pairwise parity groups.
	cfg2 := reconstruct.Config{
		N: 4,
		Reads: []reconstruct.Read{
			{Bits: "00", Weights: []float64{0, 1}, Offset: reconstruct.OffsetRef(0)}, // pins x1=0
		},
		Parity: []reconstruct.ParityGroup{
			reconstruct.RangeParity(0, 1, 1),       // x0 xor x1 = 1 -> x0=1
			reconstruct.RangeParity(1, 2, 1),       // x1 xor x2 = 1 -> x2=1
			{Positions: []int{0, 2, 3}, Parity: 0}, // 1 xor 1 xor x3 = 0 -> x3=0
		},
	}
	res2, err := reconstruct.Reconstruct(cfg2)
	if err != nil {
		t.Fatalf("chain Reconstruct: %v", err)
	}
	want2 := []int{1, 0, 1, 0}
	for p, v := range want2 {
		if res2.Status[p] != reconstruct.Bit(v) {
			t.Errorf("chain Status[%d]=%v want %d", p, res2.Status[p], v)
		}
	}
	if got := intsOfBits(res2.Canonical.Bits); !eqInts(got, want2) {
		t.Errorf("chain Canonical=%v want %v", got, want2)
	}
}

// ---------------------------------------------------------------------------
// Scenario 6: parity-only ambiguity over all-even assignments
// ---------------------------------------------------------------------------

func TestParityOnlyAmbiguityAndEvidence(t *testing.T) {
	cfg := reconstruct.Config{
		N:      3,
		Parity: []reconstruct.ParityGroup{reconstruct.RangeParity(0, 2, 0)},
	}
	res, err := reconstruct.Reconstruct(cfg)
	if err != nil {
		t.Fatalf("Reconstruct: %v", err)
	}
	if res.OptimalCount != 4 {
		t.Fatalf("OptimalCount=%d want 4 (even parity on 3 bits)", res.OptimalCount)
	}
	wantAll := []string{"000", "011", "101", "110"}
	gotAll := []string{}
	for _, ex := range res.AllOptimal {
		gotAll = append(gotAll, keyOfBits(ex.Bits))
	}
	if len(gotAll) != 4 {
		t.Fatalf("AllOptimal=%v", gotAll)
	}
	for i := range wantAll {
		if gotAll[i] != wantAll[i] {
			t.Errorf("AllOptimal[%d]=%s want %s", i, gotAll[i], wantAll[i])
		}
	}
	if keyOfBits(res.Canonical.Bits) != "000" {
		t.Errorf("canonical=%s want 000", keyOfBits(res.Canonical.Bits))
	}
	for p := 0; p < 3; p++ {
		if res.Status[p] != reconstruct.Unknown {
			t.Errorf("Status[%d]=%v want Unknown", p, res.Status[p])
		}
	}
	wantWitness := map[int]string{0: "101", 1: "011", 2: "011"}
	for _, ue := range res.UnknownEvidence {
		want := wantWitness[ue.Position]
		if got := keyOfBits(ue.Explanation.Bits); got != want {
			t.Errorf("UE p%d=%s want %s", ue.Position, got, want)
		}
		if ue.Explanation.Cost != 0 || !ue.Explanation.SatisfiesParity {
			t.Errorf("UE p%d bad explanation: cost=%v parity=%v", ue.Position, ue.Explanation.Cost, ue.Explanation.SatisfiesParity)
		}
	}
	if len(res.Explanations) != 3 { // 000 + distinct witnesses {101,011}
		t.Errorf("representative Explanations len=%d want 3", len(res.Explanations))
	}

	// Disabling AllOptimal collection keeps the count and evidence.
	cfg.MaxAllOptimal = -1
	res2, err := reconstruct.Reconstruct(cfg)
	if err != nil {
		t.Fatalf("disabled AllOptimal Reconstruct: %v", err)
	}
	if res2.AllOptimal != nil {
		t.Errorf("AllOptimal should be nil when MaxAllOptimal<0")
	}
	if res2.OptimalCount != 4 || len(res2.UnknownEvidence) != 3 {
		t.Errorf("disabled collection changed results: count=%d ue=%d", res2.OptimalCount, len(res2.UnknownEvidence))
	}
}

// ---------------------------------------------------------------------------
// Scenario 7: boundary N=1 and unsuccessful pinned alignment
// ---------------------------------------------------------------------------

func TestBoundaryN1AndFailedAlignment(t *testing.T) {
	// N=1, pinned d=0 exact '1', with a non-zero edge cost.
	cfg := reconstruct.Config{
		N:         1,
		Reads:     []reconstruct.Read{{Bits: "1", Weights: []float64{5}, Offset: reconstruct.OffsetRef(0)}},
		EdgeCosts: [3]float64{7, 3, 9},
	}
	res, err := reconstruct.Reconstruct(cfg)
	if err != nil {
		t.Fatalf("N=1 Reconstruct: %v", err)
	}
	if res.Status[0] != reconstruct.BitOne || keyOfBits(res.Canonical.Bits) != "1" {
		t.Errorf("N=1 status=%v canon=%s", res.Status[0], keyOfBits(res.Canonical.Bits))
	}
	if math.Abs(res.OptimalCost-3) > 1e-12 {
		t.Errorf("N=1 cost=%v want edge cost 3", res.OptimalCost)
	}
	ac := res.Canonical.Alignments[0]
	if ac.Offset != 0 || ac.Matched != 1 || ac.Trimmed != 0 || math.Abs(ac.TotalCost-3) > 1e-12 {
		t.Errorf("N=1 alignment=%+v", ac)
	}

	// N=1, pinned d=+1 with a single bit: mapping p=1 is outside -> the read
	// is an unsuccessful alignment and must be dropped ("only successfully
	// aligned reads are used").
	cfg2 := reconstruct.Config{
		N:         1,
		Reads:     []reconstruct.Read{{Bits: "0", Weights: []float64{1}, Offset: reconstruct.OffsetRef(1)}},
		EdgeCosts: [3]float64{0, 0, 0},
	}
	res2, err := reconstruct.Reconstruct(cfg2)
	if err != nil {
		t.Fatalf("failed-align Reconstruct: %v", err)
	}
	if res2.Status[0] != reconstruct.Unknown {
		t.Errorf("dropped read should leave p0 unknown, got %v", res2.Status[0])
	}
	if res2.OptimalCount != 2 {
		t.Errorf("count=%d want 2 (both bits cost 0)", res2.OptimalCount)
	}
	fac := res2.Canonical.Alignments[0]
	if fac.Aligned || fac.Offset != 1 || fac.Matched != 0 || fac.Trimmed != 1 || fac.TotalCost != 0 {
		t.Errorf("failed alignment choice=%+v", fac)
	}
	if len(res2.UnknownEvidence) != 1 || res2.UnknownEvidence[0].OppositeValue != reconstruct.BitOne {
		t.Errorf("expected opposite evidence to BitOne, got %+v", res2.UnknownEvidence)
	}
	ueAc := res2.UnknownEvidence[0].Explanation.Alignments[0]
	if ueAc.Aligned {
		t.Errorf("witness alignment should also record the failed alignment")
	}
}

// ---------------------------------------------------------------------------
// Scenario 8: interleaved sector reads with mixed offsets and overlapping
// parity coverage, with exact edge/trimming accounting.
// ---------------------------------------------------------------------------

func TestInterleavedReadsAndOverlappingParity(t *testing.T) {
	truth := []int{1, 0, 1, 1, 0, 0, 1, 0} // "10110010"
	tstr := truthString(truth)
	cfg := reconstruct.Config{
		N: 8,
		Reads: []reconstruct.Read{
			// d=-1: one leading edge char trimmed, then truth covers p0..p7.
			{Bits: "0" + tstr, Weights: reconstruct.UniformWeights(9, 1), Offset: reconstruct.OffsetRef(-1)},
			// d=0: exact full-length copy.
			{Bits: tstr, Weights: reconstruct.UniformWeights(8, 1), Offset: reconstruct.OffsetRef(0)},
			// d=+1: truth[1..7] aligns to p1..p7 plus one trailing edge char.
			{Bits: tstr[1:] + "0", Weights: reconstruct.UniformWeights(8, 1), Offset: reconstruct.OffsetRef(1)},
		},
		Parity: []reconstruct.ParityGroup{
			reconstruct.RangeParity(0, 3, xorRange(truth, 0, 3)),          // =1
			reconstruct.RangeParity(4, 7, xorRange(truth, 4, 7)),          // =1
			{Positions: []int{2, 3, 4, 5}, Parity: xorRange(truth, 2, 5)}, // =0, overlaps both
		},
		EdgeCosts: [3]float64{2, 3, 4},
	}
	res, err := reconstruct.Reconstruct(cfg)
	if err != nil {
		t.Fatalf("interleaved Reconstruct: %v", err)
	}
	for p, want := range truth {
		if res.Status[p] != reconstruct.Bit(want) {
			t.Errorf("interleaved Status[%d]=%v want %d", p, res.Status[p], want)
		}
	}
	if got := intsOfBits(res.Canonical.Bits); !eqInts(got, truth) {
		t.Errorf("interleaved Canonical=%v want %v", got, truth)
	}
	if res.OptimalCount != 1 {
		t.Errorf("interleaved count=%d want 1", res.OptimalCount)
	}
	if math.Abs(res.OptimalCost-9) > 1e-12 { // 2+3+4 edge charges, zero mismatch
		t.Errorf("interleaved cost=%v want 9", res.OptimalCost)
	}
	wantAc := []reconstruct.AlignmentChoice{
		{Offset: -1, Aligned: true, Matched: 8, Trimmed: 1, MismatchCost: 0, EdgeCost: 2, TotalCost: 2},
		{Offset: 0, Aligned: true, Matched: 8, Trimmed: 0, MismatchCost: 0, EdgeCost: 3, TotalCost: 3},
		{Offset: 1, Aligned: true, Matched: 7, Trimmed: 1, MismatchCost: 0, EdgeCost: 4, TotalCost: 4},
	}
	for i, want := range wantAc {
		got := res.Canonical.Alignments[i]
		if got != want {
			t.Errorf("alignment[%d]=%+v want %+v", i, got, want)
		}
	}
	if !res.Canonical.SatisfiesParity {
		t.Errorf("canonical fails overlapping parity")
	}
}

// ---------------------------------------------------------------------------
// Boundary: N=20 maximum fragment, fixed mixed offsets and free offsets.
// ---------------------------------------------------------------------------

func plantedTruth(n int, seed int64) []int {
	r := rand.New(rand.NewSource(seed))
	t := make([]int, n)
	for i := range t {
		t[i] = r.Intn(2)
	}
	return t
}

func shiftedReadForTruth(t []int, d int, seed int64) reconstruct.Read {
	n := len(t)
	r := rand.New(rand.NewSource(seed))
	b := make([]byte, n)
	ws := make([]float64, n)
	for j := 0; j < n; j++ {
		p := j + d
		if p >= 0 && p < n {
			b[j] = byte('0' + t[p])
		} else {
			b[j] = byte('0' + r.Intn(2)) // edge overhang character
		}
		ws[j] = float64(1 + r.Intn(3))
	}
	off := d
	return reconstruct.Read{Bits: string(b), Weights: ws, Offset: &off}
}

func TestBoundaryN20FixedMixedOffsets(t *testing.T) {
	const n = 20
	truth := plantedTruth(n, 48052)
	offsets := []int{-1, 0, 1, 0, 1}
	cfg := reconstruct.Config{
		N:         n,
		EdgeCosts: [3]float64{2, 3, 4},
		Parity: []reconstruct.ParityGroup{
			reconstruct.RangeParity(0, 6, xorRange(truth, 0, 6)),
			reconstruct.RangeParity(7, 13, xorRange(truth, 7, 13)),
			reconstruct.RangeParity(14, 19, xorRange(truth, 14, 19)),
		},
	}
	wantCost := 0.0
	for i, d := range offsets {
		cfg.Reads = append(cfg.Reads, shiftedReadForTruth(truth, d, int64(100+i)))
		wantCost += edgeCostOfOffset(d)
	}
	start := time.Now()
	res, err := reconstruct.Reconstruct(cfg)
	elapsed := time.Since(start)
	t.Logf("N=20 fixed-offset reconstruction took %v", elapsed)
	if err != nil {
		t.Fatalf("N=20 fixed Reconstruct: %v", err)
	}
	for p, want := range truth {
		if res.Status[p] != reconstruct.Bit(want) {
			t.Fatalf("N=20 Status[%d]=%v want %d (truth=%s)", p, res.Status[p], want, truthString(truth))
		}
	}
	if got := intsOfBits(res.Canonical.Bits); !eqInts(got, truth) {
		t.Fatalf("N=20 canonical mismatch")
	}
	if res.OptimalCount != 1 {
		t.Errorf("N=20 count=%d want 1", res.OptimalCount)
	}
	if math.Abs(res.OptimalCost-wantCost) > 1e-9 {
		t.Errorf("N=20 cost=%v want edge sum %v", res.OptimalCost, wantCost)
	}
	for i, ac := range res.Canonical.Alignments {
		if !ac.Aligned || ac.Offset != offsets[i] {
			t.Errorf("N=20 alignment[%d]=%+v want offset %d", i, ac, offsets[i])
		}
		if ac.Matched < n-1 {
			t.Errorf("N=20 alignment[%d] matched=%d suspicious", i, ac.Matched)
		}
	}
	if elapsed > 15*time.Second {
		t.Errorf("N=20 fixed run too slow: %v", elapsed)
	}
}

func edgeCostOfOffset(d int) float64 {
	switch d {
	case -1:
		return 2
	case 0:
		return 3
	default:
		return 4
	}
}

func TestBoundaryN20FreeOffsetsPerformance(t *testing.T) {
	const n = 20
	truth := plantedTruth(n, 99173)
	tstr := truthString(truth)
	cfg := reconstruct.Config{
		N: n,
		Reads: []reconstruct.Read{
			{Bits: tstr, Weights: reconstruct.UniformWeights(n, 1)},
			{Bits: tstr, Weights: reconstruct.UniformWeights(n, 2)},
			{Bits: tstr, Weights: reconstruct.UniformWeights(n, 1)},
			{Bits: tstr, Weights: reconstruct.UniformWeights(n, 3)},
		},
		Parity:    []reconstruct.ParityGroup{reconstruct.RangeParity(0, n-1, xorRange(truth, 0, n-1))},
		EdgeCosts: [3]float64{100, 0, 100}, // only d=0 is cheap
	}
	start := time.Now()
	res, err := reconstruct.Reconstruct(cfg)
	elapsed := time.Since(start)
	t.Logf("N=20 free-offset exhaustive reconstruction took %v (count=%d)", elapsed, res.OptimalCount)
	if err != nil {
		t.Fatalf("N=20 free Reconstruct: %v", err)
	}
	for p, want := range truth {
		if res.Status[p] != reconstruct.Bit(want) {
			t.Fatalf("N=20 free Status[%d]=%v want %d", p, res.Status[p], want)
		}
	}
	if res.OptimalCount != 1 || math.Abs(res.OptimalCost) > 1e-9 {
		t.Errorf("N=20 free count=%d cost=%v want 1/0", res.OptimalCount, res.OptimalCost)
	}
	if elapsed > 10*time.Second {
		t.Errorf("N=20 free run too slow: %v", elapsed)
	}
}

// ---------------------------------------------------------------------------
// Input validation and unsatisfiable parity
// ---------------------------------------------------------------------------

func TestEmptyEvenParityGroupIsNoOp(t *testing.T) {
	cfg := reconstruct.Config{
		N:      1,
		Reads:  []reconstruct.Read{{Bits: "1", Weights: []float64{1}, Offset: reconstruct.OffsetRef(0)}},
		Parity: []reconstruct.ParityGroup{{Positions: nil, Parity: 0}},
	}
	res, err := reconstruct.Reconstruct(cfg)
	if err != nil {
		t.Fatalf("empty even group should be accepted: %v", err)
	}
	if res.Status[0] != reconstruct.BitOne || res.OptimalCount != 1 {
		t.Errorf("empty even group changed reconstruction: status=%v count=%d", res.Status[0], res.OptimalCount)
	}
	if !res.Canonical.SatisfiesParity {
		t.Errorf("canonical should satisfy the no-op group")
	}
}

func TestInvalidConfigAndUnsat(t *testing.T) {
	good := func() reconstruct.Config {
		return reconstruct.Config{
			N:         3,
			Reads:     []reconstruct.Read{{Bits: "010", Weights: []float64{1, 2, 3}}},
			EdgeCosts: [3]float64{1, 1, 1},
		}
	}
	cases := []struct {
		name   string
		mutate func(*reconstruct.Config)
	}{
		{"N zero", func(c *reconstruct.Config) { c.N = 0 }},
		{"N too large", func(c *reconstruct.Config) { c.N = 21 }},
		{"bad bit char", func(c *reconstruct.Config) { c.Reads[0].Bits = "012" }},
		{"weight length mismatch", func(c *reconstruct.Config) { c.Reads[0].Weights = []float64{1, 2} }},
		{"negative weight", func(c *reconstruct.Config) { c.Reads[0].Weights[1] = -0.5 }},
		{"NaN weight", func(c *reconstruct.Config) { c.Reads[0].Weights[0] = math.NaN() }},
		{"infinite weight", func(c *reconstruct.Config) { c.Reads[0].Weights[0] = math.Inf(1) }},
		{"bad offset", func(c *reconstruct.Config) { c.Reads[0].Offset = reconstruct.OffsetRef(2) }},
		{"negative edge cost", func(c *reconstruct.Config) { c.EdgeCosts[0] = -1 }},
		{"NaN edge cost", func(c *reconstruct.Config) { c.EdgeCosts[1] = math.NaN() }},
		{"infinite edge cost", func(c *reconstruct.Config) { c.EdgeCosts[2] = math.Inf(-1) }},
		{"parity position out of range", func(c *reconstruct.Config) {
			c.Parity = []reconstruct.ParityGroup{{Positions: []int{0, 5}, Parity: 0}}
		}},
		{"bad parity value", func(c *reconstruct.Config) {
			c.Parity = []reconstruct.ParityGroup{{Positions: []int{0, 1}, Parity: 2}}
		}},
		{"negative tolerance", func(c *reconstruct.Config) { c.CostTolerance = -1 }},
		{"empty bits", func(c *reconstruct.Config) {
			c.Reads = []reconstruct.Read{{Bits: "", Weights: nil}}
		}},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			cfg := good()
			tc.mutate(&cfg)
			_, err := reconstruct.Reconstruct(cfg)
			if !errors.Is(err, reconstruct.ErrInvalidConfig) {
				t.Fatalf("expected ErrInvalidConfig, got %v", err)
			}
		})
	}

	t.Run("contradictory parity", func(t *testing.T) {
		cfg := reconstruct.Config{
			N:      2,
			Parity: []reconstruct.ParityGroup{{Positions: []int{0}, Parity: 0}, {Positions: []int{0}, Parity: 1}},
		}
		_, err := reconstruct.Reconstruct(cfg)
		if !errors.Is(err, reconstruct.ErrNoFeasible) {
			t.Fatalf("expected ErrNoFeasible, got %v", err)
		}
	})
	t.Run("odd empty parity group", func(t *testing.T) {
		cfg := reconstruct.Config{
			N:      1,
			Parity: []reconstruct.ParityGroup{{Positions: nil, Parity: 1}},
		}
		_, err := reconstruct.Reconstruct(cfg)
		if !errors.Is(err, reconstruct.ErrNoFeasible) {
			t.Fatalf("expected ErrNoFeasible, got %v", err)
		}
	})
}

// ---------------------------------------------------------------------------
// Differential testing against the independent oracle on hundreds of
// deterministic synthetic configurations, including random interleavings,
// pinned/free offsets, zero/fractional weights and overlapping parity.
// ---------------------------------------------------------------------------

func randomConfig(r *rand.Rand) reconstruct.Config {
	n := 1 + r.Intn(10)
	cfg := reconstruct.Config{N: n}
	for k := 0; k < 3; k++ {
		cfg.EdgeCosts[k] = float64(r.Intn(6))
	}
	nr := r.Intn(6)
	for i := 0; i < nr; i++ {
		L := 1 + r.Intn(n+2)
		b := make([]byte, L)
		ws := make([]float64, L)
		fracs := []float64{0.25, 0.5, 1.5}
		for j := 0; j < L; j++ {
			b[j] = byte('0' + r.Intn(2))
			if r.Intn(3) == 0 {
				ws[j] = fracs[r.Intn(len(fracs))]
			} else {
				ws[j] = float64(r.Intn(4))
			}
		}
		rd := reconstruct.Read{Bits: string(b), Weights: ws}
		if r.Intn(2) == 0 {
			d := []int{-1, 0, 1}[r.Intn(3)]
			rd.Offset = &d
		}
		cfg.Reads = append(cfg.Reads, rd)
	}
	ng := r.Intn(5)
	for g := 0; g < ng; g++ {
		var ps []int
		if r.Intn(2) == 0 {
			a := r.Intn(n)
			b2 := r.Intn(n)
			if a > b2 {
				a, b2 = b2, a
			}
			pg := reconstruct.RangeParity(a, b2, 0)
			pg.Parity = r.Intn(2)
			ps = pg.Positions
		} else {
			k := 1 + r.Intn(n)
			set := map[int]bool{}
			for len(set) < k {
				set[r.Intn(n)] = true
			}
			for p := range set {
				ps = append(ps, p)
			}
		}
		cfg.Parity = append(cfg.Parity, reconstruct.ParityGroup{Positions: ps, Parity: r.Intn(2)})
	}
	return cfg
}

func TestRandomDifferential(t *testing.T) {
	r := rand.New(rand.NewSource(20261205))
	const cases = 400
	for i := 0; i < cases; i++ {
		cfg := randomConfig(r)
		o := oracleRun(cfg)
		res, err := reconstruct.Reconstruct(cfg)
		if !o.feasible {
			if !errors.Is(err, reconstruct.ErrNoFeasible) {
				t.Fatalf("case %d: oracle infeasible but Reconstruct err=%v (cfg=%s)", i, err, dumpConfig(cfg))
			}
			continue
		}
		if err != nil {
			t.Fatalf("case %d: Reconstruct error %v (cfg=%s)", i, err, dumpConfig(cfg))
		}
		assertMatchesOracle(t, cfg, res, o)
	}
}

// A smaller batch with N up to 12 gives the oracle a bit more coverage of
// wider fragments.
func TestRandomDifferentialWide(t *testing.T) {
	r := rand.New(rand.NewSource(48052))
	for i := 0; i < 30; i++ {
		cfg := randomConfigN(r, 11+r.Intn(2)) // N in 11..12
		o := oracleRun(cfg)
		res, err := reconstruct.Reconstruct(cfg)
		if !o.feasible {
			if !errors.Is(err, reconstruct.ErrNoFeasible) {
				t.Fatalf("wide case %d: err=%v", i, err)
			}
			continue
		}
		if err != nil {
			t.Fatalf("wide case %d: %v (cfg=%s)", i, err, dumpConfig(cfg))
		}
		assertMatchesOracle(t, cfg, res, o)
	}
}

func randomConfigN(r *rand.Rand, n int) reconstruct.Config {
	cfg := reconstruct.Config{N: n}
	for k := 0; k < 3; k++ {
		cfg.EdgeCosts[k] = float64(r.Intn(6))
	}
	for i := 0; i < r.Intn(6); i++ {
		L := 1 + r.Intn(n+2)
		b := make([]byte, L)
		ws := make([]float64, L)
		for j := 0; j < L; j++ {
			b[j] = byte('0' + r.Intn(2))
			if r.Intn(3) == 0 {
				ws[j] = []float64{0.5, 0.25}[r.Intn(2)]
			} else {
				ws[j] = float64(r.Intn(4))
			}
		}
		rd := reconstruct.Read{Bits: string(b), Weights: ws}
		if r.Intn(2) == 0 {
			d := []int{-1, 0, 1}[r.Intn(3)]
			rd.Offset = &d
		}
		cfg.Reads = append(cfg.Reads, rd)
	}
	for g := 0; g < r.Intn(5); g++ {
		var ps []int
		if r.Intn(2) == 0 {
			a := r.Intn(n)
			b2 := r.Intn(n)
			if a > b2 {
				a, b2 = b2, a
			}
			pg := reconstruct.RangeParity(a, b2, r.Intn(2))
			ps = pg.Positions
		} else {
			k := 1 + r.Intn(n)
			set := map[int]bool{}
			for len(set) < k {
				set[r.Intn(n)] = true
			}
			for p := range set {
				ps = append(ps, p)
			}
		}
		cfg.Parity = append(cfg.Parity, reconstruct.ParityGroup{Positions: ps, Parity: r.Intn(2)})
	}
	return cfg
}

func dumpConfig(cfg reconstruct.Config) string {
	s := "Config{N=" + itoa(cfg.N) + " EdgeCosts=" + f3(cfg.EdgeCosts) + " Reads:["
	for i, r := range cfg.Reads {
		off := "nil"
		if r.Offset != nil {
			off = itoa(*r.Offset)
		}
		s += "{Bits:" + r.Bits + " W:" + fws(r.Weights) + " Off:" + off + "},"
		_ = i
	}
	s += "] Parity:["
	for _, g := range cfg.Parity {
		s += "{" + fps(g.Positions) + " q=" + itoa(g.Parity) + "},"
	}
	s += "]}"
	return s
}

func itoa(v int) string {
	if v == 0 {
		return "0"
	}
	neg := v < 0
	if neg {
		v = -v
	}
	var b [20]byte
	i := len(b)
	for v > 0 {
		i--
		b[i] = byte('0' + v%10)
		v /= 10
	}
	if neg {
		i--
		b[i] = '-'
	}
	return string(b[i:])
}

func f3(a [3]float64) string {
	return "[" + f6(a[0]) + "," + f6(a[1]) + "," + f6(a[2]) + "]"
}

func fws(ws []float64) string {
	s := "["
	for i, w := range ws {
		if i > 0 {
			s += ","
		}
		s += f6(w)
	}
	return s + "]"
}

func fps(ps []int) string {
	s := "["
	for i, p := range ps {
		if i > 0 {
			s += ","
		}
		s += itoa(p)
	}
	return s + "]"
}

func f6(v float64) string {
	return strconv.FormatFloat(v, 'g', -1, 64)
}
