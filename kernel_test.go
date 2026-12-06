package prefixbeam_test

import (
	"math/big"
	"math/rand"
	"sort"
	"strconv"
	"strings"
	"testing"

	pb "prefixbeam"
)

// ---------------------------------------------------------------------------
// Test helpers (synthetic, offline data only)
// ---------------------------------------------------------------------------

func mustRat(t *testing.T, s string) *big.Rat {
	t.Helper()
	r, err := pb.ParseRat(s)
	if err != nil {
		t.Fatalf("ParseRat(%q) failed: %v", s, err)
	}
	return r
}

// weightsFrame builds an exact rational frame whose symbol i gets weight w[i]
// over the total weight. Weights must be non-negative and at least one > 0.
func weightsFrame(weights ...int64) pb.Frame {
	var sum int64
	for _, w := range weights {
		if w < 0 {
			panic("negative weight in test frame")
		}
		sum += w
	}
	if sum == 0 {
		panic("weightsFrame requires positive total weight")
	}
	probs := make([]*big.Rat, len(weights))
	for i, w := range weights {
		probs[i] = pb.Rat(w, sum)
	}
	return pb.Frame{Probs: probs}
}

// oneHotFrame returns a deterministic frame with probability 1 on symbol id.
func oneHotFrame(nSymbols, id int) pb.Frame {
	probs := make([]*big.Rat, nSymbols)
	for i := range probs {
		probs[i] = pb.Rat(0, 1)
	}
	probs[id] = pb.Rat(1, 1)
	return pb.Frame{Probs: probs}
}

func testConfig(blankID, k int, names ...string) pb.Config {
	if len(names) == 0 {
		names = []string{"-", "a", "b", "c", "d"}
	}
	return pb.Config{Table: pb.SymbolTable{Symbols: names, BlankID: blankID}, K: k}
}

func beamDump(b pb.Beam, t pb.SymbolTable) string {
	var sb strings.Builder
	for i, e := range b.Entries {
		tot := e.Weight.Total()
		sb.WriteString(strconv.Itoa(i))
		sb.WriteString(": prefix=")
		sb.WriteString(e.Prefix.Format(t, "|"))
		sb.WriteString(" blank=")
		sb.WriteString(e.Weight.Blank.RatString())
		sb.WriteString(" nonblank=")
		sb.WriteString(e.Weight.NonBlank.RatString())
		sb.WriteString(" total=")
		sb.WriteString(tot.RatString())
		sb.WriteString("\n")
	}
	return sb.String()
}

func requireBeamFrame(t *testing.T, res pb.FrameResult, want map[string][2]string, table pb.SymbolTable) {
	t.Helper()
	byKey := map[string]pb.BeamEntry{}
	for _, e := range res.Beam.Entries {
		byKey[oracleKey(e.Prefix.IDs)] = e
	}
	for key, w := range want {
		e, ok := byKey[key]
		if !ok {
			t.Fatalf("expected prefix %s in beam:\n%s", key, beamDump(res.Beam, table))
		}
		if e.Weight.Blank.RatString() != w[0] || e.Weight.NonBlank.RatString() != w[1] {
			t.Errorf("prefix %s weights = (blank=%s, nonblank=%s), want (blank=%s, nonblank=%s)",
				key, e.Weight.Blank.RatString(), e.Weight.NonBlank.RatString(), w[0], w[1])
		}
	}
}

// ---------------------------------------------------------------------------
// Exhaustive independent oracle: enumerate every frame-symbol sequence and
// apply the CTC reduction directly, aggregating exact rational path masses.
// ---------------------------------------------------------------------------

func oracleKey(ids []int) string {
	parts := make([]string, len(ids))
	for i, id := range ids {
		parts[i] = strconv.Itoa(id)
	}
	return strings.Join(parts, ",")
}

