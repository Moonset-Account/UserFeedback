package consentring

import (
	"fmt"
	"sync"
)

// ConsentGuard holds the two authorization views consulted while saving:
//
//   - Version policies: the set of purposes each consent version granted at
//     capture time. Blocks record a ConsentVersion and the capture-time gate
//     asks the version policy whether the requested purpose was covered.
//   - Current state: which purposes are still active at save time and the
//     ordered list of scoped Revocation rules. A revocation may target one
//     channel, one sequence interval, one instance and/or one purpose.
//
// The zero value is not usable; construct one with NewConsentGuard. A guard
// is safe for concurrent use. Authorization is deny-by-default: an unknown
// version or an inactive purpose is rejected.
type ConsentGuard struct {
	mu sync.RWMutex

	// versions maps a consent version to the purposes it granted.
	versions map[ConsentVersion]map[Purpose]struct{}

	// active reports purposes still valid at save time. Missing entries mean
	// inactive.
	active map[Purpose]bool

	// revocations is append-only in recording order; matching prefers the
	// newest rule.
	revocations []Revocation
	revSeq      int
}

// NewConsentGuard returns an empty deny-by-default guard.
func NewConsentGuard() *ConsentGuard {
	return &ConsentGuard{
		versions: make(map[ConsentVersion]map[Purpose]struct{}),
		active:   make(map[Purpose]bool),
	}
}

// RegisterVersion records that consent version v granted the given purposes
// when blocks captured under v were recorded. Registering an existing version
// merges the additional purposes into its grant set.
func (g *ConsentGuard) RegisterVersion(v ConsentVersion, purposes ...Purpose) {
	g.mu.Lock()
	defer g.mu.Unlock()
	grants, ok := g.versions[v]
	if !ok {
		grants = make(map[Purpose]struct{})
		g.versions[v] = grants
	}
	for _, p := range purposes {
		grants[p] = struct{}{}
	}
}

// VersionGrants reports whether version v is registered and granted p.
func (g *ConsentGuard) VersionGrants(v ConsentVersion, p Purpose) bool {
	g.mu.RLock()
	defer g.mu.RUnlock()
	grants, ok := g.versions[v]
	if !ok {
		return false
	}
	_, ok = grants[p]
	return ok
}

// SetPurposeActive sets the save-time validity of purpose p. Call with true
// when the purpose is currently consented to and with false (or never call)
// to withdraw it globally.
func (g *ConsentGuard) SetPurposeActive(p Purpose, active bool) {
	g.mu.Lock()
	defer g.mu.Unlock()
	g.active[p] = active
}

// PurposeActive reports whether p is valid at save time.
func (g *ConsentGuard) PurposeActive(p Purpose) bool {
	g.mu.RLock()
	defer g.mu.RUnlock()
	return g.active[p]
}

// Revoke records a scoped withdrawal and returns the rule id used in marker
// details. If r.ID is empty an id of the form "rev-N" is assigned.
func (g *ConsentGuard) Revoke(r Revocation) string {
	g.mu.Lock()
	defer g.mu.Unlock()
	g.revSeq++
	if r.ID == "" {
		r.ID = fmt.Sprintf("rev-%d", g.revSeq)
	}
	g.revocations = append(g.revocations, r)
	return r.ID
}

// Revocations returns a defensive copy of the recorded revocation rules in
// recording order.
func (g *ConsentGuard) Revocations() []Revocation {
	g.mu.RLock()
	defer g.mu.RUnlock()
	out := make([]Revocation, len(g.revocations))
	copy(out, g.revocations)
	return out
}

// CaptureAllowed is the capture-time gate: the consent version recorded on
// the sample's block must have granted purpose p.
func (g *ConsentGuard) CaptureAllowed(version ConsentVersion, p Purpose) bool {
	return g.VersionGrants(version, p)
}

// MatchingRevocation returns the newest recorded revocation matching t. The
// boolean is false when no rule matches.
func (g *ConsentGuard) MatchingRevocation(t Target) (Revocation, bool) {
	g.mu.RLock()
	defer g.mu.RUnlock()
	for i := len(g.revocations) - 1; i >= 0; i-- {
		r := g.revocations[i]
		if r.matches(t) {
			return r, true
		}
	}
	return Revocation{}, false
}
