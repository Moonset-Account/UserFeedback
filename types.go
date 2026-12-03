// Package clocksync implements synthesis and feasibility solving for
// bidirectional timing samples of a data-center clock-synchronization link.
//
// # Model
//
// The host (master) clock is the reference: a host reading is a host time
// h. The slave clock is linear in host time with rational rate f and offset
// o (slave reading at host time zero):
//
//	S(h) = f*h + o,  f > 0,  f inside a caller-supplied rational interval.
//
// For one round r the six pieces are:
//
//	T1 = host send reading          (host clock, forward direction start)
//	T2 = slave receive reading      (slave clock, forward direction end)
//	T3 = slave send reading         (slave clock, backward direction start)
//	T4 = host receive reading       (host clock, backward direction end)
//	Cf = forward switch residence correction
//	Cb = backward switch residence correction
//
// After removing residence, the two one-way line propagation times of the
// round are the same non-negative value p_r. With the convention that
// corrections are durations in the common time unit:
//
//	T2 = f*(T1 + Cf + p_r) + o
//	T3 = f*(T4 - Cb - p_r) + o
//
// Eliminating p_r gives the exact round constraint used by the solver:
//
//	H_r = (T1 + T4 + Cf - Cb)/2      (corrected host midpoint)
//	Q_r = (T2 + T3)/2                 (slave midpoint reading)
//	Q_r = f*H_r + o
//
// and the propagation non-negativity is:
//
//	p_r = (f*L_r + X_r)/(2f) >= 0,
//	L_r = (T4 - T1) - (Cf + Cb),
//	X_r = T2 - T3.
//
// All arithmetic in Solve is exact rational arithmetic (math/big.Rat);
// integer timestamps/corrections are the wire-level input. A set of rounds
// is accepted only when every round shares one (f, o) satisfying the
// frequency interval and every propagation constraint. Incompatible
// materials produce *IncompatibleError naming the offending rounds; rounds
// are never dropped to make a fit.
package clocksync

import (
	"fmt"
	"math/big"
)

// Direction identifies a message direction through the switching fabric.
type Direction int

const (
	// DirectionForward is host -> slave (the Sync/forward leg).
	DirectionForward Direction = iota + 1
	// DirectionBackward is slave -> host (the Delay_Req/backward leg).
	DirectionBackward
)

// String returns the stable direction name.
func (d Direction) String() string {
	switch d {
	case DirectionForward:
		return "forward"
	case DirectionBackward:
		return "backward"
	default:
		return fmt.Sprintf("Direction(%d)", int(d))
	}
}

// Field identifies one of the six slots that make up a round.
type Field int

const (
	// FieldMasterSend is T1: host send timestamp, forward leg.
	FieldMasterSend Field = iota + 1
	// FieldSlaveReceive is T2: slave receive timestamp, forward leg.
	FieldSlaveReceive
	// FieldSlaveSend is T3: slave send timestamp, backward leg.
	FieldSlaveSend
	// FieldMasterReceive is T4: host receive timestamp, backward leg.
	FieldMasterReceive
	// FieldForwardResidence is Cf: forward-direction switch residence.
	FieldForwardResidence
	// FieldBackwardResidence is Cb: backward-direction switch residence.
	FieldBackwardResidence
)

// String returns the stable machine-readable field name.
func (f Field) String() string {
	switch f {
	case FieldMasterSend:
		return "master_send_T1"
	case FieldSlaveReceive:
		return "slave_receive_T2"
	case FieldSlaveSend:
		return "slave_send_T3"
	case FieldMasterReceive:
		return "master_receive_T4"
	case FieldForwardResidence:
		return "forward_residence_Cf"
	case FieldBackwardResidence:
		return "backward_residence_Cb"
	default:
		return fmt.Sprintf("Field(%d)", int(f))
	}
}

// Direction returns the direction this field belongs to.
func (f Field) Direction() Direction {
	switch f {
	case FieldMasterSend, FieldSlaveReceive, FieldForwardResidence:
		return DirectionForward
	case FieldSlaveSend, FieldMasterReceive, FieldBackwardResidence:
		return DirectionBackward
	default:
		return 0
	}
}

// Valid reports whether f is one of the six known slots.
func (f Field) Valid() bool {
	return f >= FieldMasterSend && f <= FieldBackwardResidence
}

// AllFields returns the six slots in canonical order.
func AllFields() []Field {
	return []Field{
		FieldMasterSend,
		FieldSlaveReceive,
		FieldSlaveSend,
		FieldMasterReceive,
		FieldForwardResidence,
		FieldBackwardResidence,
	}
}

// Receipt is one arrived piece of a timing exchange. Records may arrive in
// any order; the same (Round, Field) repeated with the same Value is a
// duplicate and contributes exactly one slot.
type Receipt struct {
	Round int64
	Field Field
	// Value is a timestamp reading (ns on the emitting clock) for the four
	// timestamp fields, or a signed residence correction (ns) for the two
	// correction fields.
	Value int64
}

// Sample is a fully assembled round: the four timestamps plus the two
// directional residence corrections, matched by round number.
type Sample struct {
	Round int64

	T1 int64 // host send
	T2 int64 // slave receive
	T3 int64 // slave send
	T4 int64 // host receive

	Cf int64 // forward residence correction
	Cb int64 // backward residence correction
}