// ctcReduceReference implements "collapse adjacent equal symbols first
// (blank included), then delete blanks".
func ctcReduceReference(seq []int, blank int) []int {
	collapsed := make([]int, 0, len(seq))
	for _, x := range seq {
		if len(collapsed) == 0 || collapsed[len(collapsed)-1] != x {
			collapsed = append(collapsed, x)
		}
	}
	out := make([]int, 0, len(collapsed))
	for _, x := range collapsed {
		if x != blank {
			out = append(out, x)
		}
	}
	return out
}

type oracleAgg struct {
	ids      []int
	blank    *big.Rat
	nonBlank *big.Rat
}

// oracleTrace returns one aggregation map per frame horizon. Each horizon h is
// verified by independently enumerating every length-h frame-symbol sequence
// (so each prefix is counted exactly once per horizon).
func oracleTrace(t *testing.T, cfg pb.Config, frames []pb.Frame) []map[string]*oracleAgg {
	t.Helper()
	n := len(cfg.Table.Symbols)
	blank := cfg.Table.BlankID
	T := len(frames)
	out := make([]map[string]*oracleAgg, T)

	for h := 1; h <= T; h++ {
		m := map[string]*oracleAgg{}
		nSequences := 1
		for i := 0; i < h; i++ {
			nSequences *= n
		}
		seq := make([]int, h)
		for combo := 0; combo < nSequences; combo++ {
			c := combo
			for j := 0; j < h; j++ {
				seq[j] = c % n
				c /= n
			}
			prefix := ctcReduceReference(seq, blank)
			// Fresh rat per product to keep test arithmetic alias-free.
			pathWeight := big.NewRat(1, 1)
			for j := 0; j < h; j++ {
				pathWeight = new(big.Rat).Mul(pathWeight, frames[j].Probs[seq[j]])
			}
			key := oracleKey(prefix)
			agg := m[key]
			if agg == nil {
				agg = &oracleAgg{ids: append([]int(nil), prefix...), blank: new(big.Rat), nonBlank: new(big.Rat)}
				m[key] = agg
			}
			if seq[h-1] == blank {
				agg.blank = new(big.Rat).Add(agg.blank, pathWeight)
			} else {
				agg.nonBlank = new(big.Rat).Add(agg.nonBlank, pathWeight)
			}
		}
		out[h-1] = m
	}
	return out
}

func oracleBeam(om map[string]*oracleAgg) pb.Beam {
	entries := make([]pb.BeamEntry, 0, len(om))
	for _, a := range om {
		entries = append(entries, pb.BeamEntry{
			Prefix: pb.Prefix{IDs: append([]int(nil), a.ids...)},
			Weight: pb.Weight{
				Blank:    new(big.Rat).Set(a.blank),
				NonBlank: new(big.Rat).Set(a.nonBlank),
			},
		})
	}
	return pb.Beam{Entries: entries}
}

func cmpIDs(a, b []int) int {
	n := len(a)
	if len(b) < n {
		n = len(b)
	}
	for i := 0; i < n; i++ {
		if a[i] != b[i] {
			if a[i] < b[i] {
				return -1
			}
			return 1
		}
	}
	switch {
	case len(a) < len(b):
		return -1
	case len(a) > len(b):
		return 1
	default:
		return 0
	}
}

// expectedTopK ranks positive-mass oracle aggregates exactly as the spec
// requires (total desc, label-lex asc), then truncates to k.
func expectedTopK(om map[string]*oracleAgg, k int) []pb.BeamEntry {
	entries := make([]pb.BeamEntry, 0, len(om))
	for _, a := range om {
		tot := new(big.Rat).Add(a.blank, a.nonBlank)
		if tot.Sign() == 0 {
			continue
		}
		entries = append(entries, pb.BeamEntry{
			Prefix: pb.Prefix{IDs: append([]int(nil), a.ids...)},
			Weight: pb.Weight{Blank: a.blank, NonBlank: a.nonBlank},
		})
	}
	sort.Slice(entries, func(i, j int) bool {
		ti := new(big.Rat).Add(entries[i].Weight.Blank, entries[i].Weight.NonBlank)
		tj := new(big.Rat).Add(entries[j].Weight.Blank, entries[j].Weight.NonBlank)
		if c := ti.Cmp(tj); c != 0 {
			return c > 0
		}
		return cmpIDs(entries[i].Prefix.IDs, entries[j].Prefix.IDs) < 0
	})
	if len(entries) > k {
		entries = entries[:k]
	}
	return entries
}

