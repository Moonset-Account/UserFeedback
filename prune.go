package cenet

// ExhaustiveLimit is the largest wire count for which the compiler proves
// correctness by exhaustive enumeration (n! permutations and 2^n padding
// layouts). Larger networks receive structural pruning plus fixed-seed
// replay verification.
const ExhaustiveLimit = 6

// pruneStructural removes every comparator that cannot influence the k
// output wires, using content-independent backward data-flow analysis.
//
// A compare-exchange on (low, high) produces min on low and max on high, and
// either output is a function of BOTH inputs. A comparator is therefore
// relevant exactly when at least one of its two output wires is currently
// reachable from the required outputs {0, ..., k-1}; keeping it marks both
// input wires reachable. Scanning layers backwards computes the set of
// comparators whose values can reach an output wire of interest, and drops
// the rest.
//
// The proof is valid for any n and any total order on records, so it is the
// conservative pruning path used for large networks.
func pruneStructural(net Network, n, k int) Network {
	reachable := make([]bool, n)
	for w := 0; w < k; w++ {
		reachable[w] = true
	}
	out := make(Network, len(net))
	for li := len(net) - 1; li >= 0; li-- {
		kept := Layer{}
		for _, c := range net[li] {
			if reachable[c.Low] || reachable[c.High] {
				kept = append(kept, c)
				reachable[c.Low] = true
				reachable[c.High] = true
			}
		}
		out[li] = kept
	}
	return dropEmptyLayers(out)
}

// pruneExhaustive starts from the structural result and greedily drops
// individual comparators, retaining a removal only when the surviving network
// still passes full exhaustive verification. A fresh sweep is restarted after
// each successful removal so every position is reconsidered under the new
// dependency structure; the fixed iteration order makes the output fully
// deterministic.
//
// Each retained removal has direct execution evidence (every permutation and
// every padding layout replayed), and the final network is re-verified by the
// caller.
func pruneExhaustive(net Network, n, k int) (Network, error) {
	current := net.clone()
	for {
		removed := false
	sweep:
		for li, layer := range current {
			for ci := range layer {
				candidate := removeComparator(current, li, ci)
				if _, err := verifyExhaustive(candidate, n, k); err == nil {
					current = candidate
					removed = true
					break sweep
				}
			}
		}
		if !removed {
			return dropEmptyLayers(current), nil
		}
	}
}

// removeComparator returns a copy of net with one comparator deleted.
func removeComparator(net Network, layerIdx, compIdx int) Network {
	out := make(Network, len(net))
	for i, layer := range net {
		if i != layerIdx {
			out[i] = append(Layer(nil), layer...)
			continue
		}
		next := make(Layer, 0, len(layer)-1)
		next = append(next, layer[:compIdx]...)
		next = append(next, layer[compIdx+1:]...)
		out[i] = next
	}
	return out
}

// dropEmptyLayers removes layers that contain no comparator after pruning.
// Empty layers consume time without touching any wire, so deleting them
// changes neither the trace nor the semantics.
func dropEmptyLayers(net Network) Network {
	out := make(Network, 0, len(net))
	for _, layer := range net {
		if len(layer) > 0 {
			out = append(out, layer)
		}
	}
	return out
}
