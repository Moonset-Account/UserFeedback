package wom

import (
	"math/rand"
	"reflect"
	"testing"
)

func binaryRounds(n int) [][]string {
	rounds := make([][]string, n)
	for i := range rounds {
		rounds[i] = []string{"0", "1"}
	}
	return rounds
}

func assertNoViolations(t *testing.T, sol Solution) {
	t.Helper()
	if len(sol.Replay.Violations) != 0 {
		t.Fatalf("replay violations: %v", sol.Replay.Violations)
	}
}

func TestTwoCellsGuaranteeTwoRounds(t *testing.T) {
	sol, err := Generate(Problem{
		Cells:    2,
		Rounds:   binaryRounds(2),
		MaxFlips: []int{1},
	})
	if err != nil {
		t.Fatal(err)
	}
	if sol.GuaranteedRounds != 2 {
		t.Fatalf("GuaranteedRounds = %d, want 2", sol.GuaranteedRounds)
	}
	if sol.NextRoundInfeasible {
		t.Fatalf("all requested rounds were feasible, flag should be false")
	}
	assertNoViolations(t, sol)
	// Four symbol strings (2*2). They share first-round prefixes, so the
	// replay performs 2 first-round writes and 4 second-round writes = 6.
	if sol.Replay.StringsChecked != 4 || sol.Replay.WritesChecked != 6 {
		t.Fatalf("replay counts = %d strings / %d writes, want 4/6",
			sol.Replay.StringsChecked, sol.Replay.WritesChecked)
	}
	if !reflect.DeepEqual(sol.Replay.MaxFlipsUsed, []int{1, 1}) {
		t.Fatalf("max flips = %v, want [1 1]", sol.Replay.MaxFlipsUsed)
	}
}

func TestThreeCellsStandardWOMCapacity(t *testing.T) {
	// Binary WOM, three cells, at most one flip per write. The exact search
	// finds a table that guarantees three rounds (eight symbol strings).
	sol, err := Generate(Problem{
		Cells:    3,
		Rounds:   binaryRounds(3),
		MaxFlips: []int{1},
	})
	if err != nil {
		t.Fatal(err)
	}
	if sol.GuaranteedRounds != 3 {
		t.Fatalf("GuaranteedRounds = %d, want 3", sol.GuaranteedRounds)
	}
	assertNoViolations(t, sol)
	if sol.Replay.StringsChecked != 8 {
		t.Fatalf("strings checked = %d, want 8", sol.Replay.StringsChecked)
	}

	// Asking for a fourth round must be proven impossible.
	sol4, err := Generate(Problem{
		Cells:    3,
		Rounds:   binaryRounds(4),
		MaxFlips: []int{1},
	})
	if err != nil {
		t.Fatal(err)
	}
	if sol4.GuaranteedRounds != 3 || !sol4.NextRoundInfeasible || sol4.InfeasibleRound != 3 {
		t.Fatalf("limit = rounds %d (flag %v, infeasible round %d), want 3 (true, 3)",
			sol4.GuaranteedRounds, sol4.NextRoundInfeasible, sol4.InfeasibleRound)
	}
	assertNoViolations(t, sol4)
}

func TestOneCellSingleRound(t *testing.T) {
	sol, err := Generate(Problem{
		Cells:    1,
		Rounds:   binaryRounds(1),
		MaxFlips: []int{1},
	})
	if err != nil {
		t.Fatal(err)
	}
	if sol.GuaranteedRounds != 1 || sol.InitialState != 0 {
		t.Fatalf("got rounds=%d initial=%#x, want 1 and 0", sol.GuaranteedRounds, sol.InitialState)
	}
	assertNoViolations(t, sol)

	// A second binary round cannot be guaranteed: once the cell is one,
	// the other symbol cannot be produced without an erase.
	sol2, err := Generate(Problem{
		Cells:    1,
		Rounds:   binaryRounds(2),
		MaxFlips: []int{1},
	})
	if err != nil {
		t.Fatal(err)
	}
	if sol2.GuaranteedRounds != 1 || !sol2.NextRoundInfeasible {
		t.Fatalf("got rounds=%d flag=%v, want 1 and infeasible flag set",
			sol2.GuaranteedRounds, sol2.NextRoundInfeasible)
	}
	assertNoViolations(t, sol2)
}

