// Package minres implements a local, in-process delegation-resolution flow
// whose distinguishing feature is strict QNAME minimisation: a parent zone is
// only ever asked the single additional label that is needed to locate the
// next delegation. The full queried name and record type are revealed only to
// the final authoritative zone.
package minres

import (
	"errors"
	"strings"
)

// Name is an absolute domain name stored as its sequence of labels, ordered
// from the leftmost (least significant) label to the rightmost (TLD) label.
// The root name is represented by an empty label slice.
//
// For example, "www.example.com." is stored as
// ["www", "example", "com"], and "." is stored as nil.
type Name struct {
	labels []string
}

var (
	errEmptyLabel   = errors.New("minres: empty label in domain name")
	errRootNoParent = errors.New("minres: root name has no parent")
)

// ParseName parses an absolute or relative textual domain name into a Name.
// A trailing dot is optional and only affects the textual form; every Name
// handled by the resolver is treated as absolute. The special value "." (or
// the empty string) denotes the root.
func ParseName(s string) (Name, error) {
	if s == "" || s == "." {
		return Name{}, nil
	}
	s = strings.TrimSuffix(s, ".")
	raw := strings.Split(s, ".")
	labels := make([]string, len(raw))
	for i, l := range raw {
		if l == "" {
			return Name{}, errEmptyLabel
		}
		// Store the label verbatim; matching is case-insensitive per DNS.
		labels[i] = strings.ToLower(l)
	}
	return Name{labels: labels}, nil
}

// MustParseName parses s and panics on error. It is intended for building
// static test fixtures.
func MustParseName(s string) Name {
	n, err := ParseName(s)
	if err != nil {
		panic(err)
	}
	return n
}

// String renders the name in conventional absolute textual form.
func (n Name) String() string {
	if len(n.labels) == 0 {
		return "."
	}
	return strings.Join(n.labels, ".") + "."
}

// IsRoot reports whether n is the root name.
func (n Name) IsRoot() bool { return len(n.labels) == 0 }

// Labels returns a copy of the label slice, leftmost label first.
func (n Name) Labels() []string {
	if len(n.labels) == 0 {
		return nil
	}
	out := make([]string, len(n.labels))
	copy(out, n.labels)
	return out
}

// Equal reports whether two names are identical (comparison is
// case-insensitive because ParseName already folds labels to lower case).
func (n Name) Equal(o Name) bool {
	if len(n.labels) != len(o.labels) {
		return false
	}
	for i := range n.labels {
		if n.labels[i] != o.labels[i] {
			return false
		}
	}
	return true
}

// IsSuffixOf reports whether n is an ancestor zone of (or equal to) child.
// The root is a suffix of every name.
//
// Labels are stored leftmost-first, so the suffix occupies the tail of the
// child's label slice: ["www","example","com"] ends with ["example","com"].
func (n Name) IsSuffixOf(child Name) bool {
	if len(n.labels) > len(child.labels) {
		return false
	}
	offset := len(child.labels) - len(n.labels)
	for i, l := range n.labels {
		if l != child.labels[offset+i] {
			return false
		}
	}
	return true
}

// Parent returns the immediate parent name. It fails on the root name.
func (n Name) Parent() (Name, error) {
	if n.IsRoot() {
		return Name{}, errRootNoParent
	}
	// Dropping the leftmost label yields the parent: "www.example.com." ->
	// "example.com.".
	parent := make([]string, len(n.labels)-1)
	copy(parent, n.labels[1:])
	return Name{labels: parent}, nil
}

// RelativeLabels returns the labels of child that sit above zone n.
// For "www.example.com." relative to "example.com." it returns ["www"].
// It fails when n is not a suffix of child.
func (n Name) RelativeLabels(child Name) ([]string, error) {
	if !n.IsSuffixOf(child) {
		return nil, errors.New("minres: " + n.String() + " is not a suffix of " + child.String())
	}
	// The leading labels of child are precisely those above the zone suffix.
	k := len(child.labels) - len(n.labels)
	out := make([]string, k)
	copy(out, child.labels[:k])
	return out, nil
}

// JoinName prepends the given relative labels to zone n, producing a new
// name. For example, ["www"] joined with "example.com." gives
// "www.example.com.".
func JoinName(relative []string, n Name) Name {
	out := make([]string, 0, len(relative)+len(n.labels))
	for _, l := range relative {
		out = append(out, strings.ToLower(l))
	}
	out = append(out, n.labels...)
	return Name{labels: out}
}
