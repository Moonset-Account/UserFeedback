// Package windowintegral implements exact window integration for measurement
// curves that are assembled from independently produced shards (fragments).
// # Model
//
// A curve is a sorted set of valid samples (Sample) connected by linear
// interpolation between adjacent samples, plus a set of explicitly
// disconnected half-open intervals (Gap). All integrals and averages are
// computed with math/big.Rat, so the returned area and rational average are
// exact; integer time coordinates (typically Unix nanoseconds, but any
// monotonic integer unit works) keep the arithmetic exact.
//
// # Boundary convention
//
// Every query window is half-open [Start, End). A shard may therefore end at
// the left limit of a shared timestamp (its terminal sample anchors the
// segment up to that timestamp) while another shard starts at the right limit
// of the same timestamp (its initial sample anchors the segment from that
// timestamp). Samples sharing one timestamp are canonicalised to a single
// point by a total, grouping-independent priority (highest Version, then
// highest exact Value, then smallest Key), so fragment joins never create a
// duplicate segment and merging any grouping of the same shards yields the
// same curve and the same window results.
package windowintegral

import "math/big"

// Sample is one valid measurement at an integer Time coordinate.
//
// Value is an exact rational. Use Rat / RatInt to construct one; the
// library never mutates the Rat values it stores. Key is the stable identity
// used by Engine mutations; when empty the time coordinate is used. Version
// is a monotonic revision used to resolve duplicate timestamps coming from
// different shards or corrected points (larger wins).
type Sample struct {
	Key     string
	Time    int64
	Value   *big.Rat
	Version int64
}

// Gap is an explicitly disconnected interval [Start, End). No measurement
// curve exists inside a gap: its length is reported as missing time and the
// linear integral is carved out of it.
type Gap struct {
	Start int64
	End   int64
}

// Length returns the gap length (End-Start). Invalid gaps have non-positive
// length and are dropped during canonicalisation.
func (g Gap) Length() int64 { return g.End - g.Start }

// Window is a half-open integration window [Start, End).
type Window struct {
	Start int64
	End   int64
}

// Length returns the window length (End-Start).
func (w Window) Length() int64 { return w.End - w.Start }

// Contains reports whether t belongs to the half-open window.
func (w Window) Contains(t int64) bool { return w.Start <= t && t < w.End }

// Result is the exact outcome of integrating one Window over a Curve.
type Result struct {
	// Window is the queried half-open window.
	Window Window
	// Area is the exact integral of the piecewise-linear curve over the
	// covered portions of the window, excluding explicit gaps.
	Area *big.Rat
	// CoveredTime is the total integer time length inside the window where
	// the linear curve is defined (segments, with gaps carved out).
	CoveredTime int64
	// MissingTime is the total length of explicit gaps intersecting the
	// window (overlapping gaps are unioned first).
	MissingTime int64
	// UncoveredTime is window length minus CoveredTime minus MissingTime:
	// time with neither a defining segment nor a declared gap (for example
	// before the first or after the last sample).
	UncoveredTime int64
	// Average is the exact rational mean value Area/CoveredTime. It is nil
	// when CoveredTime is zero (a window that only touches gaps or is empty).
	Average *big.Rat
	// Segments is the number of adjacent sample segments with positive
	// intersection length with the window.
	Segments int
	// GapHits is the number of canonical (merged) gaps intersecting the
	// window.
	GapHits int
}

// Summary is the aggregate of several window results. The aggregate average
// is total area divided by total covered time (never an average of averages).
type Summary struct {
	WindowCount   int
	Area          *big.Rat
	CoveredTime   int64
	MissingTime   int64
	UncoveredTime int64
	Average       *big.Rat
}

// Fragment is one shard delivered by an upstream分片. Its samples and gaps
// are merged into the canonical curve; fragment identity is only used by the
// reactive Engine for replacement/removal bookkeeping.
type Fragment struct {
	ID      string
	Samples []Sample
	Gaps    []Gap
}

// Rat builds an exact rational value num/den.
func Rat(num, den int64) *big.Rat { return big.NewRat(num, den) }

// RatInt builds an exact integer rational value.
func RatInt(v int64) *big.Rat { return big.NewRat(v, 1) }

// cloneRat returns an independent copy of r; nil becomes zero.
func cloneRat(r *big.Rat) *big.Rat {
	if r == nil {
		return big.NewRat(0, 1)
	}
	return new(big.Rat).Set(r)
}

func ratOrZero(r *big.Rat) *big.Rat {
	if r == nil {
		return big.NewRat(0, 1)
	}
	return r
}

func maxInt64(a, b int64) int64 {
	if a > b {
		return a
	}
	return b
}

func minInt64(a, b int64) int64 {
	if a < b {
		return a
	}
	return b
}
