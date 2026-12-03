// Package truncaccept implements a small acceptance module for a fixed-point
// truncation release protocol over the ring Z/qZ.
//
// A node publishes the masked, ring-wrapped residue (x + m) mod q of a secret
// fixed-point integer x. The private side reconstructs an integer quotient
// from the public residue alone, using a caller-supplied lookup rule, and the
// result is compared against exact floor division x/scale.
//
// For every secret value in the allowed interval the module computes, with
// exact rational arithmetic (math/big.Rat):
//
//   - the probability distribution of the public residue, induced by the
//     integer-weighted mask table;
//   - the probability distribution of the reconstruction error
//     (reconstructed quotient minus floor(x/scale)).
//
// A parameter set is accepted only if the public distribution is identical
// for every secret value AND every attainable error is within tolerance.
// Negative secrets, zero crossings and ring wrap-around are evaluated with
// the same rational arithmetic.
package truncaccept

import (
	"fmt"
	"math/big"
	"sort"
)

// MaxSecrets bounds the number of secret values evaluated in one call.
// The module is intended for small-scale acceptance checks; larger
// intervals are rejected during validation.
const MaxSecrets = 1 << 20

// MaskEntry is one row of the mask table: a mask value (interpreted modulo
// the ring modulus) and a non-negative integer weight. The probability of
// the entry is Weight / (sum of all weights).
type MaskEntry struct {
	Mask   int64
	Weight int64
}

// Params describes one acceptance evaluation.
type Params struct {
	Modulus   int64       // ring modulus q; must be even and >= 2
	Scale     int64       // fixed-point scale divisor s; must be >= 1
	Lo        int64       // smallest allowed secret value (inclusive)
	Hi        int64       // largest allowed secret value (inclusive)
	Tolerance int64       // maximum allowed |error|; must be >= 0
	Masks     []MaskEntry // mask table with integer weights
}

// LookupRule reconstructs an integer quotient from a public residue in
// [0, Modulus). It is supplied by the caller and may be any deterministic
// table or formula; see CenteredFloorLookup for the standard rule.
type LookupRule func(residue int64) int64

// Distribution is an exact probability distribution over int64 values.
// Probabilities are normalized big.Rat values and sum to 1.
type Distribution struct {
	Probs map[int64]*big.Rat
}

// ValueReport holds the per-secret evaluation results.
type ValueReport struct {
	Secret          int64        // the secret value x
	Public          Distribution // distribution of (x + m) mod q over the mask table
	Error           Distribution // distribution of (reconstructed quotient - floor(x/scale))
	MaxAbsErr       int64        // largest |error| with non-zero probability
	WithinTolerance bool         // MaxAbsErr <= Params.Tolerance
}

// Report is the outcome of one acceptance evaluation.
type Report struct {
	Values          []ValueReport // one entry per secret, ascending from Lo to Hi
	UniformPublic   bool          // public distribution identical for all secrets
	WithinTolerance bool          // every secret's errors within tolerance
	Accepted        bool          // UniformPublic && WithinTolerance
}

// FloorDiv returns floor(a/b) for b > 0, rounding toward negative infinity
// (unlike Go's truncating /). It is the reference "向下取整" operation.
func FloorDiv(a, b int64) int64 {
	q := a / b
	if a%b != 0 && a < 0 {
		q--
	}
	return q
}

// CenteredResidue maps v into the centered representative interval
// (-m/2, m/2] of the ring Z/mZ. m must be positive and even.
func CenteredResidue(v, m int64) int64 {
	r := mod(v, m)
	if r > m/2 {
		r -= m
	}
	return r
}

// CenteredFloorLookup builds the standard lookup rule: interpret the public
// residue as a centered signed integer, then floor-divide by the scale.
func CenteredFloorLookup(modulus, scale int64) LookupRule {
	return func(residue int64) int64 {
		return FloorDiv(CenteredResidue(residue, modulus), scale)
	}
}

// mod returns a mod m in [0, m) for m > 0.
func mod(a, m int64) int64 {
	r := a % m
	if r < 0 {
		r += m
	}
	return r
}

func abs64(v int64) int64 {
	if v < 0 {
		return -v
	}
	return v
}

// add merges delta into the probability of value.
func (d Distribution) add(value int64, delta *big.Rat) {
	if cur, ok := d.Probs[value]; ok {
		cur.Add(cur, delta)
	} else {
		d.Probs[value] = new(big.Rat).Set(delta)
	}
}

