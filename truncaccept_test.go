package truncaccept

import (
	"math/big"
	"strings"
	"testing"
)

// checkDist asserts that d equals want exactly (same support, equal rational
// probabilities) and that its total probability is exactly 1.
func checkDist(t *testing.T, label string, d Distribution, want map[int64]*big.Rat) {
	t.Helper()
	if len(d.Probs) != len(want) {
		t.Fatalf("%s: support size = %d, want %d (got keys %v)", label, len(d.Probs), len(want), d.Keys())
	}
	for k, wv := range want {
		gv, ok := d.Probs[k]
		if !ok {
			t.Errorf("%s: missing key %d (got keys %v)", label, k, d.Keys())
			continue
		}
		if gv.Cmp(wv) != 0 {
			t.Errorf("%s: P(%d) = %s, want %s", label, k, gv.RatString(), wv.RatString())
		}
	}
	if tot := d.Total(); tot.Cmp(big.NewRat(1, 1)) != 0 {
		t.Errorf("%s: total probability = %s, want 1", label, tot.RatString())
	}
}

func fullRingMasks(q int64) []MaskEntry {
	ms := make([]MaskEntry, q)
	for i := int64(0); i < q; i++ {
		ms[i] = MaskEntry{Mask: i, Weight: 1}
	}
	return ms
}

// Passing scenario: a full-ring uniform mask table makes the public residue
// a one-time pad (identical uniform distribution for every secret). The
// residue-only lookup rule then reconstructs a quotient whose error is
// bounded by q/(2*scale); with tolerance 4 every error is inside the limit,
// so the parameter set is accepted.
func TestAcceptUniformFullRing(t *testing.T) {
	p := Params{
		Modulus:   16,
		Scale:     4,
		Lo:        -7,
		Hi:        8, // 8 is the centered boundary (maps to itself)
		Tolerance: 4,
		Masks:     fullRingMasks(16),
	}
	rep, err := Evaluate(p, CenteredFloorLookup(p.Modulus, p.Scale))
	if err != nil {
		t.Fatalf("Evaluate: %v", err)
	}
	if !rep.Accepted {
		t.Fatalf("Accepted = false (UniformPublic=%v, WithinTolerance=%v)", rep.UniformPublic, rep.WithinTolerance)
	}
	if !rep.UniformPublic || !rep.WithinTolerance {
		t.Fatalf("UniformPublic=%v WithinTolerance=%v, want both true", rep.UniformPublic, rep.WithinTolerance)
	}
	if len(rep.Values) != 16 {
		t.Fatalf("len(Values) = %d, want 16", len(rep.Values))
	}
	wantPub := make(map[int64]*big.Rat)
	for r := int64(0); r < 16; r++ {
		wantPub[r] = big.NewRat(1, 16)
	}
	for i, vr := range rep.Values {
		if vr.Secret != p.Lo+int64(i) {
			t.Errorf("Values[%d].Secret = %d, want %d", i, vr.Secret, p.Lo+int64(i))
		}
		checkDist(t, "public", vr.Public, wantPub)
		if tot := vr.Error.Total(); tot.Cmp(big.NewRat(1, 1)) != 0 {
			t.Errorf("x=%d: error total = %s, want 1", vr.Secret, tot.RatString())
		}
		if vr.MaxAbsErr > 4 || !vr.WithinTolerance {
			t.Errorf("x=%d: MaxAbsErr=%d WithinTolerance=%v", vr.Secret, vr.MaxAbsErr, vr.WithinTolerance)
		}
	}
	// Exact error distribution for x=0 (want = floor(0/4) = 0): the public
	// residue is uniform, so the reconstructed quotient takes centered
	// values with probabilities determined by the ring geometry.
	//   q= 0: p in {0,1,2,3}     -> 4/16
	//   q= 1: p in {4,5,6,7}     -> 4/16
	//   q= 2: p = 8              -> 1/16
	//   q=-1: p in {12..15}      -> 4/16
	//   q=-2: p in {9,10,11}     -> 3/16
	checkDist(t, "x=0 error", rep.Values[7].Error, map[int64]*big.Rat{
		0: big.NewRat(1, 4), 1: big.NewRat(1, 4), 2: big.NewRat(1, 16),
		-1: big.NewRat(1, 4), -2: big.NewRat(3, 16),
	})
}

