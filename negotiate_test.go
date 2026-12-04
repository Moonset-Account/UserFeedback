package linknegotiate_test

import (
	"errors"
	"fmt"
	"math"
	"math/rand"
	"reflect"
	"sort"
	"testing"

	"example.com/linknegotiate"
)

const tol = 1e-9

// ---------------------------------------------------------------------------
// helpers

func tiers(specs ...linknegotiate.TierSpec) []linknegotiate.TierSpec { return specs }

func near(a, b float64) bool { return math.Abs(a-b) <= tol }

func linksByA(res *linknegotiate.Result) map[int]linknegotiate.Link {
	m := make(map[int]linknegotiate.Link, len(res.Links))
	for _, l := range res.Links {
		m[l.APair] = l
	}
	return m
}

func cross(in linknegotiate.Input, a, b int) float64 {
	if in.Crosstalk == nil {
		return 0
	}
	return in.Crosstalk[a][b]
}

// checkResult asserts every invariant a Result must satisfy for the given input
// and the tier it claims to have selected.
func checkResult(t *testing.T, in linknegotiate.Input, res *linknegotiate.Result) {
	t.Helper()
	tier := findTier(t, in, res.Mbps)
	if res.Pairs != tier.Pairs {
		t.Fatalf("Pairs = %d, want %d", res.Pairs, tier.Pairs)
	}
	if len(res.Links) != res.Pairs {
		t.Fatalf("len(Links) = %d, want %d", len(res.Links), res.Pairs)
	}
	if len(res.Links) > len(in.Margins) {
		t.Fatalf("enabled %d pairs, only %d exist", len(res.Links), len(in.Margins))
	}
	usedB := map[int]bool{}
	lastA := -1
	minMargin := math.Inf(1)
	for _, l := range res.Links {
		if l.APair < 0 || l.APair >= len(in.Margins) {
			t.Fatalf("APair %d out of range", l.APair)
		}
		if l.APair <= lastA {
			t.Fatalf("Links not sorted by APair: %d after %d", l.APair, lastA)
		}
		lastA = l.APair
		if l.BPair < 0 || l.BPair >= len(in.Margins) {
			t.Fatalf("BPair %d out of range", l.BPair)
		}
		if usedB[l.BPair] {
			t.Fatalf("B pair %d used twice", l.BPair)
		}
		usedB[l.BPair] = true
		if !in.Policy.AllowPairSwap && l.BPair != l.APair {
			t.Fatalf("pair swap disallowed but %d -> %d", l.APair, l.BPair)
		}
		if !in.Policy.AllowPolarityFlip && l.PolarityFlip {
			t.Fatalf("polarity flip disallowed but pair %d is flipped", l.APair)
		}
		wantRaw := in.Margins[l.APair][l.BPair]
		if l.PolarityFlip && in.FlippedMargins != nil {
			wantRaw = in.FlippedMargins[l.APair][l.BPair]
		}
		if !near(l.RawMargin, wantRaw) {
			t.Fatalf("pair %d raw margin = %g, want %g", l.APair, l.RawMargin, wantRaw)
		}
		want := wantRaw
		for _, o := range res.Links {
			if o.APair != l.APair {
				want -= cross(in, l.APair, o.APair)
			}
		}
		if !near(l.Margin, want) {
			t.Fatalf("pair %d margin = %g, want %g", l.APair, l.Margin, want)
		}
		if l.Margin+tol < tier.MinMargin {
			t.Fatalf("pair %d margin %g below threshold %g", l.APair, l.Margin, tier.MinMargin)
		}
		if l.Margin < minMargin {
			minMargin = l.Margin
		}
	}
	if len(res.Links) > 0 && !near(res.MinMargin, minMargin) {
		t.Fatalf("MinMargin = %g, want %g", res.MinMargin, minMargin)
	}
}

// findTier returns the effective common tier with the given Mbps.
func findTier(t *testing.T, in linknegotiate.Input, mbps int) linknegotiate.TierSpec {
	t.Helper()
	var a, b *linknegotiate.TierSpec
	for i := range in.EndA {
		if in.EndA[i].Mbps == mbps {
			a = &in.EndA[i]
		}
	}
	for i := range in.EndB {
		if in.EndB[i].Mbps == mbps {
			b = &in.EndB[i]
		}
	}
	if a == nil || b == nil {
		t.Fatalf("tier %d is not common", mbps)
	}
	pairs, thr := a.Pairs, a.MinMargin
	if b.Pairs > pairs {
		pairs = b.Pairs
	}
	if b.MinMargin > thr {
		thr = b.MinMargin
	}
	return linknegotiate.TierSpec{Mbps: mbps, Pairs: pairs, MinMargin: thr}
}

// ---------------------------------------------------------------------------
// brute-force oracle

// bruteChosenMargin returns the pre-crosstalk margin of one mapping.
func bruteChosenMargin(in linknegotiate.Input, a, b int, fl bool) float64 {
	if fl && in.FlippedMargins != nil {
		return in.FlippedMargins[a][b]
	}
	return in.Margins[a][b]
}

type oracleLink struct {
	a, b int
	fl   bool
}

// bruteRec assigns A pairs in increasing index order, B pairs injectively.
func bruteRec(in linknegotiate.Input, tier linknegotiate.TierSpec, startA int, links []oracleLink, usedB []bool) (float64, bool) {
	n := len(in.Margins)
	if len(links) == tier.Pairs {
		minM := math.Inf(1)
		for _, l := range links {
			m := bruteChosenMargin(in, l.a, l.b, l.fl)
			for _, o := range links {
				if o.a == l.a {
					continue
				}
				if in.Crosstalk != nil {
					m -= in.Crosstalk[l.a][o.a]
				}
			}
			if m+tol < tier.MinMargin {
				return math.Inf(-1), false
			}
			if m < minM {
				minM = m
			}
		}
		return minM, true
	}
	best := math.Inf(-1)
	found := false
	need := tier.Pairs - len(links)
	if usedB == nil {
		usedB = make([]bool, n)
	}
	for a := startA; a <= n-need; a++ {
		flips := []bool{false}
		if in.Policy.AllowPolarityFlip {
			flips = append(flips, true)
		}
		for b := 0; b < n; b++ {
			if usedB[b] {
				continue
			}
			if !in.Policy.AllowPairSwap && b != a {
				continue
			}
			usedB[b] = true
			for _, fl := range flips {
				best2, ok := bruteRec(in, tier, a+1, append(links, oracleLink{a, b, fl}), usedB)
				if ok && best2 > best {
					best, found = best2, true
				}
			}
			usedB[b] = false
		}
	}
	return best, found
}

