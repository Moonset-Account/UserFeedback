// Package overloadwatch implements an offline acceptance library for the
// question: "given a sustained overload, is it necessarily discovered by the
// existing monitoring chain, and if so, how early / how late can notification
// be?"
//
// # Model
//
// Time is a global, discrete tick counter starting at 0. Each probe samples at
// its own integer period and holds the sampled value until its next sample.
// All probes share one overload window [Start, Start+Duration-1]: before it
// they are steady (report 0), inside it they are overloaded (report 1). A
// probe whose scheduled sample is listed as missed takes no sample at that
// tick and keeps the previously held value.
//
// The aggregator reads at its own integer period. On every tick the probes
// sample first and the aggregator reads afterwards ("same beat: sample then
// aggregate"). An aggregation beat "hits" when at least RequiredProbes probes
// currently hold a value >= Threshold. An alarm fires at the aggregation beat
// that completes ConsecutiveBeats consecutive hits.
package overloadwatch

// Probe describes one probe.
type Probe struct {
	// Name is only used for traces and diagnostics. It must be unique.
	Name string
	// Period is the integer sampling period in ticks. Must be >= 1.
	Period int64
	// Phases lists the candidate start phases to enumerate. Every value must
	// satisfy 0 <= phase < Period. When empty, all residues 0..Period-1 are
	// used as candidates.
	Phases []int64
	// Misses lists absolute ticks at which this probe's scheduled sample is
	// dropped and the previously held value is kept. The list is a fixed tick
	// table shared by every candidate phase of the probe: on a tick that is not
	// a scheduled sample for a given phase, the entry is inert for that phase.
	// The value before any successful sample is the steady report 0.
	Misses []int64
}

// Config is a complete acceptance scenario.
type Config struct {
	Probes []Probe

	// AggPeriod is the aggregator read period in ticks. Must be >= 1.
	AggPeriod int64
	// AggPhase is the first aggregator read tick; later reads are
	// AggPhase + k*AggPeriod. Must satisfy 0 <= AggPhase < AggPeriod.
	AggPhase int64

	// RequiredProbes is the minimum number of probes that must currently
	// report a value >= Threshold for an aggregation beat to hit.
	RequiredProbes int
	// ConsecutiveBeats is the number of consecutive hitting aggregation beats
	// required before an alarm is raised. Must be >= 1.
	ConsecutiveBeats int
	// Threshold is the per-probe report value that counts as "reaching the
	// threshold". Values are integer reports; 0 is steady, 1 is overloaded.
	// Defaults to 1 when zero.
	Threshold int

	// StartMin and StartMax bound the unknown event start tick, inclusive.
	// All starts in [StartMin, StartMax] are enumerated.
	StartMin int64
	StartMax int64
	// Duration is the overload duration in ticks, counted inclusively:
	// overloaded ticks are [Start, Start+Duration-1]. Must be >= 1.
	Duration int64

	// MaxCombinations caps the number of phase/start combinations that may be
	// enumerated. Zero selects DefaultMaxCombinations. A scenario above the
	// cap is rejected with ErrTooManyCombinations instead of silently
	// returning a partial answer.
	MaxCombinations int
}

// DefaultMaxCombinations is the default cap on enumerated combinations.
const DefaultMaxCombinations = 2_000_000

// MaxWorkTicks is the default budget for total simulated ticks across every
// combination. It keeps a plausible-looking scenario from monopolising a CPU
// for an unbounded time. Scenarios above it are rejected with ErrTooExpensive.
const MaxWorkTicks = 400_000_000

// Alarm identifies one concrete combination that notifies.
type Alarm struct {
	// Tick is the global tick at which the alarm fires.
	Tick int64
	// Phases holds one candidate start phase per probe, in Config.Probes order.
	Phases []int64
	// Start is the event start tick for this combination.
	Start int64
}

// ProbeSample describes one probe on one tick.
type ProbeSample struct {
	Name string
	// Scheduled reports whether the tick was a scheduled sample tick.
	Scheduled bool
	// Sampled reports whether the probe actually took a sample on this tick.
	Sampled bool
	// Missed reports whether a scheduled sample was suppressed by Misses.
	Missed bool
	// Value is the value held by the probe after the sample phase of this tick.
	Value int
}

// TickRecord is one fully reproducible tick of a trace.
type TickRecord struct {
	Tick int64
	// EventActive reports whether this tick lies inside the overload window.
	EventActive bool
	// Probes holds the post-sample held value of every probe.
	Probes []ProbeSample
	// Aggregated reports whether the aggregator read on this tick.
	Aggregated bool
	// HitCount is the number of probes meeting the threshold, as seen by the
	// aggregator (valid only when Aggregated).
	HitCount int
	// Run is the number of consecutive hitting aggregation beats including
	// this one (valid only when Aggregated).
	Run int
	// Alarm reports whether the alarm fired on this tick.
	Alarm bool
}

// ComboResult is the outcome of simulating a single combination.
type ComboResult struct {
	Phases []int64
	Start  int64
	// Notified reports whether an alarm ever fired for this combination.
	Notified bool
	// AlarmTick is the notification tick; meaningful only when Notified.
	AlarmTick int64
	// Trace holds one record per simulated tick. It is populated by
	// SimulateCombo and left nil by Evaluate's bulk scan.
	Trace []TickRecord
}

// Result is the answer for the whole scenario.
type Result struct {
	// HasEarliest reports whether at least one combination notifies.
	HasEarliest bool
	// Earliest is the earliest notification over all notifying combinations.
	// On a tie the first combination in enumeration order is reported.
	Earliest Alarm
	// HasLatest reports whether at least one combination notifies.
	HasLatest bool
	// Latest is the latest notification over all notifying combinations.
	// On a tie the first combination in enumeration order is reported.
	Latest Alarm

	// MissCount is the number of combinations that notify on no tick at all.
	MissCount int
	// HasMiss reports whether at least one combination is fully missed.
	HasMiss bool
	// SampleMiss is the first fully missed combination in enumeration order.
	// Its Trace (from ComboResult.Trace semantics) is reproduced below.
	SampleMiss Alarm
	// Trace is a tick-by-tick reproduction of SampleMiss.
	Trace []TickRecord

	// CombosEvaluated is the number of phase/start combinations simulated.
	CombosEvaluated int
}
