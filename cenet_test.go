package cenet

import (
	"reflect"
	"testing"
)

// helper: build an odd-even candidate and compile it.
func mustCompile(t *testing.T, n, k int) *Schedule {
	t.Helper()
	cand, err := OddEvenTransposition(n)
	if err != nil {
		t.Fatalf("candidate build: %v", err)
	}
	sched, err := Compile(n, k, cand, nil)
	if err != nil {
		t.Fatalf("Compile(%d,%d): %v", n, k, err)
	}
	return sched
}

func TestLessOrderingRule(t *testing.T) {
	valid := Record{Key: 10, Index: 0}
	pad := Record{Key: -999, Index: 1, Padding: true}
	// Padding with a tiny key must still sort after every valid record.
	if Less(pad, valid) {
		t.Fatal("padding record must never precede a valid record")
	}
	if !Less(valid, pad) {
		t.Fatal("valid record must precede padding record")
	}
	a := Record{Key: 5, Index: 3}
	b := Record{Key: 5, Index: 1}
	if !Less(b, a) || Less(a, b) {
		t.Fatal("equal keys must be broken by original index")
	}
	c := Record{Key: 4, Index: 9}
	if !Less(c, a) || Less(a, c) {
		t.Fatal("smaller key must come first regardless of index")
	}
}

func TestCompileAndRunSmall(t *testing.T) {
	for n := 1; n <= ExhaustiveLimit; n++ {
		for k := 1; k <= n; k++ {
			sched := mustCompile(t, n, k)
			if sched.Mode != ModeExhaustive {
				t.Fatalf("n=%d: expected exhaustive mode, got %q", n, sched.Mode)
			}
			recs := []Record{
				{Key: 9, Index: 0},
				{Key: 1, Index: 1},
				{Key: 5, Index: 2},
				{Key: 1, Index: 3},
				{Key: 7, Index: 4},
				{Key: 3, Index: 5},
			}[:n]
			out, err := sched.Run(recs)
			if err != nil {
				t.Fatalf("n=%d k=%d run: %v", n, k, err)
			}
			want := sortedPrefix(recs, k)
			if !prefixEqual(out, want) {
				t.Fatalf("n=%d k=%d: prefix %v, want %v", n, k, out[:k], want)
			}
			if !validBeforePadding(out[:k]) {
				t.Fatalf("n=%d k=%d: padding crossed ahead of a valid record in the k-prefix", n, k)
			}
		}
	}
}

func TestExhaustiveAllPermutations(t *testing.T) {
	// Every n <= 6: every rank permutation and every 2^n padding layout must
	// be handled correctly by the compiled schedule.
	for n := 1; n <= ExhaustiveLimit; n++ {
		k := n/2 + 1
		sched := mustCompile(t, n, k)
		ranks := make([]int, n)
		for i := range ranks {
			ranks[i] = i
		}
		permCount := 0
		heap(ranks, func(perm []int) bool {
			permCount++
			recs := make([]Record, n)
			for i, r := range perm {
				recs[i] = Record{Key: r, Index: i}
			}
			out, err := sched.Run(recs)
			if err != nil {
				t.Fatalf("n=%d run: %v", n, err)
			}
			if !prefixEqual(out, sortedPrefix(recs, k)) {
				t.Fatalf("n=%d perm=%v: wrong k-prefix %v", n, perm, out[:k])
			}
			return true
		})
		if permCount != factorial(n) {
			t.Fatalf("n=%d: enumerated %d permutations, want %d", n, permCount, factorial(n))
		}
		for mask := 0; mask < (1 << n); mask++ {
			recs := make([]Record, n)
			for i := range recs {
				recs[i] = Record{Key: i, Index: i, Padding: mask&(1<<i) != 0}
			}
			out, err := sched.Run(recs)
			if err != nil {
				t.Fatalf("n=%d padding run: %v", n, err)
			}
			if !prefixEqual(out, sortedPrefix(recs, k)) || !validBeforePadding(out[:k]) {
				t.Fatalf("n=%d mask=%0*b: padding leaked ahead of valid records in the k-prefix", n, n, mask)
			}
		}
	}
}

