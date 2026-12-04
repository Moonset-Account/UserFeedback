package linknegotiate_test

import (
	"math"
	"math/rand"
	"testing"

	"example.com/linknegotiate"
)

// retrainOracle enumerates every wiring for one tier, then filters the leaves by
// the retrain constraints, returning the best achievable min margin. It is
// deliberately independent of the package search.
func retrainOracle(in linknegotiate.Input, tier linknegotiate.TierSpec, prev *linknegotiate.Result, budget, degraded int) (float64, bool) {
	n := len(in.Margins)
	usedB := make([]bool, n)
	best := math.Inf(-1)
	found := false

	var walk func(startA int, links []oracleLink)
	walk = func(startA int, links []oracleLink) {
		if len(links) == tier.Pairs {
			if !legalUnderPrev(in, tier, links, prev, budget, degraded) {
				return
			}
			minM := math.Inf(1)
			for _, l := range links {
				m := bruteChosenMargin(in, l.a, l.b, l.fl)
				for _, o := range links {
					if o.a != l.a && in.Crosstalk != nil {
						m -= in.Crosstalk[l.a][o.a]
					}
				}
				if m+tol < tier.MinMargin {
					return
				}
				if m < minM {
					minM = m
				}
			}
			found = true
			if minM > best {
				best = minM
			}
			return
		}
		need := tier.Pairs - len(links)
		flips := []bool{false}
		if in.Policy.AllowPolarityFlip {
			flips = append(flips, true)
		}
		for a := startA; a <= n-need; a++ {
			for b := 0; b < n; b++ {
				if usedB[b] {
					continue
				}
				if !in.Policy.AllowPairSwap && b != a {
					continue
				}
				usedB[b] = true
				for _, fl := range flips {
					walk(a+1, append(links, oracleLink{a, b, fl}))
				}
				usedB[b] = false
			}
		}
	}
	walk(0, nil)
	return best, found
}

// legalUnderPrev independently applies the change budget and degraded-pair rule.
func legalUnderPrev(in linknegotiate.Input, tier linknegotiate.TierSpec, links []oracleLink, prev *linknegotiate.Result, budget, degraded int) bool {
	prevByA := map[int]linknegotiate.Link{}
	for _, l := range prev.Links {
		prevByA[l.APair] = l
	}
	changes := 0
	for _, l := range links {
		old, ok := prevByA[l.a]
		if !ok || old.BPair != l.b || old.PolarityFlip != l.fl {
			changes++
		}
	}
	// Every previous A pair that is no longer enabled counts as a change.
	for a := range prevByA {
		kept := false
		for _, l := range links {
			if l.a == a {
				kept = true
				break
			}
		}
		if !kept {
			changes++
		}
	}
	if budget >= 0 && changes > budget {
		return false
	}
	if degraded >= 0 {
		if old, ok := prevByA[degraded]; ok {
			for _, l := range links {
				if l.a == degraded && l.b == old.BPair && l.fl == old.PolarityFlip {
					return false
				}
			}
		}
	}
	return true
}

func TestRandomRetrainAgainstOracle(t *testing.T) {
	rng := rand.New(rand.NewSource(424242))
	for iter := 0; iter < 200; iter++ {
		n := 2 + rng.Intn(3)
		pairs := 1 + rng.Intn(n)
		thr := -1 + rng.Float64()*8

		genMatrix := func() [][]float64 {
			m := make([][]float64, n)
			for i := range m {
				m[i] = make([]float64, n)
				for j := range m[i] {
					m[i][j] = -2 + rng.Float64()*14
				}
			}
			return m
		}
		m1 := genMatrix()
		m2 := genMatrix()
		var ct [][]float64
		if rng.Intn(2) == 0 {
			ct = make([][]float64, n)
			for i := range ct {
				ct[i] = make([]float64, n)
			}
			for i := 0; i < n; i++ {
				for j := i + 1; j < n; j++ {
					v := rng.Float64() * 2
					ct[i][j], ct[j][i] = v, v
				}
			}
		}
		swap, flip := rng.Intn(2) == 0, rng.Intn(2) == 0
		mk := func(m [][]float64) linknegotiate.Input {
			return linknegotiate.Input{
				EndA:      tiers(linknegotiate.TierSpec{Name: "t", Mbps: 1000, Pairs: pairs, MinMargin: thr}),
				EndB:      tiers(linknegotiate.TierSpec{Name: "t", Mbps: 1000, Pairs: pairs, MinMargin: thr}),
				Margins:   m,
				Crosstalk: ct,
				Policy:    linknegotiate.Policy{AllowPairSwap: swap, AllowPolarityFlip: flip},
			}
		}
		before := mk(m1)
		prev, err := linknegotiate.Negotiate(before)
		if err != nil {
			continue // no feasible starting point; skip this iteration
		}
		after := mk(m2)
		budget := rng.Intn(4) - 1 // -1..2
		degraded := rng.Intn(n+1) - 1

		tier := linknegotiate.TierSpec{Name: "t", Mbps: 1000, Pairs: pairs, MinMargin: thr}
		wantBest, wantOK := retrainOracle(after, tier, prev, budget, degraded)

		got, err := linknegotiate.Retrain(after, prev, linknegotiate.RetrainOptions{MaxChanges: budget, DegradedAPair: degraded})
		if !wantOK {
			if err == nil {
				t.Fatalf("iter %d: oracle infeasible but got %+v", iter, got)
			}
			continue
		}
		if err != nil {
			t.Fatalf("iter %d: oracle feasible at %g but err %v", iter, wantBest, err)
		}
		checkResult(t, after, got)
		if math.Abs(got.MinMargin-wantBest) > 1e-6 {
			t.Fatalf("iter %d: MinMargin = %g, oracle %g", iter, got.MinMargin, wantBest)
		}
		if budget >= 0 && got.Changes > budget {
			t.Fatalf("iter %d: Changes = %d > budget %d", iter, got.Changes, budget)
		}
		if degraded >= 0 {
			for _, l := range prev.Links {
				if l.APair != degraded {
					continue
				}
				for _, g := range got.Links {
					if g.APair == degraded && g.BPair == l.BPair && g.PolarityFlip == l.PolarityFlip {
						t.Fatalf("iter %d: degraded pair reused old wiring", iter)
					}
				}
			}
		}
	}
}