func TestZeroFlips(t *testing.T) {
	// With no flips allowed, a binary alphabet can only be guaranteed for
	// one round; the second round needs two distinct states from a fixed
	// entry state, which zero flips cannot provide.
	sol, err := Generate(Problem{
		Cells:    2,
		Rounds:   binaryRounds(2),
		MaxFlips: []int{0, 0},
	})
	if err != nil {
		t.Fatal(err)
	}
	if sol.GuaranteedRounds != 0 || !sol.NextRoundInfeasible {
		t.Fatalf("zero-flip binary: got rounds=%d flag=%v, want 0 / true",
			sol.GuaranteedRounds, sol.NextRoundInfeasible)
	}
	if len(sol.Tables) != 0 {
		t.Fatalf("zero-flip binary: expected no tables, got %d", len(sol.Tables))
	}
	if sol.Replay.StringsChecked != 1 {
		t.Fatalf("zero-flip binary: empty-prefix replay count = %d, want 1",
			sol.Replay.StringsChecked)
	}

	// A single-symbol alphabet can repeat forever with zero flips because
	// no state ever needs to distinguish two symbols.
	solOne, err := Generate(Problem{
		Cells:    2,
		Rounds:   [][]string{{"x"}, {"x"}, {"x"}},
		MaxFlips: []int{0},
	})
	if err != nil {
		t.Fatal(err)
	}
	if solOne.GuaranteedRounds != 3 {
		t.Fatalf("single-symbol zero-flip: rounds = %d, want 3", solOne.GuaranteedRounds)
	}
	assertNoViolations(t, solOne)
	if !reflect.DeepEqual(solOne.Replay.MaxFlipsUsed, []int{0, 0, 0}) {
		t.Fatalf("max flips = %v, want all zero", solOne.Replay.MaxFlipsUsed)
	}
}

func TestBadCells(t *testing.T) {
	// Cell 1 is stuck at one from the start, cell 0 is the only writable
	// cell. This is effectively a one-cell block.
	sol, err := Generate(Problem{
		Cells:    2,
		Rounds:   binaryRounds(2),
		BadOne:   []int{1},
		MaxFlips: []int{1},
	})
	if err != nil {
		t.Fatal(err)
	}
	if sol.GuaranteedRounds != 1 || !sol.NextRoundInfeasible || sol.InitialState != 0b10 {
		t.Fatalf("stuck-at-one: rounds=%d flag=%v initial=%#x",
			sol.GuaranteedRounds, sol.NextRoundInfeasible, sol.InitialState)
	}
	assertNoViolations(t, sol)

	// Cell 0 is stuck at zero; cell 1 alone must carry one binary round.
	sol0, err := Generate(Problem{
		Cells:    2,
		Rounds:   binaryRounds(1),
		BadZero:  []int{0},
		MaxFlips: []int{1},
	})
	if err != nil {
		t.Fatal(err)
	}
	if sol0.GuaranteedRounds != 1 {
		t.Fatalf("stuck-at-zero: rounds = %d, want 1", sol0.GuaranteedRounds)
	}
	assertNoViolations(t, sol0)
	for _, tb := range sol0.Tables {
		for _, row := range tb.Policy {
			for _, w := range row {
				if w.Next&1 != 0 {
					t.Fatalf("write used stuck-at-zero cell 0: %#x", w.Next)
				}
			}
		}
	}

	// Every cell unusable: even the first round cannot encode two symbols.
	solDead, err := Generate(Problem{
		Cells:    2,
		Rounds:   binaryRounds(2),
		BadZero:  []int{0, 1},
		MaxFlips: []int{1},
	})
	if err != nil {
		t.Fatal(err)
	}
	if solDead.GuaranteedRounds != 0 || !solDead.NextRoundInfeasible ||
		solDead.InfeasibleRound != 0 || len(solDead.Tables) != 0 {
		t.Fatalf("dead block: rounds=%d flag=%v infeasible=%d tables=%d",
			solDead.GuaranteedRounds, solDead.NextRoundInfeasible,
			solDead.InfeasibleRound, len(solDead.Tables))
	}
	if solDead.Replay.StringsChecked != 1 {
		t.Fatalf("empty-prefix replay should check the single empty string, got %d",
			solDead.Replay.StringsChecked)
	}
}