func TestKernelMatchesExhaustiveOracle(t *testing.T) {
	scenarios := []struct {
		name    string
		blankID int
		names   []string
		frames  []pb.Frame
	}{
		{
			name:    "two-symbols-uniform",
			blankID: 0,
			names:   []string{"-", "a"},
			frames: []pb.Frame{
				weightsFrame(1, 1),
				weightsFrame(2, 1),
				weightsFrame(1, 3),
			},
		},
		{
			name:    "three-symbols-fractions",
			blankID: 0,
			names:   []string{"-", "a", "b"},
			frames: []pb.Frame{
				weightsFrame(1, 2, 3),
				weightsFrame(5, 1, 1),
				weightsFrame(1, 1, 1),
				weightsFrame(0, 4, 1), // zero blank weight
			},
		},
		{
			name:    "blank-last-order",
			blankID: 2,
			names:   []string{"a", "b", "-"},
			frames: []pb.Frame{
				weightsFrame(1, 1, 1),
				weightsFrame(3, 1, 2),
				weightsFrame(1, 0, 1), // zero b
			},
		},
	}

	rng := rand.New(rand.NewSource(48391))
	for s := 0; s < 24; s++ {
		nSym := 2 + rng.Intn(3) // 2..4 symbols (1..3 labels)
		blankID := rng.Intn(nSym)
		names := make([]string, nSym)
		for i := range names {
			if i == blankID {
				names[i] = "-"
			} else {
				names[i] = "L" + strconv.Itoa(i)
			}
		}
		T := 1 + rng.Intn(6) // 1..6 frames -> at most 4^6=4096 sequences
		frames := make([]pb.Frame, T)
		for j := range frames {
			w := make([]int64, nSym)
			for i := range w {
				w[i] = int64(1 + rng.Intn(20))
			}
			frames[j] = weightsFrame(w...)
		}
		scenarios = append(scenarios, struct {
			name    string
			blankID int
			names   []string
			frames  []pb.Frame
		}{name: "random-" + strconv.Itoa(s), blankID: blankID, names: names, frames: frames})
	}

	for _, sc := range scenarios {
		t.Run(sc.name, func(t *testing.T) {
			cfgAll := testConfig(sc.blankID, 100000, sc.names...)
			oracle := oracleTrace(t, cfgAll, sc.frames)

			trace, err := pb.Decode(cfgAll, sc.frames)
			if err != nil {
				t.Fatalf("Decode: %v", err)
			}
			if len(trace) != len(sc.frames) {
				t.Fatalf("trace length %d != frames %d", len(trace), len(sc.frames))
			}

			for ti, res := range trace {
				om := oracle[ti]
				// 1) Every kernel entry must equal the exhaustive aggregation.
				for _, e := range res.Beam.Entries {
					oe, ok := om[oracleKey(e.Prefix.IDs)]
					if !ok {
						t.Errorf("frame %d: kernel prefix %s not in oracle\nkernel beam:\n%s",
							ti, e.Prefix.String(), beamDump(res.Beam, cfgAll.Table))
						continue
					}
					if e.Weight.Blank.Cmp(oe.blank) != 0 || e.Weight.NonBlank.Cmp(oe.nonBlank) != 0 {
						t.Errorf("frame %d prefix %s weight mismatch: kernel=(%s,%s) oracle=(%s,%s)",
							ti, e.Prefix.Format(cfgAll.Table, ""),
							e.Weight.Blank.RatString(), e.Weight.NonBlank.RatString(),
							oe.blank.RatString(), oe.nonBlank.RatString())
					}
				}
				// 2) The wide beam key set must equal the positive-mass oracle
				//    prefix set exactly (no missing, no extra zero artifacts).
				kernelKeys := map[string]bool{}
				var massSum big.Rat
				for _, e := range res.Beam.Entries {
					kernelKeys[oracleKey(e.Prefix.IDs)] = true
					massSum.Set(new(big.Rat).Add(&massSum, e.Weight.Total()))
				}
				oraclePositiveKeys := map[string]bool{}
				for key, oe := range om {
					tot := new(big.Rat).Add(oe.blank, oe.nonBlank)
					if tot.Sign() == 0 {
						continue
					}
					oraclePositiveKeys[key] = true
					if !kernelKeys[key] {
						t.Errorf("frame %d: positive oracle prefix %s missing from wide beam", ti, key)
					}
				}
				for key := range kernelKeys {
					if !oraclePositiveKeys[key] {
						t.Errorf("frame %d: kernel beam contains prefix %s with no positive oracle mass", ti, key)
					}
				}
				// 3) Probability mass is conserved exactly (frames are distributions).
				if massSum.Cmp(big.NewRat(1, 1)) != 0 {
					t.Errorf("frame %d: total beam mass = %s, want 1", ti, massSum.RatString())
				}

				// 4) Rank+truncate against the independent top-K ordering,
				//    feeding the complete previous oracle state into Step so
				//    pruning is tested in isolation at every horizon.
				for _, k := range []int{1, 2, 3} {
					cfgK := testConfig(sc.blankID, k, sc.names...)
					var in pb.Beam
					if ti == 0 {
						in = pb.InitialBeam()
					} else {
						in = oracleBeam(oracle[ti-1])
					}
					got, err := pb.Step(cfgK, in, sc.frames[ti])
					if err != nil {
						t.Fatalf("Step k=%d frame %d: %v", k, ti, err)
					}
					wantEntries := expectedTopK(om, k)
					if len(got.Entries) != len(wantEntries) {
						t.Fatalf("frame %d k=%d: got %d entries, want %d\n got:\n%s want:\n%s",
							ti, k, len(got.Entries), len(wantEntries),
							beamDump(got, cfgAll.Table), beamDump(pb.Beam{Entries: wantEntries}, cfgAll.Table))
					}
					for i := range wantEntries {
						ge, we := got.Entries[i], wantEntries[i]
						if !pb.PrefixEqual(ge.Prefix, we.Prefix) ||
							ge.Weight.Blank.Cmp(we.Weight.Blank) != 0 ||
							ge.Weight.NonBlank.Cmp(we.Weight.NonBlank) != 0 {
							t.Errorf("frame %d k=%d rank %d mismatch:\n got prefix=%s (%s,%s)\n want prefix=%s (%s,%s)",
								ti, k, i,
								ge.Prefix.Format(cfgAll.Table, "|"), ge.Weight.Blank.RatString(), ge.Weight.NonBlank.RatString(),
								we.Prefix.Format(cfgAll.Table, "|"), we.Weight.Blank.RatString(), we.Weight.NonBlank.RatString())
						}
					}
				}
			}
		})
	}
}

