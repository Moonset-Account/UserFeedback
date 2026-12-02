// Package feedbackverify implements sender-side verification of transport
// acknowledgement feedback that carries packet-number ranges together with
// cumulative ECN counters.
//
// The model verified here is:
//
//   - A packet sent as NotECT can never be counted by an ECN counter.
//   - A packet sent as ECT0 or ECT1 (the two markable types) may be observed
//     either unchanged or as CE while in flight.
//   - A packet sent as CE can only remain CE.
//   - Feedback frames are grouped into snapshots identified by SnapshotID.
//     Every snapshot may arrive in several segments; the segment carrying
//     Fin=true seals the snapshot. Cumulative counters of a snapshot describe
//     the union of all packets covered by that snapshot and every earlier one.
//   - Overlapping ranges, delayed (late) snapshots and repeated acknowledges
//     never cause double counting: coverage is a set union.
//
// After each accepted segment, Process seals every snapshot whose Fin segment
// has been seen, replays sealed snapshots in snapshot-number order and checks
// whether one fixed per-packet marking interpretation exists that satisfies
// all sealed feedback. The first contradiction is reported; a verifier that
// failed stays failed.
package feedbackverify

import (
	"fmt"
	"math/big"
	"math/bits"
	"sort"
)

// PacketType is the ECN type with which a packet was actually sent.
type PacketType int

const (
	// NotECT packets are not ECN-capable and never contribute to ECN counters.
	NotECT PacketType = iota
	// ECT0 is the first markable packet type. It may arrive as ECT0 or CE.
	ECT0
	// ECT1 is the second markable packet type. It may arrive as ECT1 or CE.
	ECT1
	// CE packets were already congested at send time and can only remain CE.
	CE
)

// Counters are the three cumulative receiver counters of a feedback snapshot.
type Counters struct {
	ECT0 int64
	ECT1 int64
	CE   int64
}

// Range is an inclusive packet-number interval.
type Range struct {
	Lo int64
	Hi int64
}

// Frame is one feedback segment. Segments sharing a SnapshotID belong to the
// same snapshot; the segment with Fin=true seals it.
type Frame struct {
	SnapshotID int64
	Ranges     []Range
	Counters   Counters
	Fin        bool
}

// MarkBreakdown reports how newly covered markable packets of one sent type
// are classified at the moment their snapshot is evaluated.
type MarkBreakdown struct {
	// ForcedMarked packets must be CE in every feasible interpretation.
	ForcedMarked int64
	// ForcedUnmarked packets must keep their original ECT type in every
	// feasible interpretation.
	ForcedUnmarked int64
	// Ambiguous packets admit both a marked and an unmarked interpretation.
	Ambiguous int64
}

// SegmentResult describes one sealed snapshot at the first time its feedback
// becomes determined. Replaying the same snapshot later never produces a
// second result; an identical repeated segment is reported with Duplicate=true
// and the original result.
type SegmentResult struct {
	SnapshotID int64
	// Late is true when another snapshot with a larger ID had already sealed
	// before this snapshot's Fin segment was processed.
	Late bool
	// Duplicate is true when the input frame was an exact repeat of an
	// already sealed snapshot.
	Duplicate bool

	// NewCovered is the number of packets first covered by this snapshot
	// (duplicated and overlapping ranges counted once).
	NewCovered int64

	// NewCE is the increase of the CE counter versus the previous snapshot.
	NewCE int64
	// NewCongestion is the increase of in-flight CE marks versus the previous
	// snapshot, i.e. NewCE minus newly covered packets that were sent as CE.
	NewCongestion int64

	// ECT0 / ECT1 classify the newly covered markable packets.
	ECT0 MarkBreakdown
	ECT1 MarkBreakdown
}

