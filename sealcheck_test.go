package sealcheck

import (
	"math"
	"testing"
)

// Synthetic seal: 12 graduations, 30° pitch, characters 'a'..'l' at
// positions 0..11.
func testTemplate(grads []float64) Template {
	order := make([]rune, 12)
	for i := range order {
		order[i] = rune('a' + i)
	}
	return Template{Order: order, Graduations: grads, Step: 30}
}

func mkArc(id string, slots []ObservedChar, known, forward bool) Arc {
	return Arc{ID: id, Slots: slots, DirectionKnown: known, Forward: forward}
}

// fwd builds a forward arc whose slots occupy positions pos..pos+len(runes)-1
// at rotation rot, with every observed angle shifted by dAng and the given
// uniform tolerance. runes[i] == Missing keeps the slot free.
func fwd(runes []rune, pos int, rot, dAng, tol float64) []ObservedChar {
	out := make([]ObservedChar, len(runes))
	for i, r := range runes {
		out[i] = ObservedChar{
			Rune:      r,
			Angle:     rot + float64(pos+i)*30 + dAng,
			Tolerance: tol,
		}
	}
	return out
}

// rev builds a backward arc whose anchor occupies template position pos and
// whose slots walk positions pos, pos-1, ... around the circle. The measured
// angle is the absolute angle of the graduation each slot lands on.
func rev(runes []rune, pos int, rot, dAng, tol float64) []ObservedChar {
	out := make([]ObservedChar, len(runes))
	for i, r := range runes {
		p := mod(pos-i, 12)
		out[i] = ObservedChar{
			Rune:      r,
			Angle:     rot + float64(p)*30 + dAng,
			Tolerance: tol,
		}
	}
	return out
}

func findPair(rep *Report, id1, id2 string) *PairReport {
	k := pairKey(id1, id2)
	for i := range rep.Pairs {
		if pairKey(rep.Pairs[i].ID1, rep.Pairs[i].ID2) == k {
			return &rep.Pairs[i]
		}
	}
	return nil
}

func TestBasicComplementaryPair(t *testing.T) {
	tpl := testTemplate([]float64{0, 30, 60, 90})

	// A covers positions 0..4 forward, B covers 5..11 forward at rotation 0:
	// disjoint, whole circle covered, endpoints 4/5 and 11/0 touch.
	a := mkArc("A", fwd([]rune{'a', 'b', 'c', 'd', 'e'}, 0, 0, 0, 0), true, true)
	b := mkArc("B", fwd([]rune{'f', 'g', 'h', 'i', 'j', 'k', 'l'}, 5, 0, 0, 0), true, true)

	rep, err := Solve(tpl, []Arc{a, b})
	if err != nil {
		t.Fatalf("unexpected error: %v", err)
	}
	pr := findPair(rep, "A", "B")
	if pr == nil || !pr.Compatible {
		t.Fatalf("expected A|B compatible")
	}
	if len(pr.Feasible) != 1 || pr.Feasible[0].Rotation != 0 {
		t.Fatalf("expected exactly one feasible placement at rotation 0, got %+v", pr.Feasible)
	}
	if !rep.GroupSolvable || len(rep.Solutions) != 1 {
		t.Fatalf("expected exactly one full arrangement, got %d", len(rep.Solutions))
	}
	if !pr.InSomeSolution || !pr.InAllSolutions {
		t.Fatalf("the only pair must occur in all solutions")
	}
	if len(rep.DisputedPairs) != 0 {
		t.Fatalf("expected no disputed pairs, got %v", rep.DisputedPairs)
	}
	// Coverage complement sanity check on the witness placement.
	if !isComplementary(12, pr.Feasible[0].A.Covered, pr.Feasible[0].B.Covered) {
		t.Fatalf("witness placement is not complementary")
	}
}

func TestReverseDirectionKnown(t *testing.T) {
	tpl := testTemplate([]float64{0})

	// A forward positions 2..7; B backward anchor 1 covering 1,0,11,10,9,8.
	a := mkArc("A", fwd([]rune{'c', 'd', 'e', 'f', 'g', 'h'}, 2, 0, 0, 0), true, true)
	brunes := []rune{'b', 'a', 'l', 'k', 'j', 'i'}
	b := mkArc("B", rev(brunes, 1, 0, 0, 0), true, false)

	rep, err := Solve(tpl, []Arc{a, b})
	if err != nil {
		t.Fatalf("unexpected error: %v", err)
	}
	pr := findPair(rep, "A", "B")
	if pr == nil || !pr.Compatible {
		t.Fatalf("expected reversed-arc pair compatible")
	}
	if !pr.Feasible[0].B.Reversed {
		t.Fatalf("B placement must be marked reversed")
	}
	if !rep.GroupSolvable {
		t.Fatalf("group should be solvable")
	}
}

