package cenet

import (
	"errors"
	"math/rand"
	"sort"
)

// Verification modes reported by the compiler.
const (
	// ModeExhaustive: every permutation of n distinct ranks and every one of
	// the 2^n valid/padding layouts was executed (n <= 6).
	ModeExhaustive = "exhaustive"
	// ModeRandom: a fixed-seed stream of synthetic mixed inputs was executed;
	// pruning additionally relies on a content-independent structural proof.
	ModeRandom = "random"
)

// verifyResult summarizes one candidate-network verification pass.
type verifyResult struct {
	mode   string
	trials int
}

// verify checks that net selects the k smallest records correctly on n wires.
// For n <= ExhaustiveLimit every input ordering and padding layout is
// enumerated; otherwise a reproducible random stream is used.
func verify(net Network, n, k int, randomTrials int, seed int64) (verifyResult, error) {
	if n <= ExhaustiveLimit {
		return verifyExhaustive(net, n, k)
	}
	return verifyRandom(net, n, k, randomTrials, seed)
}

// verifyExhaustive enumerates:
//
//  1. every permutation of n distinct ranks assigned to the n wires (n!
//     runs), proving the k-prefix is the k smallest records under the
//     key/index order; and
//  2. every one of the 2^n valid/padding bit layouts, proving padding can
//     never move ahead of a valid record within the required k-prefix, for
//     any key values. Wires k..n-1 are irrelevant to a selection network.
func verifyExhaustive(net Network, n, k int) (verifyResult, error) {
	ranks := make([]int, n)
	for i := range ranks {
		ranks[i] = i
	}
	trials := 0
	failed := false
	heap(ranks, func(perm []int) bool {
		trials++
		recs := make([]Record, n)
		for i, r := range perm {
			recs[i] = Record{Key: r, Index: i}
		}
		want := sortedPrefix(recs, k)
		out, err := Execute(net, recs)
		if err != nil {
			failed = true
			return false
		}
		if !prefixEqual(out, want) || !validBeforePadding(out[:k]) {
			failed = true
			return false
		}
		return true
	})
	if failed {
		return verifyResult{}, errors.New("cenet: candidate network fails exhaustive verification")
	}

	// Every bit layout: bit i marks wire i as padding. Keys are kept equal on
	// purpose so the check isolates the valid/padding ordering guarantee.
	for mask := 0; mask < (1 << n); mask++ {
		trials++
		recs := make([]Record, n)
		for i := range recs {
			recs[i] = Record{Key: 0, Index: i, Padding: mask&(1<<i) != 0}
		}
		want := sortedPrefix(recs, k)
		out, err := Execute(net, recs)
		if err != nil {
			return verifyResult{}, err
		}
		if !prefixEqual(out, want) || !validBeforePadding(out[:k]) {
			return verifyResult{}, errors.New("cenet: candidate network fails exhaustive verification")
		}
	}
	return verifyResult{mode: ModeExhaustive, trials: trials}, nil
}

// verifyRandom executes randomTrials synthetic inputs drawn from a
// deterministic, seed-controlled source. Keys come from a small bounded range
// to force duplicate keys and exercise the original-index tie break; the
// padding flag is randomized independently to interleave filler and valid
// records.
func verifyRandom(net Network, n, k, randomTrials int, seed int64) (verifyResult, error) {
	rng := rand.New(rand.NewSource(seed))
	for t := 0; t < randomTrials; t++ {
		recs := make([]Record, n)
		for i := range recs {
			recs[i] = Record{
				Key:     rng.Intn(5) - 2,
				Index:   i,
				Padding: rng.Intn(2) == 0,
			}
		}
		want := sortedPrefix(recs, k)
		out, err := Execute(net, recs)
		if err != nil {
			return verifyResult{}, err
		}
		if !prefixEqual(out, want) || !validBeforePadding(out[:k]) {
			return verifyResult{}, errors.New("cenet: candidate network fails random verification")
		}
	}
	return verifyResult{mode: ModeRandom, trials: randomTrials}, nil
}

// sortedPrefix returns the k records that must occupy output wires 0..k-1.
func sortedPrefix(recs []Record, k int) []Record {
	sorted := make([]Record, len(recs))
	copy(sorted, recs)
	sort.Slice(sorted, func(i, j int) bool { return Less(sorted[i], sorted[j]) })
	return sorted[:k]
}

// prefixEqual checks the first k wires against the expected k-prefix.
func prefixEqual(out, want []Record) bool {
	if len(out) < len(want) {
		return false
	}
	for i := range want {
		if out[i] != want[i] {
			return false
		}
	}
	return true
}

// validBeforePadding reports that no padding record is followed on a later
// wire by a valid record within the given slice. Callers pass the required
// k-prefix; wires beyond the prefix are irrelevant to selection.
func validBeforePadding(out []Record) bool {
	seenPadding := false
	for _, r := range out {
		if r.Padding {
			seenPadding = true
		} else if seenPadding {
			return false
		}
	}
	return true
}

// heap invokes visit with every permutation of a in Heap's-algorithm order.
// A visit returning false stops enumeration early.
func heap(a []int, visit func([]int) bool) bool {
	var generate func(int) bool
	generate = func(m int) bool {
		if m == 1 {
			return visit(a)
		}
		if !generate(m - 1) {
			return false
		}
		for i := 0; i < m-1; i++ {
			if m%2 == 0 {
				a[i], a[m-1] = a[m-1], a[i]
			} else {
				a[0], a[m-1] = a[m-1], a[0]
			}
			if !generate(m - 1) {
				return false
			}
		}
		return true
	}
	return generate(len(a))
}
