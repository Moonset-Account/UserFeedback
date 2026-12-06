package channelbinding

import (
	"fmt"
	"sync"
)

// GenerationStatus describes the lifecycle of a committed generation.
type GenerationStatus uint8

const (
	// GenerationUnknown means no context was ever committed for the generation.
	GenerationUnknown GenerationStatus = iota
	// GenerationCurrent is the generation whose context is currently bound.
	GenerationCurrent
	// GenerationRetired was superseded by a jointly confirmed newer generation.
	GenerationRetired
)

// String returns the stable name of the generation status.
func (s GenerationStatus) String() string {
	switch s {
	case GenerationCurrent:
		return "current"
	case GenerationRetired:
		return "retired"
	default:
		return "unknown"
	}
}

// PendingRenegotiation is a candidate context that has been proposed but not
// yet confirmed by both roles. It never replaces the committed binding until
// both ConfirmRenegotiation calls have happened.
type PendingRenegotiation struct {
	ID          uint64
	Candidate   *Context
	Proposer    Role
	ConfirmedBy map[Role]bool
}

// Clone returns a deep, independent copy of the pending proposal.
func (p *PendingRenegotiation) Clone() *PendingRenegotiation {
	if p == nil {
		return nil
	}
	cp := &PendingRenegotiation{
		ID:          p.ID,
		Candidate:   p.Candidate.Clone(),
		Proposer:    p.Proposer,
		ConfirmedBy: make(map[Role]bool, len(p.ConfirmedBy)),
	}
	for r, v := range p.ConfirmedBy {
		cp.ConfirmedBy[r] = v
	}
	return cp
}

// Channel is the local binding state machine for one bidirectional channel
// model. It keeps the single committed (bound) context per current generation,
// the history of committed generations (so pinned logins can still recompute
// their original binding), the set of retired generations, and at most one
// pending renegotiation candidate.
//
// The type is safe for concurrent use: login sessions pin generations and
// complete while renegotiations may advance the channel.
type Channel struct {
	mu sync.Mutex

	self Role

	current   uint64
	committed map[uint64]*Context // every committed generation, including retired ones
	retired   map[uint64]bool

	pending *PendingRenegotiation
	nextID  uint64
}

// NewChannel opens a channel bound to the initial context (generation >= 1).
func NewChannel(self Role, initial *Context) (*Channel, error) {
	if !self.Valid() {
		return nil, fmt.Errorf("%w: %w", ErrInvalidChannel, ErrInvalidRole)
	}
	if initial == nil {
		return nil, fmt.Errorf("%w: nil initial context", ErrInvalidChannel)
	}
	ctx := initial.Clone()
	if err := ctx.validate(); err != nil {
		return nil, fmt.Errorf("%w: %w", ErrInvalidChannel, err)
	}
	return &Channel{
		self:      self,
		current:   ctx.Generation,
		committed: map[uint64]*Context{ctx.Generation: ctx},
		retired:   make(map[uint64]bool),
	}, nil
}

// SelfRole returns the role of the endpoint owning this channel view.
func (c *Channel) SelfRole() Role {
	c.mu.Lock()
	defer c.mu.Unlock()
	return c.self
}

// CurrentGeneration returns the generation currently bound to logins.
func (c *Channel) CurrentGeneration() uint64 {
	c.mu.Lock()
	defer c.mu.Unlock()
	return c.current
}

// CurrentContext returns a deep copy of the currently committed context.
func (c *Channel) CurrentContext() *Context {
	c.mu.Lock()
	defer c.mu.Unlock()
	return c.committed[c.current].Clone()
}

// Binding returns the binding digest of the current generation.
func (c *Channel) Binding() (Digest, error) {
	return Bind(c.CurrentContext())
}

// ContextForGeneration returns a deep copy of a committed generation's
// context, including retired generations.
func (c *Channel) ContextForGeneration(generation uint64) (*Context, error) {
	c.mu.Lock()
	defer c.mu.Unlock()
	ctx, ok := c.committed[generation]
	if !ok {
		return nil, fmt.Errorf("%w: generation %d", ErrUnknownGeneration, generation)
	}
	return ctx.Clone(), nil
}

// BindingForGeneration recomputes the binding digest of any committed
// generation (current or retired).
func (c *Channel) BindingForGeneration(generation uint64) (Digest, error) {
	ctx, err := c.ContextForGeneration(generation)
	if err != nil {
		return Digest{}, err
	}
	return Bind(ctx)
}