func TestUnknownDirectionTriesBothWays(t *testing.T) {
	tpl := testTemplate([]float64{0})
	// Same physical arcs as the reverse test, but B's direction is unknown.
	a := mkArc("A", fwd([]rune{'c', 'd', 'e', 'f', 'g', 'h'}, 2, 0, 0, 0), true, true)
	brunes := []rune{'b', 'a', 'l', 'k', 'j', 'i'}
	b := mkArc("B", rev(brunes, 1, 0, 0, 0), false, true) // Forward flag ignored

	rep, err := Solve(tpl, []Arc{a, b})
	if err != nil {
		t.Fatalf("unexpected error: %v", err)
	}
	pr := findPair(rep, "A", "B")
	if pr == nil || !pr.Compatible {
		t.Fatalf("unknown-direction arc must still fit in reverse")
	}
}

func TestMissingSlotConstrainsNoCharacter(t *testing.T) {
	tpl := testTemplate([]float64{0})
	runes := []rune{'a', 'b', Missing, 'd', 'e'}
	a := mkArc("A", fwd(runes, 0, 0, 0, 0), true, true)
	b := mkArc("B", fwd([]rune{'f', 'g', 'h', 'i', 'j', 'k', 'l'}, 5, 0, 0, 0), true, true)

	rep, err := Solve(tpl, []Arc{a, b})
	if err != nil {
		t.Fatalf("unexpected error: %v", err)
	}
	pr := findPair(rep, "A", "B")
	if pr == nil || !pr.Compatible {
		t.Fatalf("missing slot must not break matching")
	}
	// The missing slot still occupies graduation 2.
	cov := pr.Feasible[0].A.Covered
	if len(cov) != 5 || cov[2] != 2 {
		t.Fatalf("missing slot must still cover its graduation, got %v", cov)
	}
}

func TestCharacterMismatchRejects(t *testing.T) {
	tpl := testTemplate([]float64{0})
	// Position 2 must show 'c'; supply 'x' instead.
	a := mkArc("A", fwd([]rune{'a', 'b', 'x', 'd', 'e'}, 0, 0, 0, 0), true, true)
	b := mkArc("B", fwd([]rune{'f', 'g', 'h', 'i', 'j', 'k', 'l'}, 5, 0, 0, 0), true, true)

	rep, err := Solve(tpl, []Arc{a, b})
	if err != nil {
		t.Fatalf("unexpected error: %v", err)
	}
	pr := findPair(rep, "A", "B")
	if pr == nil || pr.Compatible {
		t.Fatalf("character mismatch must reject the pair")
	}
	if rep.GroupSolvable {
		t.Fatalf("no arrangement can exist for a mismatched pair")
	}
}

func TestPerCharacterAngularToleranceBoundary(t *testing.T) {
	tpl := testTemplate([]float64{0})
	baseRunes := []rune{'a', 'b', 'c', 'd', 'e'}

	build := func(dAng float64) []Arc {
		a := mkArc("A", fwd(baseRunes, 0, 0, dAng, 5), true, true)
		b := mkArc("B", fwd([]rune{'f', 'g', 'h', 'i', 'j', 'k', 'l'}, 5, 0, 0, 5), true, true)
		return []Arc{a, b}
	}

	// Shift inside the per-character error budget (3 <= 5): fits.
	rep, err := Solve(tpl, build(3))
	if err != nil {
		t.Fatalf("unexpected error: %v", err)
	}
	if pr := findPair(rep, "A", "B"); pr == nil || !pr.Compatible {
		t.Fatalf("shift within tolerance must fit")
	}

	// Shift outside the budget (8 > 5): rejected; no other graduation helps.
	rep, err = Solve(tpl, build(8))
	if err != nil {
		t.Fatalf("unexpected error: %v", err)
	}
	if pr := findPair(rep, "A", "B"); pr == nil || pr.Compatible {
		t.Fatalf("shift beyond tolerance must be rejected")
	}
}

