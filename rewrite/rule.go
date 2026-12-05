package rewrite

import "fmt"

// Rule pairs a matching finite automaton with the fixed replacement bytes
// emitted when the rule wins at the current position.
//
// Rules are registered with a Registry in registration order. The
// registration index is the priority for equal-length matches: the earlier
// registered rule wins.
//
// Auto and Replacement are treated as immutable after registration. The
// engine clones replacement bytes into decisions.
type Rule struct {
	// Name is optional metadata copied into Decision.RuleName.
	Name string
	// Auto recognizes the rule's match language and must be non-nil and
	// valid.
	Auto *Automaton
	// Replacement is emitted verbatim when the rule wins. It may be empty,
	// in which case the rule deletes its consumed bytes.
	Replacement []byte
}

// Registry holds rules in registration order.
type Registry struct {
	rules []Rule
}

// NewRegistry creates an empty registry.
func NewRegistry() *Registry {
	return &Registry{}
}

// Register validates and appends rule, returning its zero-based
// registration index (the tie-break priority).
func (r *Registry) Register(rule Rule) (int, error) {
	if rule.Auto == nil {
		return 0, fmt.Errorf("rewrite: rule %q has nil automaton", rule.Name)
	}
	if err := rule.Auto.Validate(); err != nil {
		return 0, fmt.Errorf("rewrite: rule %q invalid automaton: %w", rule.Name, err)
	}
	r.rules = append(r.rules, rule)
	return len(r.rules) - 1, nil
}

// MustRegister registers rule and panics if it is invalid. It is intended for
// construction-time wiring with synthetic, known-good rules.
func (r *Registry) MustRegister(rule Rule) int {
	idx, err := r.Register(rule)
	if err != nil {
		panic(err)
	}
	return idx
}

// Len returns the number of registered rules.
func (r *Registry) Len() int {
	return len(r.rules)
}

// Rules returns a copy of the registered rules in registration order.
func (r *Registry) Rules() []Rule {
	out := make([]Rule, len(r.rules))
	copy(out, r.rules)
	return out
}
