package cenet

import (
	"math/rand"
	"reflect"
	"testing"
)

// TestLargeNetworkConservativePruning covers n > ExhaustiveLimit, where only
// the content-independent structural proof plus fixed-seed replay is allowed.
func TestLargeNetworkConservativePruning(t *testing.T) {
	const n, k = 8, 3
	cand, err := OddEvenTransposition(n)
	if err != nil {
		t.Fatal(err)
	}
	sched, err := Compile(n, k, cand, &Options{RandomTrials: 1500, RandomSeed: 42})
	if err != nil {
		t.Fatalf("large compile: %v", err)
	}
	if sched.Mode != ModeRandom {
		t.Fatalf("mode = %q, want %q", sched.Mode, ModeRandom)
	}
	if sched.RemovedComparators <= 0 {
		t.Fatal("structural pruning should remove comparators for k < n")
	}
	// Independently recompute the structural result and assert the large
	// network schedule contains no comparator the proof would have dropped.
	structural := pruneStructural(cand, n, k)
	if !reflect.DeepEqual(sched.Layers, structural) {
		t.Fatal("large-network schedule must equal the conservative structural result")
	}

	// Deterministic replay: independent RNG stream with duplicate keys and
	// interspersed padding.
	rng := rand.New(rand.NewSource(99))
	staticTrace := sched.Trace()
	for trial := 0; trial < 300; trial++ {
		recs := make([]Record, n)
		for i := range recs {
			recs[i] = Record{
				Key:     rng.Intn(4) - 1,
				Index:   i,
				Padding: rng.Intn(2) == 0,
			}
		}
		out, trace, err := sched.RunTrace(recs)
		if err != nil {
			t.Fatal(err)
		}
		if !reflect.DeepEqual(trace, staticTrace) {
			t.Fatal("large network: wire sequence changed between replays")
		}
		if !prefixEqual(out, sortedPrefix(recs, k)) {
			t.Fatalf("trial %d: wrong k-prefix", trial)
		}
		if !validBeforePadding(out[:k]) {
			t.Fatalf("trial %d: padding moved ahead of a valid record in the k-prefix", trial)
		}
	}
}

func TestLargeNetworkAllPaddingAndAllValid(t *testing.T) {
	const n, k = 7, 5
	sched := mustCompileLarge(t, n, k)
	allPad := make([]Record, n)
	for i := range allPad {
		allPad[i] = Record{Key: -100 + i, Index: i, Padding: true}
	}
	out, err := sched.Run(allPad)
	if err != nil {
		t.Fatal(err)
	}
	if !prefixEqual(out, sortedPrefix(allPad, k)) || !validBeforePadding(out[:k]) {
		t.Fatalf("all-padding large case failed: %v", out)
	}

	allValid := make([]Record, n)
	for i := range allValid {
		allValid[i] = Record{Key: n - i, Index: i}
	}
	out, err = sched.Run(allValid)
	if err != nil {
		t.Fatal(err)
	}
	if !prefixEqual(out, sortedPrefix(allValid, k)) {
		t.Fatalf("all-valid large case failed: %v", out)
	}
}

func TestLargeNetworkRejectsBadCandidate(t *testing.T) {
	// Odd-even on 8 wires with several middle layers deleted cannot select
	// the 3 smallest; the fixed-seed replay must detect the failure.
	const n = 8
	cand, err := OddEvenTransposition(n)
	if err != nil {
		t.Fatal(err)
	}
	broken := Network{}
	for i, layer := range cand {
		if i == 3 || i == 4 || i == 5 {
			continue
		}
		broken = append(broken, layer)
	}
	if _, err := Compile(n, 3, broken, &Options{RandomTrials: 1000, RandomSeed: 7}); err == nil {
		t.Fatal("expected the damaged candidate to fail verification")
	}
}

func TestStructuralPruneSoundnessLemma(t *testing.T) {
	// For every n <= 6 and every k, the structural pruning result itself
	// passes the exhaustive check: this directly tests the soundness argument
	// that large-network pruning relies on.
	for n := 1; n <= ExhaustiveLimit; n++ {
		cand, err := OddEvenTransposition(n)
		if err != nil {
			t.Fatal(err)
		}
		for k := 1; k <= n; k++ {
			structural := pruneStructural(cand, n, k)
			if _, err := verifyExhaustive(structural, n, k); err != nil {
				t.Fatalf("structural pruning unsound for n=%d k=%d: %v", n, k, err)
			}
		}
	}
}

func mustCompileLarge(t *testing.T, n, k int) *Schedule {
	t.Helper()
	cand, err := OddEvenTransposition(n)
	if err != nil {
		t.Fatal(err)
	}
	sched, err := Compile(n, k, cand, nil)
	if err != nil {
		t.Fatalf("Compile(%d,%d): %v", n, k, err)
	}
	return sched
}