// GenerationStatus reports whether a generation is current, retired, or unknown.
func (c *Channel) GenerationStatus(generation uint64) GenerationStatus {
	c.mu.Lock()
	defer c.mu.Unlock()
	if _, ok := c.committed[generation]; !ok {
		return GenerationUnknown
	}
	if generation == c.current {
		return GenerationCurrent
	}
	if c.retired[generation] {
		return GenerationRetired
	}
	return GenerationUnknown
}

// GenerationRetired reports whether generation was superseded by a later
// jointly confirmed generation. Unknown generations report false; use
// GenerationStatus to distinguish them.
func (c *Channel) GenerationRetired(generation uint64) bool {
	c.mu.Lock()
	defer c.mu.Unlock()
	return c.retired[generation]
}

// HasPending reports whether a renegotiation candidate is awaiting confirmation.
func (c *Channel) HasPending() bool {
	c.mu.Lock()
	defer c.mu.Unlock()
	return c.pending != nil
}

// PendingProposal returns an independent copy of the pending candidate, or
// nil when no proposal is pending.
func (c *Channel) PendingProposal() *PendingRenegotiation {
	c.mu.Lock()
	defer c.mu.Unlock()
	return c.pending.Clone()
}

// ProposeRenegotiation stores candidate as the single pending renegotiation.
// The committed binding is untouched. The candidate generation must be
// strictly greater than the current generation. Only one pending proposal is
// allowed; abort or complete the existing one first.
func (c *Channel) ProposeRenegotiation(candidate *Context, proposer Role) (*PendingRenegotiation, error) {
	c.mu.Lock()
	defer c.mu.Unlock()

	if !proposer.Valid() {
		return nil, fmt.Errorf("%w: %w", ErrInvalidChannel, ErrInvalidRole)
	}
	if candidate == nil {
		return nil, fmt.Errorf("%w: nil renegotiation candidate", ErrInvalidContext)
	}
	cand := candidate.Clone()
	if err := cand.validate(); err != nil {
		return nil, err
	}
	if c.pending != nil {
		return nil, fmt.Errorf("%w: proposal %d is still awaiting confirmations",
			ErrPendingExists, c.pending.ID)
	}
	if cand.Generation <= c.current {
		return nil, fmt.Errorf("%w: candidate generation %d must be > current %d",
			ErrGenerationNotAdvancing, cand.Generation, c.current)
	}

	c.nextID++
	p := &PendingRenegotiation{
		ID:          c.nextID,
		Candidate:   cand,
		Proposer:    proposer,
		ConfirmedBy: make(map[Role]bool),
	}
	c.pending = p
	return p.Clone(), nil
}

// ConfirmRenegotiation records one party's confirmation of proposal id.
// Confirmations are idempotent per (proposal, role). When both roles have
// confirmed, the candidate is committed atomically: the previous generation
// is marked retired, the candidate becomes current, and the pending slot is
// cleared. The returned committed flag reports whether this call triggered
// the commit.
func (c *Channel) ConfirmRenegotiation(id uint64, confirmer Role) (committed bool, err error) {
	c.mu.Lock()
	defer c.mu.Unlock()

	if !confirmer.Valid() {
		return false, fmt.Errorf("%w: %w", ErrInvalidChannel, ErrInvalidRole)
	}
	if c.pending == nil || c.pending.ID != id {
		return false, fmt.Errorf("%w: proposal id %d", ErrNoPendingProposal, id)
	}
	p := c.pending
	if p.ConfirmedBy[confirmer] {
		// Retransmitted/duplicate confirmation: safe no-op.
		return false, nil
	}
	p.ConfirmedBy[confirmer] = true

	if p.ConfirmedBy[RoleInitiator] && p.ConfirmedBy[RoleResponder] {
		oldGeneration := c.current
		newGeneration := p.Candidate.Generation
		// The candidate pointer is owned by the pending proposal and has no
		// external alias (Propose clones its input and returns a clone).
		c.committed[newGeneration] = p.Candidate
		c.retired[oldGeneration] = true
		c.current = newGeneration
		c.pending = nil
		return true, nil
	}
	return false, nil
}

// AbortRenegotiation discards the pending candidate for proposal id and
// returns a copy of the discarded context. The committed binding remains
// exactly as it was; the generation number may be reused by a later proposal.
func (c *Channel) AbortRenegotiation(id uint64) (*Context, error) {
	c.mu.Lock()
	defer c.mu.Unlock()

	if c.pending == nil || c.pending.ID != id {
		return nil, fmt.Errorf("%w: proposal id %d", ErrNoPendingProposal, id)
	}
	discarded := c.pending.Candidate.Clone()
	c.pending = nil
	return discarded, nil
}