// Contradiction codes returned inside *ContradictionError.
const (
	// ErrUnknownPacket: a range references a packet number with no sent type.
	ErrUnknownPacket = "unknown packet"
	// ErrBadRange: a range is empty or reversed.
	ErrBadRange = "bad range"
	// ErrCounterMismatch: segments of one snapshot carry different counters.
	ErrCounterMismatch = "counter mismatch"
	// ErrSealedMutation: a sealed snapshot was changed by a later segment.
	ErrSealedMutation = "snapshot already sealed"
	// ErrECT0Overflow: ECT0 counter exceeds ECT0 packets covered.
	ErrECT0Overflow = "ECT0 counter overflow"
	// ErrECT1Overflow: ECT1 counter exceeds ECT1 packets covered.
	ErrECT1Overflow = "ECT1 counter overflow"
	// ErrCEMinimumViolation: CE counter is below the covered sent-CE count.
	ErrCEMinimumViolation = "CE counter below fixed CE packets"
	// ErrCounterSum: the three counters do not partition the covered ECN packets.
	ErrCounterSum = "counter sum mismatch"
	// ErrMarkDelta: marks increased without enough newly covered markable packets.
	ErrMarkDelta = "mark increase exceeds newly covered packets"
	// ErrVerifierFailed: the verifier already reported an earlier contradiction.
	ErrVerifierFailed = "verifier already failed"
)

// ContradictionError is the first feedback inconsistency detected.
type ContradictionError struct {
	Code       string
	SnapshotID int64
	Detail     string
}

func (e *ContradictionError) Error() string {
	return fmt.Sprintf("feedbackverify: %s at snapshot %d: %s", e.Code, e.SnapshotID, e.Detail)
}

func snapError(code string, snapshotID int64, format string, args ...any) error {
	return &ContradictionError{
		Code:       code,
		SnapshotID: snapshotID,
		Detail:     fmt.Sprintf(format, args...),
	}
}

type snapshotState struct {
	id       int64
	ranges   []Range
	set      *big.Int
	counters Counters
	sealed   bool
	late     bool
	result   *SegmentResult
}

// Verifier replays feedback frames against a fixed per-packet send-type trace.
type Verifier struct {
	packetTypes []PacketType
	typeBits    [4]*big.Int
	snapshots   map[int64]*snapshotState
	order       []int64
	maxSealed   int64
	haveMax     bool
	failed      error
}

// New builds a Verifier for the given per-packet send types. Packet numbers
// are the slice indices.
func New(packetTypes []PacketType) *Verifier {
	v := &Verifier{
		packetTypes: append([]PacketType(nil), packetTypes...),
		snapshots:   make(map[int64]*snapshotState),
	}
	for t := range v.typeBits {
		v.typeBits[t] = new(big.Int)
	}
	for i, pt := range packetTypes {
		if pt < NotECT || pt > CE {
			pt = NotECT
		}
		v.typeBits[pt].SetBit(v.typeBits[pt], i, 1)
	}
	return v
}

func rangesEqual(a, b []Range) bool {
	if len(a) != len(b) {
		return false
	}
	for i := range a {
		if a[i] != b[i] {
			return false
		}
	}
	return true
}

func countersEqual(a, b Counters) bool {
	return a.ECT0 == b.ECT0 && a.ECT1 == b.ECT1 && a.CE == b.CE
}

func (v *Verifier) rangeSet(snapshotID int64, ranges []Range) (*big.Int, error) {
	set := new(big.Int)
	n := int64(len(v.packetTypes))
	for _, r := range ranges {
		if r.Lo > r.Hi || r.Lo < 0 {
			return nil, snapError(ErrBadRange, snapshotID, "range [%d,%d] is invalid", r.Lo, r.Hi)
		}
		if r.Hi >= n {
			return nil, snapError(ErrUnknownPacket, snapshotID,
				"packet %d is outside the send trace of %d packets", r.Hi, n)
		}
		for p := r.Lo; p <= r.Hi; p++ {
			set.SetBit(set, int(p), 1)
		}
	}
	return set, nil
}

func popCount(set *big.Int) int64 {
	words := set.Bits()
	var n int
	for _, w := range words {
		n += bits.OnesCount64(uint64(w))
	}
	return int64(n)
}

func (v *Verifier) countType(set *big.Int, t PacketType) int64 {
	return popCount(new(big.Int).And(set, v.typeBits[t]))
}

