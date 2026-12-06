package auditexport

import (
	"fmt"
	"strconv"
	"strings"
	"unicode"
)

// SegmentKind identifies the kind of one path segment.
type SegmentKind int

const (
	// FieldSegment is a literal object key, e.g. "actor" in actor.name.
	FieldSegment SegmentKind = iota
	// IndexSegment is a literal zero-based array index from the ORIGINAL
	// source tree, e.g. the 2 in items[2].secret.
	IndexSegment
	// WildFieldSegment matches any single object key ("*" or ".*").
	WildFieldSegment
	// WildIndexSegment matches any array element index ("[*]" or "[]").
	WildIndexSegment
)

// Segment is one step of a path. Concrete source paths only use
// FieldSegment/IndexSegment; rule patterns may additionally use wildcards.
type Segment struct {
	Kind  SegmentKind
	Name  string
	Index int
}

// Field returns a literal object-key segment.
func Field(name string) Segment { return Segment{Kind: FieldSegment, Name: name} }

// Index returns a literal zero-based array-index segment.
func Index(i int) Segment { return Segment{Kind: IndexSegment, Index: i} }

// WildField returns a wildcard object-key segment ("*").
func WildField() Segment { return Segment{Kind: WildFieldSegment} }

// WildIndex returns a wildcard array-index segment ("[*]").
func WildIndex() Segment { return Segment{Kind: WildIndexSegment} }

// Path is an ordered sequence of segments. Paths are always interpreted
// against the original source tree; public renumbered paths are only used for
// source-map reporting and never for authorization.
type Path []Segment

// ParsePath parses a field path or rule pattern.
//
// Supported grammar (the whole string is trimmed; a leading "$" root marker is
// accepted):
//
//	actor.name                 dotted object fields
//	items[2].secret            field followed by a literal original index
//	[0].x                      literal index at the root array
//	items[*].name              wildcard over every array element
//	items[].name               equivalent to items[*].name
//	user.*                     wildcard over every object key
//	a["b.c"].d                 double-quoted arbitrary key (Go quoting)
//	a['b c']                   single-quoted arbitrary key
//	$                          the root node itself
//
// Bare field tokens run until '.' or '[' and may contain Unicode letters.
func ParsePath(s string) (Path, error) {
	s = strings.TrimSpace(s)
	if s == "$" {
		return Path{}, nil
	}
	if s == "" {
		return nil, fmt.Errorf("%w: empty path", ErrInvalidPath)
	}
	if strings.HasPrefix(s, "$") {
		s = s[1:]
		if strings.HasPrefix(s, ".") {
			s = s[1:]
		}
	}

	var p Path
	i := 0
	for i < len(s) {
		switch s[i] {
		case '.':
			i++
			if i >= len(s) {
				return nil, fmt.Errorf("%w: trailing dot in %q", ErrInvalidPath, s)
			}
			tok, next, err := readBareToken(s, i)
			if err != nil {
				return nil, err
			}
			p = appendNamedSegment(p, tok)
			i = next
		case '[':
			seg, next, err := readBracketSegment(s, i)
			if err != nil {
				return nil, err
			}
			p = append(p, seg)
			i = next
		default:
			tok, next, err := readBareToken(s, i)
			if err != nil {
				return nil, err
			}
			p = appendNamedSegment(p, tok)
			i = next
		}
	}
	if len(p) == 0 {
		return nil, fmt.Errorf("%w: path %q has no segments", ErrInvalidPath, s)
	}
	return p, nil
}

func readBareToken(s string, i int) (string, int, error) {
	start := i
	for i < len(s) && s[i] != '.' && s[i] != '[' {
		i++
	}
	tok := s[start:i]
	if tok == "" {
		return "", i, fmt.Errorf("%w: empty field name near %q", ErrInvalidPath, s)
	}
	return tok, i, nil
}

func appendNamedSegment(p Path, tok string) Path {
	if tok == "*" {
		return append(p, WildField())
	}
	return append(p, Field(tok))
}