func TestInterleavedSymbolSets(t *testing.T) {
	// Round alphabets differ in size: 2, 3, 2 symbols, one flip per write.
	rounds := [][]string{
		{"a", "b"},
		{"a", "b", "c"},
		{"a", "b"},
	}
	sol, err := Generate(Problem{
		Cells:    4,
		Rounds:   rounds,
		MaxFlips: []int{1, 1, 1},
	})
	if err != nil {
		t.Fatal(err)
	}
	if sol.GuaranteedRounds != 3 || sol.NextRoundInfeasible {
		t.Fatalf("interleaved: rounds=%d flag=%v, want 3 / false",
			sol.GuaranteedRounds, sol.NextRoundInfeasible)
	}
	assertNoViolations(t, sol)
	if sol.Replay.StringsChecked != 2*3*2 {
		t.Fatalf("strings = %d, want 12", sol.Replay.StringsChecked)
	}
	// Prefixes are shared across the 12 strings: 2 + 6 + 12 = 20 writes.
	if sol.Replay.WritesChecked != 20 {
		t.Fatalf("writes = %d, want 20", sol.Replay.WritesChecked)
	}

	// Every produced state must decode to exactly one symbol within its
	// round: the decoder only sees the current bits.
	for r, tb := range sol.Tables {
		seen := map[uint16]string{}
		for _, row := range tb.Policy {
			for _, w := range row {
				if prev, ok := seen[w.Next]; ok && prev != w.Symbol {
					t.Fatalf("round %d state %#x encodes both %q and %q",
						r, w.Next, prev, w.Symbol)
				}
				seen[w.Next] = w.Symbol
				if got := tb.Decode[w.Next]; got != w.Symbol {
					t.Fatalf("round %d decode(%#x) = %q, want %q",
						r, w.Next, got, w.Symbol)
				}
			}
		}
	}
}

func TestPerRoundFlipBudgets(t *testing.T) {
	// Two cells, generous first round then a zero-flip round. After round
	// zero, the two possible entry states (one per symbol) must each still
	// distinguish two symbols without any flip. Only the state that was not
	// used in round zero can be reached as a fresh entry, so the exact
	// search proves that both zero-flip entry states cannot be guaranteed
	// simultaneously: the maximum is one round.
	sol, err := Generate(Problem{
		Cells:    2,
		Rounds:   binaryRounds(2),
		MaxFlips: []int{2, 0},
	})
	if err != nil {
		t.Fatal(err)
	}
	if sol.GuaranteedRounds != 1 || !sol.NextRoundInfeasible {
		t.Fatalf("rounds=%d flag=%v, want 1 / true",
			sol.GuaranteedRounds, sol.NextRoundInfeasible)
	}
	assertNoViolations(t, sol)

	// When every round permits at least one flip on two cells, both binary
	// rounds are guaranteed.
	sol2, err := Generate(Problem{
		Cells:    2,
		Rounds:   binaryRounds(2),
		MaxFlips: []int{1, 1},
	})
	if err != nil {
		t.Fatal(err)
	}
	if sol2.GuaranteedRounds != 2 {
		t.Fatalf("rounds = %d, want 2", sol2.GuaranteedRounds)
	}
	assertNoViolations(t, sol2)
	if !reflect.DeepEqual(sol2.Replay.MaxFlipsUsed, []int{1, 1}) {
		t.Fatalf("max flips = %v, want [1 1]", sol2.Replay.MaxFlipsUsed)
	}
}

