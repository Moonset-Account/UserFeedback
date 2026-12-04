package delegation

import (
	"fmt"
)

// ValueKind selects how a pattern node's terminal field is matched.
type ValueKind int

const (
	// ValueAny matches any terminal value legal for the concrete node type.
	ValueAny ValueKind = iota
	// ValueConst matches exactly ValueMatch.Const.
	ValueConst
	// ValueVar binds ValueMatch.Var. The same variable name occurring on several
	// leaves of one Pattern forces those leaves to take the same enum value.
	ValueVar
	// ValueNone matches a node that carries no terminal field.
	ValueNone
)

// ValueMatch is the terminal-field matcher of a pattern node.
type ValueMatch struct {
	Kind  ValueKind
	Const string
	Var   string
}

// AnyValue returns a matcher accepting any legal terminal enum value.
func AnyValue() ValueMatch { return ValueMatch{Kind: ValueAny} }

// ConstValue returns an exact terminal-value matcher.
func ConstValue(v string) ValueMatch { return ValueMatch{Kind: ValueConst, Const: v} }

// VarValue returns a named equality variable. Multiple leaves in the same
// pattern using the same name must bind to the same enum value.
func VarValue(name string) ValueMatch { return ValueMatch{Kind: ValueVar, Var: name} }

// NoValue returns a matcher for a structural node without a terminal field.
func NoValue() ValueMatch { return ValueMatch{Kind: ValueNone} }

// PNode is one node of a tree pattern.
//
// Type == "" or Type == Wildcard means "any type allowed at this position by
// the schema". Children are ordered slots. A slot marked Optional may be absent
// in a matched request; every other slot must align to a request child and,
// under the exact-cover matching semantics, every request child must be aligned
// to a slot.
type PNode struct {
	Type     string     `json:"type"`
	Value    ValueMatch `json:"value"`
	Children []PSlot    `json:"children"`
}

// PSlot is one ordered child position of a PNode.
type PSlot struct {
	Optional bool   `json:"optional,omitempty"`
	Node     *PNode `json:"node"`
}

// Pattern is a named tree pattern. A permission or application is a finite set
// of Patterns; a concrete request is authorized/signable when it matches at
// least one pattern of the set (union semantics). Variables are scoped to a
// single Pattern.
type Pattern struct {
	Name string `json:"name"`
	Root *PNode `json:"root"`
}

// Leaf builds a pattern node without child slots.
func Leaf(typ string, vm ValueMatch) *PNode {
	return &PNode{Type: typ, Value: vm}
}

// NewPNode builds a pattern node with ordered child slots.
func NewPNode(typ string, vm ValueMatch, slots ...PSlot) *PNode {
	return &PNode{Type: typ, Value: vm, Children: slots}
}

// Required wraps a child pattern as a mandatory slot.
func Required(n *PNode) PSlot { return PSlot{Node: n} }

// Optional wraps a child pattern as an optional subtree slot.
func Optional(n *PNode) PSlot { return PSlot{Optional: true, Node: n} }

// NewPattern constructs a named pattern from its root node.
func NewPattern(name string, root *PNode) *Pattern {
	return &Pattern{Name: name, Root: root}
}

// IsWildcardType reports whether t denotes the type wildcard.
func IsWildcardType(t string) bool { return t == "" || t == Wildcard }

// NodeCount returns the number of PNodes in the pattern, i.e. the maximum
// number of concrete nodes any instantiation of the pattern can contain.
func (p *Pattern) NodeCount() int {
	if p == nil || p.Root == nil {
		return 0
	}
	return pNodeCount(p.Root)
}

func pNodeCount(pn *PNode) int {
	if pn == nil {
		return 0
	}
	n := 1
	for _, s := range pn.Children {
		n += pNodeCount(s.Node)
	}
	return n
}

// Validate checks the pattern against the schema: referenced types must be
// known and constant terminal values must belong to the enum domain of their
// (fixed) type. Position-dependent wildcard candidates are resolved during
// enumeration/matching.
func (p *Pattern) Validate(sch *Schema) error {
	if p == nil {
		return fmt.Errorf("%w: nil pattern", ErrInvalidPattern)
	}
	if p.Root == nil {
		return fmt.Errorf("%w: pattern %q has nil root", ErrInvalidPattern, p.Name)
	}
	return validatePNode(p.Root, sch, "root")
}

func validatePNode(pn *PNode, sch *Schema, path string) error {
	if pn == nil {
		return fmt.Errorf("%w: pattern node at %s is nil", ErrInvalidPattern, path)
	}
	if !IsWildcardType(pn.Type) && !sch.KnownType(pn.Type) {
		return fmt.Errorf("%w: pattern %s references unknown type %q",
			ErrInvalidPattern, path, pn.Type)
	}
	switch pn.Value.Kind {
	case ValueVar:
		if pn.Value.Var == "" {
			return fmt.Errorf("%w: pattern %s has a variable with empty name", ErrInvalidPattern, path)
		}
	case ValueConst:
		if IsWildcardType(pn.Type) {
			// Domain depends on the concrete type chosen at instantiation time;
			// enumeration filters candidates whose domain lacks the constant.
			break
		}
		domain, isTerminal := sch.TerminalValues[pn.Type]
		if !isTerminal {
			return fmt.Errorf("%w: constant value %q on non-terminal type %q at %s",
				ErrInvalidPattern, pn.Value.Const, pn.Type, path)
		}
		if !containsString(domain, pn.Value.Const) {
			return fmt.Errorf("%w: constant %q is outside enum domain of %q at %s",
				ErrInvalidPattern, pn.Value.Const, pn.Type, path)
		}
	case ValueAny, ValueNone:
		// no static constraint
	default:
		return fmt.Errorf("%w: pattern %s has unknown value kind %d", ErrInvalidPattern, path, pn.Value.Kind)
	}
	for i, slot := range pn.Children {
		if slot.Node == nil {
			return fmt.Errorf("%w: slot %d at %s has nil node", ErrInvalidPattern, i, path)
		}
		childPath := fmt.Sprintf("%s.child[%d]", path, i)
		if slot.Optional {
			childPath += "?"
		}
		if err := validatePNode(slot.Node, sch, childPath); err != nil {
			return err
		}
	}
	return nil
}

// PatternMatches reports whether the concrete request n matches pattern p
// under the ordered exact-cover semantics. The request is assumed to have
// passed Schema.ValidateTree; CheckRequest validates before calling.
func PatternMatches(sch *Schema, p *Pattern, n *Node) bool {
	if sch == nil || p == nil || p.Root == nil || n == nil {
		return false
	}
	b := newBindings()
	return matchPNode(p.Root, n, sch, b)
}