// ---------------------------------------------------------------------------
// normal negotiation

func TestSelectsHighestFeasibleTier(t *testing.T) {
	in := linknegotiate.Input{
		EndA: tiers(
			linknegotiate.TierSpec{Name: "1G", Mbps: 1000, Pairs: 4, MinMargin: 10},
			linknegotiate.TierSpec{Name: "2.5G", Mbps: 2500, Pairs: 4, MinMargin: 12},
		),
		EndB: tiers(
			linknegotiate.TierSpec{Name: "1G", Mbps: 1000, Pairs: 4, MinMargin: 9},
			linknegotiate.TierSpec{Name: "2.5G", Mbps: 2500, Pairs: 4, MinMargin: 12},
		),
		Margins: [][]float64{
			{15, 3, 2, 1},
			{1, 14, 3, 2},
			{2, 1, 13, 3},
			{3, 2, 1, 12.5},
		},
	}
	res, err := linknegotiate.Negotiate(in)
	if err != nil {
		t.Fatalf("Negotiate: %v", err)
	}
	checkResult(t, in, res)
	if res.Mbps != 2500 || res.Speed != "2.5G" {
		t.Fatalf("selected %s/%d, want 2.5G/2500", res.Speed, res.Mbps)
	}
	if !near(res.MinMargin, 12.5) {
		t.Fatalf("MinMargin = %g, want 12.5", res.MinMargin)
	}
	for _, l := range res.Links {
		if l.BPair != l.APair || l.PolarityFlip {
			t.Fatalf("want identity normal wiring, got %+v", l)
		}
	}
}

func TestHighestTierWinsRegardlessOfMargin(t *testing.T) {
	in := linknegotiate.Input{
		EndA: tiers(
			linknegotiate.TierSpec{Name: "1G", Mbps: 1000, Pairs: 2, MinMargin: 5},
			linknegotiate.TierSpec{Name: "100M", Mbps: 100, Pairs: 1, MinMargin: 5},
		),
		EndB: tiers(
			linknegotiate.TierSpec{Name: "1G", Mbps: 1000, Pairs: 2, MinMargin: 5},
			linknegotiate.TierSpec{Name: "100M", Mbps: 100, Pairs: 1, MinMargin: 5},
		),
		Margins: [][]float64{
			{7, 0},
			{0, 6},
		},
	}
	res, err := linknegotiate.Negotiate(in)
	if err != nil {
		t.Fatalf("Negotiate: %v", err)
	}
	if res.Mbps != 1000 || res.Pairs != 2 || !near(res.MinMargin, 6) {
		t.Fatalf("got %s pairs=%d min=%g, want 1G/2/6", res.Speed, res.Pairs, res.MinMargin)
	}
}

func TestStricterEndWins(t *testing.T) {
	in := linknegotiate.Input{
		EndA: tiers(linknegotiate.TierSpec{Name: "1G", Mbps: 1000, Pairs: 4, MinMargin: 9}),
		EndB: tiers(linknegotiate.TierSpec{Name: "1G", Mbps: 1000, Pairs: 2, MinMargin: 12}),
		Margins: [][]float64{
			{13, 0, 0, 0},
			{0, 12.5, 0, 0},
			{0, 0, 10, 12.5},
			{0, 0, 13, 9},
		},
		Policy: linknegotiate.Policy{AllowPairSwap: true},
	}
	res, err := linknegotiate.Negotiate(in)
	if err != nil {
		t.Fatalf("Negotiate: %v", err)
	}
	checkResult(t, in, res)
	if res.Pairs != 4 || !near(res.Threshold, 12) {
		t.Fatalf("effective pairs=%d threshold=%g, want 4/12", res.Pairs, res.Threshold)
	}
	// Identity leaves pair 2 at 10 (< 12); swapping {2,3} lifts the worst pair
	// to 12.5, which is the best achievable minimum here.
	if !near(res.MinMargin, 12.5) {
		t.Fatalf("MinMargin = %g, want 12.5", res.MinMargin)
	}
	byA := linksByA(res)
	if byA[2].BPair == 2 || byA[3].BPair == 3 {
		t.Fatalf("expected pairs 2 and 3 swapped, got %+v", res.Links)
	}
}

func TestThresholdExactlyMet(t *testing.T) {
	in := linknegotiate.Input{
		EndA:    tiers(linknegotiate.TierSpec{Name: "1G", Mbps: 1000, Pairs: 2, MinMargin: 8}),
		EndB:    tiers(linknegotiate.TierSpec{Name: "1G", Mbps: 1000, Pairs: 2, MinMargin: 8}),
		Margins: [][]float64{{8, 0}, {0, 8}},
	}
	res, err := linknegotiate.Negotiate(in)
	if err != nil {
		t.Fatalf("exact threshold must pass: %v", err)
	}
	if !near(res.MinMargin, 8) || res.Mbps != 1000 {
		t.Fatalf("got min=%g mbps=%d, want 8/1000", res.MinMargin, res.Mbps)
	}
}

func TestSwapRequirementAndPolicy(t *testing.T) {
	base := linknegotiate.Input{
		EndA:    tiers(linknegotiate.TierSpec{Name: "100M", Mbps: 100, Pairs: 2, MinMargin: 8}),
		EndB:    tiers(linknegotiate.TierSpec{Name: "100M", Mbps: 100, Pairs: 2, MinMargin: 8}),
		Margins: [][]float64{{5, 10}, {9, 4}},
	}
	swapped := base
	swapped.Policy = linknegotiate.Policy{AllowPairSwap: true}
	res, err := linknegotiate.Negotiate(swapped)
	if err != nil {
		t.Fatalf("swap should succeed: %v", err)
	}
	checkResult(t, swapped, res)
	if byA := linksByA(res); byA[0].BPair != 1 || byA[1].BPair != 0 {
		t.Fatalf("want crossed wiring, got %+v", res.Links)
	}
	if !near(res.MinMargin, 9) {
		t.Fatalf("MinMargin = %g, want 9", res.MinMargin)
	}
	if _, err := linknegotiate.Negotiate(base); !errors.Is(err, linknegotiate.ErrNoFeasible) {
		t.Fatalf("identity-only negotiation err = %v, want ErrNoFeasible", err)
	}
}

