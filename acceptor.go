package shufflecred

import (
	"crypto/ed25519"
	"errors"
	"fmt"
	"sync"
)

// Protocol and state-machine errors. Cryptographic verification failures are
// NOT returned as Go errors: they are reported in RoundConclusion with
// Accepted=false so that every round yields an explicit conclusion.
var (
	// ErrInvalidConfig indicates NewAcceptor received unusable configuration.
	ErrInvalidConfig = errors.New("shufflecred: invalid acceptor configuration")
	// ErrInvalidChallenge indicates a malformed or unsupported challenge.
	ErrInvalidChallenge = errors.New("shufflecred: invalid challenge")
	// ErrInvalidOpening indicates a malformed opening envelope.
	ErrInvalidOpening = errors.New("shufflecred: invalid opening")
	// ErrBatchMismatch indicates a challenge/round belongs to another batch.
	ErrBatchMismatch = errors.New("shufflecred: batch identifier mismatch")
	// ErrRoundNotFound references an unknown round identifier.
	ErrRoundNotFound = errors.New("shufflecred: round not found")
	// ErrChallengeAlreadyAccepted means a round already holds its challenge.
	ErrChallengeAlreadyAccepted = errors.New("shufflecred: challenge already accepted for round")
	// ErrChallengeReplay means a challenge nonce was already consumed.
	ErrChallengeReplay = errors.New("shufflecred: challenge nonce replay")
	// ErrBadChallengeSignature is defined in challenge.go.
	// ErrCommitmentMismatch means a challenge binds a digest different from
	// the registered intermediate list digest.
	ErrCommitmentMismatch = errors.New("shufflecred: intermediate commitment mismatch")
	// ErrChallengeNotAccepted means an opening arrived before its challenge.
	ErrChallengeNotAccepted = errors.New("shufflecred: challenge has not been accepted")
	// ErrSideMismatch means an opening tries to reveal a different side than
	// the authenticated challenge pinned for that round (including retries).
	ErrSideMismatch = errors.New("shufflecred: opening side does not match challenged side")
	// ErrRoundCompleted means a passing round cannot accept another opening.
	ErrRoundCompleted = errors.New("shufflecred: round already accepted a valid witness")
	// ErrRoundStale means the round's batch content was replaced after it was
	// registered; its original challenge can no longer be used.
	ErrRoundStale = errors.New("shufflecred: round is stale because batch content was replaced")
	// ErrIncomplete means Confirm was called before every required side had
	// a valid witness.
	ErrIncomplete = errors.New("shufflecred: batch has not collected witnesses for all required sides")
)

type roundStateKind uint8

const (
	roundRegistered roundStateKind = iota
	roundChallenged
	roundPassed
	roundFailed
	roundStale
)

func (k roundStateKind) String() string {
	switch k {
	case roundRegistered:
		return "registered"
	case roundChallenged:
		return "challenged"
	case roundPassed:
		return "passed"
	case roundFailed:
		return "failed"
	case roundStale:
		return "stale"
	default:
		return "unknown"
	}
}

// Config configures an Acceptor for one batch. Input/Middle/Output are the
// three position-aligned ciphertext lists of the two-leg shuffle chain.
// ChallengerKey is the Ed25519 public key used to authenticate challenges.
// RequiredSides defaults to both legs when nil/empty.
type Config struct {
	BatchID       string
	Params        GroupParams
	Input         []Ciphertext
	Middle        []Ciphertext
	Output        []Ciphertext
	ChallengerKey ed25519.PublicKey
	RequiredSides []Side
}

// Registration is the result of registering one round's intermediate
// commitment. The commitment is the public digest that the next challenge
// must bind to.
type Registration struct {
	RoundID         string `json:"round_id"`
	Seq             uint64 `json:"seq"`
	Commitment      string `json:"commitment"`
	DigestAlgorithm string `json:"digest_algorithm"`
}

// RoundInfo is a safe view of a round's protocol state.
type RoundInfo struct {
	RoundID    string `json:"round_id"`
	Seq        uint64 `json:"seq"`
	Commitment string `json:"commitment"`
	Side       Side   `json:"side"`
	State      string `json:"state"`
	Attempts   int    `json:"attempts"`
}

