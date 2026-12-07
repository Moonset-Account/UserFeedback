// Package offlinecorrection implements an offline correction module for
// closed-loop stress-test load.
//
// # Background
//
// A batch of closed-loop clients generates load: a client has at most one
// outstanding request and the next initiation is governed by a planned
// pacing interval schedule. When one request gets stuck, every later planned
// initiation of that same client that falls while the client is still
// occupied produces no measured sample.
//
// The module reconstructs the ideal planned initiation timeline from each
// client's interval schedule (whose interval may change at logical times),
// accounts for deliberate pause periods with the input-agreed resume origin,
// preserves every measured request value, and adds one synthetic delay sample
// per occupied-and-missed planned moment: the delay from that planned moment
// to the unblocking instant (the blocking request's real End). Every
// contribution is assigned to a fixed-size time window by its *original
// planned initiation time*, and every synthetic contribution carries a
// traceable link to the original blocking request.
//
// All inputs are ordinary in-memory synthetic data; the package performs no
// I/O and uses only the Go standard library.
package offlinecorrection

import (
	"time"
)

// IntervalSegment is one piece of a client's planned initiation interval
// schedule.
//
// The schedule is interpreted on a continuous logical clock anchored at the
// client leg origin (logical time zero maps to the leg's Origin real time).
// Segment i applies to a planned moment whose logical offset l satisfies
//
//	Segments[i].Start <= l < Segments[i+1].Start
//
// (with the last segment extending to infinity), and the interval attached to
// the segment containing a planned moment governs the gap from that moment
// to the next planned moment. Changing the interval at a segment boundary
// never resets the origin: the walk keeps accumulating logical time and no
// tick is inserted at the boundary itself.
type IntervalSegment struct {
	// Start is the logical offset (from the current leg origin) at which the
	// segment becomes effective. Segments must be ordered by Start, the first
	// segment must have Start == 0, and Starts must be strictly increasing.
	Start time.Duration

	// Interval is the planned spacing from a planned moment in this segment
	// to the next planned moment. It must be positive.
	Interval time.Duration
}

// Pause describes a deliberate period during which one client does not
// generate load ("暂停发压的时段").
//
// The pause covers the half-open real-time interval [Start, End): planned
// ticks whose reconstructed time falls in it are suppressed and do not
// produce correction records (the suspension is intentional, not an
// occupation by a stuck request). At the pause end the input convention
// supplies the new starting point: NewOrigin is the real timestamp of the
// first planned initiation of the next schedule leg. When NewOrigin is the
// zero value it defaults to End, i.e. load resumes at the pause end. The
// logical clock of the new leg restarts at zero and the interval table is
// interpreted relative to that new origin.
type Pause struct {
	// Start is the inclusive beginning of the pause.
	Start time.Time

	// End is the exclusive end of the pause.
	End time.Time

	// NewOrigin is the agreed new starting point after the pause. It must be
	// zero (meaning End) or not before End.
	NewOrigin time.Time

	// Reason is optional free-form provenance (e.g. "maintenance-window").
	Reason string
}

// ClientSchedule is the per-client planned cadence and its pause periods.
type ClientSchedule struct {
	// ClientID uniquely identifies the closed-loop client.
	ClientID string

	// Origin is the real timestamp of logical time zero of the first leg; it
	// is the first planned initiation of the client.
	Origin time.Time

	// Segments is the ordered interval schedule, see IntervalSegment.
	Segments []IntervalSegment

	// Pauses are the client's deliberate load-generation pauses. They must be
	// non-overlapping and start no earlier than Origin.
	Pauses []Pause
}

// Request is one measured sample: a real request with its real start and end
// interval ("真实起止区间"). The preserved measured latency is End-Start.
//
// In a closed-loop client the real request intervals of one client are
// non-overlapping. A request whose (Start, End) occupation contains later
// planned ticks is the "original blocking request" those corrections trace
// back to.
type Request struct {
	// ID uniquely identifies the measured request across the whole input.
	ID string

	// ClientID is the client that produced the request; it must match a
	// ClientSchedule.ClientID.
	ClientID string

	// Start is the real initiation timestamp.
	Start time.Time

	// End is the real completion timestamp; for a stuck request this is the
	// client's unblocking instant. End must be >= Start.
	End time.Time

	// PlannedAt optionally records the original planned initiation time used
	// for windowing this measured sample. When zero, the engine resolves it
	// from the reconstructed plan: first an exact match with a planned tick
	// at Start, otherwise the nearest planned tick.
	PlannedAt time.Time
}

