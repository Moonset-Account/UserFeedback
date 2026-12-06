package mailbox

import (
	"strings"
)

// Exact returns a pattern matching a message whose body is exactly body.
func Exact(name, body string) Pattern {
	return Pattern{Name: name, Match: func(m Message) bool { return m.Body == body }}
}

// Prefix returns a pattern matching a message whose body starts with prefix.
func Prefix(name, prefix string) Pattern {
	return Pattern{Name: name, Match: func(m Message) bool {
		return strings.HasPrefix(m.Body, prefix)
	}}
}

// Contains returns a pattern matching a message whose body contains substr.
func Contains(name, substr string) Pattern {
	return Pattern{Name: name, Match: func(m Message) bool {
		return strings.Contains(m.Body, substr)
	}}
}

// Predicate returns a named pattern backed by an arbitrary pure predicate. A
// nil match never matches.
func Predicate(name string, match func(Message) bool) Pattern {
	return Pattern{Name: name, Match: match}
}