// A two-point mask table shifts the public support with the secret, so the
// public distributions differ and the parameter set must be rejected even
// when every error is inside tolerance.
func TestRejectNonUniformPublic(t *testing.T) {
	p := Params{
		Modulus:   16,
		Scale:     4,
		Lo:        0,
		Hi:        3,
		Tolerance: 4,
		Masks:     []MaskEntry{{Mask: 0, Weight: 1}, {Mask: 1, Weight: 1}},
	}
	rep, err := Evaluate(p, CenteredFloorLookup(p.Modulus, p.Scale))
	if err != nil {
		t.Fatalf("Evaluate: %v", err)
	}
	if rep.UniformPublic {
		t.Error("UniformPublic = true, want false")
	}
	if !rep.WithinTolerance {
		t.Error("WithinTolerance = false, want true (max error here is 1)")
	}
	if rep.Accepted {
		t.Error("Accepted = true, want false")
	}
	checkDist(t, "x=0 public", rep.Values[0].Public, map[int64]*big.Rat{
		0: big.NewRat(1, 2), 1: big.NewRat(1, 2),
	})
	checkDist(t, "x=1 public", rep.Values[1].Public, map[int64]*big.Rat{
		1: big.NewRat(1, 2), 2: big.NewRat(1, 2),
	})
}

// Exact error distribution for a single secret straddling a scale boundary:
// x=3, s=4, masks {0,1} give errors 0 and +1 with probability 1/2 each.
func TestExactErrorDistribution(t *testing.T) {
	p := Params{
		Modulus:   16,
		Scale:     4,
		Lo:        3,
		Hi:        3,
		Tolerance: 0,
		Masks:     []MaskEntry{{Mask: 0, Weight: 1}, {Mask: 1, Weight: 1}},
	}
	rep, err := Evaluate(p, CenteredFloorLookup(p.Modulus, p.Scale))
	if err != nil {
		t.Fatalf("Evaluate: %v", err)
	}
	vr := rep.Values[0]
	checkDist(t, "error", vr.Error, map[int64]*big.Rat{
		0: big.NewRat(1, 2), 1: big.NewRat(1, 2),
	})
	if vr.MaxAbsErr != 1 {
		t.Errorf("MaxAbsErr = %d, want 1", vr.MaxAbsErr)
	}
	if rep.WithinTolerance {
		t.Error("WithinTolerance = true with tolerance 0, want false")
	}
	if rep.Accepted {
		t.Error("Accepted = true, want false")
	}

	// Same setup with tolerance 1: errors pass. The interval holds a single
	// secret, so public uniformity holds vacuously and the set is accepted.
	p.Tolerance = 1
	rep, err = Evaluate(p, CenteredFloorLookup(p.Modulus, p.Scale))
	if err != nil {
		t.Fatalf("Evaluate: %v", err)
	}
	if !rep.WithinTolerance || !rep.UniformPublic || !rep.Accepted {
		t.Errorf("WithinTolerance=%v UniformPublic=%v Accepted=%v, want all true",
			rep.WithinTolerance, rep.UniformPublic, rep.Accepted)
	}
}

// Negative secrets and zero crossing with an asymmetric weighted mask table
// {0:2, 1:1, -1:1}. All expected values below are hand-computed.
func TestNegativeAndZeroCrossing(t *testing.T) {
	p := Params{
		Modulus:   16,
		Scale:     4,
		Lo:        -1,
		Hi:        0,
		Tolerance: 1,
		Masks:     []MaskEntry{{Mask: 0, Weight: 2}, {Mask: 1, Weight: 1}, {Mask: -1, Weight: 1}},
	}
	rep, err := Evaluate(p, CenteredFloorLookup(p.Modulus, p.Scale))
	if err != nil {
		t.Fatalf("Evaluate: %v", err)
	}
	if len(rep.Values) != 2 {
		t.Fatalf("len(Values) = %d, want 2", len(rep.Values))
	}

	// x = -1: floor(-1/4) = -1.
	//   m= 0 (w2): p=15 -> centered -1 -> q=-1 -> err 0
	//   m= 1 (w1): p= 0 -> centered  0 -> q= 0 -> err +1
	//   m=-1 (w1): p=14 -> centered -2 -> q=-1 -> err 0
	neg := rep.Values[0]
	if neg.Secret != -1 {
		t.Fatalf("Values[0].Secret = %d, want -1", neg.Secret)
	}
	checkDist(t, "x=-1 public", neg.Public, map[int64]*big.Rat{
		15: big.NewRat(1, 2), 0: big.NewRat(1, 4), 14: big.NewRat(1, 4),
	})
	checkDist(t, "x=-1 error", neg.Error, map[int64]*big.Rat{
		0: big.NewRat(3, 4), 1: big.NewRat(1, 4),
	})

	// x = 0: floor(0/4) = 0.
	//   m= 0 (w2): p= 0 -> q= 0 -> err 0
	//   m= 1 (w1): p= 1 -> q= 0 -> err 0
	//   m=-1 (w1): p=15 -> centered -1 -> q=-1 -> err -1
	zero := rep.Values[1]
	checkDist(t, "x=0 public", zero.Public, map[int64]*big.Rat{
		0: big.NewRat(1, 2), 1: big.NewRat(1, 4), 15: big.NewRat(1, 4),
	})
	checkDist(t, "x=0 error", zero.Error, map[int64]*big.Rat{
		0: big.NewRat(3, 4), -1: big.NewRat(1, 4),
	})

	if !rep.WithinTolerance {
		t.Error("WithinTolerance = false, want true (max |err| = 1)")
	}
	if rep.UniformPublic || rep.Accepted {
		t.Errorf("UniformPublic=%v Accepted=%v, want false/false", rep.UniformPublic, rep.Accepted)
	}
}