// ---------------------------------------------------------------------------
// Targeted CTC reduction and state-rule semantics
// ---------------------------------------------------------------------------

func TestCTCReductionRules(t *testing.T) {
	const blank = 0
	names := []string{"-", "a", "b"}
	cfg := testConfig(blank, 10, names...)

	run := func(ids []int) pb.Beam {
		frames := make([]pb.Frame, len(ids))
		for i, id := range ids {
			frames[i] = oneHotFrame(len(names), id)
		}
		trace, err := pb.Decode(cfg, frames)
		if err != nil {
			t.Fatalf("Decode: %v", err)
		}
		return trace[len(trace)-1].Beam
	}

	t.Run("adjacent same labels collapse", func(t *testing.T) {
		b := run([]int{1, 1, 1}) // a a a -> a
		best, ok := b.Best()
		if !ok {
			t.Fatal("empty beam")
		}
		if !pb.PrefixEqual(best.Prefix, pb.Prefix{IDs: []int{1}}) {
			t.Fatalf("best prefix = %s, want [a]", best.Prefix.String())
		}
		if best.Weight.NonBlank.Cmp(mustRat(t, "1")) != 0 || best.Weight.Blank.Sign() != 0 {
			t.Fatalf("weights = blank %s nonblank %s, want (0,1)",
				best.Weight.Blank.RatString(), best.Weight.NonBlank.RatString())
		}
	})

	t.Run("blank between same labels doubles", func(t *testing.T) {
		b := run([]int{1, 0, 1}) // a - a -> aa
		best, ok := b.Best()
		if !ok {
			t.Fatal("empty beam")
		}
		if !pb.PrefixEqual(best.Prefix, pb.Prefix{IDs: []int{1, 1}}) {
			t.Fatalf("best prefix = %s, want [a a]", best.Prefix.String())
		}
		if best.Weight.NonBlank.Cmp(mustRat(t, "1")) != 0 {
			t.Fatalf("nonblank weight = %s, want 1", best.Weight.NonBlank.RatString())
		}
	})

	t.Run("same label run split around blank", func(t *testing.T) {
		// b | a a a | - | a a a  -> collapse-first: b a - a -> "baa"
		b := run([]int{2, 1, 1, 1, 0, 1, 1, 1})
		best, ok := b.Best()
		if !ok {
			t.Fatal("empty beam")
		}
		if !pb.PrefixEqual(best.Prefix, pb.Prefix{IDs: []int{2, 1, 1}}) {
			t.Fatalf("best prefix = %s (%s), want [b a a]",
				best.Prefix.String(), best.Prefix.Format(cfg.Table, ""))
		}
		if best.Weight.NonBlank.Cmp(mustRat(t, "1")) != 0 {
			t.Fatalf("nonblank weight = %s, want 1", best.Weight.NonBlank.RatString())
		}
	})

	t.Run("only blanks yields empty prefix", func(t *testing.T) {
		b := run([]int{0, 0, 0})
		best, ok := b.Best()
		if !ok {
			t.Fatal("empty beam")
		}
		if len(best.Prefix.IDs) != 0 {
			t.Fatalf("best prefix = %s, want empty", best.Prefix.String())
		}
		if best.Weight.Blank.Cmp(mustRat(t, "1")) != 0 {
			t.Fatalf("blank weight = %s, want 1", best.Weight.Blank.RatString())
		}
	})
}