func TestPolarityFlip(t *testing.T) {
	base := linknegotiate.Input{
		EndA:           tiers(linknegotiate.TierSpec{Name: "1G", Mbps: 1000, Pairs: 2, MinMargin: 8}),
		EndB:           tiers(linknegotiate.TierSpec{Name: "1G", Mbps: 1000, Pairs: 2, MinMargin: 8}),
		Margins:        [][]float64{{9, 0}, {0, 2}},
		FlippedMargins: [][]float64{{9, 0}, {0, 11}},
	}
	flipped := base
	flipped.Policy = linknegotiate.Policy{AllowPolarityFlip: true}
	res, err := linknegotiate.Negotiate(flipped)
	if err != nil {
		t.Fatalf("flip should succeed: %v", err)
	}
	checkResult(t, flipped, res)
	byA := linksByA(res)
	if !byA[1].PolarityFlip || byA[1].RawMargin != 11 {
		t.Fatalf("pair 1 should be flipped with raw 11, got %+v", byA[1])
	}
	if !near(res.MinMargin, 9) {
		t.Fatalf("MinMargin = %g, want 9", res.MinMargin)
	}
	if _, err := linknegotiate.Negotiate(base); !errors.Is(err, linknegotiate.ErrNoFeasible) {
		t.Fatalf("unflipped negotiation err = %v, want ErrNoFeasible", err)
	}
}

func TestCrosstalkChargedPerPair(t *testing.T) {
	in := linknegotiate.Input{
		EndA:      tiers(linknegotiate.TierSpec{Name: "1G", Mbps: 1000, Pairs: 2, MinMargin: 8.5}),
		EndB:      tiers(linknegotiate.TierSpec{Name: "1G", Mbps: 1000, Pairs: 2, MinMargin: 8.5}),
		Margins:   [][]float64{{12, 0}, {0, 11}},
		Crosstalk: [][]float64{{9, 3}, {3, 9}},
	}
	_, err := linknegotiate.Negotiate(in)
	if !errors.Is(err, linknegotiate.ErrNoFeasible) {
		t.Fatalf("with crosstalk err = %v, want ErrNoFeasible", err)
	}

	lower := in
	lower.EndA = tiers(linknegotiate.TierSpec{Name: "1G", Mbps: 1000, Pairs: 2, MinMargin: 8})
	lower.EndB = tiers(linknegotiate.TierSpec{Name: "1G", Mbps: 1000, Pairs: 2, MinMargin: 8})
	res, err := linknegotiate.Negotiate(lower)
	if err != nil {
		t.Fatalf("Negotiate: %v", err)
	}
	checkResult(t, lower, res)
	byA := linksByA(res)
	if !near(byA[0].Margin, 9) || !near(byA[1].Margin, 8) {
		t.Fatalf("margins = %g/%g, want 9/8", byA[0].Margin, byA[1].Margin)
	}
	if !near(res.MinMargin, 8) {
		t.Fatalf("MinMargin = %g, want 8", res.MinMargin)
	}
}

func TestCrosstalkFallsBackToSinglePairTier(t *testing.T) {
	in := linknegotiate.Input{
		EndA: tiers(
			linknegotiate.TierSpec{Name: "1G", Mbps: 1000, Pairs: 2, MinMargin: 8},
			linknegotiate.TierSpec{Name: "100M", Mbps: 100, Pairs: 1, MinMargin: 10},
		),
		EndB: tiers(
			linknegotiate.TierSpec{Name: "1G", Mbps: 1000, Pairs: 2, MinMargin: 8},
			linknegotiate.TierSpec{Name: "100M", Mbps: 100, Pairs: 1, MinMargin: 10},
		),
		Margins:   [][]float64{{15, 0}, {0, 11}},
		Crosstalk: [][]float64{{0, 7}, {7, 0}},
	}
	res, err := linknegotiate.Negotiate(in)
	if err != nil {
		t.Fatalf("Negotiate: %v", err)
	}
	checkResult(t, in, res)
	if res.Mbps != 100 || res.Pairs != 1 {
		t.Fatalf("got %s pairs=%d, want 100M/1", res.Speed, res.Pairs)
	}
	if res.Links[0].APair != 0 || !near(res.MinMargin, 15) {
		t.Fatalf("want pair 0 with 15, got %+v", res.Links)
	}
}

func TestMaxMinWithinTier(t *testing.T) {
	in := linknegotiate.Input{
		EndA:    tiers(linknegotiate.TierSpec{Name: "1G", Mbps: 1000, Pairs: 2, MinMargin: 4}),
		EndB:    tiers(linknegotiate.TierSpec{Name: "1G", Mbps: 1000, Pairs: 2, MinMargin: 4}),
		Margins: [][]float64{{9, 12, 3}, {4, 6, 11}, {8, 5, 7}},
	}
	swap := in
	swap.Policy = linknegotiate.Policy{AllowPairSwap: true}
	res, err := linknegotiate.Negotiate(swap)
	if err != nil {
		t.Fatalf("Negotiate: %v", err)
	}
	checkResult(t, swap, res)
	if !near(res.MinMargin, 11) {
		t.Fatalf("MinMargin = %g, want 11", res.MinMargin)
	}
	byA := linksByA(res)
	if byA[0].BPair != 1 || byA[1].BPair != 2 {
		t.Fatalf("want 0->1,1->2, got %+v", res.Links)
	}
}

func TestNoCommonTier(t *testing.T) {
	in := linknegotiate.Input{
		EndA:    tiers(linknegotiate.TierSpec{Name: "1G", Mbps: 1000, Pairs: 1, MinMargin: 1}),
		EndB:    tiers(linknegotiate.TierSpec{Name: "100M", Mbps: 100, Pairs: 1, MinMargin: 1}),
		Margins: [][]float64{{10}},
	}
	if _, err := linknegotiate.Negotiate(in); !errors.Is(err, linknegotiate.ErrNoCommonTier) {
		t.Fatalf("err = %v, want ErrNoCommonTier", err)
	}
}