// Ring wrap-around: x + m wraps past the modulus, and secrets outside the
// centered interval (-q/2, q/2] wrap in representation.
func TestWrapAround(t *testing.T) {
	// x=7, m=12: p = 19 mod 16 = 3 -> q=0, floor(7/4)=1 -> err -1.
	p := Params{
		Modulus:   16,
		Scale:     4,
		Lo:        7,
		Hi:        7,
		Tolerance: 1,
		Masks:     []MaskEntry{{Mask: 12, Weight: 1}},
	}
	rep, err := Evaluate(p, CenteredFloorLookup(p.Modulus, p.Scale))
	if err != nil {
		t.Fatalf("Evaluate: %v", err)
	}
	vr := rep.Values[0]
	checkDist(t, "x=7 public", vr.Public, map[int64]*big.Rat{3: big.NewRat(1, 1)})
	checkDist(t, "x=7 error", vr.Error, map[int64]*big.Rat{-1: big.NewRat(1, 1)})

	// Secrets at and beyond the centered boundary, mask {0}:
	//   x=8: p=8 -> centered 8 (boundary kept) -> q=2, floor(8/4)=2 -> err 0
	//   x=9: p=9 -> centered -7 -> q=-2, floor(9/4)=2 -> err -4
	p = Params{
		Modulus:   16,
		Scale:     4,
		Lo:        8,
		Hi:        9,
		Tolerance: 4,
		Masks:     []MaskEntry{{Mask: 0, Weight: 1}},
	}
	rep, err = Evaluate(p, CenteredFloorLookup(p.Modulus, p.Scale))
	if err != nil {
		t.Fatalf("Evaluate: %v", err)
	}
	checkDist(t, "x=8 error", rep.Values[0].Error, map[int64]*big.Rat{0: big.NewRat(1, 1)})
	checkDist(t, "x=9 error", rep.Values[1].Error, map[int64]*big.Rat{-4: big.NewRat(1, 1)})
	if !rep.WithinTolerance {
		t.Error("WithinTolerance = false with tolerance 4, want true")
	}

	p.Tolerance = 3
	rep, err = Evaluate(p, CenteredFloorLookup(p.Modulus, p.Scale))
	if err != nil {
		t.Fatalf("Evaluate: %v", err)
	}
	if rep.WithinTolerance || rep.Accepted {
		t.Errorf("WithinTolerance=%v Accepted=%v with tolerance 3, want false/false",
			rep.WithinTolerance, rep.Accepted)
	}
	if rep.Values[1].WithinTolerance {
		t.Error("x=9 WithinTolerance = true with tolerance 3, want false")
	}
}

