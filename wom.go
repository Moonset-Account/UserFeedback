// Package wom generates small write-once-memory (WOM) encoding/decoding
// tables for a block of binary storage cells that can only be flipped from
// zero to one.
//
// The encoder is asked to write one symbol per round. It knows the round
// number and the current cell state; the decoder only knows the round number
// and the current bits and must recover the symbol written in that round.
//
// An encoding choice is only accepted when, after making it, every legal
// symbol can still be written in every remaining round. The solver therefore
// guarantees completion of the maximal number of rounds against any legal
// symbol sequence, not merely the next write.
package wom

import (
	"errors"
	"fmt"
	"sort"
	"strings"
)

// MaxCells is the largest block size supported by the table generator.
const MaxCells = 16

// Problem describes one block and the rounds to be written.
type Problem struct {
	// Cells is the total number of binary storage cells N.
	Cells int

	// Rounds holds, for every round, the distinct symbols that may be
	// written in that round. Round order is the slice order.
	Rounds [][]string

	// BadZero marks cells that are stuck at zero: they can never be
	// turned into one. Bit i corresponds to cell i.
	BadZero []int

	// BadOne marks cells that already read one and can never be cleared.
	BadOne []int

	// MaxFlips bounds, per round, the number of zero-to-one transitions
	// the writer may perform in that round. One entry per round; a
	// single entry is reused for every round when its length is one.
	MaxFlips []int
}

// Write is one table entry: writing a symbol from a state produces Next.
type Write struct {
	From   uint16
	Symbol string
	Next   uint16
	Flips  int
}

// RoundTable covers every reachable state at the beginning of one round and
// gives, for each legal symbol, a feasible write.
type RoundTable struct {
	Round  int
	Flips  int
	Policy map[uint16]map[string]Write
	// Decode maps a resulting state to the symbol encoded in this round.
	// Every state produced in this round has exactly one entry, so the
	// decoder reading only the current bits is unambiguous.
	Decode map[uint16]string
}

// ReplayReport is the result of replaying every legal symbol string.
type ReplayReport struct {
	StringsChecked int
	WritesChecked  int
	Violations     []string
	MaxFlipsUsed   []int
}

// Solution is a guaranteed table for the maximal number of rounds.
type Solution struct {
	GuaranteedRounds int
	InitialState     uint16
	Tables           []RoundTable
	// NextRoundInfeasible is true when the problem asked for at least one
	// more round than GuaranteedRounds and the solver proved that no table
	// can guarantee the additional round from the initial state.
	NextRoundInfeasible bool
	// InfeasibleRound is the zero-based round that could not be guaranteed
	// (only meaningful when NextRoundInfeasible is true).
	InfeasibleRound int
	Replay          ReplayReport
}

type normalized struct {
	cells   int
	symbols [][]string
	bad0    uint16
	bad1    uint16
	flips   []int
	mask    uint16
}

func normalize(p Problem) (*normalized, error) {
	if p.Cells <= 0 || p.Cells > MaxCells {
		return nil, fmt.Errorf("wom: Cells must be in [1,%d], got %d", MaxCells, p.Cells)
	}
	if len(p.Rounds) == 0 {
		return nil, errors.New("wom: Rounds must contain at least one round")
	}
	n := &normalized{cells: p.Cells, mask: fullMask16() >> (MaxCells - p.Cells)}

	seen := make(map[int]bool)
	for _, i := range p.BadZero {
		if i < 0 || i >= p.Cells {
			return nil, fmt.Errorf("wom: BadZero cell %d out of range [0,%d)", i, p.Cells)
		}
		if seen[i] {
			return nil, fmt.Errorf("wom: cell %d listed as BadZero more than once", i)
		}
		seen[i] = true
		n.bad0 |= uint16(1) << i
	}
	seenOne := make(map[int]bool)
	for _, i := range p.BadOne {
		if i < 0 || i >= p.Cells {
			return nil, fmt.Errorf("wom: BadOne cell %d out of range [0,%d)", i, p.Cells)
		}
		if seen[i] {
			return nil, fmt.Errorf("wom: cell %d cannot be both BadZero and BadOne", i)
		}
		if seenOne[i] {
			return nil, fmt.Errorf("wom: cell %d listed as BadOne more than once", i)
		}
		seenOne[i] = true
		n.bad1 |= uint16(1) << i
	}
	if n.bad0&n.bad1 != 0 {
		return nil, errors.New("wom: a cell cannot be both stuck-at-zero and stuck-at-one")
	}

	if len(p.MaxFlips) != 1 && len(p.MaxFlips) != len(p.Rounds) {
		return nil, fmt.Errorf("wom: MaxFlips must have one entry or one per round, got %d for %d rounds",
			len(p.MaxFlips), len(p.Rounds))
	}
	n.flips = make([]int, len(p.Rounds))
	for r := range p.Rounds {
		k := p.MaxFlips[0]
		if len(p.MaxFlips) == len(p.Rounds) {
			k = p.MaxFlips[r]
		}
		if k < 0 {
			return nil, fmt.Errorf("wom: MaxFlips for round %d is negative: %d", r, k)
		}
		if k > p.Cells {
			k = p.Cells
		}
		n.flips[r] = k
	}

	n.symbols = make([][]string, len(p.Rounds))
	for r, raw := range p.Rounds {
		if len(raw) == 0 {
			return nil, fmt.Errorf("wom: round %d has an empty symbol set", r)
		}
		dup := make(map[string]bool, len(raw))
		out := make([]string, 0, len(raw))
		for _, s := range raw {
			if dup[s] {
				return nil, fmt.Errorf("wom: round %d lists symbol %q more than once", r, s)
			}
			dup[s] = true
			out = append(out, s)
		}
		sort.Strings(out)
		n.symbols[r] = out
	}
	return n, nil
}