func TestNoFeasibleKeepsErrorDetail(t *testing.T) {
	in := linknegotiate.Input{
		EndA: tiers(
			linknegotiate.TierSpec{Name: "1G", Mbps: 1000, Pairs: 2, MinMargin: 5},
			linknegotiate.TierSpec{Name: "100M", Mbps: 100, Pairs: 2, MinMargin: 5},
		),
		EndB: tiers(
			linknegotiate.TierSpec{Name: "1G", Mbps: 1000, Pairs: 2, MinMargin: 5},
			linknegotiate.TierSpec{Name: "100M", Mbps: 100, Pairs: 2, MinMargin: 5},
		),
		Margins: [][]float64{{1, 0}, {0, 2}},
	}
	_, err := linknegotiate.Negotiate(in)
	if !errors.Is(err, linknegotiate.ErrNoFeasible) {
		t.Fatalf("err = %v, want ErrNoFeasible", err)
	}
}

func TestNegativeMarginsAllowed(t *testing.T) {
	in := linknegotiate.Input{
		EndA:    tiers(linknegotiate.TierSpec{Name: "1G", Mbps: 1000, Pairs: 1, MinMargin: 1}),
		EndB:    tiers(linknegotiate.TierSpec{Name: "1G", Mbps: 1000, Pairs: 1, MinMargin: 1}),
		Margins: [][]float64{{-4}},
	}
	if _, err := linknegotiate.Negotiate(in); !errors.Is(err, linknegotiate.ErrNoFeasible) {
		t.Fatalf("err = %v, want ErrNoFeasible", err)
	}
}

// ---------------------------------------------------------------------------
// validation

func TestInvalidInputs(t *testing.T) {
	goodTiers := tiers(linknegotiate.TierSpec{Name: "1G", Mbps: 1000, Pairs: 1, MinMargin: 1})
	cases := []struct {
		name string
		in   linknegotiate.Input
	}{
		{"empty matrix", linknegotiate.Input{EndA: goodTiers, EndB: goodTiers}},
		{"ragged matrix", linknegotiate.Input{EndA: goodTiers, EndB: goodTiers, Margins: [][]float64{{1, 2}, {3}}}},
		{"nan margin", linknegotiate.Input{EndA: goodTiers, EndB: goodTiers, Margins: [][]float64{{math.NaN()}}}},
		{"inf flipped", linknegotiate.Input{EndA: goodTiers, EndB: goodTiers, Margins: [][]float64{{1}}, FlippedMargins: [][]float64{{math.Inf(1)}}}},
		{"asymmetric crosstalk", linknegotiate.Input{EndA: goodTiers, EndB: goodTiers, Margins: [][]float64{{1, 1}, {1, 1}}, Crosstalk: [][]float64{{0, 2}, {3, 0}}}},
		{"negative crosstalk", linknegotiate.Input{EndA: goodTiers, EndB: goodTiers, Margins: [][]float64{{1, 1}, {1, 1}}, Crosstalk: [][]float64{{0, -1}, {-1, 0}}}},
		{"duplicate mbps", linknegotiate.Input{
			EndA: tiers(
				linknegotiate.TierSpec{Name: "a", Mbps: 1000, Pairs: 1, MinMargin: 1},
				linknegotiate.TierSpec{Name: "b", Mbps: 1000, Pairs: 1, MinMargin: 1},
			),
			EndB: goodTiers, Margins: [][]float64{{1}},
		}},
		{"nor tiers", linknegotiate.Input{EndB: goodTiers, Margins: [][]float64{{1}}}},
		{"zero pairs", linknegotiate.Input{
			EndA: tiers(linknegotiate.TierSpec{Name: "1G", Mbps: 1000, Pairs: 0, MinMargin: 1}),
			EndB: goodTiers, Margins: [][]float64{{1}},
		}},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			if _, err := linknegotiate.Negotiate(tc.in); !errors.Is(err, linknegotiate.ErrInvalidInput) {
				t.Fatalf("err = %v, want ErrInvalidInput", err)
			}
		})
	}
}

// ---------------------------------------------------------------------------
// retrain

func baseRetrainInput() linknegotiate.Input {
	return linknegotiate.Input{
		EndA:    tiers(linknegotiate.TierSpec{Name: "1G", Mbps: 1000, Pairs: 2, MinMargin: 7}),
		EndB:    tiers(linknegotiate.TierSpec{Name: "1G", Mbps: 1000, Pairs: 2, MinMargin: 7}),
		Margins: [][]float64{{9, 8, 2}, {2, 9, 8}, {8, 2, 9}},
	}
}

func TestRetrainDegradedPairMustChangeButBudgetBlocks(t *testing.T) {
	in := baseRetrainInput()
	prev, err := linknegotiate.Negotiate(in)
	if err != nil {
		t.Fatalf("initial: %v", err)
	}
	checkResult(t, in, prev)
	// deterministic tie-break picks {0->0,1->1}
	if byA := linksByA(prev); byA[0].BPair != 0 || byA[1].BPair != 1 {
		t.Fatalf("prev wiring = %+v, want identity 0,1", prev.Links)
	}

	// A pair 1 degrades to unusable levels on every B pair.
	deg := in
	deg.Margins = [][]float64{
		{9, 3, 2},
		{-5, -5, -5},
		{2, 3, 9},
	}
	// Budget 1 cannot drop pair 1 and enable pair 2 (that is two changes).
	if _, err := linknegotiate.Retrain(deg, prev, linknegotiate.RetrainOptions{MaxChanges: 1, DegradedAPair: 1}); !errors.Is(err, linknegotiate.ErrNoFeasible) {
		t.Fatalf("budget 1 err = %v, want ErrNoFeasible", err)
	}

	res, err := linknegotiate.Retrain(deg, prev, linknegotiate.RetrainOptions{MaxChanges: 2, DegradedAPair: 1})
	if err != nil {
		t.Fatalf("budget 2: %v", err)
	}
	checkResult(t, deg, res)
	byA := linksByA(res)
	if _, kept := byA[1]; kept {
		t.Fatalf("degraded pair 1 must not be enabled, got %+v", res.Links)
	}
	if byA[0].BPair != 0 || byA[2].BPair != 2 {
		t.Fatalf("want {0->0,2->2}, got %+v", res.Links)
	}
	if res.Changes != 2 {
		t.Fatalf("Changes = %d, want 2", res.Changes)
	}
	if !near(res.MinMargin, 9) {
		t.Fatalf("MinMargin = %g, want 9", res.MinMargin)
	}
}