func TestDeterministicTables(t *testing.T) {
	p := Problem{
		Cells:    3,
		Rounds:   binaryRounds(2),
		MaxFlips: []int{1},
	}
	a, err := Generate(p)
	if err != nil {
		t.Fatal(err)
	}
	b, err := Generate(p)
	if err != nil {
		t.Fatal(err)
	}
	if !reflect.DeepEqual(a, b) {
		t.Fatalf("two runs produced different tables")
	}
}

func TestWriteMaskAndFormat(t *testing.T) {
	cases := []struct {
		a, b     uint16
		wantMask uint16
		wantOK   bool
	}{
		{0b00, 0b01, 0b01, true},
		{0b01, 0b11, 0b10, true},
		{0b11, 0b11, 0b00, true},
		{0b10, 0b01, 0, false}, // erase attempt
		{0b11, 0b01, 0, false},
	}
	for _, c := range cases {
		mask, ok := WriteMask(2, c.a, c.b)
		if ok != c.wantOK || (ok && mask != c.wantMask) {
			t.Fatalf("WriteMask(2,%#x,%#x) = %#x,%v want %#x,%v",
				c.a, c.b, mask, ok, c.wantMask, c.wantOK)
		}
	}
	if _, ok := WriteMask(2, 0, 1<<2); ok {
		t.Fatal("out-of-range state was accepted")
	}
	if got := FormatState(3, 0b101); got != "101" {
		t.Fatalf("FormatState = %q, want 101", got)
	}
}

func TestMaxCellsBoundary(t *testing.T) {
	// Largest supported block: a single binary round must be feasible using
	// at most one flip, and the 16-bit mask must cover every cell.
	sol, err := Generate(Problem{
		Cells:    MaxCells,
		Rounds:   binaryRounds(1),
		MaxFlips: []int{1},
	})
	if err != nil {
		t.Fatal(err)
	}
	if sol.GuaranteedRounds != 1 {
		t.Fatalf("rounds = %d, want 1", sol.GuaranteedRounds)
	}
	assertNoViolations(t, sol)
	// All 16 bits set without a width-dependent constant shift.
	fullMask16 := ^uint16(0)
	for _, tb := range sol.Tables {
		for _, row := range tb.Policy {
			for _, w := range row {
				if w.Next&^fullMask16 != 0 {
					t.Fatalf("write %#x escapes the %d-cell mask", w.Next, MaxCells)
				}
			}
		}
	}

	if _, err := Generate(Problem{
		Cells:    MaxCells + 1,
		Rounds:   binaryRounds(1),
		MaxFlips: []int{1},
	}); err == nil {
		t.Fatal("block above MaxCells was accepted")
	}
}

func TestReplayCountFormula(t *testing.T) {
	// For R guaranteed rounds, replay visits every legal string once and
	// performs, per round r, the number of distinct prefixes ending there:
	// product of alphabet sizes up to r inclusive.
	sol, err := Generate(Problem{
		Cells:    4,
		Rounds:   [][]string{{"a", "b"}, {"a", "b", "c"}, {"a", "b"}},
		MaxFlips: []int{1},
	})
	if err != nil {
		t.Fatal(err)
	}
	if sol.GuaranteedRounds != 3 {
		t.Fatalf("rounds = %d, want 3", sol.GuaranteedRounds)
	}
	wantStrings := 2 * 3 * 2
	wantWrites := 2 + 2*3 + 2*3*2
	if sol.Replay.StringsChecked != wantStrings || sol.Replay.WritesChecked != wantWrites {
		t.Fatalf("counts = %d/%d, want %d/%d",
			sol.Replay.StringsChecked, sol.Replay.WritesChecked, wantStrings, wantWrites)
	}
	assertNoViolations(t, sol)
}