// RoundConclusion is the per-round verdict returned for every opening
// submission. It never contains the permutation or random exponents.
type RoundConclusion struct {
	BatchID          string    `json:"batch_id"`
	RoundID          string    `json:"round_id"`
	Seq              uint64    `json:"seq"`
	Attempt          int       `json:"attempt"`
	Side             Side      `json:"side"`
	Commitment       string    `json:"commitment"`
	Authenticated    bool      `json:"authenticated"`
	Bijection        bool      `json:"bijection"`
	PositionsChecked int       `json:"positions_checked"`
	Accepted         bool      `json:"accepted"`
	Code             string    `json:"code"`
	Message          string    `json:"message"`
	WitnessDigest    string    `json:"witness_digest,omitempty"`
	Report           LegReport `json:"report"`
}

// SideWitness records the accepted witness that covers one side.
type SideWitness struct {
	Side          Side   `json:"side"`
	RoundID       string `json:"round_id"`
	WitnessDigest string `json:"witness_digest"`
	Seq           uint64 `json:"seq"`
}

// BatchStatus is a snapshot of coverage and confirmation state.
type BatchStatus struct {
	BatchID       string               `json:"batch_id"`
	Generation    uint64               `json:"generation"`
	RoundCount    int                  `json:"round_count"`
	RequiredSides []Side               `json:"required_sides"`
	Witnessed     map[Side]SideWitness `json:"witnessed"`
	MissingSides  []Side               `json:"missing_sides"`
	Confirmed     bool                 `json:"confirmed"`
}

type roundState struct {
	id            string
	seq           uint64
	commitment    string
	generation    uint64
	side          Side
	state         roundStateKind
	attempts      int
	lastCode      string
	witnessDigest string
	challenge     *Challenge
}

// Acceptor is the shuffle-credential acceptance library entry point. It is
// safe for concurrent use by multiple protocol goroutines.
type Acceptor struct {
	mu sync.Mutex

	cfg        Config
	required   []Side
	generation uint64

	seq    uint64
	rounds map[string]*roundState
	order  []string
	nonces map[string]string

	attempts  []RoundConclusion
	witnessed map[Side]SideWitness
	receipt   *PublicReceipt
}

// NewAcceptor validates the configuration and constructs a batch acceptor.
func NewAcceptor(cfg Config) (*Acceptor, error) {
	if cfg.BatchID == "" {
		return nil, fmt.Errorf("%w: BatchID is required", ErrInvalidConfig)
	}
	if err := cfg.Params.Validate(); err != nil {
		return nil, fmt.Errorf("%w: %v", ErrInvalidConfig, err)
	}
	n := len(cfg.Input)
	if len(cfg.Middle) != n || len(cfg.Output) != n {
		return nil, fmt.Errorf("%w: list lengths must agree: input=%d middle=%d output=%d",
			ErrInvalidConfig, len(cfg.Input), len(cfg.Middle), len(cfg.Output))
	}
	for name, list := range map[string][]Ciphertext{"input": cfg.Input, "middle": cfg.Middle, "output": cfg.Output} {
		for i, c := range list {
			if !c.validFor(cfg.Params) {
				return nil, fmt.Errorf("%w: %s[%d] is not a valid ciphertext for the group", ErrInvalidConfig, name, i)
			}
		}
	}
	if len(cfg.ChallengerKey) != ed25519.PublicKeySize {
		return nil, fmt.Errorf("%w: ChallengerKey must be an Ed25519 public key (%d bytes)",
			ErrInvalidConfig, ed25519.PublicKeySize)
	}

	required := cfg.RequiredSides
	if len(required) == 0 {
		required = []Side{SideInputMiddle, SideMiddleOutput}
	}
	seenSide := map[Side]bool{}
	for _, s := range required {
		if !s.Valid() {
			return nil, fmt.Errorf("%w: unknown required side %d", ErrInvalidConfig, s)
		}
		if seenSide[s] {
			return nil, fmt.Errorf("%w: duplicate required side %s", ErrInvalidConfig, s.Code())
		}
		seenSide[s] = true
	}

	// Defensive copies: the acceptor owns its lists and never mutates the
	// caller's slice headers.
	cfg.Input = append([]Ciphertext(nil), cfg.Input...)
	cfg.Middle = append([]Ciphertext(nil), cfg.Middle...)
	cfg.Output = append([]Ciphertext(nil), cfg.Output...)
	cfg.RequiredSides = append([]Side(nil), required...)

	return &Acceptor{
		cfg:       cfg,
		required:  append([]Side(nil), required...),
		rounds:    map[string]*roundState{},
		nonces:    map[string]string{},
		witnessed: map[Side]SideWitness{},
	}, nil
}