func TestTwoFrameMixedPathsExactAggregation(t *testing.T) {
	// Symbols [blank, a]; both frames: blank=1/2, a=1/2.
	// Exhaustive path accounting:
	//   --        -> ""    Blank    = 1/4
	//   a-        -> "a"   Blank    = 1/4
	//   -a        -> "a"   NonBlank = 1/4
	//   aa(coll)  -> "a"   NonBlank += 1/4 => NonBlank("a") = 1/2
	cfg := testConfig(0, 10, "-", "a")
	frames := []pb.Frame{weightsFrame(1, 1), weightsFrame(1, 1)}
	trace, err := pb.Decode(cfg, frames)
	if err != nil {
		t.Fatal(err)
	}
	last := trace[1].Beam
	requireBeamFrame(t, trace[1], map[string][2]string{
		"":  {"1/4", "0"},
		"1": {"1/4", "1/2"},
	}, cfg.Table)

	// [a a] needs a blank between the two a frames and has zero mass here;
	// exact-zero prefixes are filtered out of the ranked beam.
	if _, ok := last.Get(1, 1); ok {
		t.Error("zero-mass prefix [a a] should be filtered from the beam")
	}

	empty, ok := last.Get()
	if !ok {
		t.Fatal("missing empty prefix")
	}
	if empty.Weight.Total().Cmp(mustRat(t, "1/4")) != 0 {
		t.Errorf("empty total = %s want 1/4", empty.Weight.Total().RatString())
	}
	a, ok := last.Get(1)
	if !ok {
		t.Fatal("missing prefix [a]")
	}
	if a.Weight.Total().Cmp(mustRat(t, "3/4")) != 0 {
		t.Errorf("prefix [a] total = %s want 3/4", a.Weight.Total().RatString())
	}
}