// Mask entries are taken modulo q and merged: weights of congruent masks
// accumulate, and zero-weight entries are ignored.
func TestMaskTableMerging(t *testing.T) {
	p := Params{
		Modulus:   16,
		Scale:     4,
		Lo:        0,
		Hi:        0,
		Tolerance: 4,
		Masks: []MaskEntry{
			{Mask: 1, Weight: 1},
			{Mask: 17, Weight: 1},  // 17 ≡ 1 (mod 16)
			{Mask: -15, Weight: 1}, // -15 ≡ 1 (mod 16)
			{Mask: 2, Weight: 3},
			{Mask: 5, Weight: 0}, // ignored
		},
	}
	rep, err := Evaluate(p, CenteredFloorLookup(p.Modulus, p.Scale))
	if err != nil {
		t.Fatalf("Evaluate: %v", err)
	}
	// Total weight 6: residue 1 gets 3/6, residue 2 gets 3/6.
	checkDist(t, "x=0 public", rep.Values[0].Public, map[int64]*big.Rat{
		1: big.NewRat(1, 2), 2: big.NewRat(1, 2),
	})
}

// Interleaved sweep across zero on a tiny ring (q=4, s=2, masks {0,1}).
// Every value's public and error distributions are hand-computed.
func TestInterleavedZeroCrossing(t *testing.T) {
	p := Params{
		Modulus:   4,
		Scale:     2,
		Lo:        -2,
		Hi:        1,
		Tolerance: 2,
		Masks:     []MaskEntry{{Mask: 0, Weight: 1}, {Mask: 1, Weight: 1}},
	}
	rep, err := Evaluate(p, CenteredFloorLookup(p.Modulus, p.Scale))
	if err != nil {
		t.Fatalf("Evaluate: %v", err)
	}
	if len(rep.Values) != 4 {
		t.Fatalf("len(Values) = %d, want 4", len(rep.Values))
	}
	half := big.NewRat(1, 2)
	one := big.NewRat(1, 1)

	// x=-2: floor(-2/2)=-1.
	//   m=0: p=2 -> centered 2 -> q=1 -> err +2
	//   m=1: p=3 -> centered -1 -> q=-1 -> err 0
	checkDist(t, "x=-2 public", rep.Values[0].Public, map[int64]*big.Rat{2: half, 3: half})
	checkDist(t, "x=-2 error", rep.Values[0].Error, map[int64]*big.Rat{2: half, 0: half})

	// x=-1: floor(-1/2)=-1.
	//   m=0: p=3 -> centered -1 -> q=-1 -> err 0
	//   m=1: p=0 -> q=0 -> err +1
	checkDist(t, "x=-1 public", rep.Values[1].Public, map[int64]*big.Rat{3: half, 0: half})
	checkDist(t, "x=-1 error", rep.Values[1].Error, map[int64]*big.Rat{0: half, 1: half})

	// x=0: floor(0/2)=0.
	//   m=0: p=0 -> q=0 -> err 0
	//   m=1: p=1 -> q=0 -> err 0
	checkDist(t, "x=0 public", rep.Values[2].Public, map[int64]*big.Rat{0: half, 1: half})
	checkDist(t, "x=0 error", rep.Values[2].Error, map[int64]*big.Rat{0: one})

	// x=1: floor(1/2)=0.
	//   m=0: p=1 -> q=0 -> err 0
	//   m=1: p=2 -> centered 2 -> q=1 -> err +1
	checkDist(t, "x=1 public", rep.Values[3].Public, map[int64]*big.Rat{1: half, 2: half})
	checkDist(t, "x=1 error", rep.Values[3].Error, map[int64]*big.Rat{0: half, 1: half})

	if !rep.WithinTolerance {
		t.Error("WithinTolerance = false, want true (max |err| = 2 <= tolerance 2)")
	}
	if rep.UniformPublic || rep.Accepted {
		t.Errorf("UniformPublic=%v Accepted=%v, want false/false", rep.UniformPublic, rep.Accepted)
	}
}

// Uniformity comparison must be on exact rational probabilities, not just
// the support: on Z/2Z both secrets share the support {0,1} but swap the
// probabilities 1/3 and 2/3.
func TestUniformityComparesExactRationals(t *testing.T) {
	p := Params{
		Modulus:   2,
		Scale:     1,
		Lo:        0,
		Hi:        1,
		Tolerance: 1,
		Masks:     []MaskEntry{{Mask: 0, Weight: 1}, {Mask: 1, Weight: 2}},
	}
	rep, err := Evaluate(p, CenteredFloorLookup(p.Modulus, p.Scale))
	if err != nil {
		t.Fatalf("Evaluate: %v", err)
	}
	checkDist(t, "x=0 public", rep.Values[0].Public, map[int64]*big.Rat{
		0: big.NewRat(1, 3), 1: big.NewRat(2, 3),
	})
	checkDist(t, "x=1 public", rep.Values[1].Public, map[int64]*big.Rat{
		0: big.NewRat(2, 3), 1: big.NewRat(1, 3),
	})
	if rep.UniformPublic {
		t.Error("UniformPublic = true, want false (same support, different probabilities)")
	}
}