// WriteMask returns the mask of cells that change when moving from state a to
// state b under write-once semantics. The mask is invalid (its high flag is
// set) when b clears a bit that was set in a.
func WriteMask(cells int, a, b uint16) (mask uint16, ok bool) {
	if cells <= 0 || cells > MaxCells {
		return 0, false
	}
	m := cellMask(cells)
	if a&^m != 0 || b&^m != 0 {
		return 0, false
	}
	if a&^b != 0 {
		return 0, false
	}
	return b &^ a, true
}

func popCount(x uint16) int {
	n := 0
	for x != 0 {
		x &= x - 1
		n++
	}
	return n
}

// fullMask16 returns a uint16 with every bit set. It avoids a width-dependent
// constant shift, which would overflow when Cells equals 16.
func fullMask16() uint16 { return ^uint16(0) }

// cellMask returns the low-cells-bits mask for cells in [1,16].
func cellMask(cells int) uint16 {
	return fullMask16() >> (MaxCells - cells)
}

// Generate solves the problem, returns the maximal guaranteed solution and
// replays every legal symbol string against the produced tables.
func Generate(p Problem) (Solution, error) {
	n, err := normalize(p)
	if err != nil {
		return Solution{}, err
	}
	sol := newSolver(n).solve()
	sol.Replay = ReplayAll(p, sol)
	if len(sol.Replay.Violations) != 0 {
		return Solution{}, fmt.Errorf("wom: internal error, generated table failed replay: %s",
			sol.Replay.Violations[0])
	}
	return sol, nil
}