func TestTieBreakUsesLabelOrder(t *testing.T) {
	// Declared order is ["-", "z", "a"]: equal 1/2 mass on ids 1 (z) and
	// 2 (a) must rank id 1 first even though the name "a" sorts earlier
	// alphabetically.
	cfg := testConfig(0, 1, "-", "z", "a")
	frame := pb.Frame{Probs: []*big.Rat{
		mustRat(t, "0"),
		mustRat(t, "1/2"),
		mustRat(t, "1/2"),
	}}
	res, err := pb.Step(cfg, pb.InitialBeam(), frame)
	if err != nil {
		t.Fatal(err)
	}
	if len(res.Entries) != 1 {
		t.Fatalf("K=1 beam has %d entries: %s", len(res.Entries), beamDump(res, cfg.Table))
	}
	if !pb.PrefixEqual(res.Entries[0].Prefix, pb.Prefix{IDs: []int{1}}) {
		t.Fatalf("tie winner = %s, want id 1 (z, earlier in label order)", res.Entries[0].Prefix.String())
	}

	cfgK2 := testConfig(0, 2, "-", "z", "a")
	res2, err := pb.Step(cfgK2, pb.InitialBeam(), frame)
	if err != nil {
		t.Fatal(err)
	}
	if len(res2.Entries) != 2 ||
		!pb.PrefixEqual(res2.Entries[0].Prefix, pb.Prefix{IDs: []int{1}}) ||
		!pb.PrefixEqual(res2.Entries[1].Prefix, pb.Prefix{IDs: []int{2}}) {
		t.Fatalf("K=2 tie order wrong:\n%s", beamDump(res2, cfgK2.Table))
	}

	// Conventional order ["-","a","b"] ties -> a before b.
	cfgConv := testConfig(0, 2, "-", "a", "b")
	frameConv := pb.Frame{Probs: []*big.Rat{mustRat(t, "0"), mustRat(t, "1/2"), mustRat(t, "1/2")}}
	resConv, err := pb.Step(cfgConv, pb.InitialBeam(), frameConv)
	if err != nil {
		t.Fatal(err)
	}
	if !pb.PrefixEqual(resConv.Entries[0].Prefix, pb.Prefix{IDs: []int{1}}) ||
		!pb.PrefixEqual(resConv.Entries[1].Prefix, pb.Prefix{IDs: []int{2}}) {
		t.Fatalf("conventional tie order wrong:\n%s", beamDump(resConv, cfgConv.Table))
	}

	// Direct comparator coverage including prefix-of-prefix.
	cases := []struct {
		a, b []int
		want int
	}{
		{[]int{1}, []int{2}, -1},
		{[]int{2}, []int{1}, 1},
		{[]int{1, 2}, []int{1, 3}, -1},
		{[]int{1}, []int{1, 2}, -1},
		{[]int{1, 2}, []int{1}, 1},
		{[]int{1, 2}, []int{1, 2}, 0},
	}
	for _, c := range cases {
		if got := pb.ComparePrefixes(pb.Prefix{IDs: c.a}, pb.Prefix{IDs: c.b}); got != c.want {
			t.Errorf("ComparePrefixes(%v,%v)=%d want %d", c.a, c.b, got, c.want)
		}
	}
}