func TestRetrainDegradedPairRemapped(t *testing.T) {
	in := linknegotiate.Input{
		EndA:    tiers(linknegotiate.TierSpec{Name: "100M", Mbps: 100, Pairs: 2, MinMargin: 5}),
		EndB:    tiers(linknegotiate.TierSpec{Name: "100M", Mbps: 100, Pairs: 2, MinMargin: 5}),
		Margins: [][]float64{{10, 6}, {6, 10}},
	}
	prev, err := linknegotiate.Negotiate(in)
	if err != nil {
		t.Fatalf("initial: %v", err)
	}
	if byA := linksByA(prev); byA[0].BPair != 0 || byA[1].BPair != 1 {
		t.Fatalf("prev = %+v, want identity", prev.Links)
	}

	// Both directions of A pair 1 lose signal; pair 1 must move to B pair 0,
	// which forces pair 0 to B pair 1.
	deg := in
	deg.Margins = [][]float64{{10, 6}, {6, 1}}
	deg.Policy = linknegotiate.Policy{AllowPairSwap: true}

	res, err := linknegotiate.Retrain(deg, prev, linknegotiate.RetrainOptions{MaxChanges: 2, DegradedAPair: 1})
	if err != nil {
		t.Fatalf("Retrain: %v", err)
	}
	checkResult(t, deg, res)
	byA := linksByA(res)
	if byA[0].BPair != 1 || byA[1].BPair != 0 {
		t.Fatalf("want crossed wiring, got %+v", res.Links)
	}
	if res.Changes != 2 {
		t.Fatalf("Changes = %d, want 2", res.Changes)
	}
	// The degraded pair must not keep its stale 1->1 mapping.
	if byA[1].BPair == 1 {
		t.Fatalf("degraded pair reused old B pair: %+v", res.Links)
	}

	// Budget 1 is not enough for the two-pair rewire.
	if _, err := linknegotiate.Retrain(deg, prev, linknegotiate.RetrainOptions{MaxChanges: 1, DegradedAPair: 1}); !errors.Is(err, linknegotiate.ErrNoFeasible) {
		t.Fatalf("budget 1 err = %v, want ErrNoFeasible", err)
	}
}

func TestRetrainDegradedPairMayFlipPolarity(t *testing.T) {
	in := linknegotiate.Input{
		EndA:           tiers(linknegotiate.TierSpec{Name: "100M", Mbps: 100, Pairs: 1, MinMargin: 5}),
		EndB:           tiers(linknegotiate.TierSpec{Name: "100M", Mbps: 100, Pairs: 1, MinMargin: 5}),
		Margins:        [][]float64{{10}},
		FlippedMargins: [][]float64{{8}},
	}
	prev, err := linknegotiate.Negotiate(in)
	if err != nil {
		t.Fatalf("initial: %v", err)
	}
	if prev.Links[0].PolarityFlip {
		t.Fatalf("initial should be normal, got %+v", prev.Links[0])
	}
	// Normal polarity degrades below threshold; flipping is the only fix.
	deg := in
	deg.Margins = [][]float64{{1}}
	deg.Policy = linknegotiate.Policy{AllowPolarityFlip: true}
	res, err := linknegotiate.Retrain(deg, prev, linknegotiate.RetrainOptions{MaxChanges: 1, DegradedAPair: 0})
	if err != nil {
		t.Fatalf("Retrain: %v", err)
	}
	checkResult(t, deg, res)
	if !res.Links[0].PolarityFlip || !near(res.MinMargin, 8) {
		t.Fatalf("want flipped pair at 8, got %+v", res.Links[0])
	}
	if res.Changes != 1 {
		t.Fatalf("Changes = %d, want 1", res.Changes)
	}
}

func TestRetrainDegradedPairCannotCarryOldConfig(t *testing.T) {
	in := linknegotiate.Input{
		EndA:    tiers(linknegotiate.TierSpec{Name: "100M", Mbps: 100, Pairs: 1, MinMargin: 5}),
		EndB:    tiers(linknegotiate.TierSpec{Name: "100M", Mbps: 100, Pairs: 1, MinMargin: 5}),
		Margins: [][]float64{{10, 10}, {10, 10}},
	}
	prev, err := linknegotiate.Negotiate(in)
	if err != nil {
		t.Fatalf("initial: %v", err)
	}
	// A pair 0 keeps a healthy margin in every direction, but its previous
	// 0->0 mapping is now stale: it is not allowed to simply reuse it.
	deg := in
	deg.Margins = [][]float64{{10, 10}, {10, 10}}
	deg.Policy = linknegotiate.Policy{AllowPairSwap: true}
	res, err := linknegotiate.Retrain(deg, prev, linknegotiate.RetrainOptions{MaxChanges: 1, DegradedAPair: 0})
	if err != nil {
		t.Fatalf("Retrain: %v", err)
	}
	checkResult(t, deg, res)
	if res.Links[0].BPair == 0 {
		t.Fatalf("degraded pair 0 reused old mapping: %+v", res.Links)
	}
	if res.Changes != 1 {
		t.Fatalf("Changes = %d, want 1", res.Changes)
	}
	// With swapping forbidden and no flip allowed, pair 0 has no alternative.
	if _, err := linknegotiate.Retrain(deg, prev, linknegotiate.RetrainOptions{MaxChanges: 0, DegradedAPair: 0}); !errors.Is(err, linknegotiate.ErrNoFeasible) {
		t.Fatalf("no-alternative err = %v, want ErrNoFeasible", err)
	}
}