func TestNonComplementaryCoverageRejects(t *testing.T) {
	tpl := testTemplate([]float64{0})
	// Lengths 4 + 4 cannot cover all 12 graduations and leave gaps.
	a := mkArc("A", fwd([]rune{'a', 'b', 'c', 'd'}, 0, 0, 0, 0), true, true)
	b := mkArc("B", fwd([]rune{'f', 'g', 'h', 'i'}, 5, 0, 0, 0), true, true)

	rep, err := Solve(tpl, []Arc{a, b})
	if err != nil {
		t.Fatalf("unexpected error: %v", err)
	}
	pr := findPair(rep, "A", "B")
	if pr == nil || pr.Compatible {
		t.Fatalf("non-complementary arcs must not form a seam pair")
	}
	if rep.GroupSolvable {
		t.Fatalf("group cannot be solved")
	}
}

func TestOverlappingCoverageRejects(t *testing.T) {
	tpl := testTemplate([]float64{0})
	// Both arcs are long enough to jointly cover the circle, but overlap on
	// positions 2..4 instead of meeting at endpoints.
	a := mkArc("A", fwd([]rune{'a', 'b', 'c', 'd', 'e', 'f', 'g'}, 0, 0, 0, 0), true, true)
	b := mkArc("B", fwd([]rune{'c', 'd', 'e', 'f', 'g'}, 2, 0, 0, 0), true, true)

	rep, err := Solve(tpl, []Arc{a, b})
	if err != nil {
		t.Fatalf("unexpected error: %v", err)
	}
	if pr := findPair(rep, "A", "B"); pr == nil || pr.Compatible {
		t.Fatalf("overlapping arcs must be rejected")
	}
}

func TestRotationMustBeAnAllowedGraduation(t *testing.T) {
	// Measured angles express rotation 0, but 0 is not an allowed graduation.
	tpl := testTemplate([]float64{30})
	a := mkArc("A", fwd([]rune{'a', 'b', 'c', 'd', 'e'}, 0, 0, 0, 0), true, true)
	b := mkArc("B", fwd([]rune{'f', 'g', 'h', 'i', 'j', 'k', 'l'}, 5, 0, 0, 0), true, true)

	rep, err := Solve(tpl, []Arc{a, b})
	if err != nil {
		t.Fatalf("unexpected error: %v", err)
	}
	if pr := findPair(rep, "A", "B"); pr == nil || pr.Compatible {
		t.Fatalf("rotation outside the finite graduation set must be rejected")
	}

	// Adding the actual graduation restores compatibility.
	tpl2 := testTemplate([]float64{0, 30})
	rep2, err := Solve(tpl2, []Arc{a, b})
	if err != nil {
		t.Fatalf("unexpected error: %v", err)
	}
	if pr := findPair(rep2, "A", "B"); pr == nil || !pr.Compatible {
		t.Fatalf("pair must fit once the real graduation is allowed")
	}
}

func TestInterleavedDisputedPairs(t *testing.T) {
	// 12 graduations, half-circle arcs (6 slots). With a single allowed
	// rotation and 16° per-character tolerance (just over half a 30° pitch),
	// every anchor within a 15° neighborhood matches, so each half-circle arc
	// can sit on either half of the circle: all four arcs form a complete
	// compatibility graph with two distinct perfect matchings.
	tpl := testTemplate([]float64{60})

	half := []rune{'a', 'b', 'c', 'd', 'e', 'f'}
	other := []rune{'g', 'h', 'i', 'j', 'k', 'l'}

	arcs := []Arc{
		mkArc("A", fwd(half, 0, 60, 0, 16), true, true),
		mkArc("B", fwd(other, 6, 60, 0, 16), true, true),
		mkArc("C", fwd(half, 0, 60, 0, 16), true, true),
		mkArc("D", fwd(other, 6, 60, 0, 16), true, true),
	}

	rep, err := Solve(tpl, arcs)
	if err != nil {
		t.Fatalf("unexpected error: %v", err)
	}
	if !rep.GroupSolvable || len(rep.Solutions) != 2 {
		t.Fatalf("expected 2 full arrangements, got %d", len(rep.Solutions))
	}
	if len(rep.DisputedPairs) != 4 {
		t.Fatalf("expected 4 disputed pairs, got %v", rep.DisputedPairs)
	}
	for _, k := range rep.DisputedPairs {
		var pr *PairReport
		for i := range rep.Pairs {
			if pairKey(rep.Pairs[i].ID1, rep.Pairs[i].ID2) == k {
				pr = &rep.Pairs[i]
			}
		}
		if pr.InAllSolutions || !pr.InSomeSolution {
			t.Fatalf("%s must be disputed (some, not all)", k)
		}
		if pr.Example == nil {
			t.Fatalf("disputed pair %s needs a full-group example", k)
		}
		found := false
		for _, p := range pr.Example.Pairs {
			if pairKey(p.ID1, p.ID2) == k {
				found = true
			}
		}
		if !found {
			t.Fatalf("example arrangement for %s does not contain it", k)
		}
		if len(pr.Example.Pairs) != 2 {
			t.Fatalf("example must pair all four vouchers")
		}
		// Every disputed pair has at least one shared-rotation witness.
		if len(pr.Feasible) == 0 {
			t.Fatalf("%s should have feasible shared placements", k)
		}
	}

	// The two arrangements must be distinct perfect matchings.
	s0 := map[string]bool{}
	for _, p := range rep.Solutions[0].Pairs {
		s0[pairKey(p.ID1, p.ID2)] = true
	}
	s1 := map[string]bool{}
	for _, p := range rep.Solutions[1].Pairs {
		s1[pairKey(p.ID1, p.ID2)] = true
	}
	if len(s0) != 2 || len(s1) != 2 {
		t.Fatalf("each arrangement needs two pairs")
	}
	for k := range s0 {
		if s1[k] {
			t.Fatalf("the two arrangements must use different pairings")
		}
	}
}