func TestAdversarialPaddingAndTies(t *testing.T) {
	// Padding records carrying the smallest keys, plus duplicate keys that
	// force the original-index tie break.
	n, k := 6, 3
	sched := mustCompile(t, n, k)
	recs := []Record{
		{Key: 100, Index: 0},
		{Key: -50, Index: 1, Padding: true},
		{Key: 2, Index: 2},
		{Key: -60, Index: 3, Padding: true},
		{Key: 2, Index: 4},
		{Key: 5, Index: 5},
	}
	out, trace, err := sched.RunTrace(recs)
	if err != nil {
		t.Fatal(err)
	}
	want := sortedPrefix(recs, k)
	if !prefixEqual(out, want) {
		t.Fatalf("prefix %v, want %v", out[:k], want)
	}
	// Expected first three: key2/idx2, key2/idx4, key5/idx5 — all valid.
	expectKeys := []Record{{Key: 2, Index: 2}, {Key: 2, Index: 4}, {Key: 5, Index: 5}}
	for i := range expectKeys {
		if out[i].Key != expectKeys[i].Key || out[i].Index != expectKeys[i].Index || out[i].Padding {
			t.Fatalf("position %d = %+v, want %+v", i, out[i], expectKeys[i])
		}
	}
	if !validBeforePadding(out[:k]) {
		t.Fatal("padding record crossed ahead of a valid record in the k-prefix")
	}
	if !reflect.DeepEqual(trace, sched.Trace()) {
		t.Fatal("dynamic trace diverged from the static schedule trace")
	}
}

func TestInterleavedDuplicates(t *testing.T) {
	// Alternating valid/padding records and fully duplicated keys: the only
	// discriminators are the padding flag and original order.
	n, k := 5, 4
	sched := mustCompile(t, n, k)
	recs := make([]Record, n)
	for i := range recs {
		recs[i] = Record{Key: 7, Index: i, Padding: i%2 == 1}
	}
	out, err := sched.Run(recs)
	if err != nil {
		t.Fatal(err)
	}
	if !prefixEqual(out, sortedPrefix(recs, k)) || !validBeforePadding(out[:k]) {
		t.Fatalf("interleaved case failed: %v", out)
	}
	// Valid indices 0,2,4 must occupy the first three wires in index order.
	for pos, idx := range []int{0, 2, 4} {
		if out[pos].Index != idx || out[pos].Padding {
			t.Fatalf("position %d = %+v, want valid index %d", pos, out[pos], idx)
		}
	}
}

func TestAllPaddingAndAllValid(t *testing.T) {
	for n := 1; n <= ExhaustiveLimit; n++ {
		sched := mustCompile(t, n, n)
		allPad := make([]Record, n)
		for i := range allPad {
			allPad[i] = Record{Key: -i, Index: i, Padding: true}
		}
		out, err := sched.Run(allPad)
		if err != nil {
			t.Fatal(err)
		}
		if !prefixEqual(out, sortedPrefix(allPad, n)) || !validBeforePadding(out[:n]) {
			t.Fatalf("all-padding n=%d failed: %v", n, out)
		}
		allValid := make([]Record, n)
		for i := range allValid {
			allValid[i] = Record{Key: i, Index: i}
		}
		out, err = sched.Run(allValid)
		if err != nil {
			t.Fatal(err)
		}
		if !prefixEqual(out, sortedPrefix(allValid, n)) {
			t.Fatalf("all-valid n=%d failed: %v", n, out)
		}
	}
}

func TestDeterministicReplayTrace(t *testing.T) {
	n, k := 6, 2
	sched := mustCompile(t, n, k)
	inputs := [][]Record{
		{{Key: 1, Index: 0}, {Key: 2, Index: 1}, {Key: 3, Index: 2}, {Key: 4, Index: 3}, {Key: 5, Index: 4}, {Key: 6, Index: 5}},
		{{Key: 6, Index: 0}, {Key: 5, Index: 1}, {Key: 4, Index: 2}, {Key: 3, Index: 3}, {Key: 2, Index: 4}, {Key: 1, Index: 5}},
		{{Key: 0, Index: 0, Padding: true}, {Key: 0, Index: 1}, {Key: 0, Index: 2, Padding: true}, {Key: 0, Index: 3}, {Key: 0, Index: 4, Padding: true}, {Key: 0, Index: 5}},
	}
	static := sched.Trace()
	for ti, in := range inputs {
		_, trace, err := sched.RunTrace(in)
		if err != nil {
			t.Fatal(err)
		}
		if !reflect.DeepEqual(trace, static) {
			t.Fatalf("input %d touched a different wire sequence", ti)
		}
	}
	// Compiling twice with the same candidate must yield byte-identical layers.
	cand, _ := OddEvenTransposition(n)
	other, err := Compile(n, k, cand, nil)
	if err != nil {
		t.Fatal(err)
	}
	if !reflect.DeepEqual(other.Layers, sched.Layers) {
		t.Fatal("compilation is not deterministic")
	}
}