// Receipts returns the six receipts that reconstruct this sample.
func (s Sample) Receipts() []Receipt {
	return []Receipt{
		{Round: s.Round, Field: FieldMasterSend, Value: s.T1},
		{Round: s.Round, Field: FieldSlaveReceive, Value: s.T2},
		{Round: s.Round, Field: FieldSlaveSend, Value: s.T3},
		{Round: s.Round, Field: FieldMasterReceive, Value: s.T4},
		{Round: s.Round, Field: FieldForwardResidence, Value: s.Cf},
		{Round: s.Round, Field: FieldBackwardResidence, Value: s.Cb},
	}
}

// FrequencyRange is the inclusive rational interval that the slave frequency
// f = d(slave reading)/d(host time) is guaranteed to lie in. Endpoints must
// be strictly positive and Min <= Max.
type FrequencyRange struct {
	Min *big.Rat
	Max *big.Rat
}

// NewFrequencyRange validates and constructs a FrequencyRange.
func NewFrequencyRange(min, max *big.Rat) (FrequencyRange, error) {
	fr := FrequencyRange{Min: new(big.Rat).Set(min), Max: new(big.Rat).Set(max)}
	if err := fr.Validate(); err != nil {
		return FrequencyRange{}, err
	}
	return fr, nil
}

// MustFrequencyRange is NewFrequencyRange but panics on invalid arguments.
// It is intended for tests and statically known configuration.
func MustFrequencyRange(min, max *big.Rat) FrequencyRange {
	fr, err := NewFrequencyRange(min, max)
	if err != nil {
		panic(err)
	}
	return fr
}

// PPMFrequencyRange builds the absolute-ratio interval
// [1+minPPM/1e6, 1+maxPPM/1e6] from signed parts-per-million bounds around
// nominal rate 1. minPPM must be <= maxPPM and the lower endpoint positive.
func PPMFrequencyRange(minPPM, maxPPM int64) (FrequencyRange, error) {
	if minPPM > maxPPM {
		return FrequencyRange{}, fmt.Errorf("%w: ppm bounds %d > %d",
			ErrInvalidFrequencyRange, minPPM, maxPPM)
	}
	const million = int64(1_000_000)
	min := big.NewRat(million+minPPM, million)
	max := big.NewRat(million+maxPPM, million)
	return NewFrequencyRange(min, max)
}

// MustPPMFrequencyRange is PPMFrequencyRange that panics on invalid bounds.
func MustPPMFrequencyRange(minPPM, maxPPM int64) FrequencyRange {
	fr, err := PPMFrequencyRange(minPPM, maxPPM)
	if err != nil {
		panic(err)
	}
	return fr
}

// Validate checks the interval invariants.
func (f FrequencyRange) Validate() error {
	if f.Min == nil || f.Max == nil {
		return fmt.Errorf("%w: nil endpoint", ErrInvalidFrequencyRange)
	}
	if f.Min.Sign() <= 0 {
		return fmt.Errorf("%w: Min=%s must be strictly positive",
			ErrInvalidFrequencyRange, f.Min.RatString())
	}
	if f.Min.Cmp(f.Max) > 0 {
		return fmt.Errorf("%w: Min=%s > Max=%s",
			ErrInvalidFrequencyRange, f.Min.RatString(), f.Max.RatString())
	}
	return nil
}

// TimeRange is an inclusive exact rational interval [Min, Max] with
// Min <= Max. A degenerate range has Min == Max.
type TimeRange struct {
	Min *big.Rat
	Max *big.Rat
}

// Float64Bounds returns the endpoints as float64 for logging/display.
func (r TimeRange) Float64Bounds() (min, max float64) {
	if r.Min != nil {
		min, _ = r.Min.Float64()
	}
	if r.Max != nil {
		max, _ = r.Max.Float64()
	}
	return min, max
}

// Int64Envelope returns the integer host-reading envelope
// (floor(Min), ceil(Max)) when both bounds fit in int64. It is the set of
// integer nanosecond readings that intersect the exact rational range; use
// Min/Max directly when exact fractions matter.
func (r TimeRange) Int64Envelope() (floorMin, ceilMax int64, ok bool) {
	if r.Min == nil || r.Max == nil {
		return 0, 0, false
	}
	// Rat.Denom is positive and big.Int.Div is Euclidean, so the quotient
	// of Num/Denom is exactly floor for signed rationals.
	floor := new(big.Int).Div(r.Min.Num(), r.Min.Denom())
	ceil := new(big.Int).Div(r.Max.Num(), r.Max.Denom())
	if !r.Max.IsInt() {
		ceil.Add(ceil, big.NewInt(1))
	}
	if !floor.IsInt64() || !ceil.IsInt64() {
		return 0, 0, false
	}
	return floor.Int64(), ceil.Int64(), true
}

// Rat returns an exact rational from an integer numerator and denominator.
// It is a thin wrapper around big.NewRat kept for readable call sites.
func Rat(num, den int64) *big.Rat { return big.NewRat(num, den) }

// ratInt64 is the exact rational form of an int64 reading.
func ratInt64(v int64) *big.Rat { return big.NewRat(v, 1) }

var ratTwo = big.NewRat(2, 1)