func TestOddSizedGroupHasNoArrangement(t *testing.T) {
	tpl := testTemplate([]float64{0})
	a := mkArc("A", fwd([]rune{'a', 'b', 'c', 'd', 'e'}, 0, 0, 0, 0), true, true)
	b := mkArc("B", fwd([]rune{'f', 'g', 'h', 'i', 'j', 'k', 'l'}, 5, 0, 0, 0), true, true)
	c := mkArc("C", fwd([]rune{'a', 'b', 'c'}, 0, 0, 0, 0), true, true)

	rep, err := Solve(tpl, []Arc{a, b, c})
	if err != nil {
		t.Fatalf("unexpected error: %v", err)
	}
	if rep.GroupSolvable || len(rep.Solutions) != 0 {
		t.Fatalf("an odd number of vouchers cannot be fully paired")
	}
	// Pair-level compatibility is still reported independently.
	pr := findPair(rep, "A", "B")
	if pr == nil || !pr.Compatible {
		t.Fatalf("A|B alone should still fit")
	}
	if pr.InSomeSolution {
		t.Fatalf("no full arrangement exists, so no pair can be in one")
	}
}

func TestForcedMatchingMarksInAllSolutions(t *testing.T) {
	tpl := testTemplate([]float64{0})
	// Two independent seams with unequal arc lengths, so each long arc has
	// exactly one complementary partner and the perfect matching is forced.
	arcs := []Arc{
		mkArc("A", fwd([]rune{'a', 'b', 'c', 'd', 'e'}, 0, 0, 0, 0), true, true),
		mkArc("B", fwd([]rune{'f', 'g', 'h', 'i', 'j', 'k', 'l'}, 5, 0, 0, 0), true, true),
		mkArc("C", fwd([]rune{'a', 'b', 'c'}, 0, 0, 0, 0), true, true),
		mkArc("D", fwd([]rune{'d', 'e', 'f', 'g', 'h', 'i', 'j', 'k', 'l'}, 3, 0, 0, 0), true, true),
	}
	rep, err := Solve(tpl, arcs)
	if err != nil {
		t.Fatalf("unexpected error: %v", err)
	}
	if !rep.GroupSolvable || len(rep.Solutions) != 1 {
		t.Fatalf("expected exactly one arrangement, got %d", len(rep.Solutions))
	}
	if len(rep.DisputedPairs) != 0 {
		t.Fatalf("no disputed pairs in a forced matching: %v", rep.DisputedPairs)
	}
	for _, k := range []string{"A|B", "C|D"} {
		pr := findPair(rep, k[:1], k[2:])
		if pr == nil || !pr.Compatible || !pr.InAllSolutions {
			t.Fatalf("%s must be compatible and mandatory", k)
		}
		if pr.Example != nil {
			t.Fatalf("mandatory pairs must not carry a dispute example")
		}
	}
	for _, k := range []string{"A|C", "A|D", "B|C", "B|D"} {
		pr := findPair(rep, k[:1], k[2:])
		if pr == nil || pr.Compatible {
			t.Fatalf("%s must be incompatible (overlap or gap)", k)
		}
	}
}

