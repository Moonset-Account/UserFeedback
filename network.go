package cenet

import "errors"

// Comparator is one compare-exchange unit between two wires.
//
// When executed, the record that is smaller according to Less ends up on wire
// Low and the other record ends up on wire High. Both wire numbers are fixed
// before any secret data is observed.
type Comparator struct {
	Low  int
	High int
}

// Layer is a set of comparators that may execute in parallel. Comparators in
// one layer must be wire-disjoint; every wire is touched at most once.
type Layer []Comparator

// Network is an ordered list of comparator layers, executed from first to
// last.
type Network []Layer

// NewNetwork validates a candidate against wire count n and returns a
// defensive deep copy. It is an error to reference a wire outside [0, n), to
// compare a wire with itself, or to place two comparators sharing a wire in
// the same layer.
func NewNetwork(n int, layers []Layer) (Network, error) {
	if n < 1 {
		return nil, errors.New("cenet: wire count must be positive")
	}
	out := make(Network, 0, len(layers))
	for _, layer := range layers {
		seen := make(map[int]bool)
		next := make(Layer, 0, len(layer))
		for _, c := range layer {
			if c.Low < 0 || c.Low >= n || c.High < 0 || c.High >= n {
				return nil, errors.New("cenet: comparator references wire outside [0,n)")
			}
			if c.Low == c.High {
				return nil, errors.New("cenet: comparator must connect two distinct wires")
			}
			if seen[c.Low] || seen[c.High] {
				return nil, errors.New("cenet: comparators in one layer must be wire-disjoint")
			}
			seen[c.Low] = true
			seen[c.High] = true
			next = append(next, c)
		}
		out = append(out, next)
	}
	return out, nil
}

// ComparatorCount returns the total number of comparators across all layers.
func (net Network) ComparatorCount() int {
	total := 0
	for _, l := range net {
		total += len(l)
	}
	return total
}

// clone returns a deep copy so pruning never mutates the caller's network.
func (net Network) clone() Network {
	out := make(Network, len(net))
	for i, l := range net {
		out[i] = append(Layer(nil), l...)
	}
	return out
}

// OddEvenTransposition builds the canonical odd-even transposition sorting
// network on n wires: n alternating phases of (1,2),(3,4),... and
// (0,1),(2,3),... . It fully sorts every input under any total order, which
// makes it a valid candidate for every 1 <= k <= n. It contains n layers.
func OddEvenTransposition(n int) (Network, error) {
	if n < 1 {
		return nil, errors.New("cenet: wire count must be positive")
	}
	layers := make(Network, 0, n)
	for phase := 0; phase < n; phase++ {
		start := 1 - phase%2 // phase 0: pairs (1,2),(3,4)...; phase 1: (0,1),(2,3)...
		layer := Layer{}
		for w := start; w+1 < n; w += 2 {
			layer = append(layer, Comparator{Low: w, High: w + 1})
		}
		layers = append(layers, layer)
	}
	return layers, nil
}

// InsertionNetwork builds an insertion-sort style comparator network on n
// wires. Each new wire is bubbled left through the already sorted prefix,
// with independent bubbling steps grouped into one layer where possible. The
// result fully sorts every input and serves as a second independent
// candidate for testing.
func InsertionNetwork(n int) (Network, error) {
	if n < 1 {
		return nil, errors.New("cenet: wire count must be positive")
	}
	layers := Network{}
	for r := 1; r < n; r++ {
		// Insert wire r by compare-exchanges (r-1,r), (r-2,r-1), ... in
		// successive layers so each layer stays wire-disjoint.
		for w := r; w > 0; w-- {
			layers = append(layers, Layer{{Low: w - 1, High: w}})
		}
	}
	return layers, nil
}