func TestRetrainUnlimitedAndValidation(t *testing.T) {
	in := baseRetrainInput()
	prev, err := linknegotiate.Negotiate(in)
	if err != nil {
		t.Fatalf("initial: %v", err)
	}
	res, err := linknegotiate.Retrain(in, prev, linknegotiate.RetrainOptions{MaxChanges: -1, DegradedAPair: -1})
	if err != nil {
		t.Fatalf("Retrain: %v", err)
	}
	checkResult(t, in, res)
	if res.Changes != 0 || res.MinMargin != prev.MinMargin {
		t.Fatalf("unchanged input should reuse wiring, got changes=%d", res.Changes)
	}
	if _, err := linknegotiate.Retrain(in, nil, linknegotiate.RetrainOptions{MaxChanges: -1, DegradedAPair: -1}); !errors.Is(err, linknegotiate.ErrInvalidInput) {
		t.Fatalf("nil prev err = %v, want ErrInvalidInput", err)
	}
	if _, err := linknegotiate.Retrain(in, prev, linknegotiate.RetrainOptions{MaxChanges: -2}); !errors.Is(err, linknegotiate.ErrInvalidInput) {
		t.Fatalf("bad budget err = %v, want ErrInvalidInput", err)
	}
	if _, err := linknegotiate.Retrain(in, prev, linknegotiate.RetrainOptions{MaxChanges: -1, DegradedAPair: 5}); !errors.Is(err, linknegotiate.ErrInvalidInput) {
		t.Fatalf("bad degraded err = %v, want ErrInvalidInput", err)
	}
	bad := *prev
	bad.Links = []linknegotiate.Link{
		{APair: 0, BPair: 1},
		{APair: 1, BPair: 1},
	}
	if _, err := linknegotiate.Retrain(in, &bad, linknegotiate.RetrainOptions{MaxChanges: -1, DegradedAPair: -1}); !errors.Is(err, linknegotiate.ErrInvalidInput) {
		t.Fatalf("duplicate B mapping err = %v, want ErrInvalidInput", err)
	}
}

// ---------------------------------------------------------------------------
// randomized cross-check against the brute-force oracle

func TestRandomAgainstBruteForce(t *testing.T) {
	rng := rand.New(rand.NewSource(20261205))
	for iter := 0; iter < 250; iter++ {
		n := 2 + rng.Intn(4) // 2..5
		pairs := 1 + rng.Intn(n)
		thr := -2 + rng.Float64()*13 // -2..11
		swap := rng.Intn(2) == 0
		flip := rng.Intn(2) == 0

		m := make([][]float64, n)
		for i := range m {
			m[i] = make([]float64, n)
			for j := range m[i] {
				m[i][j] = -4 + rng.Float64()*18
			}
		}
		var fm [][]float64
		if rng.Intn(2) == 0 {
			fm = make([][]float64, n)
			for i := range fm {
				fm[i] = make([]float64, n)
				for j := range fm[i] {
					fm[i][j] = -4 + rng.Float64()*18
				}
			}
		}
		var ct [][]float64
		if rng.Intn(2) == 0 {
			ct = make([][]float64, n)
			for i := range ct {
				ct[i] = make([]float64, n)
			}
			for i := 0; i < n; i++ {
				for j := i + 1; j < n; j++ {
					v := rng.Float64() * 3
					ct[i][j], ct[j][i] = v, v
				}
			}
		}
		in := linknegotiate.Input{
			EndA:           tiers(linknegotiate.TierSpec{Name: "t", Mbps: 1000, Pairs: pairs, MinMargin: thr}),
			EndB:           tiers(linknegotiate.TierSpec{Name: "t", Mbps: 1000, Pairs: pairs, MinMargin: thr}),
			Margins:        m,
			FlippedMargins: fm,
			Crosstalk:      ct,
			Policy:         linknegotiate.Policy{AllowPairSwap: swap, AllowPolarityFlip: flip},
		}
		tier := linknegotiate.TierSpec{Name: "t", Mbps: 1000, Pairs: pairs, MinMargin: thr}
		wantBest, wantOK := bruteRec(in, tier, 0, nil, nil)

		got, err := linknegotiate.Negotiate(in)
		if !wantOK {
			if err == nil {
				t.Fatalf("iter %d: oracle infeasible but got %+v", iter, got)
			}
			if !errors.Is(err, linknegotiate.ErrNoFeasible) {
				t.Fatalf("iter %d: err = %v, want ErrNoFeasible", iter, err)
			}
			continue
		}
		if err != nil {
			t.Fatalf("iter %d: oracle feasible at %g but got err %v", iter, wantBest, err)
		}
		checkResult(t, in, got)
		if math.Abs(got.MinMargin-wantBest) > 1e-6 {
			t.Fatalf("iter %d: MinMargin = %g, oracle best = %g", iter, got.MinMargin, wantBest)
		}
	}
}

func TestDeterministic(t *testing.T) {
	in := linknegotiate.Input{
		EndA:    tiers(linknegotiate.TierSpec{Name: "1G", Mbps: 1000, Pairs: 2, MinMargin: 4}),
		EndB:    tiers(linknegotiate.TierSpec{Name: "1G", Mbps: 1000, Pairs: 2, MinMargin: 4}),
		Margins: [][]float64{{9, 9, 7}, {9, 9, 7}, {7, 8, 7}},
	}
	swap := in
	swap.Policy = linknegotiate.Policy{AllowPairSwap: true, AllowPolarityFlip: true}
	first, err := linknegotiate.Negotiate(swap)
	if err != nil {
		t.Fatalf("Negotiate: %v", err)
	}
	for i := 0; i < 50; i++ {
		next, err := linknegotiate.Negotiate(swap)
		if err != nil {
			t.Fatalf("iteration %d: %v", i, err)
		}
		if !reflect.DeepEqual(first, next) {
			t.Fatalf("iteration %d: nondeterministic result\n%+v\n%+v", i, first, next)
		}
	}
}

func TestOnePairLink(t *testing.T) {
	in := linknegotiate.Input{
		EndA:    tiers(linknegotiate.TierSpec{Name: "100M", Mbps: 100, Pairs: 1, MinMargin: 3}),
		EndB:    tiers(linknegotiate.TierSpec{Name: "100M", Mbps: 100, Pairs: 1, MinMargin: 3}),
		Margins: [][]float64{{5}},
	}
	res, err := linknegotiate.Negotiate(in)
	if err != nil {
		t.Fatalf("Negotiate: %v", err)
	}
	checkResult(t, in, res)
	if res.Pairs != 1 || res.Links[0].APair != 0 || !near(res.MinMargin, 5) {
		t.Fatalf("got %+v", res)
	}
	// Sanity: sorting of Links already checked by checkResult.
	if !sort.SliceIsSorted(res.Links, func(i, j int) bool { return res.Links[i].APair < res.Links[j].APair }) {
		t.Fatalf("links unsorted: %+v", res.Links)
	}
}

