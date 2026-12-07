package offlinecorrection

import (
	"sort"
	"time"
)

// newLatencyHistogram builds a histogram with the given edges. Edges are
// copied and sorted ascending; duplicate or non-positive edges are rejected by
// the caller validation.
func newLatencyHistogram(edges []time.Duration) LatencyHistogram {
	e := make([]time.Duration, len(edges))
	copy(e, edges)
	sort.Slice(e, func(i, j int) bool { return e[i] < e[j] })
	bins := make([]LatencyBin, 0, len(e)+1)
	for _, up := range e {
		bins = append(bins, LatencyBin{Upper: up})
	}
	bins = append(bins, LatencyBin{Upper: LatencyOverflowUpper})
	return LatencyHistogram{Edges: e, Bins: bins}
}

// add records v in the appropriate bucket. Buckets are (prevEdge, edge] for
// edge buckets and (lastEdge, +Inf) for the overflow bucket. Negative values
// (never produced by this module) fall into the first bucket.
func (h *LatencyHistogram) add(v time.Duration) {
	h.Total++
	placed := false
	for i, edge := range h.Edges {
		if v <= edge {
			h.Bins[i].Count++
			placed = true
			break
		}
	}
	if !placed {
		h.Bins[len(h.Bins)-1].Count++
	}
}

// windowAccumulator is the mutable aggregation state for one time window.
type windowAccumulator struct {
	result WindowResult
	hist   LatencyHistogram
}

func newWindowAccumulator(index int64, base time.Time, width time.Duration, edges []time.Duration) *windowAccumulator {
	start, end := windowBounds(base, width, index)
	return &windowAccumulator{
		result: WindowResult{
			Index: index,
			Start: start,
			End:   end,
		},
		hist: newLatencyHistogram(edges),
	}
}

func (w *windowAccumulator) add(s Sample) {
	w.result.Total++
	w.result.Sum += s.Value
	if w.result.Total == 1 {
		w.result.Min = s.Value
		w.result.Max = s.Value
	} else {
		if s.Value < w.result.Min {
			w.result.Min = s.Value
		}
		if s.Value > w.result.Max {
			w.result.Max = s.Value
		}
	}
	w.hist.add(s.Value)
	switch s.Kind {
	case SampleMeasured:
		w.result.MeasuredCount++
	case SampleCorrection:
		w.result.CorrectionCount++
		w.result.CorrectionIDs = append(w.result.CorrectionIDs, s.CorrectionID)
	}
}

// finalize copies the latency histogram and sorts trace ID lists.
func (w *windowAccumulator) finalize(blockingIDs map[string]struct{}) WindowResult {
	w.result.Latency = w.hist
	sort.Strings(w.result.CorrectionIDs)
	ids := make([]string, 0, len(blockingIDs))
	for id := range blockingIDs {
		ids = append(ids, id)
	}
	sort.Strings(ids)
	w.result.BlockingRequestIDs = ids
	return w.result
}