func TestSingleArcCannotFormGroup(t *testing.T) {
	tpl := testTemplate([]float64{0})
	a := mkArc("A", fwd([]rune{'a', 'b', 'c'}, 0, 0, 0, 0), true, true)
	rep, err := Solve(tpl, []Arc{a})
	if err != nil {
		t.Fatalf("unexpected error: %v", err)
	}
	if rep.GroupSolvable || len(rep.Pairs) != 0 {
		t.Fatalf("one arc yields no pairs and no arrangement")
	}
}

func TestPairFitsAloneButGroupCannotPair(t *testing.T) {
	// A|B fit as a seam on their own, but a third arc E has no partner whose
	// coverage complements it: the whole group has no arrangement even though
	// the pair is independently compatible.
	tpl := testTemplate([]float64{0})
	arcs := []Arc{
		mkArc("A", fwd([]rune{'a', 'b', 'c', 'd', 'e'}, 0, 0, 0, 0), true, true),
		mkArc("B", fwd([]rune{'f', 'g', 'h', 'i', 'j', 'k', 'l'}, 5, 0, 0, 0), true, true),
		// E overlaps both A and B coverage, so no complementary partner exists.
		mkArc("E", fwd([]rune{'b', 'c', 'd', 'e', 'f', 'g', 'h', 'i'}, 1, 0, 0, 0), true, true),
	}
	rep, err := Solve(tpl, arcs)
	if err != nil {
		t.Fatalf("unexpected error: %v", err)
	}
	pr := findPair(rep, "A", "B")
	if pr == nil || !pr.Compatible {
		t.Fatalf("A|B must remain compatible when considered alone")
	}
	if pr.InSomeSolution {
		t.Fatalf("a pair cannot occur in a full arrangement when none exists")
	}
	if rep.GroupSolvable || len(rep.Solutions) != 0 {
		t.Fatalf("the whole group must not be pairable")
	}
	// E is incompatible with both other arcs.
	for _, other := range []string{"A", "B"} {
		if p := findPair(rep, "E", other); p == nil || p.Compatible {
			t.Fatalf("E|%s must be incompatible", other)
		}
	}
}

func TestUnknownDirectionProducesBothOrientations(t *testing.T) {
	// Two all-missing slots with unknown direction. Their angles are
	// constructed as a backward reading, so the solver must discover the
	// reversed orientation; an identical forward copy of the same arc checks
	// that a forward witness exists too. Both pair against a ten-slot
	// complementary partner covering every other graduation.
	tpl := testTemplate([]float64{0})
	bwdSlots := rev([]rune{Missing, Missing}, 1, 0, 0, 0) // angles 30, 0
	fwdSlots := fwd([]rune{Missing, Missing}, 0, 0, 0, 0) // angles 0, 30
	b := mkArc("B", fwd([]rune{'c', 'd', 'e', 'f', 'g', 'h', 'i', 'j', 'k', 'l'}, 2, 0, 0, 0), true, true)

	aBack := mkArc("Ab", bwdSlots, false, true)
	aFront := mkArc("Af", fwdSlots, false, true)

	repBack, err := Solve(tpl, []Arc{aBack, b})
	if err != nil {
		t.Fatalf("unexpected error: %v", err)
	}
	prBack := findPair(repBack, "Ab", "B")
	if prBack == nil || !prBack.Compatible {
		t.Fatalf("unknown-direction backward arc must fit via a reversed placement")
	}
	if !prBack.Feasible[0].A.Reversed {
		t.Fatalf("backward arc witness must be marked reversed")
	}

	repFront, err := Solve(tpl, []Arc{aFront, b})
	if err != nil {
		t.Fatalf("unexpected error: %v", err)
	}
	prFront := findPair(repFront, "Af", "B")
	if prFront == nil || !prFront.Compatible {
		t.Fatalf("unknown-direction forward arc must fit")
	}
	if prFront.Feasible[0].A.Reversed {
		t.Fatalf("forward arc witness must not be marked reversed")
	}
}

