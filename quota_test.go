package quotaiso

import (
	"testing"
)

// fullAllowed returns an allow-list letting every page use every unit.
func fullAllowed(n, m int) [][]int {
	all := make([]int, m)
	for p := range all {
		all[p] = p
	}
	allowed := make([][]int, n)
	for l := range allowed {
		allowed[l] = append([]int(nil), all...)
	}
	return allowed
}

func singletonRequest(l int) map[int]bool { return map[int]bool{l: true} }

func mustState(t *testing.T, life, curMap []int, allowed [][]int, maxMig int) *State {
	t.Helper()
	s, err := NewState(life, curMap, allowed, maxMig)
	if err != nil {
		t.Fatalf("NewState unexpected error: %v", err)
	}
	return s
}

// TestOneUnitOnePage: a single unit with k life can serve exactly k rounds;
// every round writes the only unit once. Covers the basic normal case and the
// natural exhaustion boundary.
func TestOneUnitOnePage(t *testing.T) {
	for _, life := range []int{1, 2, 5} {
		s := mustState(t, []int{life}, []int{0}, [][]int{{0}}, 0)
		g, err := GuaranteedRounds(s, AllRequests)
		if err != nil {
			t.Fatalf("life=%d: %v", life, err)
		}
		if g != life {
			t.Fatalf("life=%d: guarantee=%d want %d", life, g, life)
		}
	}

	// Replay through the manager and check each plan writes unit 0 once.
	s := mustState(t, []int{3}, []int{0}, [][]int{{0}}, 0)
	q, err := IssueQuota([]*State{s}, AllRequests)
	if err != nil {
		t.Fatal(err)
	}
	if q.PublicRounds != 3 {
		t.Fatalf("public quota=%d want 3", q.PublicRounds)
	}
	mgr, err := NewManager(s, q)
	if err != nil {
		t.Fatal(err)
	}
	for r := 1; r <= 3; r++ {
		plan, err := mgr.Deduct(singletonRequest(0))
		if err != nil {
			t.Fatalf("round %d unexpected error: %v", r, err)
		}
		if len(plan.Written) != 1 || plan.Written[0] != 0 {
			t.Fatalf("round %d written=%v want [0]", r, plan.Written)
		}
		if mgr.CompletedRounds() != r {
			t.Fatalf("round counter=%d want %d", mgr.CompletedRounds(), r)
		}
	}
	// The next request must stop uniformly and be located at round 4.
	_, err = mgr.Deduct(singletonRequest(0))
	re, ok := err.(*RoundError)
	if !ok {
		t.Fatalf("expected *RoundError, got %T: %v", err, err)
	}
	if re.Round != 4 || re.Kind != RejectQuotaExhausted {
		t.Fatalf("stop error round=%d kind=%d, want round 4 / quota exhausted", re.Round, re.Kind)
	}
	if !mgr.Stopped() {
		t.Fatal("manager should report stopped")
	}
	if got := mgr.Snapshot().Life[0]; got != 0 {
		t.Fatalf("remaining life=%d want 0", got)
	}
}

// TestOnePageWearLeveling: one page, two units of unequal life, no migration
// budget needed because an update-time remap is merged into the write. The
// page can consume all 1+3=4 writes, so the guarantee is 4 under both request
// families (the only request updates page 0).
func TestOnePageWearLeveling(t *testing.T) {
	s := mustState(t, []int{1, 3}, []int{0}, [][]int{{0, 1}}, 0)
	for _, kind := range []RequestKind{AllRequests, SingletonRequests} {
		g, err := GuaranteedRounds(s, kind)
		if err != nil {
			t.Fatal(err)
		}
		if g != 4 {
			t.Fatalf("kind=%d guarantee=%d want 4", kind, g)
		}
	}

	q, _ := IssueQuota([]*State{s}, AllRequests)
	mgr, _ := NewManager(s, q)
	unitWrites := map[int]int{}
	for r := 1; r <= 4; r++ {
		plan, err := mgr.Deduct(singletonRequest(0))
		if err != nil {
			t.Fatalf("round %d: %v", r, err)
		}
		if len(plan.MigrationTarget) != 0 {
			t.Fatalf("round %d: update-time remap must not be a migration", r)
		}
		for _, p := range plan.Written {
			unitWrites[p]++
		}
	}
	if unitWrites[0] != 1 || unitWrites[1] != 3 {
		t.Fatalf("per-unit writes=%v want unit0=1 unit1=3", unitWrites)
	}
}