// Equal reports whether two distributions assign exactly equal rational
// probability to every value.
func (d Distribution) Equal(o Distribution) bool {
	if len(d.Probs) != len(o.Probs) {
		return false
	}
	for k, v := range d.Probs {
		ov, ok := o.Probs[k]
		if !ok || v.Cmp(ov) != 0 {
			return false
		}
	}
	return true
}

// Total returns the sum of all probabilities (1 for a full distribution).
func (d Distribution) Total() *big.Rat {
	t := new(big.Rat)
	for _, v := range d.Probs {
		t.Add(t, v)
	}
	return t
}

// Keys returns the supported values in ascending order.
func (d Distribution) Keys() []int64 {
	ks := make([]int64, 0, len(d.Probs))
	for k := range d.Probs {
		ks = append(ks, k)
	}
	sort.Slice(ks, func(i, j int) bool { return ks[i] < ks[j] })
	return ks
}

func (p Params) validate() error {
	if p.Modulus < 2 || p.Modulus%2 != 0 {
		return fmt.Errorf("truncaccept: modulus must be even and >= 2, got %d", p.Modulus)
	}
	if p.Scale < 1 {
		return fmt.Errorf("truncaccept: scale must be >= 1, got %d", p.Scale)
	}
	if p.Lo > p.Hi {
		return fmt.Errorf("truncaccept: empty secret interval [%d, %d]", p.Lo, p.Hi)
	}
	span := new(big.Int).Sub(big.NewInt(p.Hi), big.NewInt(p.Lo))
	if span.Cmp(big.NewInt(MaxSecrets-1)) > 0 {
		count := new(big.Int).Add(span, big.NewInt(1))
		return fmt.Errorf("truncaccept: secret interval too large (%s values, max %d)", count, MaxSecrets)
	}
	if p.Tolerance < 0 {
		return fmt.Errorf("truncaccept: tolerance must be >= 0, got %d", p.Tolerance)
	}
	if len(p.Masks) == 0 {
		return fmt.Errorf("truncaccept: mask table is empty")
	}
	total := new(big.Int)
	for i, m := range p.Masks {
		if m.Weight < 0 {
			return fmt.Errorf("truncaccept: mask entry %d has negative weight %d", i, m.Weight)
		}
		total.Add(total, big.NewInt(m.Weight))
	}
	if total.Sign() == 0 {
		return fmt.Errorf("truncaccept: total mask weight is zero")
	}
	return nil
}

// Evaluate runs the acceptance evaluation and returns the full report.
// It returns an error for invalid parameters or a nil lookup rule.
func Evaluate(p Params, rule LookupRule) (*Report, error) {
	if rule == nil {
		return nil, fmt.Errorf("truncaccept: lookup rule is nil")
	}
	if err := p.validate(); err != nil {
		return nil, err
	}

	total := new(big.Int)
	for _, m := range p.Masks {
		total.Add(total, big.NewInt(m.Weight))
	}

	rep := &Report{UniformPublic: true, WithinTolerance: true}
	for x := p.Lo; ; x++ {
		vr := ValueReport{
			Secret: x,
			Public: Distribution{Probs: make(map[int64]*big.Rat)},
			Error:  Distribution{Probs: make(map[int64]*big.Rat)},
		}
		want := FloorDiv(x, p.Scale)
		for _, m := range p.Masks {
			if m.Weight == 0 {
				continue
			}
			// Public residue: (x + m) mod q, reduced via pre-reduced
			// operands so no int64 overflow can occur for q < 2^62.
			res := mod(mod(x, p.Modulus)+mod(m.Mask, p.Modulus), p.Modulus)
			prob := new(big.Rat).SetFrac(big.NewInt(m.Weight), total)
			vr.Public.add(res, prob)

			err := rule(res) - want
			vr.Error.add(err, prob)
			if a := abs64(err); a > vr.MaxAbsErr {
				vr.MaxAbsErr = a
			}
		}
		vr.WithinTolerance = vr.MaxAbsErr <= p.Tolerance
		if !vr.WithinTolerance {
			rep.WithinTolerance = false
		}
		if len(rep.Values) > 0 && !vr.Public.Equal(rep.Values[0].Public) {
			rep.UniformPublic = false
		}
		rep.Values = append(rep.Values, vr)
		if x == p.Hi {
			break
		}
	}
	rep.Accepted = rep.UniformPublic && rep.WithinTolerance
	return rep, nil
}
