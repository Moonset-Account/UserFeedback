package delegation

import (
	"errors"
	"fmt"
	"sort"
	"strconv"
	"strings"
)

// Sentinel errors returned by the verifier. Callers can use errors.Is.
var (
	// ErrInvalidSchema is returned when the structural schema is malformed.
	ErrInvalidSchema = errors.New("delegation: invalid schema")
	// ErrInvalidTree is returned when a concrete request tree violates the schema.
	ErrInvalidTree = errors.New("delegation: invalid request tree")
	// ErrInvalidPattern is returned when a tree pattern is malformed or inconsistent
	// with the schema.
	ErrInvalidPattern = errors.New("delegation: invalid pattern")
	// ErrEnumerationLimit is returned when exhaustive application-tree enumeration
	// exceeds the configured safety cap. Raising WithMaxAppTrees resolves it.
	ErrEnumerationLimit = errors.New("delegation: application tree enumeration limit exceeded")
)

// Wildcard is the pattern node type that matches any node type allowed at the
// pattern's position by the schema. An empty PNode.Type is treated identically.
const Wildcard = "*"

// Node is a concrete, ordered transaction request tree.
//
// Type is the node's type. When the schema registers TerminalValues for Type,
// Value carries the node's terminal enum value and must be one of the registered
// values. Otherwise Value must be empty. Children are ordered and significant:
// pattern matching is order sensitive.
type Node struct {
	Type     string  `json:"type"`
	Value    string  `json:"value,omitempty"`
	Children []*Node `json:"children,omitempty"`
}

// Schema is the finite structural domain inside which delegation is checked.
//
// MaxDepth counts nodes on a root-to-leaf path with the root at depth 1.
// RootTypes lists the types legal at the root.
// AllowedChildren maps a parent type to the set of child types that may appear
// directly under it (membership only; child order is not constrained by the
// table, but request/pattern order is always matched positionally).
// TerminalValues maps a type carrying a terminal field to its finite enum domain.
type Schema struct {
	MaxDepth        int                 `json:"maxDepth"`
	RootTypes       []string            `json:"rootTypes"`
	AllowedChildren map[string][]string `json:"allowedChildren"`
	TerminalValues  map[string][]string `json:"terminalValues"`
}

// Validate checks the schema itself for internal consistency.
func (s *Schema) Validate() error {
	if s == nil {
		return fmt.Errorf("%w: nil schema", ErrInvalidSchema)
	}
	if s.MaxDepth < 1 {
		return fmt.Errorf("%w: MaxDepth must be >= 1, got %d", ErrInvalidSchema, s.MaxDepth)
	}
	if len(s.RootTypes) == 0 {
		return fmt.Errorf("%w: RootTypes must not be empty", ErrInvalidSchema)
	}
	for _, t := range s.RootTypes {
		if t == "" {
			return fmt.Errorf("%w: root type must not be empty", ErrInvalidSchema)
		}
	}
	for parent, kids := range s.AllowedChildren {
		if parent == "" {
			return fmt.Errorf("%w: AllowedChildren has an empty parent type", ErrInvalidSchema)
		}
		for _, c := range kids {
			if c == "" {
				return fmt.Errorf("%w: AllowedChildren[%q] contains an empty child type", ErrInvalidSchema, parent)
			}
		}
	}
	for t, vals := range s.TerminalValues {
		if t == "" {
			return fmt.Errorf("%w: TerminalValues has an empty type", ErrInvalidSchema)
		}
		if len(vals) == 0 {
			return fmt.Errorf("%w: TerminalValues[%q] has an empty enum domain", ErrInvalidSchema, t)
		}
		for _, v := range vals {
			if v == "" {
				return fmt.Errorf("%w: TerminalValues[%q] contains an empty enum value", ErrInvalidSchema, t)
			}
		}
	}
	return nil
}

// KnownType reports whether t appears anywhere in the schema's type vocabulary
// (root types, child-table keys/values, or terminal-type keys).
func (s *Schema) KnownType(t string) bool {
	if t == "" {
		return false
	}
	for _, r := range s.RootTypes {
		if r == t {
			return true
		}
	}
	if _, ok := s.AllowedChildren[t]; ok {
		return true
	}
	if _, ok := s.TerminalValues[t]; ok {
		return true
	}
	for _, kids := range s.AllowedChildren {
		for _, c := range kids {
			if c == t {
				return true
			}
		}
	}
	return false
}

// ChildAllowed reports whether childType is a legal direct child of parentType.
func (s *Schema) ChildAllowed(parentType, childType string) bool {
	for _, c := range s.AllowedChildren[parentType] {
		if c == childType {
			return true
		}
	}
	return false
}