// TestCommonQuotaIsMin: two possible states of one device get individual
// guarantees 2 and 1; the signed public quota must be the common minimum 1.
// Both managers then stop at the same round regardless of their real state.
func TestCommonQuotaIsMin(t *testing.T) {
	allowed := fullAllowed(2, 2)
	healthy := mustState(t, []int{2, 2}, []int{0, 1}, allowed, 1)
	worn := mustState(t, []int{1, 1}, []int{0, 1}, allowed, 1)

	q, err := IssueQuota([]*State{healthy, worn}, AllRequests)
	if err != nil {
		t.Fatal(err)
	}
	per := q.PerStateGuarantees()
	if per[0] != 2 || per[1] != 1 {
		t.Fatalf("per-state guarantees=%v want [2 1]", per)
	}
	if q.PublicRounds != 1 {
		t.Fatalf("public quota=%d want 1", q.PublicRounds)
	}

	for _, st := range []*State{healthy, worn} {
		mgr, err := NewManager(st, q)
		if err != nil {
			t.Fatal(err)
		}
		if _, err := mgr.Deduct(map[int]bool{0: true, 1: true}); err != nil {
			t.Fatalf("first round failed: %v", err)
		}
		_, err = mgr.Deduct(singletonRequest(0))
		re, ok := err.(*RoundError)
		if !ok || re.Kind != RejectQuotaExhausted || re.Round != 2 {
			t.Fatalf("uniform stop missing: %+v", err)
		}
	}
}

// TestRoundLocatorNoPlan: a legal request with no feasible plan is refused
// and the refusal names the concrete round with RejectNoPlan. Two scenarios
// are exercised: an immediate round-1 refusal, and a refusal reached
// mid-stream after one successful round (which must report round 2).
func TestRoundLocatorNoPlan(t *testing.T) {
	// Immediate refusal. Unit 0 (page 0's home) is dead. Page 0 may use unit
	// 1, but page 1 is pinned there and no migration budget exists to make
	// room, so updating page 0 has no feasible plan in round 1.
	s := mustState(t,
		[]int{0, 2},
		[]int{0, 1},
		[][]int{{0, 1}, {1}},
		0)
	// Build a positive public quota from a separate healthy device with the
	// same geometry/allow-list shape, then bind it to the dead state. Because
	// its quota is positive, the dead state is refused on its own infeasibility
	// rather than by the uniform quota stop.
	template := mustState(t,
		[]int{5, 5},
		[]int{0, 1},
		[][]int{{0, 1}, {1}},
		0)
	q, err := IssueQuota([]*State{template}, AllRequests)
	if err != nil {
		t.Fatal(err)
	}
	if q.PublicRounds <= 0 {
		t.Fatalf("template quota=%d must be positive", q.PublicRounds)
	}
	mgr, _ := NewManager(s, q)
	_, err = mgr.Deduct(singletonRequest(0))
	re, ok := err.(*RoundError)
	if !ok {
		t.Fatalf("expected RoundError got %T", err)
	}
	if re.Round != 1 || re.Kind != RejectNoPlan {
		t.Fatalf("got round=%d kind=%d, want round 1 no-plan", re.Round, re.Kind)
	}

	// Mid-stream refusal. Spend one round in place on a healthy device, then
	// simulate wear that kills page 0's home while page 1 still pins unit 1
	// and migration is disallowed; round 2 must be a located no-plan refusal.
	// The healthy state needs a quota of at least 2 so the uniform stop does
	// not mask the deliberately induced infeasibility.
	healthy := mustState(t, []int{3, 3}, []int{0, 1}, [][]int{{0, 1}, {1}}, 0)
	q2 := mustQuota(t, healthy, AllRequests)
	if q2.PublicRounds < 2 {
		t.Fatalf("setup quota=%d want >= 2", q2.PublicRounds)
	}
	m2, _ := NewManager(healthy, q2)
	if _, err := m2.Deduct(singletonRequest(0)); err != nil {
		t.Fatalf("round 1 should succeed in place: %v", err)
	}
	m2.state.Life[0] = 0
	_, err = m2.Deduct(singletonRequest(0))
	re, ok = err.(*RoundError)
	if !ok || re.Kind != RejectNoPlan || re.Round != 2 {
		t.Fatalf("mid-stream refusal=%v want round 2 no-plan", err)
	}
}

