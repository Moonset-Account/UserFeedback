// Package dicerng extracts uniformly distributed bytes from independent,
// uniform dice rolls (six-sided and ten-sided dice as used in a key
// generation ceremony).
//
// The extractor keeps the unused randomness as a value x uniform on the
// integer interval [0,m). When a roll with s sides showing the 1-based
// value v is folded in, the new interval [0,m*s) is:
//
//	x' = x*s + (v-1), m' = m*s
//
// The prefix [0, q*256) of that interval is split into q blocks of 256
// equally likely integers. Each block emits one byte (the remainder of the
// interval value divided by 256) and the quotient q becomes the new
// residual range, so it can produce further bytes after later rolls. The
// tail [q*256, m*s) (r = m*s mod 256 values) cannot be split evenly into
// 256 parts, so it is retained as the new residual interval and merged with
// the next roll. This is the standard range-based rejection-sampling
// construction; every emitted byte is uniform and independent.
package dicerng

import "errors"

// Roll is one recorded dice throw from the ceremony.
//
// Seq is the continuous 1-based sequence number assigned to the throw.
// Sides is the die's face count (6 or 10). Value is the observed face,
// numbered 1 through Sides.
type Roll struct {
	Seq   int
	Sides int
	Value int
}

// Record is the recovery record of an extractor. It contains only
// committed rolls (their count), the residual state (ResidualValue uniform
// on [0, ResidualRange)) and the already emitted output position (number of
// bytes produced). Output bytes themselves are never stored here; the
// ceremony log keeps them.
type Record struct {
	CommittedRolls int `json:"committed_rolls"`
	ResidualValue  int `json:"residual_value"`
	ResidualRange  int `json:"residual_range"`
	OutputPosition int `json:"output_position"`
}

// Sentinel errors returned by an extractor. All of them leave the
// extractor's committed state untouched.
var (
	// ErrInvalidRoll means a roll has an unsupported face count, a face
	// value outside 1..Sides, or a non-positive sequence number.
	ErrInvalidRoll = errors.New("dicerng: invalid roll")

	// ErrSequenceGap means a roll arrived whose sequence number is not
	// exactly one greater than the last committed roll.
	ErrSequenceGap = errors.New("dicerng: roll sequence gap")

	// ErrRollConflict means a roll repeats a committed sequence number
	// with different sides or value. The state remains exactly as it was
	// before the conflicting roll (stopped before the conflict).
	ErrRollConflict = errors.New("dicerng: conflicting roll for same sequence number")

	// ErrInvalidRecord means a recovery record fails consistency checks.
	ErrInvalidRecord = errors.New("dicerng: invalid recovery record")
)

// Extractor folds dice rolls in arrival order and emits uniform bytes.
// An Extractor is not safe for concurrent use.
type Extractor struct {
	committed int // number of committed rolls (last committed sequence)
	x         int // residual value, uniform on [0,m)
	m         int // residual range
	outPos    int // number of bytes emitted so far
	lastSides int // die faces of the last committed roll (duplicate check)
	lastValue int // face value of the last committed roll (duplicate check)
}

// New returns an empty extractor with a single-point residual interval.
func New() *Extractor {
	return &Extractor{committed: 0, x: 0, m: 1, outPos: 0}
}

// merge folds a normalized roll value v0 (0-based, 0 <= v0 < sides) into a
// residual interval x uniform on [0,m). The result x' = x*sides + v0 is
// uniform on [0,m*sides): for every target t there is exactly one pair
// (x, v0) producing it.
func merge(x, m, sides, v0 int) (nx, nm int) {
	return x*sides + v0, m * sides
}