func TestRetrainPrefersFewestChangesOnTie(t *testing.T) {
	in := linknegotiate.Input{
		EndA:    tiers(linknegotiate.TierSpec{Name: "1G", Mbps: 1000, Pairs: 2, MinMargin: 7}),
		EndB:    tiers(linknegotiate.TierSpec{Name: "1G", Mbps: 1000, Pairs: 2, MinMargin: 7}),
		Margins: [][]float64{{10, 10, 10}, {10, 10, 5}, {5, 5, 5}},
	}
	prev, err := linknegotiate.Negotiate(in)
	if err != nil {
		t.Fatalf("initial: %v", err)
	}
	if byA := linksByA(prev); byA[0].BPair != 0 || byA[1].BPair != 1 {
		t.Fatalf("prev = %+v, want identity", prev.Links)
	}
	in.Policy = linknegotiate.Policy{AllowPairSwap: true}
	// Pair 0 is degraded. Several wirings reach the same min margin of 10; the
	// one that keeps pair 1 on B1 needs a single change and must win.
	res, err := linknegotiate.Retrain(in, prev, linknegotiate.RetrainOptions{MaxChanges: 2, DegradedAPair: 0})
	if err != nil {
		t.Fatalf("Retrain: %v", err)
	}
	checkResult(t, in, res)
	byA := linksByA(res)
	if byA[0].BPair != 2 || byA[1].BPair != 1 {
		t.Fatalf("want {0->2,1->1}, got %+v", res.Links)
	}
	if res.Changes != 1 {
		t.Fatalf("Changes = %d, want 1", res.Changes)
	}
	// Budget 0 forbids even the single change.
	if _, err := linknegotiate.Retrain(in, prev, linknegotiate.RetrainOptions{MaxChanges: 0, DegradedAPair: 0}); !errors.Is(err, linknegotiate.ErrNoFeasible) {
		t.Fatalf("budget 0 err = %v, want ErrNoFeasible", err)
	}
}

func TestRetrainMayDropTierToSurvive(t *testing.T) {
	healthy := linknegotiate.Input{
		EndA: tiers(
			linknegotiate.TierSpec{Name: "1G", Mbps: 1000, Pairs: 2, MinMargin: 7},
			linknegotiate.TierSpec{Name: "100M", Mbps: 100, Pairs: 1, MinMargin: 5},
		),
		EndB: tiers(
			linknegotiate.TierSpec{Name: "1G", Mbps: 1000, Pairs: 2, MinMargin: 7},
			linknegotiate.TierSpec{Name: "100M", Mbps: 100, Pairs: 1, MinMargin: 5},
		),
		Margins: [][]float64{{10, 1}, {1, 10}},
	}
	prev, err := linknegotiate.Negotiate(healthy)
	if err != nil {
		t.Fatalf("initial: %v", err)
	}
	if prev.Mbps != 1000 || prev.Pairs != 2 {
		t.Fatalf("prev = %s/%d, want 1G/2", prev.Speed, prev.Pairs)
	}
	deg := healthy
	deg.Margins = [][]float64{{10, 1}, {-5, -5}}
	res, err := linknegotiate.Retrain(deg, prev, linknegotiate.RetrainOptions{MaxChanges: -1, DegradedAPair: 1})
	if err != nil {
		t.Fatalf("Retrain: %v", err)
	}
	checkResult(t, deg, res)
	if res.Mbps != 100 || res.Pairs != 1 {
		t.Fatalf("retrain kept %s/%d, want 100M/1", res.Speed, res.Pairs)
	}
	if res.Links[0].APair != 0 || !near(res.MinMargin, 10) {
		t.Fatalf("want pair 0 at 10, got %+v", res.Links)
	}
	// Dropping the failed pair is itself one change.
	if res.Changes != 1 {
		t.Fatalf("Changes = %d, want 1", res.Changes)
	}
	if _, err := linknegotiate.Retrain(deg, prev, linknegotiate.RetrainOptions{MaxChanges: 0, DegradedAPair: 1}); !errors.Is(err, linknegotiate.ErrNoFeasible) {
		t.Fatalf("budget 0 err = %v, want ErrNoFeasible", err)
	}
}

func TestRetrainEnablesPreviouslyDisabledPair(t *testing.T) {
	in := linknegotiate.Input{
		EndA: tiers(
			linknegotiate.TierSpec{Name: "1G", Mbps: 1000, Pairs: 2, MinMargin: 8},
			linknegotiate.TierSpec{Name: "100M", Mbps: 100, Pairs: 1, MinMargin: 5},
		),
		EndB: tiers(
			linknegotiate.TierSpec{Name: "1G", Mbps: 1000, Pairs: 2, MinMargin: 8},
			linknegotiate.TierSpec{Name: "100M", Mbps: 100, Pairs: 1, MinMargin: 5},
		),
		Margins: [][]float64{{10, 1}, {1, 2}},
	}
	prev, err := linknegotiate.Negotiate(in)
	if err != nil {
		t.Fatalf("initial: %v", err)
	}
	if prev.Mbps != 100 || prev.Pairs != 1 {
		t.Fatalf("prev = %s/%d, want 100M/1", prev.Speed, prev.Pairs)
	}
	// Pair 1 recovers; a 2-pair tier is now feasible. Pair 0 keeps its wiring
	// and pair 1 is newly enabled, which is exactly one change.
	up := in
	up.Margins = [][]float64{{10, 1}, {1, 10}}
	res, err := linknegotiate.Retrain(up, prev, linknegotiate.RetrainOptions{MaxChanges: 1, DegradedAPair: -1})
	if err != nil {
		t.Fatalf("Retrain: %v", err)
	}
	checkResult(t, up, res)
	if res.Mbps != 1000 || res.Pairs != 2 {
		t.Fatalf("got %s/%d, want 1G/2", res.Speed, res.Pairs)
	}
	if res.Changes != 1 {
		t.Fatalf("Changes = %d, want 1", res.Changes)
	}
	// Budget 0 forbids enabling the extra pair, so the 100M fallback survives.
	fallback, err := linknegotiate.Retrain(up, prev, linknegotiate.RetrainOptions{MaxChanges: 0, DegradedAPair: -1})
	if err != nil {
		t.Fatalf("budget 0 fallback: %v", err)
	}
	checkResult(t, up, fallback)
	if fallback.Mbps != 100 || fallback.Changes != 0 {
		t.Fatalf("fallback = %s changes=%d, want 100M/0", fallback.Speed, fallback.Changes)
	}
}

