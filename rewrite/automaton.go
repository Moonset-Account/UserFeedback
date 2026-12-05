// Package rewrite implements the fixed byte-rewriting stage of the audit
// bus as a streaming, frame-oriented transformer.
//
// Every rule is a deterministic finite automaton (DFA) over the byte
// alphabet paired with a fixed replacement string. At the first unconsumed
// position the transformer chooses the longest match; equal-length matches
// are resolved by earliest registration order; with no match it copies one
// input byte. Every rule consumes at least one byte.
//
// Frames may be cut at arbitrary byte boundaries. After each frame the
// transformer emits only decisions that can no longer change for any possible
// suffix (including the consumed offset). Matches that might still be
// extended by a future frame are held back and are only settled by Finish,
// which marks the end of the message. Cross-frame state can be saved with
// Transformer.Save and restored with Transformer.Restore (and can be
// serialized through Checkpoint.MarshalBinary).
package rewrite

import (
	"errors"
	"fmt"
)

// AlphabetSize is the cardinality of the byte alphabet.
const AlphabetSize = 256

// ErrEnded is returned by Transformer.Feed (and StreamWriter.Write) after the
// end frame has been finalized.
var ErrEnded = errors.New("rewrite: transformer has already finished")

// Automaton is a deterministic finite automaton over bytes.
//
// Trans[state][b] is the destination state after reading byte b, or -1 when
// the automaton defines no transition for that byte (the path is rejected).
// Accept[state] reports whether state is accepting. Start is the initial
// state.
//
// A rule matches a non-empty byte string when, after consuming the whole
// string, the automaton is in an accepting state. Acceptance of the start
// state (an empty match) is intentionally ignored by the engine so that every
// rule consumes at least one byte.
type Automaton struct {
	// Name is optional metadata used in diagnostics.
	Name string
	// Start is the initial state index.
	Start int
	// Trans[q][b] is the next state, or -1 for a missing transition.
	Trans [][]int
	// Accept marks accepting states.
	Accept []bool
}

// Validate checks the automaton table for internal consistency.
func (a *Automaton) Validate() error {
	if a == nil {
		return errors.New("rewrite: nil automaton")
	}
	n := len(a.Trans)
	if n == 0 {
		return errors.New("rewrite: automaton has no states")
	}
	if a.Start < 0 || a.Start >= n {
		return fmt.Errorf("rewrite: start state %d out of range [0,%d)", a.Start, n)
	}
	if len(a.Accept) != n {
		return fmt.Errorf("rewrite: accept table has %d entries for %d states", len(a.Accept), n)
	}
	for q, row := range a.Trans {
		if len(row) != AlphabetSize {
			return fmt.Errorf("rewrite: state %d has %d transitions, want %d", q, len(row), AlphabetSize)
		}
		for b, to := range row {
			if to < -1 || to >= n {
				return fmt.Errorf("rewrite: state %d on byte 0x%02x references invalid state %d", q, b, to)
			}
		}
	}
	return nil
}

// AutomatonBuilder constructs an Automaton step by step. State 0 is created as
// the non-accepting start state by NewAutomaton.
type AutomatonBuilder struct {
	name   string
	start  int
	trans  [][]int
	accept []bool
}

// NewAutomaton creates a builder with a single non-accepting start state
// (index 0) and no defined transitions.
func NewAutomaton() *AutomatonBuilder {
	b := &AutomatonBuilder{}
	b.AddState(false)
	b.start = 0
	return b
}

// Name sets the optional automaton name and returns the builder.
func (b *AutomatonBuilder) Name(name string) *AutomatonBuilder {
	b.name = name
	return b
}

// SetStart sets the start state and returns the builder.
func (b *AutomatonBuilder) SetStart(q int) *AutomatonBuilder {
	b.start = q
	return b
}

// AddState appends a state with no outgoing transitions and returns its index.
func (b *AutomatonBuilder) AddState(accept bool) int {
	row := make([]int, AlphabetSize)
	for i := range row {
		row[i] = -1
	}
	b.trans = append(b.trans, row)
	b.accept = append(b.accept, accept)
	return len(b.accept) - 1
}

// SetAccept marks state q as accepting or non-accepting.
func (b *AutomatonBuilder) SetAccept(q int, accept bool) *AutomatonBuilder {
	b.accept[q] = accept
	return b
}

// AddTransition defines (or overwrites) the transition from q on byte ch to
// to and returns the builder.
func (b *AutomatonBuilder) AddTransition(q int, ch byte, to int) *AutomatonBuilder {
	b.trans[q][ch] = to
	return b
}

// Build validates the builder and returns the automaton.
func (b *AutomatonBuilder) Build() (*Automaton, error) {
	a := &Automaton{
		Name:   b.name,
		Start:  b.start,
		Trans:  b.trans,
		Accept: b.accept,
	}
	if err := a.Validate(); err != nil {
		return nil, err
	}
	return a, nil
}

// MustBuild is Build for automata known to be valid; it panics on error.
func (b *AutomatonBuilder) MustBuild() *Automaton {
	a, err := b.Build()
	if err != nil {
		panic(err)
	}
	return a
}

// LiteralPattern builds a DFA that accepts exactly the single fixed byte
// string pattern. An empty pattern yields an automaton that accepts nothing
// (a rule using it can never consume a byte).
func LiteralPattern(pattern string) *Automaton {
	return LiteralAutomaton([]byte(pattern))
}

// LiteralAutomaton is LiteralPattern for an explicit byte slice.
func LiteralAutomaton(pattern []byte) *Automaton {
	b := NewAutomaton().Name("literal:" + string(pattern))
	prev := 0
	for i, ch := range pattern {
		q := b.AddState(i == len(pattern)-1)
		b.AddTransition(prev, ch, q)
		prev = q
	}
	return b.MustBuild()
}

// LiteralsAutomaton builds a trie DFA accepting exactly the given finite set
// of literal byte strings. Shared prefixes share states; every supplied
// pattern end is an accepting state. This is the convenient way to give a
// single rule a finite automaton with several fixed matches.
func LiteralsAutomaton(patterns ...[]byte) *Automaton {
	b := NewAutomaton().Name("literals")
	for _, pattern := range patterns {
		q := 0
		for i, ch := range pattern {
			next := b.trans[q][ch]
			if next < 0 {
				next = b.AddState(false)
				b.AddTransition(q, ch, next)
			}
			q = next
			if i == len(pattern)-1 {
				b.SetAccept(q, true)
			}
		}
	}
	return b.MustBuild()
}