// RegisterRound performs the first step of every round: it registers the
// canonical digest of the current intermediate ciphertext list and returns
// the round identifier plus commitment that the next challenge must bind.
// Re-registering an unchanged intermediate list yields the same commitment
// but a fresh round identifier/sequence.
func (a *Acceptor) RegisterRound() (Registration, error) {
	a.mu.Lock()
	defer a.mu.Unlock()

	a.seq++
	id := fmt.Sprintf("round-%d", a.seq)
	commitment := DigestCiphertextsHex(a.cfg.Middle)
	rs := &roundState{
		id:         id,
		seq:        a.seq,
		commitment: commitment,
		generation: a.generation,
		state:      roundRegistered,
		lastCode:   "pending",
	}
	a.rounds[id] = rs
	a.order = append(a.order, id)
	return Registration{RoundID: id, Seq: a.seq, Commitment: commitment, DigestAlgorithm: "sha256"}, nil
}

// AcceptChallenge authenticates and binds the received challenge to the
// registered round commitment and pins the round's side.
func (a *Acceptor) AcceptChallenge(ch *Challenge) (RoundInfo, error) {
	a.mu.Lock()
	defer a.mu.Unlock()

	if ch == nil {
		return RoundInfo{}, fmt.Errorf("%w: nil challenge", ErrInvalidChallenge)
	}
	if ch.BatchID != a.cfg.BatchID {
		return RoundInfo{}, fmt.Errorf("%w: challenge batch %q != acceptor batch %q",
			ErrBatchMismatch, ch.BatchID, a.cfg.BatchID)
	}
	rs, ok := a.rounds[ch.RoundID]
	if !ok {
		return RoundInfo{}, fmt.Errorf("%w: %q", ErrRoundNotFound, ch.RoundID)
	}
	if rs.generation != a.generation || rs.state == roundStale {
		return RoundInfo{}, fmt.Errorf("%w: %q", ErrRoundStale, ch.RoundID)
	}
	if rs.state != roundRegistered {
		return RoundInfo{}, fmt.Errorf("%w: %q is in state %s", ErrChallengeAlreadyAccepted, ch.RoundID, rs.state)
	}
	if !VerifyChallengeSignature(a.cfg.ChallengerKey, ch) {
		return RoundInfo{}, ErrBadChallengeSignature
	}
	if ch.Commitment != rs.commitment {
		return RoundInfo{}, fmt.Errorf("%w: challenge commits to %s but round %s registered %s",
			ErrCommitmentMismatch, ch.Commitment, ch.RoundID, rs.commitment)
	}
	if !ch.Side.Valid() {
		return RoundInfo{}, fmt.Errorf("%w: side %d", ErrInvalidChallenge, ch.Side)
	}
	nonceKey := ch.NonceKey()
	if _, exists := a.nonces[nonceKey]; exists {
		return RoundInfo{}, fmt.Errorf("%w: nonce %s", ErrChallengeReplay, nonceKey)
	}
	a.nonces[nonceKey] = rs.id

	rs.challenge = ch
	rs.side = ch.Side
	rs.state = roundChallenged
	return a.roundInfoLocked(rs), nil
}

// SubmitOpening verifies the opened witness for the round's pinned side.
// A failed cryptographic check yields a RoundConclusion with Accepted=false
// (and nil error); protocol violations return a non-nil sentinel error.
// Every submission is recorded as a per-round attempt conclusion.
func (a *Acceptor) SubmitOpening(roundID string, op Opening) (RoundConclusion, error) {
	a.mu.Lock()
	defer a.mu.Unlock()

	rs, ok := a.rounds[roundID]
	if !ok {
		return RoundConclusion{}, fmt.Errorf("%w: %q", ErrRoundNotFound, roundID)
	}
	if rs.generation != a.generation || rs.state == roundStale {
		return RoundConclusion{}, fmt.Errorf("%w: %q", ErrRoundStale, roundID)
	}
	if rs.state == roundRegistered {
		return RoundConclusion{}, fmt.Errorf("%w: %q", ErrChallengeNotAccepted, roundID)
	}
	if rs.state == roundPassed {
		return RoundConclusion{}, fmt.Errorf("%w: %q", ErrRoundCompleted, roundID)
	}
	if !op.Side.Valid() {
		return RoundConclusion{}, fmt.Errorf("%w: side %d", ErrInvalidOpening, op.Side)
	}
	// Cross-retry same-side pin: the authenticated challenge fixed the side;
	// no retry of this commitment/round may reveal the other leg.
	if op.Side != rs.side {
		return RoundConclusion{}, fmt.Errorf("%w: round %s is pinned to %s but opening declares %s",
			ErrSideMismatch, roundID, rs.side.Code(), op.Side.Code())
	}

	rs.attempts++
	src, dst := a.legListsLocked(rs.side)
	rep := CheckLeg(a.cfg.Params, src, dst, op)

	concl := RoundConclusion{
		BatchID:          a.cfg.BatchID,
		RoundID:          roundID,
		Seq:              rs.seq,
		Attempt:          rs.attempts,
		Side:             rs.side,
		Commitment:       rs.commitment,
		Authenticated:    true,
		Bijection:        rep.Bijection,
		PositionsChecked: rep.PositionsChecked,
		Accepted:         rep.Valid,
		Code:             rep.FirstCode(),
		Message:          conclusionMessage(rep),
		Report:           rep,
	}
	rs.lastCode = concl.Code
	a.attempts = append(a.attempts, concl)

	if rep.Valid {
		rs.state = roundPassed
		rs.witnessDigest = op.WitnessDigest()
		concl.WitnessDigest = rs.witnessDigest
		a.witnessed[rs.side] = SideWitness{
			Side:          rs.side,
			RoundID:       roundID,
			WitnessDigest: rs.witnessDigest,
			Seq:           rs.seq,
		}
		a.receipt = nil
	} else {
		rs.state = roundFailed
	}
	return concl, nil
}