func TestValidationErrors(t *testing.T) {
	bad := []Problem{
		{Cells: 0, Rounds: binaryRounds(1), MaxFlips: []int{1}},
		{Cells: MaxCells + 1, Rounds: binaryRounds(1), MaxFlips: []int{1}},
		{Cells: 2, Rounds: nil, MaxFlips: []int{1}},
		{Cells: 2, Rounds: [][]string{nil}, MaxFlips: []int{1}},
		{Cells: 2, Rounds: [][]string{{"a", "a"}}, MaxFlips: []int{1}},
		{Cells: 2, Rounds: binaryRounds(2), MaxFlips: []int{1, 2, 3}},
		{Cells: 2, Rounds: binaryRounds(1), BadZero: []int{2}, MaxFlips: []int{1}},
		{Cells: 2, Rounds: binaryRounds(1), BadZero: []int{0}, BadOne: []int{0}, MaxFlips: []int{1}},
		{Cells: 2, Rounds: binaryRounds(1), MaxFlips: []int{-1}},
	}
	for i, p := range bad {
		if _, err := Generate(p); err == nil {
			t.Fatalf("case %d: expected validation error, got none", i)
		}
	}
}

func TestReplayDetectsTamperedTables(t *testing.T) {
	sol, err := Generate(Problem{
		Cells:    3,
		Rounds:   binaryRounds(2),
		MaxFlips: []int{1},
	})
	if err != nil {
		t.Fatal(err)
	}
	p := Problem{Cells: 3, Rounds: binaryRounds(2), MaxFlips: []int{1}}

	// 1. Forge a write that erases a one bit.
	tampered := sol
	tampered.Tables = append([]RoundTable(nil), sol.Tables...)
	tb := sol.Tables[0]
	var from uint16
	var sym string
	var w Write
	for x, row := range tb.Policy {
		for s, e := range row {
			if e.Next != x {
				from, sym, w = x, s, e
				break
			}
		}
	}
	tampered.Tables[0].Policy = clonePolicies(tb.Policy)
	w.Next = from // no bits set: clears previously set bits if from != 0
	tampered.Tables[0].Policy[from][sym] = w
	if rep := ReplayAll(p, tampered); len(rep.Violations) == 0 {
		t.Fatal("erase forgery was not detected")
	}

	// 2. Forge a decode conflict: point another symbol's entry at the same
	// state as an existing one.
	tampered2 := sol
	tampered2.Tables = append([]RoundTable(nil), sol.Tables...)
	tampered2.Tables[0].Policy = clonePolicies(sol.Tables[0].Policy)
	tampered2.Tables[0].Decode = cloneDecode(sol.Tables[0].Decode)
	var x1 uint16
	var s1, s2 string
	var target uint16
outer:
	for x, row := range sol.Tables[0].Policy {
		syms := make([]string, 0, 2)
		for s := range row {
			syms = append(syms, s)
		}
		if len(syms) == 2 {
			x1, s1, s2 = x, syms[0], syms[1]
			target = row[s1].Next
			break outer
		}
	}
	e2 := tampered2.Tables[0].Policy[x1][s2]
	e2.Next = target
	e2.Flips = popCount(target &^ x1)
	tampered2.Tables[0].Policy[x1][s2] = e2
	if rep := ReplayAll(p, tampered2); len(rep.Violations) == 0 {
		t.Fatal("decode conflict was not detected")
	}
}

func clonePolicies(in map[uint16]map[string]Write) map[uint16]map[string]Write {
	out := make(map[uint16]map[string]Write, len(in))
	for x, row := range in {
		nr := make(map[string]Write, len(row))
		for s, w := range row {
			nr[s] = w
		}
		out[x] = nr
	}
	return out
}

func cloneDecode(in map[uint16]string) map[uint16]string {
	out := make(map[uint16]string, len(in))
	for k, v := range in {
		out[k] = v
	}
	return out
}

