package quotaiso

import (
	"fmt"
	"testing"
)

// refValue is an independent, deliberately simple brute-force minimax
// implementation used only by tests to cross-check the production solver. It
// recomputes successor states directly from EnumeratePlans and uses its own
// memoization, so it does not share any solver code paths beyond plan
// enumeration.
func refValue(s *State, kind RequestKind, memo map[string]int) int {
	key := "ref:" + stateKey(s)
	if v, ok := memo[key]; ok {
		return v
	}
	reqs := legalRequests(len(s.Map), kind)
	answer := -1
	for _, group := range reqs {
		plans, err := s.EnumeratePlans(group[0])
		if err != nil || len(plans) == 0 {
			answer = 0
			break
		}
		best := 0
		dedup := map[string]bool{}
		for _, p := range plans {
			ns := s.applyPlan(p)
			k := stateKey(ns)
			if dedup[k] {
				continue
			}
			dedup[k] = true
			if v := refValue(ns, kind, memo); v > best {
				best = v
			}
		}
		cand := 1 + best
		if answer == -1 || cand < answer {
			answer = cand
		}
	}
	memo[key] = answer
	return answer
}

// TestSolverMatchesBruteForce exhaustively cross-checks GuaranteedRounds on a
// grid of small synthetic devices against the independent reference solver,
// under both request families.
func TestSolverMatchesBruteForce(t *testing.T) {
	kind := AllRequests
	cases := 0
	for m := 1; m <= 3; m++ {
		for n := 1; n <= m; n++ {
			for _, mig := range []int{0, 1} {
				for lifeSum := n; lifeSum <= n+2; lifeSum++ {
					life := make([]int, m)
					for i := 0; i < m; i++ {
						life[i] = 1
					}
					remaining := lifeSum - m
					for remaining > 0 {
						life[remaining%m]++
						remaining--
					}
					cur := make([]int, n)
					for l := range cur {
						cur[l] = l
					}
					s := mustState(t, life, cur, fullAllowed(n, m), mig)
					got, err := GuaranteedRounds(s, kind)
					if err != nil {
						t.Fatal(err)
					}
					want := refValue(s, kind, map[string]int{})
					if got != want {
						t.Fatalf("m=%d n=%d mig=%d life=%v: solver=%d ref=%d",
							m, n, mig, life, got, want)
					}
					cases++
				}
			}
		}
	}

	// Repeat a subset under the singleton (free-choice) family.
	for _, cfg := range []struct {
		life []int
		n    int
		mig  int
	}{
		{[]int{2, 2}, 2, 0},
		{[]int{2, 2, 2}, 2, 1},
		{[]int{1, 3}, 1, 0},
		{[]int{3, 3, 3}, 2, 1},
	} {
		m := len(cfg.life)
		cur := make([]int, cfg.n)
		for l := range cur {
			cur[l] = l
		}
		s := mustState(t, cfg.life, cur, fullAllowed(cfg.n, m), cfg.mig)
		got, _ := GuaranteedRounds(s, SingletonRequests)
		want := refValue(s, SingletonRequests, map[string]int{})
		if got != want {
			t.Fatalf("singleton life=%v n=%d: solver=%d ref=%d", cfg.life, cfg.n, got, want)
		}
		cases++
	}
	t.Logf("cross-checked %d small-device configurations", cases)
}

// TestGuaranteeIsActuallyProvable replays EVERY legal request sequence of
// length equal to the guarantee on each small device. No sequence may produce
// a refusal before the guarantee is fully served, and the served plan counts
// must stay within each unit's life. This is the direct operational check of
// the worst-case guarantee the module publishes.
func TestGuaranteeIsActuallyProvable(t *testing.T) {
	configs := []*State{
		mustState(t, []int{2, 2}, []int{0, 1}, fullAllowed(2, 2), 1),
		mustState(t, []int{2, 2, 2}, []int{0, 1}, fullAllowed(2, 3), 1),
		mustState(t, []int{1, 3}, []int{0}, [][]int{{0, 1}}, 0),
		mustState(t, []int{3}, []int{0}, [][]int{{0}}, 0),
	}
	for _, s := range configs {
		for _, kind := range []RequestKind{AllRequests, SingletonRequests} {
			g, err := GuaranteedRounds(s, kind)
			if err != nil {
				t.Fatal(err)
			}
			if g == 0 {
				continue
			}
			q := mustQuota(t, s, kind)
			reqs := legalRequests(len(s.Map), kind)
			flat := make([]map[int]bool, 0, len(reqs))
			for _, grp := range reqs {
				flat = append(flat, grp[0])
			}
			for _, seq := range product(flat, g) {
				mgr, err := NewManager(s, q)
				if err != nil {
					t.Fatal(err)
				}
				for r, req := range seq {
					plan, err := mgr.Deduct(req)
					if err != nil {
						t.Fatalf("state life=%v kind=%d seq=%v round %d refused inside guarantee: %v",
							s.Life, kind, seq, r+1, err)
					}
					// Every written unit must have had positive life, and the
					// post-round life must never go negative.
					snap := mgr.Snapshot()
					for p, l := range snap.Life {
						if l < 0 {
							t.Fatalf("unit %d life went negative after plan %+v", p, plan)
						}
					}
				}
				if mgr.CompletedRounds() != g {
					t.Fatalf("completed=%d want guarantee %d", mgr.CompletedRounds(), g)
				}
			}
		}
	}
}

// TestNoStateLeakageAcrossPossibleStates verifies the isolation contract
// directly: for several possible initial states, every manager answers the
// same PublicRounds and accepts/refuses the same request sequence at the same
// round, even though their internal life vectors differ.
func TestNoStateLeakageAcrossPossibleStates(t *testing.T) {
	allowed := fullAllowed(2, 3)
	states := []*State{
		mustState(t, []int{3, 3, 3}, []int{0, 1}, allowed, 1),
		mustState(t, []int{2, 2, 2}, []int{0, 1}, allowed, 1),
		mustState(t, []int{1, 2, 3}, []int{0, 1}, allowed, 1),
	}
	q, err := IssueQuota(states, AllRequests)
	if err != nil {
		t.Fatal(err)
	}
	sequence := []map[int]bool{
		{0: true, 1: true},
		singletonRequest(0),
		{0: true, 1: true},
		singletonRequest(1),
		{0: true, 1: true},
	}
	managers := make([]*Manager, len(states))
	for i, st := range states {
		managers[i], _ = NewManager(st, q)
		if managers[i].PublicRounds() != q.PublicRounds {
			t.Fatalf("manager %d exposed a different quota", i)
		}
	}
	for step, req := range sequence {
		var outcomes []string
		for _, mgr := range managers {
			_, err := mgr.Deduct(req)
			if err == nil {
				outcomes = append(outcomes, "ok")
				continue
			}
			re, ok := err.(*RoundError)
			if !ok {
				t.Fatalf("non-round error: %v", err)
			}
			outcomes = append(outcomes, fmt.Sprintf("%s@%d", rejectName(re.Kind), re.Round))
		}
		for i := 1; i < len(outcomes); i++ {
			if outcomes[i] != outcomes[0] {
				t.Fatalf("step %d: observable outcomes differ across states: %v", step+1, outcomes)
			}
		}
	}
}

func rejectName(k RejectKind) string {
	switch k {
	case RejectInvalidRequest:
		return "invalid"
	case RejectNoPlan:
		return "no-plan"
	case RejectQuotaExhausted:
		return "exhausted"
	default:
		return "unknown"
	}
}