// RetryRound re-arms a failed round for another opening attempt against the
// SAME authenticated challenge and therefore the SAME side. It returns the
// pinned round view so the caller knows which leg to open.
func (a *Acceptor) RetryRound(roundID string) (RoundInfo, error) {
	a.mu.Lock()
	defer a.mu.Unlock()

	rs, ok := a.rounds[roundID]
	if !ok {
		return RoundInfo{}, fmt.Errorf("%w: %q", ErrRoundNotFound, roundID)
	}
	if rs.generation != a.generation || rs.state == roundStale {
		return RoundInfo{}, fmt.Errorf("%w: %q", ErrRoundStale, roundID)
	}
	switch rs.state {
	case roundPassed:
		return RoundInfo{}, fmt.Errorf("%w: %q", ErrRoundCompleted, roundID)
	case roundRegistered:
		return RoundInfo{}, fmt.Errorf("%w: %q", ErrChallengeNotAccepted, roundID)
	case roundChallenged, roundFailed:
		rs.state = roundChallenged
	}
	return a.roundInfoLocked(rs), nil
}

// ReplaceMiddle installs a replacement intermediate list (batch content
// replacement). It bumps the content generation, invalidates every prior
// round/challenge and clears collected coverage. It returns the new
// intermediate commitment; old challenges carrying the old digest can no
// longer be accepted or submitted.
func (a *Acceptor) ReplaceMiddle(middle []Ciphertext) (string, error) {
	a.mu.Lock()
	defer a.mu.Unlock()

	if len(middle) != len(a.cfg.Input) {
		return "", fmt.Errorf("%w: replacement middle length %d != batch size %d",
			ErrInvalidConfig, len(middle), len(a.cfg.Input))
	}
	for i, c := range middle {
		if !c.validFor(a.cfg.Params) {
			return "", fmt.Errorf("%w: replacement middle[%d] is invalid", ErrInvalidConfig, i)
		}
	}
	a.cfg.Middle = append([]Ciphertext(nil), middle...)
	a.generation++
	for _, rs := range a.rounds {
		rs.state = roundStale
	}
	a.witnessed = map[Side]SideWitness{}
	a.receipt = nil
	return DigestCiphertextsHex(a.cfg.Middle), nil
}

// Reports returns the ordered per-round attempt conclusions. These are
// scrubbed: they contain verdicts and failure codes, never permutations or
// random exponents.
func (a *Acceptor) Reports() []RoundConclusion {
	a.mu.Lock()
	defer a.mu.Unlock()
	out := make([]RoundConclusion, len(a.attempts))
	copy(out, a.attempts)
	return out
}

// Status returns a snapshot of coverage and confirmation readiness.
func (a *Acceptor) Status() BatchStatus {
	a.mu.Lock()
	defer a.mu.Unlock()

	st := BatchStatus{
		BatchID:       a.cfg.BatchID,
		Generation:    a.generation,
		RoundCount:    len(a.order),
		RequiredSides: append([]Side(nil), a.required...),
		Witnessed:     map[Side]SideWitness{},
	}
	for _, s := range a.required {
		if w, ok := a.witnessed[s]; ok {
			st.Witnessed[s] = w
		} else {
			st.MissingSides = append(st.MissingSides, s)
		}
	}
	st.Confirmed = len(st.MissingSides) == 0
	return st
}