// extractBytes processes the interval x uniform on [0,m) while it is wide
// enough to contain a prefix of whole 256-value blocks.
//
// With q = m/256 and threshold = 256*q:
//   - if x < threshold, x lies in the evenly divisible prefix. x mod 256 is
//     a uniform byte and the quotient x/256, uniform on [0,q), is retained
//     as the new residual interval ("the quotient after producing a byte
//     can continue to be used");
//   - otherwise x lies in the tail of r = m mod 256 values. x-threshold is
//     uniform on [0,r) and is retained to be merged with the next roll.
//
// A retained quotient with range q >= 256 produces further bytes in the
// same loop, all independent of the previous ones.
func extractBytes(x, m int) (out []byte, rx, rm int) {
	for m >= 256 {
		q := m / 256
		threshold := 256 * q
		if x < threshold {
			out = append(out, byte(x%256))
			x, m = x/256, q
		} else {
			x, m = x-threshold, m-threshold
		}
	}
	return out, x, m
}

// Add commits one roll in arrival order and returns the bytes it produced
// (nil when the roll only enlarged the residual tail).
//
// Repeating the exact same roll (same sequence, sides and value) is an
// acknowledged duplicate and produces no extra bytes. A roll with an
// already committed sequence number but different sides or value fails
// with ErrRollConflict and the state is left at the pre-conflict point.
func (e *Extractor) Add(roll Roll) ([]byte, error) {
	if roll.Sides != 6 && roll.Sides != 10 {
		return nil, ErrInvalidRoll
	}
	if roll.Value < 1 || roll.Value > roll.Sides {
		return nil, ErrInvalidRoll
	}
	if roll.Seq <= 0 {
		return nil, ErrInvalidRoll
	}

	switch {
	case roll.Seq <= e.committed:
		// A sequence number that was already committed. Only an exact
		// re-delivery of the last committed roll is an idempotent
		// acknowledgement; anything else with an old number is either a
		// conflict (same number, different sides or value) or a stale
		// replay, and neither must change committed state.
		if roll.Seq == e.committed && roll.Sides == e.lastSides && roll.Value == e.lastValue {
			return nil, nil
		}
		if roll.Seq == e.committed {
			return nil, ErrRollConflict
		}
		return nil, ErrSequenceGap
	default:
		if roll.Seq != e.committed+1 {
			return nil, ErrSequenceGap
		}
	}

	x, m := merge(e.x, e.m, roll.Sides, roll.Value-1)
	out, rx, rm := extractBytes(x, m)

	e.committed = roll.Seq
	e.x, e.m = rx, rm
	e.lastSides, e.lastValue = roll.Sides, roll.Value
	e.outPos += len(out)
	return out, nil
}

// Snapshot returns a recovery record holding only the committed roll count,
// the residual state and the output position.
func (e *Extractor) Snapshot() Record {
	return Record{
		CommittedRolls: e.committed,
		ResidualValue:  e.x,
		ResidualRange:  e.m,
		OutputPosition: e.outPos,
	}
}

// Restore builds an extractor from a recovery record previously produced
// by Snapshot. The record is rejected if its residual interval is
// inconsistent. The last committed roll's sides and value are not part of
// the minimal record, so a restored extractor cannot recognize duplicate
// re-deliveries; feed new rolls with the next sequence number.
func Restore(rec Record) (*Extractor, error) {
	if rec.CommittedRolls < 0 || rec.OutputPosition < 0 {
		return nil, ErrInvalidRecord
	}
	if rec.ResidualRange < 1 || rec.ResidualValue < 0 || rec.ResidualValue >= rec.ResidualRange {
		return nil, ErrInvalidRecord
	}
	return &Extractor{
		committed: rec.CommittedRolls,
		x:         rec.ResidualValue,
		m:         rec.ResidualRange,
		outPos:    rec.OutputPosition,
	}, nil
}

// CommittedRolls returns the number of rolls committed so far (the highest
// committed sequence number).
func (e *Extractor) CommittedRolls() int { return e.committed }

// Residual returns the current residual value x, uniform on [0,m), and the
// residual range m.
func (e *Extractor) Residual() (x, m int) { return e.x, e.m }

// OutputPosition returns the number of bytes emitted so far.
func (e *Extractor) OutputPosition() int { return e.outPos }
