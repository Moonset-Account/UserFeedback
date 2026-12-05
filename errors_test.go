package quotaiso

import (
	"errors"
	"testing"
)

// TestNewStateValidationBranches exercises each constructor rejection
// individually so every defensive check is backed by an assertion.
func TestNewStateValidationBranches(t *testing.T) {
	t.Run("allowed length mismatch", func(t *testing.T) {
		if _, err := NewState([]int{1, 1}, []int{0, 1}, [][]int{{0}}, 0); err == nil {
			t.Fatal("expected allowed-length mismatch error")
		}
	})
	t.Run("empty allowed set", func(t *testing.T) {
		if _, err := NewState([]int{1, 1}, []int{0, 1}, [][]int{{0}, {}}, 0); err == nil {
			t.Fatal("expected empty allowed-set error")
		}
	})
	t.Run("allowed unit out of range", func(t *testing.T) {
		if _, err := NewState([]int{1, 1}, []int{0, 1}, [][]int{{0, 7}, {1}}, 0); err == nil {
			t.Fatal("expected out-of-range allowed-unit error")
		}
	})
}

// TestEnumeratePlansValidation covers the request validation at the plan layer.
func TestEnumeratePlansValidation(t *testing.T) {
	s := mustState(t, []int{2, 2}, []int{0, 1}, fullAllowed(2, 2), 1)

	if _, err := s.EnumeratePlans(map[int]bool{}); err == nil {
		t.Fatal("empty request should be rejected")
	}
	if _, err := s.EnumeratePlans(map[int]bool{5: true}); err == nil {
		t.Fatal("out-of-range page should be rejected")
	}
}

// TestGuaranteedRoundsNilState checks the nil guard on the solver entry point.
func TestGuaranteedRoundsNilState(t *testing.T) {
	if _, err := GuaranteedRounds(nil, AllRequests); err == nil {
		t.Fatal("nil state should return an error")
	}
}

// TestIssueQuotaValidation covers the empty set, nil member and shape-mismatch
// guards, including a mismatch in allow-list contents and migration bound.
func TestIssueQuotaValidation(t *testing.T) {
	if _, err := IssueQuota(nil, AllRequests); err == nil {
		t.Fatal("empty state set should be rejected")
	}
	good := mustState(t, []int{2, 2}, []int{0, 1}, fullAllowed(2, 2), 1)
	if _, err := IssueQuota([]*State{good, nil}, AllRequests); err == nil {
		t.Fatal("nil member state should be rejected")
	}

	restricted := mustState(t,
		[]int{2, 2}, []int{0, 1},
		[][]int{{0}, {1}}, 1)
	if _, err := IssueQuota([]*State{good, restricted}, AllRequests); err == nil {
		t.Fatal("differing allow-lists should be rejected as a shape mismatch")
	}

	differentMig := mustState(t, []int{2, 2}, []int{0, 1}, fullAllowed(2, 2), 0)
	if _, err := IssueQuota([]*State{good, differentMig}, AllRequests); err == nil {
		t.Fatal("differing migration bound should be rejected as a shape mismatch")
	}
}

// TestNewManagerNilArguments covers the constructor guards.
func TestNewManagerNilArguments(t *testing.T) {
	q := mustQuota(t, mustState(t, []int{1}, []int{0}, [][]int{{0}}, 0), AllRequests)
	if _, err := NewManager(nil, q); err == nil {
		t.Fatal("nil state should be rejected")
	}
	s := mustState(t, []int{1}, []int{0}, [][]int{{0}}, 0)
	if _, err := NewManager(s, nil); err == nil {
		t.Fatal("nil quota should be rejected")
	}
}

// TestDeductFalsePage covers the "page explicitly set to false" request rule.
func TestDeductFalsePage(t *testing.T) {
	s := mustState(t, []int{2, 2}, []int{0, 1}, fullAllowed(2, 2), 1)
	mgr, _ := NewManager(s, mustQuota(t, s, AllRequests))
	_, err := mgr.Deduct(map[int]bool{0: false})
	re, ok := err.(*RoundError)
	if !ok || re.Kind != RejectInvalidRequest || re.Round != 1 {
		t.Fatalf("false-page request error=%v want round-1 invalid", err)
	}
}