func mustQuota(t *testing.T, s *State, kind RequestKind) *Quota {
	t.Helper()
	q, err := IssueQuota([]*State{s}, kind)
	if err != nil {
		t.Fatalf("IssueQuota: %v", err)
	}
	return q
}

// TestExhaustiveReplayTwoUnits: every legal request sequence of a fixed length
// is replayed on a small device. No sequence that stays within the guarantee
// may encounter a refusal, and exactly one further request always reaches the
// uniform stop (or an infeasible-plan refusal that is round-located).
func TestExhaustiveReplayTwoUnits(t *testing.T) {
	s := mustState(t, []int{2, 2}, []int{0, 1}, fullAllowed(2, 2), 1)
	g, _ := GuaranteedRounds(s, AllRequests)
	if g != 2 {
		t.Fatalf("guarantee=%d want 2", g)
	}
	q := mustQuota(t, s, AllRequests)

	requests := allSubsetRequests(2)
	// All sequences of length 2: 3^2 = 9.
	for _, seq := range product(requests, 2) {
		mgr, _ := NewManager(s, q)
		for r, req := range seq {
			if _, err := mgr.Deduct(req); err != nil {
				t.Fatalf("seq=%v round %d refused inside guarantee: %v", seq, r+1, err)
			}
		}
		// One more request must be a located refusal (quota stop is expected
		// because the guarantee was fully served).
		_, err := mgr.Deduct(seq[0])
		re, ok := err.(*RoundError)
		if !ok {
			t.Fatalf("seq=%v expected RoundError after guarantee, got %v", seq, err)
		}
		if re.Round != 3 {
			t.Fatalf("seq=%v refusal round=%d want 3", seq, re.Round)
		}
	}
}

// TestExhaustiveReplayWithSpare: with a spare unit, enumerate longer
// sequences under both request families and assert every prefix up to the
// guarantee is serviceable.
func TestExhaustiveReplayWithSpare(t *testing.T) {
	s := mustState(t, []int{2, 2, 2}, []int{0, 1}, fullAllowed(2, 3), 1)
	gAll, _ := GuaranteedRounds(s, AllRequests)
	gSingle, _ := GuaranteedRounds(s, SingletonRequests)
	// Total life is 6; every all-request round may demand both pages and can
	// burn two units, so the strict guarantee is 3. A free-choice tenant that
	// names only one page per round cannot force that and is guaranteed more.
	if gAll != 3 {
		t.Fatalf("all-request guarantee=%d want 3", gAll)
	}
	if gSingle <= gAll {
		t.Fatalf("singleton guarantee=%d should exceed all-request %d", gSingle, gAll)
	}

	for _, tc := range []struct {
		kind RequestKind
		g    int
		reqs []map[int]bool
	}{
		{AllRequests, gAll, allSubsetRequests(2)},
		{SingletonRequests, gSingle, []map[int]bool{singletonRequest(0), singletonRequest(1)}},
	} {
		q := mustQuota(t, s, tc.kind)
		for _, seq := range product(tc.reqs, tc.g) {
			mgr, _ := NewManager(s, q)
			for r, req := range seq {
				if _, err := mgr.Deduct(req); err != nil {
					t.Fatalf("kind=%d seq=%v round %d: %v", tc.kind, seq, r+1, err)
				}
			}
		}
	}
}

