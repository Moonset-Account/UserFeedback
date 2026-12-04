package shufflecred

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"fmt"
	"math/big"
)

// Rejection codes returned in LegReport / RoundConclusion. They are stable
// machine-readable tokens and never carry permutation or randomness values.
const (
	CodeOK                 = "ok"
	CodeParamsInvalid      = "params_invalid"
	CodeLengthMismatch     = "length_mismatch"
	CodePermLength         = "permutation_length"
	CodeRandLength         = "rands_length"
	CodePermOutOfRange     = "perm_out_of_range"
	CodePermDuplicate      = "perm_duplicate"
	CodeNotBijection       = "not_bijection"
	CodeCipherMalformed    = "ciphertext_malformed"
	CodeRandInvalid        = "rand_invalid"
	CodeComponentAMismatch = "component_a_mismatch"
	CodeComponentBMismatch = "component_b_mismatch"
)

// Opening is the revealed witness for one challenged leg. Perm[j] is the
// source position corresponding to destination position j (a positional
// bijection over indices), and Rands[j] is the SAME re-randomization
// exponent used for both ciphertext components at position j.
type Opening struct {
	Side  Side       `json:"side"`
	Perm  []int      `json:"permutation"`
	Rands []*big.Int `json:"rands"`
}

// PositionFailure describes one failed positional check. Position is -1
// for list-level failures (lengths, parameters).
type PositionFailure struct {
	Position int    `json:"position"`
	Code     string `json:"code"`
	Detail   string `json:"detail"`
}

// LegReport is the deterministic result of verifying one leg opening.
type LegReport struct {
	Valid            bool              `json:"valid"`
	Bijection        bool              `json:"bijection"`
	PositionsChecked int               `json:"positions_checked"`
	Failures         []PositionFailure `json:"failures,omitempty"`
}

// FirstCode returns the code of the first failure, or CodeOK when valid.
func (r LegReport) FirstCode() string {
	if r.Valid || len(r.Failures) == 0 {
		return CodeOK
	}
	return r.Failures[0].Code
}

// CheckLeg verifies a single input->destination shuffle leg against the
// supplied group parameters. Every destination position j is checked
// against source position op.Perm[j] with exponent op.Rands[j]:
//
//	dst[j].A == src[perm[j]].A * G^rands[j] mod P
//	dst[j].B == src[perm[j]].B * Y^rands[j] mod P
//
// The permutation is checked as an index bijection independent of ciphertext
// values; identical ciphertext values at different positions are still
// accounted position by position.
func CheckLeg(p GroupParams, src, dst []Ciphertext, op Opening) LegReport {
	rep := LegReport{}

	if err := p.Validate(); err != nil {
		rep.Failures = append(rep.Failures, PositionFailure{
			Position: -1, Code: CodeParamsInvalid, Detail: err.Error(),
		})
		return rep
	}

	n := len(src)
	if len(dst) != n {
		rep.Failures = append(rep.Failures, PositionFailure{
			Position: -1, Code: CodeLengthMismatch,
			Detail: fmt.Sprintf("source has %d ciphertexts but destination has %d", n, len(dst)),
		})
		return rep
	}
	if len(op.Perm) != n {
		rep.Failures = append(rep.Failures, PositionFailure{
			Position: -1, Code: CodePermLength,
			Detail: fmt.Sprintf("permutation length %d != batch size %d", len(op.Perm), n),
		})
	}
	if len(op.Rands) != n {
		rep.Failures = append(rep.Failures, PositionFailure{
			Position: -1, Code: CodeRandLength,
			Detail: fmt.Sprintf("rands length %d != batch size %d", len(op.Rands), n),
		})
	}
	if len(op.Perm) != n || len(op.Rands) != n {
		return rep
	}

	for i, c := range src {
		if !c.validFor(p) {
			rep.Failures = append(rep.Failures, PositionFailure{
				Position: i, Code: CodeCipherMalformed, Detail: "source ciphertext component out of range",
			})
		}
	}
	for j, c := range dst {
		if !c.validFor(p) {
			rep.Failures = append(rep.Failures, PositionFailure{
				Position: j, Code: CodeCipherMalformed, Detail: "destination ciphertext component out of range",
			})
		}
	}

	// Positional bijection check over indices, never over ciphertext values.
	seen := make([]bool, n)
	bijection := true
	for j, v := range op.Perm {
		if v < 0 || v >= n {
			rep.Failures = append(rep.Failures, PositionFailure{
				Position: j, Code: CodePermOutOfRange,
				Detail: fmt.Sprintf("permutation value %d outside [0,%d)", v, n),
			})
			bijection = false
			continue
		}
		if seen[v] {
			rep.Failures = append(rep.Failures, PositionFailure{
				Position: j, Code: CodePermDuplicate,
				Detail: fmt.Sprintf("source index %d used more than once", v),
			})
			bijection = false
			continue
		}
		seen[v] = true
	}
	if bijection {
		for _, used := range seen {
			if !used {
				bijection = false
				break
			}
		}
	}
	rep.Bijection = bijection
	if !bijection {
		// A non-bijection cannot define a one-to-one shuffle; report and
		// do not evaluate the algebraic equations.
		rep.Valid = false
		return rep
	}

	order := p.Order()
	for j := 0; j < n; j++ {
		i := op.Perm[j]
		t := op.Rands[j]
		if t == nil || t.Sign() < 0 {
			rep.Failures = append(rep.Failures, PositionFailure{
				Position: j, Code: CodeRandInvalid, Detail: "re-randomization exponent is nil or negative",
			})
			continue
		}
		e := new(big.Int).Mod(t, order)
		gPow := new(big.Int).Exp(p.G, e, p.P)
		yPow := new(big.Int).Exp(p.Y, e, p.P)

		wantA := new(big.Int).Mul(src[i].A, gPow)
		wantA.Mod(wantA, p.P)
		wantB := new(big.Int).Mul(src[i].B, yPow)
		wantB.Mod(wantB, p.P)

		rep.PositionsChecked++
		if dst[j].A.Cmp(wantA) != 0 {
			rep.Failures = append(rep.Failures, PositionFailure{
				Position: j, Code: CodeComponentAMismatch,
				Detail: "first ciphertext component does not match G^t re-randomization",
			})
		}
		if dst[j].B.Cmp(wantB) != 0 {
			rep.Failures = append(rep.Failures, PositionFailure{
				Position: j, Code: CodeComponentBMismatch,
				Detail: "second ciphertext component does not match Y^t re-randomization",
			})
		}
	}

	rep.Valid = len(rep.Failures) == 0
	return rep
}

// CanonicalBytes is the deterministic encoding of an opening used for its
// public witness digest. It includes the permutation and randomness; the
// digest (not the bytes) is what may appear in a public receipt.
func (o Opening) CanonicalBytes() []byte {
	var buf bytes.Buffer
	writeDomain(&buf, "shufflecred/opening/v1")
	buf.WriteByte(byte(o.Side))
	writeUint64Frame(&buf, uint64(len(o.Perm)))
	for _, v := range o.Perm {
		writeInt64Frame(&buf, int64(v))
	}
	writeUint64Frame(&buf, uint64(len(o.Rands)))
	for _, t := range o.Rands {
		writeBigFrame(&buf, t)
	}
	return buf.Bytes()
}

// WitnessDigest returns the hex SHA-256 commitment to the opened witness.
// It lets a public receipt record that a specific opening was accepted
// without revealing the permutation or the random exponents.
func (o Opening) WitnessDigest() string {
	sum := sha256.Sum256(o.CanonicalBytes())
	return hex.EncodeToString(sum[:])
}
