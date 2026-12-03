package orproof

import (
	"bytes"
	"crypto/sha256"
	"encoding/binary"
	"errors"
	"fmt"
	"io"
	"math/big"
)

// ErrProofInvalid is returned when a well-formed proof fails the equations,
// the challenge-sum relation or the transcript challenge binding.
var ErrProofInvalid = errors.New("orproof: invalid possession proof")

// Holding identifies which of the two registered keys the prover knows the
// discrete logarithm of. It is an input to Prove only; it is never serialized
// into the public Proof message.
type Holding int

const (
	// HoldingFirst means the prover knows x1 with Y1 = G^x1.
	HoldingFirst Holding = 0
	// HoldingSecond means the prover knows x2 with Y2 = G^x2.
	HoldingSecond Holding = 1
)

// BranchProof is one Schnorr branch of the either-or proof: a commitment T,
// a sub-challenge e and a response z.
type BranchProof struct {
	// T is the commitment G^k for the real branch, or the simulated
	// commitment G^z * Y^{-e} for the fabricated branch.
	T *big.Int `json:"t"`
	// E is the branch sub-challenge in [0, Q).
	E *big.Int `json:"e"`
	// Z is the branch response in [0, Q).
	Z *big.Int `json:"z"`
}

// Proof is the public either-or possession message.
//
// Branch1 always corresponds to registered key Y1 and Branch2 to Y2 by
// position. There is deliberately no branch/flag field: an observer cannot
// tell which branch was produced from the known secret.
type Proof struct {
	Branch1 BranchProof `json:"branch1"`
	Branch2 BranchProof `json:"branch2"`
}

// Validate performs purely structural and range/membership checks without
// checking the proof equations. It is the gate that must run before any
// login state is written.
func (pr *Proof) Validate(params *Params) error {
	if pr == nil {
		return fmt.Errorf("%w: nil proof", ErrMissingField)
	}
	if err := pr.Branch1.validate(params, "branch1"); err != nil {
		return err
	}
	if err := pr.Branch2.validate(params, "branch2"); err != nil {
		return err
	}
	return nil
}

func (b *BranchProof) validate(params *Params, name string) error {
	if b == nil {
		return fmt.Errorf("%w: %s is absent", ErrMissingField, name)
	}
	if b.T == nil || b.E == nil || b.Z == nil {
		return fmt.Errorf("%w: %s requires T, e and z", ErrMissingField, name)
	}
	if err := params.CheckElement(b.T); err != nil {
		return fmt.Errorf("%s commitment T: %w", name, err)
	}
	if err := params.CheckScalar(b.E); err != nil {
		return fmt.Errorf("%s challenge e: %w", name, err)
	}
	if err := params.CheckScalar(b.Z); err != nil {
		return fmt.Errorf("%s response z: %w", name, err)
	}
	return nil
}