func readBracketSegment(s string, i int) (Segment, int, error) {
	closeRel := strings.IndexByte(s[i:], ']')
	if closeRel < 0 {
		return Segment{}, i, fmt.Errorf("%w: unterminated bracket in %q", ErrInvalidPath, s)
	}
	close := i + closeRel
	inner := s[i+1 : close]
	next := close + 1

	switch {
	case inner == "*" || inner == "":
		return WildIndex(), next, nil
	case len(inner) > 0 && inner[0] == '"':
		key, err := strconv.Unquote(inner)
		if err != nil {
			return Segment{}, i, fmt.Errorf("%w: bad quoted key %q: %v", ErrInvalidPath, inner, err)
		}
		return Field(key), next, nil
	case len(inner) > 0 && inner[0] == '\'':
		return Field(unquoteSingleQuoted(inner)), next, nil
	default:
		idx, err := strconv.Atoi(inner)
		if err != nil || idx < 0 {
			return Segment{}, i, fmt.Errorf("%w: invalid bracket segment %q in %q", ErrInvalidPath, inner, s)
		}
		return Index(idx), next, nil
	}
}

func unquoteSingleQuoted(inner string) string {
	q := inner[1 : len(inner)-1]
	var b strings.Builder
	for i := 0; i < len(q); i++ {
		if q[i] == '\\' && i+1 < len(q) {
			switch q[i+1] {
			case 'n':
				b.WriteByte('\n')
				i++
			case 't':
				b.WriteByte('\t')
				i++
			case 'r':
				b.WriteByte('\r')
				i++
			case '\\':
				b.WriteByte('\\')
				i++
			case '\'':
				b.WriteByte('\'')
				i++
			default:
				b.WriteByte(q[i])
			}
			continue
		}
		b.WriteByte(q[i])
	}
	return b.String()
}

// String renders the path in canonical compact syntax. Concrete paths render
// original indices; wildcard patterns render "*" markers.
func (p Path) String() string {
	var b strings.Builder
	for _, seg := range p {
		switch seg.Kind {
		case FieldSegment:
			if isBareName(seg.Name) {
				b.WriteByte('.')
				b.WriteString(seg.Name)
			} else {
				b.WriteByte('[')
				b.WriteString(strconv.Quote(seg.Name))
				b.WriteByte(']')
			}
		case IndexSegment:
			fmt.Fprintf(&b, "[%d]", seg.Index)
		case WildFieldSegment:
			b.WriteString(".*")
		case WildIndexSegment:
			b.WriteString("[*]")
		}
	}
	return strings.TrimPrefix(b.String(), ".")
}

func isBareName(name string) bool {
	if name == "" {
		return false
	}
	for _, r := range name {
		if r == '_' || r == '-' || unicode.IsLetter(r) || unicode.IsDigit(r) {
			continue
		}
		return false
	}
	return true
}

// Matches reports whether the concrete source path p matches the rule
// pattern pat. Pattern wildcards match any single concrete segment of the
// corresponding kind; segment lengths must be equal.
func (p Path) Matches(pat Path) bool {
	if len(p) != len(pat) {
		return false
	}
	for i := range p {
		if !segmentMatches(p[i], pat[i]) {
			return false
		}
	}
	return true
}

func segmentMatches(concrete, pattern Segment) bool {
	switch pattern.Kind {
	case WildFieldSegment:
		return concrete.Kind == FieldSegment
	case WildIndexSegment:
		return concrete.Kind == IndexSegment
	case FieldSegment:
		return concrete.Kind == FieldSegment && concrete.Name == pattern.Name
	case IndexSegment:
		return concrete.Kind == IndexSegment && concrete.Index == pattern.Index
	default:
		return false
	}
}

// With returns a new path equal to p with seg appended. It never mutates p's
// backing array, which keeps recursive walks and retained source-map strings
// safe.
func With(p Path, seg Segment) Path {
	out := make(Path, 0, len(p)+1)
	out = append(out, p...)
	out = append(out, seg)
	return out
}