// TestMigrationBudgetMechanics: a non-updated page can only move when the
// pure-migration budget permits it. With MaxMigration=0 EnumeratePlans must
// never produce a MigrationTarget entry; with budget 1 a migration becomes
// available on the spare unit.
func TestMigrationBudgetMechanics(t *testing.T) {
	base := []int{2, 2, 2}
	noMig := mustState(t, base, []int{0, 1}, fullAllowed(2, 3), 0)
	oneMig := mustState(t, base, []int{0, 1}, fullAllowed(2, 3), 1)

	plans0, err := noMig.EnumeratePlans(singletonRequest(0))
	if err != nil {
		t.Fatal(err)
	}
	for _, p := range plans0 {
		if len(p.MigrationTarget) != 0 {
			t.Fatalf("MaxMigration=0 plan unexpectedly migrates: %+v", p)
		}
	}
	plans1, err := oneMig.EnumeratePlans(singletonRequest(0))
	if err != nil {
		t.Fatal(err)
	}
	foundMigration := false
	for _, p := range plans1 {
		if len(p.MigrationTarget) == 1 && p.MigrationTarget[1] == 2 {
			// Moving page 1 onto the genuinely spare unit 2 is the canonical
			// wear-leveling migration (it may also move to unit 0, which page
			// 0 vacated in the same round).
			foundMigration = true
		}
	}
	if !foundMigration {
		t.Fatal("expected at least one plan that migrates page 1 to spare unit 2")
	}
}

// TestMergedWriteCostsOnce: when an updated page remaps onto another unit in
// the same round, that unit is written once. Construct a state where page 0
// updates and moves to unit 1 while page 1 migrates to unit 2; unit 1 is the
// target of both an update and a vacated home but appears once in Written.
func TestMergedWriteCostsOnce(t *testing.T) {
	s := mustState(t,
		[]int{5, 5, 5},
		[]int{0, 1},
		fullAllowed(2, 3), 1)
	plans, err := s.EnumeratePlans(singletonRequest(0))
	if err != nil {
		t.Fatal(err)
	}
	var picked *Plan
	for i := range plans {
		if plans[i].UpdateTarget[0] == 1 && plans[i].MigrationTarget[1] == 2 {
			picked = &plans[i]
			break
		}
	}
	if picked == nil {
		t.Fatal("expected plan: page0->1 (update), page1->2 (migration)")
	}
	// Page 0 updates onto unit 1 (merged update/remap, no migration cost) and
	// page 1 migrates to the spare unit 2. Unit 1 is both page 1's old home
	// and page 0's write target, but it is consumed exactly once; unit 2 takes
	// the migration write. Unit 0 is not written at all.
	if len(picked.Written) != 2 || picked.Written[0] != 1 || picked.Written[1] != 2 {
		t.Fatalf("written=%v want [1 2]", picked.Written)
	}
	next := s.applyPlan(*picked)
	if next.Life[0] != 5 || next.Life[1] != 4 || next.Life[2] != 4 {
		t.Fatalf("life after merged round=%v want [5 4 4]", next.Life)
	}
	if next.Map[0] != 1 || next.Map[1] != 2 {
		t.Fatalf("mapping after round=%v want [1 2]", next.Map)
	}
}

// TestAllowlistRestricts: page 0 can only use unit 0, which has one life, so
// even with a healthy spare unit the guarantee is 1.
func TestAllowlistRestricts(t *testing.T) {
	allowed := [][]int{{0}, {0, 1, 2}}
	s := mustState(t, []int{1, 5, 5}, []int{0, 1}, allowed, 1)
	g, _ := GuaranteedRounds(s, AllRequests)
	if g != 1 {
		t.Fatalf("guarantee=%d want 1 (page 0 pinned to unit 0)", g)
	}
}