// Prove constructs the either-or possession proof.
//
// y1/y2 are the two registered public keys, held selects the branch whose
// discrete log secret is known (secret must satisfy Y_held = G^secret),
// sessionID is the length-prefixed session number bound into the challenge,
// and rnd is the injectable random source used for the real blinding factor
// and the simulated branch's challenge/response coins.
//
// Random consumption order is fixed (k for the real branch, then the fake
// branch's e and z) so a deterministic io.Reader yields reproducible proofs.
func Prove(params *Params, y1, y2 *big.Int, held Holding, secret *big.Int, sessionID []byte, rnd io.Reader) (*Proof, error) {
	if params == nil {
		return nil, ErrInvalidParams
	}
	if err := params.CheckElement(y1); err != nil {
		return nil, fmt.Errorf("registered key Y1: %w", err)
	}
	if err := params.CheckElement(y2); err != nil {
		return nil, fmt.Errorf("registered key Y2: %w", err)
	}
	if held != HoldingFirst && held != HoldingSecond {
		return nil, fmt.Errorf("orproof: invalid held branch %d", int(held))
	}
	if err := params.CheckScalar(secret); err != nil {
		return nil, fmt.Errorf("held secret: %w", err)
	}
	yHeld := y1
	if held == HoldingSecond {
		yHeld = y2
	}
	if new(big.Int).Exp(params.G, secret, params.P).Cmp(yHeld) != 0 {
		return nil, errors.New("orproof: secret does not match the registered public key of the held branch")
	}
	if rnd == nil {
		return nil, errors.New("orproof: nil random source")
	}

	q := params.Q
	h := int(held)
	j := 1 - h

	// Real branch: T_h = G^k.
	k, err := randomNonZeroScalar(q, rnd)
	if err != nil {
		return nil, err
	}
	tReal := new(big.Int).Exp(params.G, k, params.P)

	// Simulated branch: pick e_j, z_j and derive
	// T_j = G^z_j * Y_j^{-e_j} (mod P) so its equation holds by construction.
	eFake, err := randomScalar(q, rnd)
	if err != nil {
		return nil, err
	}
	zFake, err := randomScalar(q, rnd)
	if err != nil {
		return nil, err
	}
	yFake := y1
	if j == 1 {
		yFake = y2
	}
	negEFake := new(big.Int).Mod(new(big.Int).Neg(eFake), q)
	tFake := new(big.Int).Exp(params.G, zFake, params.P)
	tFake.Mul(tFake, new(big.Int).Exp(yFake, negEFake, params.P))
	tFake.Mod(tFake, params.P)

	// Whole transcript challenge C.
	t := [2]*big.Int{nil, nil}
	t[h] = tReal
	t[j] = tFake
	c, err := ComputeChallenge(params, sessionID, y1, y2, t[0], t[1])
	if err != nil {
		return nil, err
	}

	// e_h = C - e_j (mod Q), hence e1 + e2 == C (mod Q).
	eReal := new(big.Int).Sub(c, eFake)
	eReal.Mod(eReal, q)

	// z_h = k + e_h * x_h (mod Q), hence G^z_h = T_h * Y_h^e_h.
	zReal := new(big.Int).Mul(eReal, secret)
	zReal.Add(zReal, k)
	zReal.Mod(zReal, q)

	var branches [2]BranchProof
	branches[h] = BranchProof{T: tReal, E: eReal, Z: zReal}
	branches[j] = BranchProof{T: tFake, E: eFake, Z: zFake}
	return &Proof{Branch1: branches[0], Branch2: branches[1]}, nil
}

// Verify checks a public proof against the registered key set and session id.
// It validates all fields and group membership first, then recomputes the
// transcript challenge, checks e1 + e2 == C (mod Q) and both Schnorr
// equations G^z_i == T_i * Y_i^e_i (mod P).
func Verify(params *Params, y1, y2 *big.Int, sessionID []byte, proof *Proof) error {
	if params == nil {
		return ErrInvalidParams
	}
	if err := params.CheckElement(y1); err != nil {
		return fmt.Errorf("registered key Y1: %w", err)
	}
	if err := params.CheckElement(y2); err != nil {
		return fmt.Errorf("registered key Y2: %w", err)
	}
	if err := proof.Validate(params); err != nil {
		return err
	}

	c, err := ComputeChallenge(params, sessionID, y1, y2, proof.Branch1.T, proof.Branch2.T)
	if err != nil {
		return fmt.Errorf("%w: %v", ErrProofInvalid, err)
	}

	sumE := new(big.Int).Add(proof.Branch1.E, proof.Branch2.E)
	if new(big.Int).Mod(sumE, params.Q).Cmp(c) != 0 {
		return fmt.Errorf("%w: e1+e2 mod Q does not equal the transcript challenge", ErrProofInvalid)
	}

	if err := checkBranchEquation(params, y1, &proof.Branch1); err != nil {
		return err
	}
	if err := checkBranchEquation(params, y2, &proof.Branch2); err != nil {
		return err
	}
	return nil
}