// ReplayAll enumerates every legal symbol string (all rounds the solution
// guarantees, in every interleaving) and checks every write against the
// physical and budget constraints and the decoding consistency requirement.
//
// Only synthetic in-memory states are touched; no device or external system
// is involved.
func ReplayAll(p Problem, sol Solution) ReplayReport {
	n, err := normalize(p)
	rep := ReplayReport{}
	if err != nil {
		rep.Violations = append(rep.Violations, err.Error())
		return rep
	}
	R := sol.GuaranteedRounds
	if R < 0 || R > len(n.symbols) {
		rep.Violations = append(rep.Violations, fmt.Sprintf("bad GuaranteedRounds %d", R))
		return rep
	}
	if len(sol.Tables) != R {
		rep.Violations = append(rep.Violations, fmt.Sprintf(
			"tables length %d does not match guaranteed rounds %d", len(sol.Tables), R))
		return rep
	}
	if sol.InitialState != n.bad1 {
		rep.Violations = append(rep.Violations, fmt.Sprintf(
			"initial state %#x does not match stuck-at-one cells %#x", sol.InitialState, n.bad1))
	}
	rep.MaxFlipsUsed = make([]int, R)

	addViolation := func(format string, args ...interface{}) {
		if len(rep.Violations) < 100 {
			rep.Violations = append(rep.Violations, fmt.Sprintf(format, args...))
		}
	}

	// Table-wide structural checks first: every reachable state must carry
	// a complete, unambiguous row, and produced states must decode uniquely.
	for r, t := range sol.Tables {
		if t.Round != r {
			addViolation("round %d table is labeled round %d", r, t.Round)
		}
		if t.Flips != n.flips[r] {
			addViolation("round %d table flip budget %d differs from problem %d", r, t.Flips, n.flips[r])
		}
		label := make(map[uint16]string)
		for x, row := range t.Policy {
			if x&^n.mask != 0 || x&n.bad0 != 0 || x&n.bad1 != n.bad1 {
				addViolation("round %d policy state %#x violates bad-cell constraints", r, x)
			}
			if len(row) != len(n.symbols[r]) {
				addViolation("round %d state %#x covers %d symbols, want %d",
					r, x, len(row), len(n.symbols[r]))
			}
			have := make(map[string]bool, len(n.symbols[r]))
			for _, s := range n.symbols[r] {
				w, ok := row[s]
				if !ok {
					addViolation("round %d state %#x missing write for symbol %q", r, x, s)
					continue
				}
				if w.From != x || w.Symbol != s {
					addViolation("round %d malformed write entry for state %#x symbol %q", r, x, s)
				}
				have[s] = true
				mask, ok := WriteMask(n.cells, x, w.Next)
				if !ok {
					addViolation("round %d symbol %q: transition %#x -> %#x clears a bit", r, s, x, w.Next)
					continue
				}
				if w.Flips != popCount(mask) {
					addViolation("round %d symbol %q: recorded flips %d, actual %d",
						r, s, w.Flips, popCount(mask))
				}
				if w.Flips > n.flips[r] {
					addViolation("round %d symbol %q: %d flips exceed budget %d",
						r, s, w.Flips, n.flips[r])
				}
				if w.Next&n.bad0 != 0 {
					addViolation("round %d symbol %q: next state %#x uses a stuck-at-zero cell",
						r, s, w.Next)
				}
				if prev, clash := label[w.Next]; clash && prev != s {
					addViolation("round %d decode conflict: state %#x encodes both %q and %q",
						r, w.Next, prev, s)
				} else {
					label[w.Next] = s
				}
			}
		}
		for y, s := range t.Decode {
			if label[y] != s {
				addViolation("round %d decode table maps %#x to %q but policies produce %q",
					r, y, s, label[y])
			}
		}
		for y, s := range label {
			if got, ok := t.Decode[y]; !ok || got != s {
				addViolation("round %d produced state %#x (%q) missing from decode table", r, y, s)
			}
		}
	}

	var walk func(r int, state uint16, prefix []string)
	walk = func(r int, state uint16, prefix []string) {
		if r == R {
			rep.StringsChecked++
			return
		}
		t := sol.Tables[r]
		row, ok := t.Policy[state]
		if !ok {
			addViolation("round %d: reachable state %#x (string %s) has no policy row",
				r, state, formatString(prefix))
			return
		}
		for _, s := range n.symbols[r] {
			w, ok := row[s]
			if !ok {
				addViolation("round %d: state %#x has no write for symbol %q", r, state, s)
				continue
			}
			rep.WritesChecked++
			mask, ok := WriteMask(n.cells, state, w.Next)
			if !ok {
				addViolation("round %d string %s: illegal erase %#x -> %#x",
					r, formatString(append(append([]string{}, prefix...), s)), state, w.Next)
				continue
			}
			f := popCount(mask)
			if f > rep.MaxFlipsUsed[r] {
				rep.MaxFlipsUsed[r] = f
			}
			if f > n.flips[r] {
				addViolation("round %d string %s: flip count %d exceeds budget %d",
					r, formatString(append(append([]string{}, prefix...), s)), f, n.flips[r])
			}
			if got, ok := t.Decode[w.Next]; !ok || got != s {
				addViolation("round %d: state %#x decodes to %v, want %q", r, w.Next, got, s)
			}
			if w.Next&n.bad0 != 0 || w.Next&n.bad1 != n.bad1 {
				addViolation("round %d: state %#x violates bad-cell constraints", r, w.Next)
			}
			walk(r+1, w.Next, append(append([]string{}, prefix...), s))
		}
	}
	walk(0, n.bad1, nil)
	return rep
}

func formatString(seq []string) string {
	if len(seq) == 0 {
		return "<empty>"
	}
	var b strings.Builder
	b.WriteString("[")
	for i, s := range seq {
		if i > 0 {
			b.WriteString(" ")
		}
		b.WriteString(s)
	}
	b.WriteString("]")
	return b.String()
}

// FormatState renders a cell state as a bit string, cell 0 on the right.
func FormatState(cells int, s uint16) string {
	b := make([]byte, cells)
	for i := 0; i < cells; i++ {
		if s&(uint16(1)<<i) != 0 {
			b[cells-1-i] = '1'
		} else {
			b[cells-1-i] = '0'
		}
	}
	return string(b)
}