// independentBruteForce is a deliberately separate implementation. For every
// round it enumerates a global labeling of ALL physically valid states: each
// state is either unused (-1) or assigned exactly one symbol index. A
// labeling is admissible when, for every entry state, every round symbol has
// at least one legal (write-once, within-budget) labeled target; the set of
// all reachable targets then becomes the next round's entry set. This mirrors
// the exact decoding-by-current-bits requirement and shares no search code
// with solver.go. It is only run on tiny blocks (at most three cells).
//
// The failed-memo key includes the round, the total horizon and the complete
// sorted entry set. Feasibility of such a triple is independent of how the
// entry set was reached, so a genuine failure is safe to reuse.
func bruteRecurse(n *normalized, entry []uint16, r, rounds int, memo map[string]bool) bool {
	sortU16(entry)
	key := bruteKey(r, rounds, entry)
	if memo[key] {
		return false
	}
	valid := validStatesBrute(n)
	label := make([]int, len(valid))
	for i := range label {
		label[i] = -1
	}
	ok := bruteEnumerate(n, valid, entry, label, 0, r, rounds, memo)
	if !ok {
		memo[key] = true
	}
	return ok
}

func validStatesBrute(n *normalized) []uint16 {
	var out []uint16
	for s := uint16(0); s <= n.mask; s++ {
		if s&n.bad0 == 0 && s&n.bad1 == n.bad1 {
			out = append(out, s)
		}
	}
	return out
}

func bruteEnumerate(n *normalized, valid, entry []uint16, label []int, pos, r, rounds int, memo map[string]bool) bool {
	if pos == len(valid) {
		return bruteCheck(n, valid, entry, label, r, rounds, memo)
	}
	m := len(n.symbols[r])
	for v := -1; v < m; v++ {
		label[pos] = v
		if bruteEnumerate(n, valid, entry, label, pos+1, r, rounds, memo) {
			return true
		}
	}
	return false
}

func bruteCheck(n *normalized, valid, entry []uint16, label []int, r, rounds int, memo map[string]bool) bool {
	byLabel := make([][]uint16, len(n.symbols[r]))
	for i, s := range valid {
		if label[i] >= 0 {
			byLabel[label[i]] = append(byLabel[label[i]], s)
		}
	}
	reachable := map[uint16]bool{}
	for _, x := range entry {
		for si := range n.symbols[r] {
			found := false
			for _, y := range byLabel[si] {
				mask, ok := WriteMask(n.cells, x, y)
				if ok && popCount(mask) <= n.flips[r] {
					found = true
					reachable[y] = true
					break
				}
			}
			if !found {
				return false
			}
		}
	}
	if r == rounds-1 {
		return true
	}
	next := make([]uint16, 0, len(reachable))
	for y := range reachable {
		next = append(next, y)
	}
	sortU16(next)
	return bruteRecurse(n, next, r+1, rounds, memo)
}

func bruteKey(r, rounds int, xs []uint16) string {
	out := strconvItoa(r) + "/" + strconvItoa(rounds) + ":"
	for _, x := range xs {
		out += strconvItoa(int(x)) + ","
	}
	return out
}

func strconvItoa(i int) string {
	if i == 0 {
		return "0"
	}
	neg := i < 0
	if neg {
		i = -i
	}
	var b [20]byte
	pos := len(b)
	for i > 0 {
		pos--
		b[pos] = byte('0' + i%10)
		i /= 10
	}
	if neg {
		pos--
		b[pos] = '-'
	}
	return string(b[pos:])
}

func sortU16(xs []uint16) {
	for i := 1; i < len(xs); i++ {
		for j := i; j > 0 && xs[j-1] > xs[j]; j-- {
			xs[j-1], xs[j] = xs[j], xs[j-1]
		}
	}
}