// TerminalDomain returns a copy of the finite enum domain registered for t.
// The second return is false when t has no terminal field.
func (s *Schema) TerminalDomain(t string) ([]string, bool) {
	vals, ok := s.TerminalValues[t]
	if !ok {
		return nil, false
	}
	out := make([]string, len(vals))
	copy(out, vals)
	return out, true
}

// ValidateTree reports whether n is a schema-valid request: depth bound, root
// type, legal child types, and terminal enum values all hold.
func (s *Schema) ValidateTree(n *Node) error {
	if err := s.Validate(); err != nil {
		return err
	}
	return s.validateNode(n, 1)
}

func (s *Schema) validateNode(n *Node, depth int) error {
	if n == nil {
		return fmt.Errorf("%w: nil node", ErrInvalidTree)
	}
	if n.Type == "" {
		return fmt.Errorf("%w: node at depth %d has empty type", ErrInvalidTree, depth)
	}
	if depth > s.MaxDepth {
		return fmt.Errorf("%w: tree depth %d exceeds MaxDepth %d (node type %q)",
			ErrInvalidTree, depth, s.MaxDepth, n.Type)
	}
	if depth == 1 {
		if !containsString(s.RootTypes, n.Type) {
			return fmt.Errorf("%w: root type %q is not in RootTypes", ErrInvalidTree, n.Type)
		}
	}
	if domain, isTerminal := s.TerminalValues[n.Type]; isTerminal {
		if n.Value == "" {
			return fmt.Errorf("%w: terminal type %q at depth %d requires an enum value",
				ErrInvalidTree, n.Type, depth)
		}
		if !containsString(domain, n.Value) {
			return fmt.Errorf("%w: value %q is not in enum domain of type %q",
				ErrInvalidTree, n.Value, n.Type)
		}
	} else if n.Value != "" {
		return fmt.Errorf("%w: non-terminal type %q must not carry value %q",
			ErrInvalidTree, n.Type, n.Value)
	}
	for i, c := range n.Children {
		if c == nil {
			return fmt.Errorf("%w: child %d of %q is nil", ErrInvalidTree, i, n.Type)
		}
		if !s.ChildAllowed(n.Type, c.Type) {
			return fmt.Errorf("%w: child type %q is not allowed under %q (child %d at depth %d)",
				ErrInvalidTree, c.Type, n.Type, i, depth+1)
		}
		if err := s.validateNode(c, depth+1); err != nil {
			return err
		}
	}
	return nil
}

// CountNodes returns the total number of nodes in the tree.
func CountNodes(n *Node) int {
	if n == nil {
		return 0
	}
	total := 1
	for _, c := range n.Children {
		total += CountNodes(c)
	}
	return total
}

// CloneNode returns a deep copy of n.
func CloneNode(n *Node) *Node {
	if n == nil {
		return nil
	}
	cp := &Node{Type: n.Type, Value: n.Value}
	if n.Children != nil {
		cp.Children = make([]*Node, len(n.Children))
		for i, c := range n.Children {
			cp.Children[i] = CloneNode(c)
		}
	}
	return cp
}

// CanonicalKey returns an injective deterministic encoding of a concrete tree,
// used for deduplication and stable tie-breaking of minimal counterexamples.
func CanonicalKey(n *Node) string {
	var b strings.Builder
	writeKey(&b, n)
	return b.String()
}

func writeKey(b *strings.Builder, n *Node) {
	if n == nil {
		b.WriteString("null")
		return
	}
	b.WriteString("n(")
	b.WriteString(strconv.Quote(n.Type))
	b.WriteByte(',')
	b.WriteString(strconv.Quote(n.Value))
	b.WriteString(",[")
	for i, c := range n.Children {
		if i > 0 {
			b.WriteByte(';')
		}
		writeKey(b, c)
	}
	b.WriteString("])")
}

// sortedStrings returns a sorted copy (used for deterministic diagnostics).
func sortedStrings(in []string) []string {
	out := append([]string(nil), in...)
	sort.Strings(out)
	return out
}

func containsString(xs []string, want string) bool {
	for _, x := range xs {
		if x == want {
			return true
		}
	}
	return false
}

func dedupeStrings(xs []string) []string {
	seen := make(map[string]struct{}, len(xs))
	out := make([]string, 0, len(xs))
	for _, x := range xs {
		if _, ok := seen[x]; ok {
			continue
		}
		seen[x] = struct{}{}
		out = append(out, x)
	}
	return out
}

func intersectStrings(a, b []string) []string {
	set := make(map[string]struct{}, len(b))
	for _, x := range b {
		set[x] = struct{}{}
	}
	var out []string
	for _, x := range a {
		if _, ok := set[x]; ok {
			out = append(out, x)
		}
	}
	return dedupeStrings(out)
}