// LatencyBin is one bucket of a latency histogram.
//
// Buckets are half-open ranges produced from ascending Upper edges: bucket i
// contains values v with (previousEdge < v <= Upper) for i < len(Edges); the
// final bucket (Upper == +Inf sentinel) contains v > last edge.
type LatencyBin struct {
	// Upper is the inclusive upper edge of the bucket. The final overflow
	// bucket uses LatencyOverflowUpper as its Upper.
	Upper time.Duration

	// Count is the number of contributions in the bucket.
	Count int64
}

// LatencyOverflowUpper is the sentinel Upper of the open-ended final latency
// bucket.
const LatencyOverflowUpper = time.Duration(1<<63 - 1)

// LatencyHistogram is a latency distribution with fixed edges.
type LatencyHistogram struct {
	// Edges are the configured ascending upper bounds (without the overflow
	// edge). Bins has len(Edges)+1 entries.
	Edges []time.Duration

	// Bins holds the counts per bucket, aligned with Edges plus the overflow.
	Bins []LatencyBin

	// Total is the number of values added.
	Total int64
}

// SampleKind distinguishes preserved measured values from synthetic
// correction samples.
type SampleKind string

const (
	// SampleMeasured is a preserved real request latency.
	SampleMeasured SampleKind = "measured"
	// SampleCorrection is a synthetic delay added for an occupied-missed
	// planned moment.
	SampleCorrection SampleKind = "correction"
)

// Sample is one contribution to the corrected time-window histogram.
type Sample struct {
	// Kind is either SampleMeasured or SampleCorrection.
	Kind SampleKind

	// ClientID is the owning client.
	ClientID string

	// RequestID is the measured request ID for measured samples, or the
	// original blocking request ID for correction samples.
	RequestID string

	// CorrectionID is set only for correction samples and matches
	// Correction.ID.
	CorrectionID string

	// PlannedAt is the original planned initiation time that governs window
	// assignment.
	PlannedAt time.Time

	// WindowIndex is the aligned time-window index containing PlannedAt.
	WindowIndex int64

	// Value is the histogram value: measured End-Start for measured samples,
	// or BlockingEnd-PlannedAt for correction samples.
	Value time.Duration
}

// Correction is the traceable record of one occupied-and-missed planned
// moment.
type Correction struct {
	// ID is the deterministic, globally unique correction identifier.
	ID string

	// ClientID is the client whose planned moment was missed.
	ClientID string

	// PlannedAt is the missed planned initiation time ("原定发起时间"); it is
	// also the windowing key.
	PlannedAt time.Time

	// WindowIndex / WindowStart / WindowEnd identify the time window selected
	// by PlannedAt.
	WindowIndex int64
	WindowStart time.Time
	WindowEnd   time.Time

	// BlockingRequestID is the original stuck request that occupied the
	// client; every correction is traceable to it.
	BlockingRequestID string

	// BlockingStart is the blocking request's real start.
	BlockingStart time.Time

	// BlockingEnd is the blocking request's real end, i.e. the unblocking
	// instant.
	BlockingEnd time.Time

	// Delay is the synthetic correction value BlockingEnd-PlannedAt.
	Delay time.Duration

	// Leg is the schedule leg index the planned tick belonged to (0 is the
	// initial origin leg; each pause re-anchoring increments it).
	Leg int
}

// WindowResult is one fixed-size time window of the corrected histogram.
type WindowResult struct {
	// Index is the aligned window index: window [Base+Index*Size,
	// Base+(Index+1)*Size). Indices may be negative for times before Base.
	Index int64

	// Start and End are the real-time boundaries of the window. End is
	// exclusive.
	Start time.Time
	End   time.Time

	// Total is the total number of contributions (measured + corrections).
	Total int

	// MeasuredCount is the number of preserved measured samples.
	MeasuredCount int

	// CorrectionCount is the number of synthetic correction samples.
	CorrectionCount int

	// Sum is the sum of all contribution values.
	Sum time.Duration

	// Min and Max are the extrema of contribution values; Min is zero when
	// the window is empty.
	Min time.Duration
	Max time.Duration

	// Latency is the within-window latency histogram.
	Latency LatencyHistogram

	// CorrectionIDs lists the correction records contributing to this window,
	// in deterministic order.
	CorrectionIDs []string

	// BlockingRequestIDs lists the unique original blocking request IDs that
	// corrections in this window trace to, in sorted order.
	BlockingRequestIDs []string
}

