package delegation

import "fmt"

// DefaultMaxAppTrees is the safety cap on distinct enumerated application
// trees. The task targets small trees and finite enums, so real workloads stay
// far below it; the cap only prevents accidental combinatorial blow-up.
const DefaultMaxAppTrees = 200000

// Option configures a Verifier.
type Option func(*options)

type options struct {
	maxAppTrees int
}

// WithMaxAppTrees sets the maximum number of distinct application-language
// trees enumerated during Verify. A non-positive value restores the default.
func WithMaxAppTrees(n int) Option {
	return func(o *options) { o.maxAppTrees = n }
}

// Verifier is a configured delegation checker bound to one schema, one parent
// permission pattern set and one workstation application pattern set.
type Verifier struct {
	sch      *Schema
	parent   []*Pattern
	app      []*Pattern
	maxTrees int
}

// NewVerifier validates the schema and all patterns and constructs a Verifier.
// An empty pattern set denotes the empty language (no request is granted /
// signable), which is a valid boundary configuration.
func NewVerifier(sch *Schema, parent, app []*Pattern, opts ...Option) (*Verifier, error) {
	if sch == nil {
		return nil, ErrInvalidSchema
	}
	if err := sch.Validate(); err != nil {
		return nil, err
	}
	o := options{maxAppTrees: DefaultMaxAppTrees}
	for _, opt := range opts {
		opt(&o)
	}
	if o.maxAppTrees <= 0 {
		o.maxAppTrees = DefaultMaxAppTrees
	}
	for i, p := range parent {
		if err := p.Validate(sch); err != nil {
			return nil, fmt.Errorf("parent pattern %d (%q): %w", i, patternName(p), err)
		}
	}
	for i, p := range app {
		if err := p.Validate(sch); err != nil {
			return nil, fmt.Errorf("application pattern %d (%q): %w", i, patternName(p), err)
		}
	}
	return &Verifier{
		sch:      sch,
		parent:   append([]*Pattern(nil), parent...),
		app:      append([]*Pattern(nil), app...),
		maxTrees: o.maxAppTrees,
	}, nil
}

func patternName(p *Pattern) string {
	if p == nil {
		return "<nil>"
	}
	return p.Name
}

// Report is the result of a delegation containment check.
type Report struct {
	// OK is true iff every schema-valid request signable by the application
	// matches at least one parent permission pattern.
	OK bool

	AppPatternCount    int
	ParentPatternCount int
	// AppTreeCount is the number of distinct schema-valid trees in the union
	// of the application pattern languages that were exhaustively examined.
	AppTreeCount int
	// ViolatingCount is the number of distinct examined trees not covered by
	// the parent permission union.
	ViolatingCount int

	// Counterexample is a violating request with the minimum possible node
	// count. It is nil when OK is true. Among equal-size witnesses the
	// lexicographically smallest canonical key is chosen for stability.
	Counterexample      *Node
	CounterexampleNodes int
	CounterexampleKey   string
}

// Verify runs the exhaustive containment check and returns the minimal
// out-of-bounds request when the delegation is not fully contained.
func (v *Verifier) Verify() (*Report, error) {
	trees, err := enumerateAppTrees(v.sch, v.app, v.maxTrees)
	if err != nil {
		return nil, err
	}
	rep := &Report{
		OK:                 true,
		AppPatternCount:    len(v.app),
		ParentPatternCount: len(v.parent),
		AppTreeCount:       len(trees),
	}

	var best *Node
	bestKey := ""
	bestNodes := 0
	for _, t := range trees {
		if v.ParentAllows(t) {
			continue
		}
		rep.ViolatingCount++
		nodes := CountNodes(t)
		key := CanonicalKey(t)
		if best == nil || nodes < bestNodes || (nodes == bestNodes && key < bestKey) {
			best = CloneNode(t)
			bestKey = key
			bestNodes = nodes
		}
	}

	if best != nil {
		rep.OK = false
		rep.Counterexample = best
		rep.CounterexampleNodes = bestNodes
		rep.CounterexampleKey = bestKey
	}
	return rep, nil
}

// AppSigns reports whether n matches at least one application pattern using the
// same matching semantics as Verify. The caller should validate n first (see
// CheckRequest); PatternMatches is also safe to call directly.
func (v *Verifier) AppSigns(n *Node) bool {
	return anyPatternMatches(v.sch, v.app, n)
}

// ParentAllows reports whether n matches at least one parent permission pattern.
func (v *Verifier) ParentAllows(n *Node) bool {
	return anyPatternMatches(v.sch, v.parent, n)
}

func anyPatternMatches(sch *Schema, patterns []*Pattern, n *Node) bool {
	for _, p := range patterns {
		if PatternMatches(sch, p, n) {
			return true
		}
	}
	return false
}

// RequestCheck is the result of checking one concrete local signing request
// with the same matchers used by the delegation verification.
type RequestCheck struct {
	// Valid is false when the request violates the schema; ValidationError
	// describes why.
	Valid           bool
	ValidationError error

	AppSigns             bool
	ParentAllows         bool
	MatchedAppPattern    string
	MatchedParentPattern string
}

// CheckRequest validates a concrete local signing request against the schema
// and evaluates it against both pattern sets. It never returns an error for a
// bad request; the validity problem is reported on the returned RequestCheck.
func (v *Verifier) CheckRequest(n *Node) *RequestCheck {
	rc := &RequestCheck{}
	if err := v.sch.ValidateTree(n); err != nil {
		rc.Valid = false
		rc.ValidationError = err
		return rc
	}
	rc.Valid = true
	for _, p := range v.app {
		if PatternMatches(v.sch, p, n) {
			rc.AppSigns = true
			rc.MatchedAppPattern = p.Name
			break
		}
	}
	for _, p := range v.parent {
		if PatternMatches(v.sch, p, n) {
			rc.ParentAllows = true
			rc.MatchedParentPattern = p.Name
			break
		}
	}
	return rc
}

// VerifyDelegation is the one-call convenience entry point: build a verifier
// and run Verify.
func VerifyDelegation(sch *Schema, parent, app []*Pattern, opts ...Option) (*Report, error) {
	v, err := NewVerifier(sch, parent, app, opts...)
	if err != nil {
		return nil, err
	}
	return v.Verify()
}