// Process feeds one feedback segment. It returns one SegmentResult per
// snapshot that becomes determined in this call. A non-Fin segment produces
// no result. The first contradiction makes every later call fail with
// ErrVerifierFailed.
func (v *Verifier) Process(f Frame) ([]SegmentResult, error) {
	if v.failed != nil {
		return nil, &ContradictionError{
			Code:       ErrVerifierFailed,
			SnapshotID: f.SnapshotID,
			Detail:     v.failed.Error(),
		}
	}

	st, known := v.snapshots[f.SnapshotID]
	if !known {
		st = &snapshotState{id: f.SnapshotID, set: new(big.Int)}
		v.snapshots[f.SnapshotID] = st
		v.order = append(v.order, f.SnapshotID)
		sort.Slice(v.order, func(i, j int) bool { return v.order[i] < v.order[j] })
	} else if st.sealed {
		// A sealed snapshot is immutable. An exact repeat is idempotent.
		if !f.Fin || !rangesEqual(st.ranges, f.Ranges) || !countersEqual(st.counters, f.Counters) {
			return nil, v.fail(snapError(ErrSealedMutation, f.SnapshotID,
				"a different segment arrived after the Fin marker"))
		}
		dup := *st.result
		dup.Duplicate = true
		return []SegmentResult{dup}, nil
	}

	frameSet, err := v.rangeSet(f.SnapshotID, f.Ranges)
	if err != nil {
		return nil, v.fail(err)
	}

	if len(st.ranges) > 0 && !countersEqual(st.counters, f.Counters) {
		return nil, v.fail(snapError(ErrCounterMismatch, f.SnapshotID,
			"segments of one snapshot report different cumulative counters"))
	}

	st.ranges = append(st.ranges, f.Ranges...)
	st.set.Or(st.set, frameSet)
	st.counters = f.Counters

	if !f.Fin {
		return nil, nil
	}

	st.sealed = true
	if v.haveMax && f.SnapshotID < v.maxSealed {
		st.late = true
	}
	if !v.haveMax || f.SnapshotID > v.maxSealed {
		v.maxSealed = f.SnapshotID
		v.haveMax = true
	}

	results, err := v.evaluate()
	if err != nil {
		return nil, v.fail(err)
	}
	return results, nil
}

func (v *Verifier) fail(err error) error {
	v.failed = err
	return err
}