func TestIndependentBruteForceCrossCheck(t *testing.T) {
	// The hand-checked capacity cases must agree with the independent
	// enumeration of every possible global labeling.
	cases := []struct {
		cells  int
		rounds [][]string
		bad0   []int
		bad1   []int
		flips  []int
		wantR  int
	}{
		{1, binaryRounds(2), nil, nil, []int{1}, 1},
		{2, binaryRounds(3), nil, nil, []int{1}, 2},
		{3, binaryRounds(4), nil, nil, []int{1}, 3},
		{2, binaryRounds(2), []int{0}, nil, []int{1}, 1},
		{2, binaryRounds(2), nil, []int{1}, []int{1}, 1},
	}
	for _, c := range cases {
		n, err := normalize(Problem{
			Cells: c.cells, Rounds: c.rounds, BadZero: c.bad0,
			BadOne: c.bad1, MaxFlips: c.flips,
		})
		if err != nil {
			t.Fatal(err)
		}
		sol, err := Generate(Problem{
			Cells: c.cells, Rounds: c.rounds, BadZero: c.bad0,
			BadOne: c.bad1, MaxFlips: c.flips,
		})
		if err != nil {
			t.Fatal(err)
		}
		if sol.GuaranteedRounds != c.wantR {
			t.Fatalf("solver gave %d rounds, hand-checked want %d", sol.GuaranteedRounds, c.wantR)
		}
		for r := 1; r <= len(c.rounds); r++ {
			got := bruteRecurse(n, []uint16{n.bad1}, 0, r, map[string]bool{})
			want := r <= c.wantR
			if got != want {
				t.Fatalf("cells=%d rounds=%d: brute force feasible=%v want %v",
					c.cells, r, got, want)
			}
		}
	}
}

func TestSyntheticFuzzSmallBlocks(t *testing.T) {
	rng := rand.New(rand.NewSource(20261208))
	for iter := 0; iter < 25; iter++ {
		cells := 1 + rng.Intn(3) // N in 1..3 so brute force stays tiny
		numRounds := 1 + rng.Intn(3)
		rounds := make([][]string, numRounds)
		product := 1
		for r := range rounds {
			m := 1 + rng.Intn(2)
			product *= m
			syms := make([]string, m)
			for i := range syms {
				syms[i] = string(rune('a' + i))
			}
			rounds[r] = syms
		}
		if product > 64 {
			continue
		}
		var bad0, bad1 []int
		for i := 0; i < cells; i++ {
			switch rng.Intn(4) {
			case 1:
				bad0 = append(bad0, i)
			case 2:
				bad1 = append(bad1, i)
			}
		}
		flips := make([]int, numRounds)
		for i := range flips {
			flips[i] = rng.Intn(3) // 0..2
		}
		p := Problem{
			Cells: cells, Rounds: rounds, BadZero: bad0, BadOne: bad1,
			MaxFlips: flips,
		}
		sol, err := Generate(p)
		if err != nil {
			t.Fatalf("iter %d: unexpected error: %v", iter, err)
		}
		if len(sol.Replay.Violations) != 0 {
			t.Fatalf("iter %d: violations %v", iter, sol.Replay.Violations)
		}
		if sol.GuaranteedRounds > numRounds {
			t.Fatalf("iter %d: guaranteed more rounds than requested", iter)
		}
		if sol.GuaranteedRounds < numRounds {
			if !sol.NextRoundInfeasible || sol.InfeasibleRound != sol.GuaranteedRounds {
				t.Fatalf("iter %d: bad infeasibility markers: %+v", iter, sol)
			}
		}
		wantStrings := 1
		for r := 0; r < sol.GuaranteedRounds; r++ {
			wantStrings *= len(rounds[r])
		}
		if sol.Replay.StringsChecked != wantStrings {
			t.Fatalf("iter %d: strings %d want %d", iter, sol.Replay.StringsChecked, wantStrings)
		}
		// Independent cross-check of the exact maximal round count.
		n, err := normalize(p)
		if err != nil {
			t.Fatal(err)
		}
		for r := 1; r <= numRounds; r++ {
			got := bruteRecurse(n, []uint16{n.bad1}, 0, r, map[string]bool{})
			want := r <= sol.GuaranteedRounds
			if got != want {
				t.Fatalf("iter %d (N=%d rounds=%d flips=%v bad0=%v bad1=%v): brute force=%v solver-feasible=%v",
					iter, cells, r, flips, bad0, bad1, got, want)
			}
		}
	}
}
