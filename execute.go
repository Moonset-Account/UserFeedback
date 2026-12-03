package cenet

import "errors"

// apply performs one compare-exchange: the smaller record lands on c.Low.
// It contains no data-dependent branch that changes which wires are touched;
// only the direction of the conditional swap depends on the payload.
func apply(recs []Record, c Comparator) {
	if Less(recs[c.High], recs[c.Low]) {
		recs[c.Low], recs[c.High] = recs[c.High], recs[c.Low]
	}
}

// Execute runs net over an in-place copy-independent input of n records and
// returns the resulting wire order. The input slice is not modified.
//
// The sequence of wire pairs touched is fully determined by net and is
// identical for every input of the same length.
func Execute(net Network, recs []Record) ([]Record, error) {
	out, err := checkedCopy(net, recs)
	if err != nil {
		return nil, err
	}
	for _, layer := range net {
		for _, c := range layer {
			apply(out, c)
		}
	}
	return out, nil
}

// ExecuteTrace behaves like Execute and additionally reports the exact wire
// pairs touched, in execution order, flattened as [low0, high0, low1,
// high1, ...]. Layers do not introduce any trace marker: the trace is purely
// the fixed wire-number sequence required by the schedule.
func ExecuteTrace(net Network, recs []Record) ([]Record, []int, error) {
	out, err := checkedCopy(net, recs)
	if err != nil {
		return nil, nil, err
	}
	trace := make([]int, 0, net.ComparatorCount()*2)
	for _, layer := range net {
		for _, c := range layer {
			apply(out, c)
			trace = append(trace, c.Low, c.High)
		}
	}
	return out, trace, nil
}

// Trace returns the static wire-number sequence of net without executing it
// on any data. It is exactly the trace any equal-length input would produce.
func Trace(net Network) []int {
	trace := make([]int, 0, net.ComparatorCount()*2)
	for _, layer := range net {
		for _, c := range layer {
			trace = append(trace, c.Low, c.High)
		}
	}
	return trace
}

func checkedCopy(net Network, recs []Record) ([]Record, error) {
	n := 0
	for _, layer := range net {
		for _, c := range layer {
			if c.High > n {
				n = c.High
			}
		}
	}
	if len(recs) < n+1 && net.ComparatorCount() > 0 {
		return nil, errors.New("cenet: input length does not cover wires referenced by the network")
	}
	out := make([]Record, len(recs))
	copy(out, recs)
	return out, nil
}