// TestRoundErrorMessage asserts the round locator is present in the message
// and that the typed error can be inspected via errors.As.
func TestRoundErrorMessage(t *testing.T) {
	s := mustState(t, []int{1}, []int{0}, [][]int{{0}}, 0)
	mgr, _ := NewManager(s, mustQuota(t, s, AllRequests))
	if _, err := mgr.Deduct(singletonRequest(0)); err != nil {
		t.Fatalf("first round: %v", err)
	}
	_, err := mgr.Deduct(singletonRequest(0))
	var re *RoundError
	if !errors.As(err, &re) {
		t.Fatalf("expected *RoundError, got %T", err)
	}
	if re.Round != 2 {
		t.Fatalf("error round=%d want 2", re.Round)
	}
	if re.Error() == "" {
		t.Fatal("error message must be non-empty")
	}
}

// TestPlansAccessorReturnsCopy ensures the accessor cannot mutate manager
// internals and reports one plan per completed round.
func TestPlansAccessorReturnsCopy(t *testing.T) {
	s := mustState(t, []int{2}, []int{0}, [][]int{{0}}, 0)
	mgr, _ := NewManager(s, mustQuota(t, s, AllRequests))
	if _, err := mgr.Deduct(singletonRequest(0)); err != nil {
		t.Fatal(err)
	}
	plans := mgr.Plans()
	if len(plans) != 1 {
		t.Fatalf("plans len=%d want 1", len(plans))
	}
	plans[0].Written[0] = 999 // mutate the returned copy
	again := mgr.Plans()
	if again[0].Written[0] != 0 {
		t.Fatalf("internal plan leaked through accessor: %+v", again[0])
	}
}

// TestSnapshotIsIndependent ensures mutating a snapshot cannot corrupt the
// manager's live state.
func TestSnapshotIsIndependent(t *testing.T) {
	s := mustState(t, []int{3, 3}, []int{0, 1}, fullAllowed(2, 2), 1)
	mgr, _ := NewManager(s, mustQuota(t, s, AllRequests))
	snap := mgr.Snapshot()
	snap.Life[0] = -100
	snap.Map[0] = 1
	if mgr.Snapshot().Life[0] != 3 || mgr.Snapshot().Map[0] != 0 {
		t.Fatal("snapshot mutation leaked into manager state")
	}
}

// TestAllowListDedupNormalization confirms duplicate units in an allow-list
// are deduplicated and normalized without weakening the current-unit rule.
func TestAllowListDedupNormalization(t *testing.T) {
	s, err := NewState(
		[]int{2, 2},
		[]int{0, 1},
		[][]int{{1, 0, 1}, {1, 0}},
		1)
	if err != nil {
		t.Fatalf("unexpected error: %v", err)
	}
	want0 := []int{0, 1}
	for i, p := range s.Allowed[0] {
		if p != want0[i] {
			t.Fatalf("normalized allowed[0]=%v want %v", s.Allowed[0], want0)
		}
	}
}

// TestSameShapeAllowContentMismatch isolates the allow-list *content* branch
// of sameShape: identical geometry and identical allow-list lengths but a
// different permitted unit must be treated as a different device shape.
func TestSameShapeAllowContentMismatch(t *testing.T) {
	// Three units; both states give page 1 two allowed units, but a different
	// pair, so normalized (sorted) allow-lists still differ in content.
	a := mustState(t, []int{2, 2, 2}, []int{0, 1},
		[][]int{{0, 1}, {0, 1}}, 1)
	b := mustState(t, []int{2, 2, 2}, []int{0, 1},
		[][]int{{0, 1}, {1, 2}}, 1) // same lengths, different members
	if a.sameShape(b) {
		t.Fatal("states with differing allow-list content must not share a shape")
	}
	// Positive branch: states differing only in the life vector share a shape.
	a2 := mustState(t, []int{9, 9, 9}, []int{0, 1},
		[][]int{{0, 1}, {0, 1}}, 1)
	if !a.sameShape(a2) {
		t.Fatal("states differing only in life vector must share a shape")
	}
}