// PlannedTick is one reconstructed planned initiation moment.
type PlannedTick struct {
	// ClientID identifies the client.
	ClientID string

	// At is the real timestamp of the planned initiation.
	At time.Time

	// Logical is the logical offset within the leg origin.
	Logical time.Duration

	// Leg is the schedule leg index (see Correction.Leg).
	Leg int

	// Origin is the real anchor of the leg this tick belongs to.
	Origin time.Time
}

// DiagnosticCode enumerates non-fatal data-resolution notes.
type DiagnosticCode string

const (
	// DiagPlannedNearestMatch means a measured request had no explicit
	// PlannedAt and no planned tick exactly at its Start; the nearest tick was
	// used for windowing.
	DiagPlannedNearestMatch DiagnosticCode = "planned-time-nearest-match"

	// DiagNoPlannedTicks means a client's plan contained no tick within the
	// horizon; its requests were windowed by their real Start.
	DiagNoPlannedTicks DiagnosticCode = "no-planned-ticks-in-horizon"
)

// Diagnostic is a non-fatal note about how input data was resolved.
type Diagnostic struct {
	Code      DiagnosticCode
	Message   string
	ClientID  string
	RequestID string
	At        time.Time
}

// Stats summarizes the correction run.
type Stats struct {
	// Clients is the number of client schedules processed.
	Clients int

	// Pauses is the number of pause records processed.
	Pauses int

	// PlannedTicks is the total number of reconstructed planned ticks.
	PlannedTicks int

	// PauseSuppressedTicks is the number of reconstructed first-leg-candidate
	// ticks that fell inside a pause interval and were removed by the pause.
	PauseSuppressedTicks int

	// MeasuredSamples is the number of preserved measured request values.
	MeasuredSamples int

	// CorrectionSamples is the number of synthetic correction records.
	CorrectionSamples int
}

// Config controls windowing, the reconstruction horizon and latency bins.
type Config struct {
	// WindowSize is the fixed width of time windows. Must be positive.
	WindowSize time.Duration

	// WindowBase is the alignment origin for windows. If zero, the earliest
	// client Origin is used. Windows are aligned to multiples of WindowSize
	// from WindowBase (floor division, so pre-base times get negative
	// indices).
	WindowBase time.Time

	// Horizon is the inclusive upper real-time bound for planned-tick
	// generation. If zero, it defaults to the latest timestamp found among
	// client origins, pause anchors and request intervals.
	Horizon time.Time

	// LatencyBins are ascending positive upper edges for the latency
	// histogram. If empty, DefaultLatencyBins is used.
	LatencyBins []time.Duration
}

// Input is the complete offline correction input.
type Input struct {
	Schedules []ClientSchedule
	Requests  []Request
	Config    Config
}

// Result is the corrected histogram and its full traceability data.
type Result struct {
	// WindowBase and WindowSize are the resolved window alignment.
	WindowBase time.Time
	WindowSize time.Duration

	// Windows is the contiguous slice of time windows from the smallest to
	// the largest occupied window index; empty windows between them are
	// included with zero counts.
	Windows []WindowResult

	// Overall is the latency histogram over every contribution.
	Overall LatencyHistogram

	// Corrections is every synthetic correction record, ordered by client and
	// planned time.
	Corrections []Correction

	// Samples is every histogram contribution (measured and correction),
	// ordered by window index and planned time.
	Samples []Sample

	// Plans maps client ID to its reconstructed planned ticks.
	Plans map[string][]PlannedTick

	// Diagnostics contains non-fatal resolution notes.
	Diagnostics []Diagnostic

	// Stats summarizes the run.
	Stats Stats
}

// DefaultLatencyBins returns the standard latency edges used when
// Config.LatencyBins is empty: 1ms, 2ms, 5ms, 10ms, 20ms, 50ms, 100ms,
// 200ms, 500ms, 1s, 2s, 5s, 10s.
func DefaultLatencyBins() []time.Duration {
	return []time.Duration{
		time.Millisecond,
		2 * time.Millisecond,
		5 * time.Millisecond,
		10 * time.Millisecond,
		20 * time.Millisecond,
		50 * time.Millisecond,
		100 * time.Millisecond,
		200 * time.Millisecond,
		500 * time.Millisecond,
		time.Second,
		2 * time.Second,
		5 * time.Second,
		10 * time.Second,
	}
}