// TestZeroLifeBoundary: a state whose only unit is already exhausted cannot
// guarantee even one round, and the quota/manager handle a zero quota.
func TestZeroLifeBoundary(t *testing.T) {
	s := mustState(t, []int{0}, []int{0}, [][]int{{0}}, 0)
	g, _ := GuaranteedRounds(s, AllRequests)
	if g != 0 {
		t.Fatalf("guarantee=%d want 0", g)
	}
	q := mustQuota(t, s, AllRequests)
	if q.PublicRounds != 0 {
		t.Fatalf("public quota=%d want 0", q.PublicRounds)
	}
	mgr, _ := NewManager(s, q)
	_, err := mgr.Deduct(singletonRequest(0))
	re, ok := err.(*RoundError)
	if !ok || re.Round != 1 || re.Kind != RejectQuotaExhausted {
		t.Fatalf("zero-quota first call error=%v want round1 exhausted", err)
	}
}

// TestInterleavedTenants: two managers over different possible states run
// interleaved rounds. They expose the identical public quota and stop after
// the same round count; per-state life vectors remain independent.
func TestInterleavedTenants(t *testing.T) {
	allowed := fullAllowed(2, 2)
	a := mustState(t, []int{2, 2}, []int{0, 1}, allowed, 1)
	b := mustState(t, []int{1, 1}, []int{0, 1}, allowed, 1)
	q, err := IssueQuota([]*State{a, b}, AllRequests)
	if err != nil {
		t.Fatal(err)
	}
	mA, _ := NewManager(a, q)
	mB, _ := NewManager(b, q)

	reqs := []map[int]bool{singletonRequest(0), singletonRequest(1)}
	for r := 0; r < q.PublicRounds; r++ {
		if _, err := mA.Deduct(reqs[r%2]); err != nil {
			t.Fatalf("A round %d: %v", r+1, err)
		}
		if _, err := mB.Deduct(reqs[(r+1)%2]); err != nil {
			t.Fatalf("B round %d: %v", r+1, err)
		}
	}
	if mA.PublicRounds() != mB.PublicRounds() || mA.CompletedRounds() != mB.CompletedRounds() {
		t.Fatal("interleaved managers diverged in public quota/completed rounds")
	}
	// The two states started with different life vectors ([2 2] vs [1 1]);
	// after the served round their concrete remaining-life vectors must still
	// differ, proving the managers keep independent device states.
	lifeA, lifeB := mA.Snapshot().Life, mB.Snapshot().Life
	if len(lifeA) != len(lifeB) {
		t.Fatalf("state shapes diverged: %v vs %v", lifeA, lifeB)
	}
	same := true
	for i := range lifeA {
		if lifeA[i] != lifeB[i] {
			same = false
			break
		}
	}
	if same {
		t.Fatalf("states not kept independent: %v vs %v", lifeA, lifeB)
	}
	// Both stop at the same next round.
	_, errA := mA.Deduct(reqs[0])
	_, errB := mB.Deduct(reqs[0])
	ra, _ := errA.(*RoundError)
	rb, _ := errB.(*RoundError)
	if ra == nil || rb == nil || ra.Round != rb.Round || ra.Kind != RejectQuotaExhausted {
		t.Fatalf("uniform interleaved stop failed: %v / %v", errA, errB)
	}
}

// TestInvalidRequestsAreLocated: malformed requests produce a located
// RejectInvalidRequest rather than a panic.
func TestInvalidRequestsAreLocated(t *testing.T) {
	s := mustState(t, []int{3, 3}, []int{0, 1}, fullAllowed(2, 2), 1)
	q := mustQuota(t, s, AllRequests)
	mgr, _ := NewManager(s, q)

	if _, err := mgr.Deduct(map[int]bool{}); err == nil {
		t.Fatal("empty request should fail")
	} else if re, ok := err.(*RoundError); !ok || re.Kind != RejectInvalidRequest || re.Round != 1 {
		t.Fatalf("empty request error=%v", err)
	}
	if _, err := mgr.Deduct(map[int]bool{9: true}); err == nil {
		t.Fatal("out-of-range request should fail")
	} else if re, ok := err.(*RoundError); !ok || re.Kind != RejectInvalidRequest || re.Round != 1 {
		t.Fatalf("out-of-range error=%v", err)
	}
}