// A caller-supplied table lookup rule is honored verbatim.
func TestCustomLookupRule(t *testing.T) {
	p := Params{
		Modulus:   8,
		Scale:     2,
		Lo:        0,
		Hi:        0,
		Tolerance: 10,
		Masks:     []MaskEntry{{Mask: 0, Weight: 1}, {Mask: 1, Weight: 1}},
	}
	table := map[int64]int64{0: 5, 1: -3}
	rule := func(residue int64) int64 { return table[residue] }
	rep, err := Evaluate(p, rule)
	if err != nil {
		t.Fatalf("Evaluate: %v", err)
	}
	// floor(0/2) = 0, so errors equal the table outputs.
	checkDist(t, "x=0 error", rep.Values[0].Error, map[int64]*big.Rat{
		5: big.NewRat(1, 2), -3: big.NewRat(1, 2),
	})
	if rep.Values[0].MaxAbsErr != 5 {
		t.Errorf("MaxAbsErr = %d, want 5", rep.Values[0].MaxAbsErr)
	}
}

func TestValidationErrors(t *testing.T) {
	good := Params{
		Modulus:   4,
		Scale:     2,
		Lo:        0,
		Hi:        1,
		Tolerance: 0,
		Masks:     []MaskEntry{{Mask: 0, Weight: 1}},
	}
	cases := []struct {
		name   string
		mutate func(*Params)
		want   string
	}{
		{"odd modulus", func(p *Params) { p.Modulus = 5 }, "modulus"},
		{"modulus too small", func(p *Params) { p.Modulus = 1 }, "modulus"},
		{"zero scale", func(p *Params) { p.Scale = 0 }, "scale"},
		{"empty interval", func(p *Params) { p.Lo, p.Hi = 2, 1 }, "interval"},
		{"negative tolerance", func(p *Params) { p.Tolerance = -1 }, "tolerance"},
		{"no masks", func(p *Params) { p.Masks = nil }, "mask"},
		{"negative weight", func(p *Params) { p.Masks = []MaskEntry{{Mask: 0, Weight: -1}} }, "negative weight"},
		{"zero total weight", func(p *Params) { p.Masks = []MaskEntry{{Mask: 0, Weight: 0}} }, "zero"},
		{"interval too large", func(p *Params) { p.Lo, p.Hi = 0, MaxSecrets }, "too large"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			p := good
			tc.mutate(&p)
			_, err := Evaluate(p, CenteredFloorLookup(p.Modulus, p.Scale))
			if err == nil {
				t.Fatalf("Evaluate succeeded, want error containing %q", tc.want)
			}
			if !strings.Contains(err.Error(), tc.want) {
				t.Fatalf("error %q does not contain %q", err.Error(), tc.want)
			}
		})
	}

	if _, err := Evaluate(good, nil); err == nil {
		t.Error("Evaluate with nil rule succeeded, want error")
	}
	if _, err := Evaluate(good, CenteredFloorLookup(good.Modulus, good.Scale)); err != nil {
		t.Errorf("Evaluate with valid params failed: %v", err)
	}
}

// FloorDiv and CenteredResidue are exported building blocks for custom
// lookup rules; pin their edge behavior.
func TestArithmeticHelpers(t *testing.T) {
	floorCases := []struct{ a, b, want int64 }{
		{7, 4, 1}, {8, 4, 2}, {0, 4, 0},
		{-1, 4, -1}, {-4, 4, -1}, {-5, 4, -2}, {1, 1, 1},
	}
	for _, c := range floorCases {
		if got := FloorDiv(c.a, c.b); got != c.want {
			t.Errorf("FloorDiv(%d, %d) = %d, want %d", c.a, c.b, got, c.want)
		}
	}
	centeredCases := []struct{ v, m, want int64 }{
		{0, 16, 0}, {8, 16, 8}, {9, 16, -7}, {15, 16, -1},
		{-1, 16, -1}, {-8, 16, 8}, {16, 16, 0}, {31, 16, -1},
	}
	for _, c := range centeredCases {
		if got := CenteredResidue(c.v, c.m); got != c.want {
			t.Errorf("CenteredResidue(%d, %d) = %d, want %d", c.v, c.m, got, c.want)
		}
	}
}
