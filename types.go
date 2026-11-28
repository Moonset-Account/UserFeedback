// Package owdmeasure implements a two-end network diagnostic measurement
// module. It reconstructs one-way delay (OWD) information from fixed-width
// counters in two independent clock domains, where each clock may wrap on its
// own and replies may be retransmitted or grouped so that receive instants are
// not uniquely known.
//
// All time results are expressed in seconds and kept as closed intervals
// [Lower, Upper]: the module never discards the uncertainty that comes from
// clock frequency ranges, counter wraps, retransmissions or grouped replies.
package owdmeasure

// Quality levels for a single probe's reconstructed OWD.
const (
	// QualityExact means a unique receive event was observed and the OWD
	// interval only carries clock-frequency uncertainty.
	QualityExact = "exact"
	// QualityAmbiguous means several receive events (retransmissions) or a
	// grouped reply envelope the true receive instant, so the OWD interval is
	// deliberately wider.
	QualityAmbiguous = "ambiguous"
	// QualityMissing means no reply confirmed the probe, so no OWD exists.
	QualityMissing = "missing"
)

// Clock describes one endpoint's fixed-width counter clock.
type Clock struct {
	// Width is the counter width in bits (1..64).
	Width uint
	// FreqMin and FreqMax bound the actual counter frequency in Hz. The
	// true frequency is assumed constant but unknown within this range.
	FreqMin float64
	FreqMax float64
}

// Transmit records that probe Seq was sent at counter value SendTick.
type Transmit struct {
	Seq      uint64
	SendTick uint64
}

// Ack is a single-probe reply. Several Ack entries with the same Seq model
// retransmissions: any one of them may be the actual confirmation, so the
// receive instant is only known to lie within their span.
type Ack struct {
	Seq          uint64
	ReceiveTick  uint64
	RetransmitID uint32 // distinguishes multiple replies for one probe
}

// GroupAck is a reply covering a consecutive range of probe sequence numbers.
// LoTick/HiTick envelope the (unknown, possibly reordered) receive instants of
// every member of the group.
type GroupAck struct {
	FirstSeq uint64
	LastSeq  uint64 // inclusive
	LoTick   uint64
	HiTick   uint64
}

// PathChange marks that probes with sequence number >= AtSeq travel over a new
// path. Each resulting path segment gets its own delay baseline.
type PathChange struct {
	AtSeq uint64
}

// DirectionInput is everything known about one measurement direction.
type DirectionInput struct {
	Name        string
	Clock       Clock
	Transmits   []Transmit
	Acks        []Ack
	GroupAcks   []GroupAck
	PathChanges []PathChange
}

// RTTWindow is an independently observed round-trip feasibility window used
// for cross-direction corroboration, expressed in seconds. An empty slice
// means no RTT reference is available.
type RTTWindow struct {
	Lower float64
	Upper float64
}

// SessionInput bundles both directions and optional RTT references.
type SessionInput struct {
	AB         DirectionInput
	BA         DirectionInput
	RTTWindows []RTTWindow
}

// Interval is a closed uncertainty interval in seconds.
type Interval struct {
	Lower float64
	Upper float64
}

// TickInterval is a closed interval of absolute (unwrapped) counter ticks.
type TickInterval struct {
	Lower uint64
	Upper uint64
}

// Sample is the reconstructed OWD for one probe.
type Sample struct {
	Seq       uint64
	PathIndex int
	// Quality is one of QualityExact, QualityAmbiguous, QualityMissing.
	Quality string
	// OWD is the one-way delay interval in seconds. It is nil for missing
	// samples.
	OWD *Interval
	// AmbiguitySources lists why a sample is ambiguous, e.g. "retransmit",
	// "group_ack". Empty for exact samples.
	AmbiguitySources []string
}

// PairVariation is the OWD difference between two adjacent confirmed probes,
// d = OWD(j) - OWD(i). Clock offset cancels in this difference even when the
// offset itself is unknown.
type PairVariation struct {
	FromSeq uint64
	ToSeq   uint64
	// Delta is d in seconds, as an interval.
	Delta Interval
	// Usable reports whether both endpoints are well-formed confirmed
	// samples within the same path segment.
	Usable bool
	// Reason explains why a pair is not usable.
	Reason string
}

// SegmentResult covers one path segment (delimited by path-change points).
type SegmentResult struct {
	Index      int
	StartSeq   uint64
	EndSeq     uint64 // inclusive; math.MaxUint64 means open ended
	SampleSeqs []uint64
	// Baseline is the minimum-OWD interval over the segment, used as the
	// relative baseline. It is nil when no confirmed sample exists.
	Baseline *Interval
	// Usable reports whether at least one usable adjacent pair exists.
	Usable bool
	Pairs  []PairVariation
}

// Contradiction records a cross-direction check that fails even though every
// direction is internally consistent.
type Contradiction struct {
	Kind   string
	Detail string
	OWDAB  Interval
	OWDBA  Interval
	RTT    *Interval
}

// DirectionResult is the full analysis for one direction.
type DirectionResult struct {
	Name     string
	Samples  []Sample
	Segments []SegmentResult
	// AnyError holds non-fatal structural problems found in the input.
	AnyError []string
}

// Report is the output of a full two-end session analysis.
type Report struct {
	AB DirectionResult
	BA DirectionResult
	// SharedOffset is the feasible interval of the unknown clock offset C
	// such that OWD = t_recv - t_send + C remains non-negative for every
	// confirmed sample. It is nil when no constraint can be derived.
	SharedOffset *Interval
	// OffsetKnown is false when the offset remains unconstrained / missing
	// baseline, in which case absolute OWDs stay uncertain.
	OffsetKnown    bool
	Contradictions []Contradiction
	// JointlyConsistent is true when no cross-direction contradiction exists.
	JointlyConsistent bool
}