// evaluate replays all currently sealed snapshots in ID order and emits
// results for snapshots not evaluated before.
func (v *Verifier) evaluate() ([]SegmentResult, error) {
	sealed := make([]*snapshotState, 0, len(v.order))
	for _, id := range v.order {
		if st := v.snapshots[id]; st.sealed {
			sealed = append(sealed, st)
		}
	}

	covered := new(big.Int)
	var prevM0, prevM1 int64
	var prevCE int64

	// Per-packet forced classification for markable packets.
	forcedMark0 := new(big.Int)
	forcedUnmark0 := new(big.Int)
	forcedMark1 := new(big.Int)
	forcedUnmark1 := new(big.Int)

	var out []SegmentResult
	for _, st := range sealed {
		newSet := new(big.Int).AndNot(st.set, covered)

		n0 := v.countType(st.set, ECT0)
		n1 := v.countType(st.set, ECT1)
		nCE := v.countType(st.set, CE)

		c := st.counters
		if c.ECT0 < 0 || c.ECT1 < 0 || c.CE < 0 {
			return nil, snapError(ErrCounterSum, st.id, "negative counters are impossible")
		}
		// The CE lower bound is a type-invariant and must be checked before
		// the ECT overflow checks so a CE counter that is too small because
		// fixed-CE packets went missing is classified correctly.
		if c.CE < nCE {
			return nil, snapError(ErrCEMinimumViolation, st.id,
				"counter CE=%d but %d covered packets were already sent as CE", c.CE, nCE)
		}
		if c.ECT0 > n0 {
			return nil, snapError(ErrECT0Overflow, st.id,
				"counter ECT0=%d but only %d covered packets were sent as ECT0", c.ECT0, n0)
		}
		if c.ECT1 > n1 {
			return nil, snapError(ErrECT1Overflow, st.id,
				"counter ECT1=%d but only %d covered packets were sent as ECT1", c.ECT1, n1)
		}
		ecnPackets := n0 + n1 + nCE
		if c.ECT0+c.ECT1+c.CE != ecnPackets {
			return nil, snapError(ErrCounterSum, st.id,
				"counters sum to %d but %d covered packets are ECN-capable",
				c.ECT0+c.ECT1+c.CE, ecnPackets)
		}

		m0 := n0 - c.ECT0
		m1 := n1 - c.ECT1
		// The overflow and non-negativity checks above already guarantee
		// 0 <= m0 <= n0 and 0 <= m1 <= n1.
		dM0 := m0 - prevM0
		dM1 := m1 - prevM1
		if dM0 < 0 {
			return nil, snapError(ErrMarkDelta, st.id,
				"ECT0 congestion marks decreased from %d to %d", prevM0, m0)
		}
		if dM1 < 0 {
			return nil, snapError(ErrMarkDelta, st.id,
				"ECT1 congestion marks decreased from %d to %d", prevM1, m1)
		}
		new0 := v.countType(newSet, ECT0)
		new1 := v.countType(newSet, ECT1)
		if dM0 > new0 {
			return nil, snapError(ErrMarkDelta, st.id,
				"ECT0 marks increased by %d but only %d new ECT0 packets were covered", dM0, new0)
		}
		if dM1 > new1 {
			return nil, snapError(ErrMarkDelta, st.id,
				"ECT1 marks increased by %d but only %d new ECT1 packets were covered", dM1, new1)
		}

		res := &SegmentResult{
			SnapshotID:    st.id,
			Late:          st.late,
			NewCovered:    popCount(newSet),
			NewCE:         c.CE - prevCE,
			NewCongestion: dM0 + dM1,
		}
		res.ECT0 = v.classify(newSet, covered, ECT0, new0, dM0, m0 == n0, forcedMark0, forcedUnmark0)
		res.ECT1 = v.classify(newSet, covered, ECT1, new1, dM1, m1 == n1, forcedMark1, forcedUnmark1)

		if st.result == nil {
			st.result = res
			out = append(out, *res)
		}
		covered.Or(covered, newSet)
		prevM0, prevM1, prevCE = m0, m1, c.CE
	}
	return out, nil
}

// classify assigns newly covered markable packets of one type to
// forced-marked / forced-unmarked / ambiguous under the nested cardinalities
// and updates the persistent classification sets. covered is the union of
// all earlier snapshots; newSet is this snapshot's added coverage.
func (v *Verifier) classify(
	newSet, covered *big.Int,
	t PacketType,
	newCount, delta int64,
	saturated bool,
	forcedMark, forcedUnmark *big.Int,
) MarkBreakdown {
	batch := new(big.Int).And(newSet, v.typeBits[t])
	out := MarkBreakdown{}

	if newCount > 0 {
		switch {
		case delta == 0:
			// The whole new batch must stay unmarked; marks can never be added
			// later to packets already covered here.
			forcedUnmark.Or(forcedUnmark, batch)
			out.ForcedUnmarked = newCount
		case delta == newCount:
			// Every newly covered packet of this type is required to be marked.
			// This includes the saturated case m == n.
			forcedMark.Or(forcedMark, batch)
			out.ForcedMarked = newCount
		default:
			// 0 < delta < newCount: any delta packets of the batch can carry
			// the marks, so each packet stays ambiguous for now.
			out.Ambiguous = newCount
		}
	}

	if saturated {
		// Saturation (m == n) forces every covered, not-yet-decided packet
		// to be marked, including ambiguity inherited from earlier snapshots.
		// Under feasible input the delta == newCount branch above already marks
		// the new batch; this block additionally keeps the persistent forced
		// sets consistent when no new packet of this type arrives.
		currentCovered := new(big.Int).Or(covered, newSet)
		decided := new(big.Int).Or(forcedMark, forcedUnmark)
		resolved := new(big.Int).And(currentCovered, v.typeBits[t])
		resolved.AndNot(resolved, decided)
		forcedMark.Or(forcedMark, resolved)
	}
	return out
}