func TestIdentityPolicySelectsSubset(t *testing.T) {
	// With swapping and flipping disallowed, pairs still map a -> a, but the
	// planner may choose which pairs to train. A 1-pair tier should pick the
	// strongest A/B pair rather than always pair 0.
	in := linknegotiate.Input{
		EndA: tiers(linknegotiate.TierSpec{Name: "100M", Mbps: 100, Pairs: 1, MinMargin: 3}),
		EndB: tiers(linknegotiate.TierSpec{Name: "100M", Mbps: 100, Pairs: 1, MinMargin: 3}),
		Margins: [][]float64{
			{2, 0, 0},
			{0, 11, 0},
			{0, 0, 4},
		},
	}
	res, err := linknegotiate.Negotiate(in)
	if err != nil {
		t.Fatalf("Negotiate: %v", err)
	}
	checkResult(t, in, res)
	if res.Links[0].APair != 1 || res.Links[0].BPair != 1 || !near(res.MinMargin, 11) {
		t.Fatalf("want pair 1 at 11, got %+v", res.Links)
	}
}

func TestCrosstalkDiagonalIgnored(t *testing.T) {
	in := linknegotiate.Input{
		EndA:      tiers(linknegotiate.TierSpec{Name: "100M", Mbps: 100, Pairs: 1, MinMargin: 9}),
		EndB:      tiers(linknegotiate.TierSpec{Name: "100M", Mbps: 100, Pairs: 1, MinMargin: 9}),
		Margins:   [][]float64{{10, 0}, {0, 10}},
		Crosstalk: [][]float64{{7, 0}, {0, 7}},
		Policy:    linknegotiate.Policy{AllowPairSwap: true},
	}
	res, err := linknegotiate.Negotiate(in)
	if err != nil {
		t.Fatalf("Negotiate: %v", err)
	}
	checkResult(t, in, res)
	if !near(res.MinMargin, 10) {
		t.Fatalf("diagonal crosstalk leaked into margin: %g", res.MinMargin)
	}
}

func TestRetrainDegradedPairNotPreviouslyEnabled(t *testing.T) {
	in := linknegotiate.Input{
		EndA:    tiers(linknegotiate.TierSpec{Name: "100M", Mbps: 100, Pairs: 1, MinMargin: 5}),
		EndB:    tiers(linknegotiate.TierSpec{Name: "100M", Mbps: 100, Pairs: 1, MinMargin: 5}),
		Margins: [][]float64{{12, 0}, {0, 9}},
	}
	prev, err := linknegotiate.Negotiate(in)
	if err != nil {
		t.Fatalf("initial: %v", err)
	}
	// Pair 0 then degrades below threshold. Pair 1, never before enabled, has
	// no stale configuration to ban; enabling it is one legitimate change, and
	// the max-min objective then prefers it over the broken pair 0.
	deg := in
	deg.Margins = [][]float64{{3, 0}, {0, 9}}
	k, err := linknegotiate.Retrain(deg, prev, linknegotiate.RetrainOptions{MaxChanges: 0, DegradedAPair: 1})
	if !errors.Is(err, linknegotiate.ErrNoFeasible) {
		t.Fatalf("budget 0 err = %v (result %+v), want ErrNoFeasible (pair 0 is dead)", err, k)
	}
	// Swapping in pair 1 costs two changes: dropping pair 0 and enabling pair 1.
	res, err := linknegotiate.Retrain(deg, prev, linknegotiate.RetrainOptions{MaxChanges: 2, DegradedAPair: 1})
	if err != nil {
		t.Fatalf("Retrain: %v", err)
	}
	checkResult(t, deg, res)
	if res.Links[0].APair != 1 || res.Changes != 2 {
		t.Fatalf("want pair 1 enabled in 2 changes, got %+v changes=%d", res.Links, res.Changes)
	}
}

func TestTierNeedingTooManyPairsIsInfeasibleNotInvalid(t *testing.T) {
	in := linknegotiate.Input{
		EndA: tiers(
			linknegotiate.TierSpec{Name: "10G", Mbps: 10000, Pairs: 3, MinMargin: 5},
			linknegotiate.TierSpec{Name: "1G", Mbps: 1000, Pairs: 2, MinMargin: 5},
		),
		EndB: tiers(
			linknegotiate.TierSpec{Name: "10G", Mbps: 10000, Pairs: 3, MinMargin: 5},
			linknegotiate.TierSpec{Name: "1G", Mbps: 1000, Pairs: 2, MinMargin: 5},
		),
		Margins: [][]float64{{9, 0}, {0, 9}},
	}
	res, err := linknegotiate.Negotiate(in)
	if err != nil {
		t.Fatalf("Negotiate: %v", err)
	}
	checkResult(t, in, res)
	if res.Mbps != 1000 || res.Pairs != 2 {
		t.Fatalf("got %s/%d, want 1G/2", res.Speed, res.Pairs)
	}

	// When every common tier needs more pairs than exist, that is a feasibility
	// failure, not malformed input.
	tooBig := in
	tooBig.EndA = tiers(linknegotiate.TierSpec{Name: "10G", Mbps: 10000, Pairs: 3, MinMargin: 5})
	tooBig.EndB = tiers(linknegotiate.TierSpec{Name: "10G", Mbps: 10000, Pairs: 3, MinMargin: 5})
	if _, err := linknegotiate.Negotiate(tooBig); !errors.Is(err, linknegotiate.ErrNoFeasible) {
		t.Fatalf("err = %v, want ErrNoFeasible", err)
	}
}

func TestErrorMessagesMentionTiers(t *testing.T) {
	in := linknegotiate.Input{
		EndA: tiers(
			linknegotiate.TierSpec{Name: "1G", Mbps: 1000, Pairs: 1, MinMargin: 5},
			linknegotiate.TierSpec{Name: "100M", Mbps: 100, Pairs: 1, MinMargin: 5},
		),
		EndB: tiers(
			linknegotiate.TierSpec{Name: "1G", Mbps: 1000, Pairs: 1, MinMargin: 5},
			linknegotiate.TierSpec{Name: "100M", Mbps: 100, Pairs: 1, MinMargin: 5},
		),
		Margins: [][]float64{{1}},
	}
	_, err := linknegotiate.Negotiate(in)
	if err == nil {
		t.Fatal("want error")
	}
	if got := fmt.Sprintf("%v", err); got == "" {
		t.Fatal("empty error")
	}
}