// TestDeterministicPlans: identical requests from an identical state yield
// identical plans across independent managers.
func TestDeterministicPlans(t *testing.T) {
	s := mustState(t, []int{2, 2, 2}, []int{0, 1}, fullAllowed(2, 3), 1)
	q := mustQuota(t, s, AllRequests)
	m1, _ := NewManager(s, q)
	m2, _ := NewManager(s, q)
	p1, err := m1.Deduct(singletonRequest(0))
	if err != nil {
		t.Fatal(err)
	}
	p2, err := m2.Deduct(singletonRequest(0))
	if err != nil {
		t.Fatal(err)
	}
	if !plansEqual(p1, p2) {
		t.Fatalf("plans differ: %+v vs %+v", p1, p2)
	}
}

// TestStateValidation covers constructor rejection paths.
func TestStateValidation(t *testing.T) {
	cases := []struct {
		name    string
		life    []int
		cur     []int
		allowed [][]int
		maxMig  int
	}{
		{"no units", []int{}, []int{0}, [][]int{{0}}, 0},
		{"no pages", []int{1}, []int{}, [][]int{}, 0},
		{"negative life", []int{-1}, []int{0}, [][]int{{0}}, 0},
		{"double mapped unit", []int{1, 1}, []int{0, 0}, fullAllowed(2, 2), 0},
		{"home not allowed", []int{1, 1}, []int{0, 1}, [][]int{{1}, {1}}, 0},
		{"unit out of range", []int{1}, []int{1}, [][]int{{1}}, 0},
		{"negative migration", []int{1}, []int{0}, [][]int{{0}}, -1},
	}
	for _, tc := range cases {
		if _, err := NewState(tc.life, tc.cur, tc.allowed, tc.maxMig); err == nil {
			t.Fatalf("%s: expected validation error", tc.name)
		}
	}
}

// TestShapeMismatchRejected: quota issuance requires one common device shape.
func TestShapeMismatchRejected(t *testing.T) {
	a := mustState(t, []int{2, 2}, []int{0, 1}, fullAllowed(2, 2), 1)
	b := mustState(t, []int{2, 2, 2}, []int{0, 1}, fullAllowed(2, 3), 1)
	if _, err := IssueQuota([]*State{a, b}, AllRequests); err == nil {
		t.Fatal("expected shape mismatch error")
	}
}

// ---- helpers ----

func allSubsetRequests(n int) []map[int]bool {
	var out []map[int]bool
	for mask := 1; mask < (1 << n); mask++ {
		req := map[int]bool{}
		for l := 0; l < n; l++ {
			if mask&(1<<l) != 0 {
				req[l] = true
			}
		}
		out = append(out, req)
	}
	return out
}

// product returns every sequence of length length whose elements come from
// reqs (reqs^length), bounded to small inputs used by the tests.
func product(reqs []map[int]bool, length int) [][]map[int]bool {
	if length == 0 {
		return [][]map[int]bool{{}}
	}
	sub := product(reqs, length-1)
	var out [][]map[int]bool
	for _, req := range reqs {
		for _, s := range sub {
			seq := make([]map[int]bool, 0, length)
			seq = append(seq, req)
			seq = append(seq, s...)
			out = append(out, seq)
		}
	}
	return out
}

func plansEqual(a, b Plan) bool {
	if len(a.Written) != len(b.Written) || len(a.UpdateTarget) != len(b.UpdateTarget) ||
		len(a.MigrationTarget) != len(b.MigrationTarget) {
		return false
	}
	for i := range a.Written {
		if a.Written[i] != b.Written[i] {
			return false
		}
	}
	for k, v := range a.UpdateTarget {
		if b.UpdateTarget[k] != v {
			return false
		}
	}
	for k, v := range a.MigrationTarget {
		if b.MigrationTarget[k] != v {
			return false
		}
	}
	return true
}
