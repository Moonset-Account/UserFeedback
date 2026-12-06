package channelbinding

import "fmt"

// Login is an upper-layer login attempt bound to a channel generation.
//
// A Login pins the channel's current generation at StartLogin time. The login
// may complete while the channel undergoes renegotiations. On Complete, if the
// pinned generation has been retired, the login is rebound to the channel's
// current committed binding and the rebind record describes the transition.
// Each Login instance is independent; many may run concurrently.
type Login struct {
	channel    *Channel
	id         string
	generation uint64
}

// StartLogin pins the channel's current generation for a new login attempt.
// The login id must be non-empty and is carried into the completion result.
func (c *Channel) StartLogin(id string) (*Login, error) {
	if id == "" {
		return nil, fmt.Errorf("channelbinding: login id must not be empty")
	}
	c.mu.Lock()
	generation := c.current
	c.mu.Unlock()
	return &Login{channel: c, id: id, generation: generation}, nil
}

// ID returns the login identifier.
func (l *Login) ID() string { return l.id }

// PinnedGeneration returns the generation fixed when the login started.
func (l *Login) PinnedGeneration() uint64 { return l.generation }

// LoginResult is the binding outcome of completing a login.
type LoginResult struct {
	// LoginID is the caller-supplied login identifier.
	LoginID string
	// PinnedGeneration is the generation fixed at StartLogin.
	PinnedGeneration uint64
	// BoundGeneration is the generation whose binding value is attached to the
	// completed login (equal to PinnedGeneration unless a rebind happened).
	BoundGeneration uint64
	// Rebound is true when the pinned generation was retired and the login was
	// rebound to the current generation.
	Rebound bool
	// Binding is the digest of BoundGeneration's context.
	Binding Digest
	// PinnedBinding is the digest of the originally pinned generation, retained
	// as evidence for the rebind transition.
	PinnedBinding Digest
}

// VerifyAgainst checks that the result's Binding equals the channel's
// recomputed binding for BoundGeneration.
func (r LoginResult) VerifyAgainst(c *Channel) (bool, error) {
	want, err := c.BindingForGeneration(r.BoundGeneration)
	if err != nil {
		return false, err
	}
	return want == r.Binding, nil
}

// Complete finishes the login binding.
//
// If the pinned generation is still current, the login is bound to its pinned
// digest. If the pinned generation was retired by one or more jointly confirmed
// renegotiations, the login is rebound to the current committed context and
// Rebound is set. The computation uses deep-copied contexts taken under the
// channel lock, so concurrent renegotiation cannot corrupt the result.
func (l *Login) Complete() (LoginResult, error) {
	c := l.channel

	c.mu.Lock()
	pinnedCtx, ok := c.committed[l.generation]
	if !ok {
		c.mu.Unlock()
		return LoginResult{}, fmt.Errorf("%w: login %q pinned generation %d",
			ErrUnknownGeneration, l.id, l.generation)
	}
	currentGeneration := c.current
	currentCtx := c.committed[currentGeneration]
	retired := c.retired[l.generation]
	pinnedClone := pinnedCtx.Clone()
	currentClone := currentCtx.Clone()
	c.mu.Unlock()

	pinnedDigest, err := Bind(pinnedClone)
	if err != nil {
		return LoginResult{}, fmt.Errorf("bind pinned generation %d: %w", l.generation, err)
	}

	result := LoginResult{
		LoginID:          l.id,
		PinnedGeneration: l.generation,
		PinnedBinding:    pinnedDigest,
	}

	if !retired {
		// The pinned generation is still the active binding.
		result.BoundGeneration = l.generation
		result.Binding = pinnedDigest
		return result, nil
	}

	currentDigest, err := Bind(currentClone)
	if err != nil {
		return LoginResult{}, fmt.Errorf("bind current generation %d: %w", currentGeneration, err)
	}
	result.Rebound = true
	result.BoundGeneration = currentGeneration
	result.Binding = currentDigest
	return result, nil
}