// Receipt returns the last issued public receipt, or nil before Confirm.
func (a *Acceptor) Receipt() *PublicReceipt {
	a.mu.Lock()
	defer a.mu.Unlock()
	return a.receipt
}

// Confirm checks that every required side has at least one valid witness
// bound to the current intermediate commitment generation and issues the
// scrubbed public receipt.
func (a *Acceptor) Confirm() (*PublicReceipt, error) {
	a.mu.Lock()
	defer a.mu.Unlock()

	var missing []Side
	for _, s := range a.required {
		if _, ok := a.witnessed[s]; !ok {
			missing = append(missing, s)
		}
	}
	if len(missing) > 0 {
		codes := make([]string, 0, len(missing))
		for _, s := range missing {
			codes = append(codes, s.Code())
		}
		return nil, fmt.Errorf("%w: %v", ErrIncomplete, codes)
	}

	receipt := a.buildReceiptLocked()
	if err := receipt.Verify(); err != nil {
		return nil, fmt.Errorf("shufflecred: internal receipt check failed: %w", err)
	}
	a.receipt = receipt
	return receipt, nil
}

func (a *Acceptor) legListsLocked(side Side) (src, dst []Ciphertext) {
	switch side {
	case SideInputMiddle:
		return a.cfg.Input, a.cfg.Middle
	case SideMiddleOutput:
		return a.cfg.Middle, a.cfg.Output
	default:
		return nil, nil
	}
}

func (a *Acceptor) roundInfoLocked(rs *roundState) RoundInfo {
	return RoundInfo{
		RoundID:    rs.id,
		Seq:        rs.seq,
		Commitment: rs.commitment,
		Side:       rs.side,
		State:      rs.state.String(),
		Attempts:   rs.attempts,
	}
}

func (a *Acceptor) buildReceiptLocked() *PublicReceipt {
	params := a.cfg.Params
	r := &PublicReceipt{
		Schema:  ReceiptSchema,
		BatchID: a.cfg.BatchID,
		Group: GroupInfo{
			P:      params.P.String(),
			G:      params.G.String(),
			Y:      params.Y.String(),
			Digest: params.ParamsDigest(),
		},
		N:            len(a.cfg.Input),
		InputDigest:  DigestCiphertextsHex(a.cfg.Input),
		MiddleDigest: DigestCiphertextsHex(a.cfg.Middle),
		OutputDigest: DigestCiphertextsHex(a.cfg.Output),
		Confirmed:    true,
	}
	for _, s := range a.required {
		r.RequiredSides = append(r.RequiredSides, s.Code())
		if w, ok := a.witnessed[s]; ok {
			r.Sides = append(r.Sides, SideReceipt{
				Side:          s.Code(),
				Verified:      true,
				RoundID:       w.RoundID,
				WitnessDigest: w.WitnessDigest,
			})
		} else {
			r.Sides = append(r.Sides, SideReceipt{Side: s.Code(), Verified: false})
		}
	}
	// Include witnesses for any non-required side that nevertheless passed.
	for _, s := range []Side{SideInputMiddle, SideMiddleOutput} {
		isRequired := false
		for _, req := range a.required {
			if req == s {
				isRequired = true
				break
			}
		}
		if isRequired {
			continue
		}
		if w, ok := a.witnessed[s]; ok {
			r.RequiredSides = append(r.RequiredSides, s.Code())
			r.Sides = append(r.Sides, SideReceipt{
				Side: s.Code(), Verified: true, RoundID: w.RoundID, WitnessDigest: w.WitnessDigest,
			})
		}
	}

	for _, id := range a.order {
		rs := a.rounds[id]
		entry := RoundReceipt{
			RoundID:  rs.id,
			Seq:      rs.seq,
			Side:     rs.side.Code(),
			Attempts: rs.attempts,
			Accepted: rs.state == roundPassed,
			Code:     rs.lastCode,
		}
		if rs.state == roundPassed {
			entry.WitnessDigest = rs.witnessDigest
			if entry.Code == "" || entry.Code == "pending" {
				entry.Code = CodeOK
			}
		}
		r.Rounds = append(r.Rounds, entry)
	}

	r.ReceiptDigest = r.Digest()
	return r
}

func conclusionMessage(rep LegReport) string {
	if rep.Valid {
		return fmt.Sprintf("verified %d positions with a positional bijection", rep.PositionsChecked)
	}
	if len(rep.Failures) == 0 {
		return "verification failed"
	}
	f := rep.Failures[0]
	if f.Position >= 0 {
		return fmt.Sprintf("position %d: %s", f.Position, f.Code)
	}
	return f.Code + ": " + f.Detail
}