func TestKnownDirectionRespectsFlag(t *testing.T) {
	// The same physically backward slots declared forward-only cannot match:
	// with one graduation and zero tolerance the reverse orientation is the
	// only feasible one, and a forward-only declaration forbids it. Missing
	// slots remove character constraints so only direction/angle decide.
	tpl := testTemplate([]float64{0})
	slots := rev([]rune{Missing, Missing}, 1, 0, 0, 0)
	a := mkArc("A", slots, true, true) // forward-only, physically backward
	b := mkArc("B", fwd([]rune{'c', 'd', 'e', 'f', 'g', 'h', 'i', 'j', 'k', 'l'}, 2, 0, 0, 0), true, true)

	rep, err := Solve(tpl, []Arc{a, b})
	if err != nil {
		t.Fatalf("unexpected error: %v", err)
	}
	if pr := findPair(rep, "A", "B"); pr == nil || pr.Compatible {
		t.Fatalf("a forward-only declaration must forbid reversed placements")
	}

	// Allowing both directions restores compatibility.
	a2 := mkArc("A2", slots, false, true)
	rep2, err := Solve(tpl, []Arc{a2, b})
	if err != nil {
		t.Fatalf("unexpected error: %v", err)
	}
	if pr := findPair(rep2, "A2", "B"); pr == nil || !pr.Compatible {
		t.Fatalf("unknown direction must allow the reversed placement")
	}
}

func TestValidationErrors(t *testing.T) {
	good := testTemplate([]float64{0})
	goodArc := func(id string) Arc {
		return mkArc(id, fwd([]rune{'a', 'b'}, 0, 0, 0, 0), true, true)
	}

	cases := []struct {
		name string
		tpl  Template
		arcs []Arc
	}{
		{"empty template", Template{Graduations: []float64{0}, Step: 30}, []Arc{goodArc("A"), goodArc("B")}},
		{"no graduations", Template{Order: good.Order, Step: 30}, []Arc{goodArc("A"), goodArc("B")}},
		{"nonpositive step", Template{Order: good.Order, Graduations: []float64{0}, Step: 0}, []Arc{goodArc("A"), goodArc("B")}},
		{"duplicate graduations", Template{Order: good.Order, Graduations: []float64{0, 0}, Step: 30}, []Arc{goodArc("A"), goodArc("B")}},
		{"template missing marker", Template{Order: []rune{Missing, 'b'}, Graduations: []float64{0}, Step: 30}, []Arc{goodArc("A"), goodArc("B")}},
		{"duplicate arc id", good, []Arc{goodArc("A"), goodArc("A")}},
		{"arc longer than circle", good, []Arc{
			mkArc("A", fwd(make([]rune, 13), 0, 0, 0, 0), true, true),
			goodArc("B"),
		}},
		{"negative tolerance", good, []Arc{
			mkArc("A", []ObservedChar{{Rune: 'a', Angle: 0, Tolerance: -1}}, true, true),
			goodArc("B"),
		}},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			if _, err := Solve(tc.tpl, tc.arcs); err == nil {
				t.Fatalf("expected validation error")
			}
		})
	}
}

func TestAngleWrappingAcrossCircle(t *testing.T) {
	// Rotation 350 with measured angles crossing the 360/0 seam.
	tpl := testTemplate([]float64{350})
	// A positions 0..2 -> angles 350, 380, 410; B covers the remaining 9
	// positions 3..11.
	aSlots := []ObservedChar{
		{Rune: 'a', Angle: 350, Tolerance: 0},
		{Rune: 'b', Angle: 380, Tolerance: 0},
		{Rune: 'c', Angle: 410, Tolerance: 0},
	}
	bRunes := []rune{'d', 'e', 'f', 'g', 'h', 'i', 'j', 'k', 'l'}
	bSlots := make([]ObservedChar, 9)
	for i, r := range bRunes {
		bSlots[i] = ObservedChar{Rune: r, Angle: 350 + float64(3+i)*30, Tolerance: 0}
	}
	arcs := []Arc{
		mkArc("A", aSlots, true, true),
		mkArc("B", bSlots, true, true),
	}
	rep, err := Solve(tpl, arcs)
	if err != nil {
		t.Fatalf("unexpected error: %v", err)
	}
	pr := findPair(rep, "A", "B")
	if pr == nil || !pr.Compatible {
		t.Fatalf("angles wrapping past 360 must be compared on the circle")
	}
	// angleDiff direct check: 410 vs 50 predicted at rotation 350, pos 2.
	if d := angleDiff(410, 350+2*30, 360); math.Abs(d) > 1e-9 {
		t.Fatalf("wrapped angle diff should be ~0, got %v", d)
	}
}