func TestPruningRemovesRedundantComparators(t *testing.T) {
	// Selecting the single smallest record cannot need the full sorting
	// network; structural reachability plus exhaustive greed must cut it.
	n, k := 6, 1
	sched := mustCompile(t, n, k)
	if sched.RemovedComparators <= 0 {
		t.Fatal("expected at least one comparator to be pruned")
	}
	if sched.Layers.ComparatorCount() >= sched.CandidateComparators {
		t.Fatal("schedule did not shrink relative to the candidate")
	}
	if sched.RemovedLayers != sched.CandidateLayers-len(sched.Layers) {
		t.Fatal("removed layer accounting inconsistent")
	}
	// k = n keeps the full sorting contract: every comparator may remain, and
	// the schedule must still fully sort (covered by exhaustive verification).
	full := mustCompile(t, n, n)
	if full.RemovedComparators < 0 {
		t.Fatal("negative removal count")
	}
}

func TestBothCandidateNetworks(t *testing.T) {
	n := 5
	for _, build := range []func(int) (Network, error){OddEvenTransposition, InsertionNetwork} {
		cand, err := build(n)
		if err != nil {
			t.Fatal(err)
		}
		sched, err := Compile(n, 3, cand, nil)
		if err != nil {
			t.Fatalf("candidate rejected: %v", err)
		}
		recs := []Record{{Key: 3, Index: 0}, {Key: 1, Index: 1, Padding: true}, {Key: 1, Index: 2}, {Key: 0, Index: 3}, {Key: 8, Index: 4}}
		out, err := sched.Run(recs)
		if err != nil {
			t.Fatal(err)
		}
		if !prefixEqual(out, sortedPrefix(recs, 3)) || !validBeforePadding(out[:3]) {
			t.Fatalf("candidate network produced wrong output: %v", out)
		}
	}
}

func TestInvalidCandidateAndArgs(t *testing.T) {
	if _, err := Compile(0, 0, Network{}, nil); err == nil {
		t.Fatal("expected error for n=0")
	}
	if _, err := Compile(4, 5, Network{}, nil); err == nil {
		t.Fatal("expected error for k > n")
	}
	if _, err := Compile(4, 0, Network{}, nil); err == nil {
		t.Fatal("expected error for k=0")
	}
	bad, _ := NewNetwork(4, []Layer{{{Low: 0, High: 4}}})
	if _, err := Compile(4, 2, bad, nil); err == nil {
		t.Fatal("expected error for out-of-range wire")
	}
	bad, _ = NewNetwork(4, []Layer{{{Low: 2, High: 2}}})
	if _, err := Compile(4, 2, bad, nil); err == nil {
		t.Fatal("expected error for self comparator")
	}
	bad, _ = NewNetwork(4, []Layer{{{Low: 0, High: 1}, {Low: 1, High: 2}}})
	if _, err := Compile(4, 2, bad, nil); err == nil {
		t.Fatal("expected error for overlapping comparators in one layer")
	}
}

func TestRejectIncorrectCandidate(t *testing.T) {
	// A network with a single comparator cannot sort n=4 inputs; exhaustive
	// verification must reject it.
	bad, err := NewNetwork(4, []Layer{{{Low: 0, High: 1}}})
	if err != nil {
		t.Fatal(err)
	}
	if _, err := Compile(4, 3, bad, nil); err == nil {
		t.Fatal("expected an incorrect candidate to be rejected")
	}
}

func TestInputNotMutatedAndLengthChecked(t *testing.T) {
	sched := mustCompile(t, 4, 2)
	recs := []Record{{Key: 4, Index: 0}, {Key: 3, Index: 1}, {Key: 2, Index: 2}, {Key: 1, Index: 3}}
	snapshot := append([]Record(nil), recs...)
	if _, err := sched.Run(recs); err != nil {
		t.Fatal(err)
	}
	if !reflect.DeepEqual(recs, snapshot) {
		t.Fatal("Run mutated the caller's input slice")
	}
	if _, err := Execute(sched.Layers, recs[:2]); err == nil {
		t.Fatal("expected length mismatch to be reported")
	}
}

func TestNewNetworkRejectsBadShape(t *testing.T) {
	if _, err := NewNetwork(3, []Layer{{{Low: 0, High: 3}}}); err == nil {
		t.Fatal("expected out-of-range rejection")
	}
	if _, err := NewNetwork(3, []Layer{{{Low: 2, High: 2}}}); err == nil {
		t.Fatal("expected self-comparator rejection")
	}
	if _, err := NewNetwork(3, []Layer{{{Low: 0, High: 1}, {Low: 1, High: 2}}}); err == nil {
		t.Fatal("expected non-disjoint layer rejection")
	}
	good, err := NewNetwork(3, []Layer{{{Low: 0, High: 1}}, {{Low: 1, High: 2}}})
	if err != nil {
		t.Fatalf("valid network rejected: %v", err)
	}
	if good.ComparatorCount() != 2 {
		t.Fatal("comparator count wrong")
	}
}

func factorial(n int) int {
	f := 1
	for i := 2; i <= n; i++ {
		f *= i
	}
	return f
}