// checkBranchEquation verifies G^z == T * Y^e (mod P).
func checkBranchEquation(params *Params, y *big.Int, b *BranchProof) error {
	lhs := new(big.Int).Exp(params.G, b.Z, params.P)
	rhs := new(big.Int).Exp(y, b.E, params.P)
	rhs.Mul(rhs, b.T)
	rhs.Mod(rhs, params.P)
	if lhs.Cmp(rhs) != 0 {
		return fmt.Errorf("%w: Schnorr equation failed for branch", ErrProofInvalid)
	}
	return nil
}

// proofEncodingDomain tags the canonical binary encoding so the same byte
// layout is never confused with another protocol message.
const proofEncodingDomain = "orproof/proof-v1\n"

// appendEncodedField appends a uint32-length-prefixed minimal big-endian
// encoding of v. A zero value is encoded as a single 0x00 byte.
func appendEncodedField(dst []byte, v *big.Int) []byte {
	raw := v.Bytes()
	if len(raw) == 0 {
		raw = []byte{0}
	}
	var prefix [4]byte
	binary.BigEndian.PutUint32(prefix[:], uint32(len(raw)))
	dst = append(dst, prefix[:]...)
	dst = append(dst, raw...)
	return dst
}

// Encode returns the canonical deterministic binary encoding of the proof in
// the fixed field order T1, E1, Z1, T2, E2, Z2.
func (pr *Proof) Encode() []byte {
	if pr == nil {
		return nil
	}
	b := make([]byte, 0, len(proofEncodingDomain)+6*8)
	b = append(b, proofEncodingDomain...)
	b = appendEncodedField(b, pr.Branch1.T)
	b = appendEncodedField(b, pr.Branch1.E)
	b = appendEncodedField(b, pr.Branch1.Z)
	b = appendEncodedField(b, pr.Branch2.T)
	b = appendEncodedField(b, pr.Branch2.E)
	b = appendEncodedField(b, pr.Branch2.Z)
	return b
}

// DecodeProof parses a proof produced by Encode. The returned proof is not
// validated against group parameters; call Validate/Verify for that.
func DecodeProof(data []byte) (*Proof, error) {
	if len(data) < len(proofEncodingDomain) || !bytes.HasPrefix(data, []byte(proofEncodingDomain)) {
		return nil, fmt.Errorf("%w: missing domain tag", ErrMalformedProof)
	}
	pos := len(proofEncodingDomain)
	readField := func() (*big.Int, error) {
		if pos+4 > len(data) {
			return nil, fmt.Errorf("%w: truncated length prefix", ErrMalformedProof)
		}
		n := int(binary.BigEndian.Uint32(data[pos : pos+4]))
		pos += 4
		if n < 0 || pos+n > len(data) {
			return nil, fmt.Errorf("%w: field length out of bounds", ErrMalformedProof)
		}
		v := new(big.Int).SetBytes(data[pos : pos+n])
		pos += n
		return v, nil
	}
	readBranch := func() (BranchProof, error) {
		var b BranchProof
		var err error
		if b.T, err = readField(); err != nil {
			return BranchProof{}, err
		}
		if b.E, err = readField(); err != nil {
			return BranchProof{}, err
		}
		if b.Z, err = readField(); err != nil {
			return BranchProof{}, err
		}
		return b, nil
	}
	b1, err := readBranch()
	if err != nil {
		return nil, err
	}
	b2, err := readBranch()
	if err != nil {
		return nil, err
	}
	if pos != len(data) {
		return nil, fmt.Errorf("%w: trailing %d bytes", ErrMalformedProof, len(data)-pos)
	}
	return &Proof{Branch1: b1, Branch2: b2}, nil
}

// Digest returns SHA-256 over the canonical Encode representation. It is used
// as the idempotency key for a consumed session.
func (pr *Proof) Digest() [32]byte {
	return sha256.Sum256(pr.Encode())
}