func TestExactRationalArithmeticAndDeterminism(t *testing.T) {
	cfg := testConfig(0, 100, "-", "a", "b")
	// 1/3 on every symbol for 3 frames: denominators stay exact; float would
	// accumulate rounding differences.
	frames := []pb.Frame{
		pb.Frame{Probs: []*big.Rat{mustRat(t, "1/3"), mustRat(t, "1/3"), mustRat(t, "1/3")}},
		pb.Frame{Probs: []*big.Rat{mustRat(t, "1/3"), mustRat(t, "1/3"), mustRat(t, "1/3")}},
		pb.Frame{Probs: []*big.Rat{mustRat(t, "1/3"), mustRat(t, "1/3"), mustRat(t, "1/3")}},
	}
	t1, err := pb.Decode(cfg, frames)
	if err != nil {
		t.Fatal(err)
	}
	t2, err := pb.Decode(cfg, frames)
	if err != nil {
		t.Fatal(err)
	}
	if !pb.TraceEqual(t1, t2) {
		t.Fatal("Decode is not deterministic across runs")
	}
	var sum big.Rat
	for _, e := range t1[2].Beam.Entries {
		sum.Set(new(big.Rat).Add(&sum, e.Weight.Total()))
	}
	if sum.Cmp(big.NewRat(1, 1)) != 0 {
		t.Fatalf("mass sum = %s want 1", sum.RatString())
	}
	// Every stored weight must be a rational with integer numerator/denominator
	// (big.Rat guarantee) and the specific 3-frame path "-a-" style masses
	// must appear as exact powers of 1/3 where expected.
	entry, ok := t1[2].Beam.Get(1, 2)
	if !ok {
		t.Fatalf("prefix [a b] missing:\n%s", beamDump(t1[2].Beam, cfg.Table))
	}
	if entry.Weight.NonBlank.Sign() <= 0 {
		t.Fatal("expected positive nonblank weight for [a b]")
	}
}

func TestValidationErrors(t *testing.T) {
	good := testConfig(0, 2, "-", "a")
	goodFrame := weightsFrame(1, 1)

	if _, err := pb.Decode(pb.Config{Table: good.Table, K: 0}, []pb.Frame{goodFrame}); err == nil {
		t.Error("K=0 should fail")
	}
	if _, err := pb.Decode(pb.Config{Table: pb.SymbolTable{Symbols: []string{"-", "a"}, BlankID: 7}, K: 2}, nil); err == nil {
		t.Error("bad blank id should fail")
	}
	if _, err := pb.Decode(good, []pb.Frame{{Probs: []*big.Rat{mustRat(t, "1")}}}); err == nil {
		t.Error("frame length mismatch should fail")
	}
	if _, err := pb.Decode(good, []pb.Frame{{Probs: []*big.Rat{mustRat(t, "-1/2"), mustRat(t, "1/2")}}}); err == nil {
		t.Error("negative probability should fail")
	}
	if _, err := pb.Decode(good, []pb.Frame{{Probs: []*big.Rat{nil, mustRat(t, "1")}}}); err == nil {
		t.Error("nil probability should fail")
	}
	if _, err := pb.NewSession(pb.Config{Table: good.Table, K: -1}); err == nil {
		t.Error("NewSession with K=-1 should fail")
	}

	s, err := pb.NewSession(good)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := s.ReplayLast(); err == nil {
		t.Error("ReplayLast on a plain session should fail")
	}
	if _, err := s.Handoff(); err == nil {
		t.Error("Handoff on empty session should fail")
	}
	if _, err := s.ProcessFrame(weightsFrame(1, 1, 1)); err == nil {
		t.Error("ProcessFrame with wrong length should fail")
	}

	// Handoff consistency validation.
	bad := pb.Handoff{
		SessionID:      "x",
		Config:         good,
		Checkpoint:     pb.InitialBeam(),
		LastFrame:      goodFrame,
		LastFrameIndex: 3,
		ConfirmedCount: 2, // inconsistent with index
	}
	if _, err := pb.RestoreHandoff(bad); err == nil {
		t.Error("inconsistent handoff should fail restore")
	}
}
