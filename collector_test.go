package younggc

import (
	"errors"
	"testing"
)

func newTestCollector(t *testing.T, cfg Config) *Collector {
	t.Helper()
	c, err := New(cfg)
	if err != nil {
		t.Fatalf("New(%+v): %v", cfg, err)
	}
	return c
}

// TestAllocValidation covers rejections of malformed pointer layouts.
func TestAllocValidation(t *testing.T) {
	c := newTestCollector(t, Config{})
	cases := []struct {
		name string
		size int
		offs []int
	}{
		{"negative size", -8, nil},
		{"zero size", 0, nil},
		{"offset past end", 16, []int{16}},
		{"unaligned offset", 24, []int{4}},
		{"duplicate offset", 24, []int{8, 8}},
		{"negative offset", 24, []int{-8}},
	}
	for _, tc := range cases {
		if _, err := c.Alloc(tc.size, tc.offs); err == nil {
			t.Fatalf("%s: expected error, got nil", tc.name)
		}
	}
	// Valid zero-field object.
	if _, err := c.Alloc(8, nil); err != nil {
		t.Fatalf("valid zero-field alloc: %v", err)
	}
}

// TestNurseryFull signals ErrNurseryFull when the semispace is exhausted.
func TestNurseryFull(t *testing.T) {
	c := newTestCollector(t, Config{SemispaceSize: 32})
	if _, err := c.Alloc(32, nil); err != nil {
		t.Fatalf("first alloc: %v", err)
	}
	_, err := c.Alloc(8, nil)
	if !errors.Is(err, ErrNurseryFull) {
		t.Fatalf("expected ErrNurseryFull, got %v", err)
	}
}

// TestCopyMovesLiveObjects verifies that a minor relocates survivors and
// reclaims unreachable young objects in allocation order.
func TestCopyMovesLiveObjects(t *testing.T) {
	c := newTestCollector(t, Config{PromotionAge: 100})
	a := c.MustAlloc(16, []int{0})
	b := c.MustAlloc(24, []int{0, 8})
	dead := c.MustAlloc(8, nil)

	rootA := c.NewRoot(a)
	rootB := c.NewRoot(b)
	if err := c.SetRef(b, 0, a); err != nil {
		t.Fatal(err)
	}
	_, _ = rootA, rootB

	oldA, oldB := a.Addr(), b.Addr()
	st := c.Minor()

	if got := st.Moved[a]; got == 0 || got == oldA {
		t.Fatalf("a should have a fresh address; old=%#x new=%#x", oldA, got)
	}
	if got := st.Moved[b]; got == 0 || got == oldB {
		t.Fatalf("b should have a fresh address; old=%#x new=%#x", oldB, got)
	}
	if len(st.Freed) != 1 || st.Freed[0] != dead {
		t.Fatalf("freed set = %v, want only dead", st.Freed)
	}
	if dead.Alive() {
		t.Fatal("dead object still marked alive")
	}
	if a.Addr() != st.Moved[a] || b.Addr() != st.Moved[b] {
		t.Fatal("handle addresses not updated")
	}
	if st.NurseryUsedAfter != 40 {
		t.Fatalf("nursery used after = %d, want 40", st.NurseryUsedAfter)
	}
}

// TestSharedReferenceMovedOnce checks a diamond: one object reachable by
// two paths is copied exactly once and both references alias it.
func TestSharedReferenceMovedOnce(t *testing.T) {
	c := newTestCollector(t, Config{PromotionAge: 100})
	shared := c.MustAlloc(8, nil)
	left := c.MustAlloc(16, []int{0})
	right := c.MustAlloc(16, []int{0})
	if err := c.SetRef(left, 0, shared); err != nil {
		t.Fatal(err)
	}
	if err := c.SetRef(right, 0, shared); err != nil {
		t.Fatal(err)
	}
	rootL := c.NewRoot(left)
	rootR := c.NewRoot(right)
	_ = rootL
	_ = rootR

	before := shared.Addr()
	st := c.Minor()
	after := st.Moved[shared]
	if after == 0 || after == before {
		t.Fatalf("shared should move once: before=%#x after=%#x", before, after)
	}
	if got, ok := left.RefAt(0); !ok || got != shared {
		t.Fatal("left no longer points at shared")
	}
	if got, ok := right.RefAt(0); !ok || got != shared {
		t.Fatal("right no longer points at shared")
	}
	// Only one survivor entry for the shared object.
	count := 0
	for o := range st.Moved {
		if o == shared {
			count++
		}
	}
	if count != 1 {
		t.Fatalf("shared appears %d times in Moved", count)
	}
}

// TestCycleCollect verifies that a young cycle reachable from a root
// survives, and one with no external root is freed.
func TestCycleCollect(t *testing.T) {
	c := newTestCollector(t, Config{PromotionAge: 100})
	x := c.MustAlloc(16, []int{0})
	y := c.MustAlloc(16, []int{0})
	_ = c.SetRef(x, 0, y)
	_ = c.SetRef(y, 0, x)
	c.NewRoot(x)

	p := c.MustAlloc(16, []int{0})
	q := c.MustAlloc(16, []int{0})
	_ = c.SetRef(p, 0, q)
	_ = c.SetRef(q, 0, p)

	st := c.Minor()
	if _, ok := st.Moved[x]; !ok {
		t.Fatal("rooted cycle x not moved")
	}
	if _, ok := st.Moved[y]; !ok {
		t.Fatal("rooted cycle y not moved")
	}
	if _, ok := st.Moved[p]; ok {
		t.Fatal("unrooted cycle p should be freed")
	}
	if len(st.Freed) != 2 {
		t.Fatalf("freed = %d, want 2 (p,q)", len(st.Freed))
	}
	if got, _ := x.RefAt(0); got != y {
		t.Fatal("cycle edge x->y broken")
	}
	if got, _ := y.RefAt(0); got != x {
		t.Fatal("cycle edge y->x broken")
	}
}

// TestPromotionAtAgeThreshold checks promotion happens exactly at the
// configured age and the promoted object lands in the old generation.
func TestPromotionAtAgeThreshold(t *testing.T) {
	c := newTestCollector(t, Config{PromotionAge: 2})
	o := c.MustAlloc(16, []int{0})
	c.NewRoot(o)

	st1 := c.Minor()
	if len(st1.Promoted) != 0 {
		t.Fatalf("promoted too early: %v", st1.Promoted)
	}
	if o.Gen() != Young || o.Age() != 1 {
		t.Fatalf("after one minor gen=%v age=%d", o.Gen(), o.Age())
	}
	st2 := c.Minor()
	if len(st2.Promoted) != 1 || st2.Promoted[0] != o {
		t.Fatalf("promoted set = %v", st2.Promoted)
	}
	if o.Gen() != Old {
		t.Fatalf("object gen = %v, want Old", o.Gen())
	}
	if o.Addr() != st2.Moved[o] {
		t.Fatal("promoted address mismatch")
	}
	// Old objects do not move again.
	st3 := c.Minor()
	if _, moved := st3.Moved[o]; moved {
		t.Fatal("old object moved in a later minor")
	}
	if o.Addr() != st2.Moved[o] {
		t.Fatal("old object address changed")
	}
}

// TestPromotedYoungEdgeFoundNextMinor is the key cross-generation case:
// a promoted object still references an object that was not promoted, and
// the next minor must discover that young target through the card table.
func TestPromotedYoungEdgeFoundNextMinor(t *testing.T) {
	c := newTestCollector(t, Config{PromotionAge: 2, CardSize: 64})

	// Parent is promoted on round two; child stays young because it is
	// allocated after the first minor.
	parent := c.MustAlloc(16, []int{0})
	c.NewRoot(parent)
	c.Minor()

	child := c.MustAlloc(16, nil) // alloc'd in to-space of round 1
	_ = c.SetRef(parent, 0, child)
	c.Minor() // round 2: parent promoted, child copied
	if parent.Gen() != Old {
		t.Fatalf("parent not promoted: %v", parent.Gen())
	}
	if child.Gen() != Young {
		t.Fatalf("child unexpectedly promoted: %v", child.Gen())
	}

	st := c.Minor() // round 3
	if _, ok := st.Moved[child]; !ok {
		t.Fatal("child not reached from promoted parent's young field")
	}
	if len(st.DirtyCards) == 0 {
		t.Fatal("promoted object's young edge did not dirty a card")
	}
	found := false
	for _, card := range st.ReadCards {
		if card == st.DirtyCards[0] {
			found = true
		}
	}
	if !found {
		t.Fatal("dirty card not read")
	}
	if got, _ := parent.RefAt(0); got != child {
		t.Fatal("parent->child reference broken")
	}
}

// TestOldObjectSpanningCards checks a large old object whose pointer
// fields fall in different cards: writing one field dirties only that
// card.
func TestOldObjectSpanningCards(t *testing.T) {
	c := newTestCollector(t, Config{PromotionAge: 1, CardSize: 64, OldCapacity: 64 * 16})
	// PromotionAge 1: promoted on first minor.
	big := c.MustAlloc(192, []int{0, 64, 128})
	c.NewRoot(big)
	c.Minor()
	if big.Gen() != Old {
		t.Fatalf("big not promoted: %v", big.Gen())
	}
	c0, _ := c.CardOf(big.Addr() + 0)
	c1, _ := c.CardOf(big.Addr() + 64)
	c2, _ := c.CardOf(big.Addr() + 128)
	if c0 == c1 || c1 == c2 {
		t.Fatalf("expected three distinct cards, got %d,%d,%d", c0, c1, c2)
	}

	// Clear tables by running a no-op minor with all old refs nil.
	st := c.Minor()
	if len(st.DirtyCards) != 0 {
		t.Fatalf("clean table expected, dirty=%v", st.DirtyCards)
	}

	young := c.MustAlloc(8, nil)
	if err := c.SetRef(big, 64, young); err != nil {
		t.Fatal(err)
	}
	st = c.Minor()
	if got := st.DirtyCards; len(got) != 1 || got[0] != c1 {
		t.Fatalf("dirty cards = %v, want [%d]", got, c1)
	}
	if st.CleanCards != c.CardCount()-1 {
		t.Fatalf("clean = %d of %d", st.CleanCards, c.CardCount())
	}
}

// TestCopyFieldsOverlap exercises a segment copy whose source and
// destination ranges overlap inside one object.
func TestCopyFieldsOverlap(t *testing.T) {
	c := newTestCollector(t, Config{PromotionAge: 1, CardSize: 32})
	dst := c.MustAlloc(64, []int{0, 8, 16, 24, 32, 40, 48, 56})
	vals := []*Object{
		c.MustAlloc(8, nil), c.MustAlloc(8, nil), c.MustAlloc(8, nil),
		c.MustAlloc(8, nil), c.MustAlloc(8, nil), c.MustAlloc(8, nil),
		c.MustAlloc(8, nil), c.MustAlloc(8, nil),
	}
	for i, off := range dst.PointerOffsets() {
		_ = c.SetRef(dst, off, vals[i])
	}
	// Copy slots 0..3 into slots 2..5 (overlap).
	if err := c.CopyFields(dst, dst, 0, 16, 32); err != nil {
		t.Fatal(err)
	}
	want := []*Object{vals[0], vals[1], vals[0], vals[1], vals[2], vals[3], vals[6], vals[7]}
	for i, off := range dst.PointerOffsets() {
		if got, _ := dst.RefAt(off); got != want[i] {
			t.Fatalf("slot %d = %v, want %v", i, got, want[i])
		}
	}
}

// TestCopyFieldsDirtyOnOldTarget copies young values into an old object
// via the bulk path and verifies the touched cards are dirtied and the
// young targets are found on the next minor.
func TestCopyFieldsDirtyOnOldTarget(t *testing.T) {
	c := newTestCollector(t, Config{PromotionAge: 1, CardSize: 64})
	dst := c.MustAlloc(16, []int{0})
	c.NewRoot(dst)
	c.MustAlloc(8, nil) // keep nursery non-empty
	c.Minor()           // dst promoted
	if dst.Gen() != Old {
		t.Fatalf("dst gen = %v", dst.Gen())
	}

	youngSrc := c.MustAlloc(16, []int{0})
	target := c.MustAlloc(8, nil)
	_ = c.SetRef(youngSrc, 0, target)
	c.NewRoot(youngSrc)
	if err := c.CopyFields(youngSrc, dst, 0, 0, 8); err != nil {
		t.Fatal(err)
	}
	if got, _ := dst.RefAt(0); got != target {
		t.Fatal("copy did not store the young reference")
	}
	st := c.Minor()
	if _, ok := st.Moved[target]; !ok {
		t.Fatal("young target written by CopyFields not found via dirty card")
	}
	if _, ok := st.Moved[youngSrc]; !ok {
		t.Fatal("rooted src not moved")
	}
}

// TestMostOldCardsStayClean builds many promoted objects spread over the
// old generation, touches one, and asserts the minor reads only the
// affected card rather than the whole heap.
func TestMostOldCardsStayClean(t *testing.T) {
	const n = 200
	c := newTestCollector(t, Config{PromotionAge: 1, CardSize: 64, OldCapacity: 64 * 400})
	objs := make([]*Object, n)
	for i := range objs {
		objs[i] = c.MustAlloc(32, []int{0})
		c.NewRoot(objs[i])
	}
	// All promoted in a heap large enough to hold them.
	c.Minor()
	for _, o := range objs {
		if o.Gen() != Old {
			t.Fatalf("object not promoted: %v", o.Gen())
		}
	}
	// A minor with no young pointers into old must read zero cards.
	st := c.Minor()
	if len(st.ReadCards) != 0 {
		t.Fatalf("expected no reads, got %v", st.ReadCards)
	}
	if st.CleanCards != c.CardCount() {
		t.Fatalf("clean = %d of %d", st.CleanCards, c.CardCount())
	}

	// Touch exactly one old object.
	young := c.MustAlloc(8, nil)
	c.NewRoot(young)
	if err := c.SetRef(objs[n/2], 0, young); err != nil {
		t.Fatal(err)
	}
	st = c.Minor()
	if len(st.ReadCards) != 1 {
		t.Fatalf("read cards = %v, want exactly one", st.ReadCards)
	}
	if st.CleanCards < c.CardCount()-2 {
		t.Fatalf("too few clean cards: %d of %d", st.CleanCards, c.CardCount())
	}
	if st.ScannedFields > 2 {
		t.Fatalf("scanned %d fields, expected ~1", st.ScannedFields)
	}
}

// TestSetRefRootsAreRewritten confirms a root slot follows the moved
// object and can be used as a live reference after several minors.
func TestSetRefRootsAreRewritten(t *testing.T) {
	c := newTestCollector(t, Config{PromotionAge: 100, SemispaceSize: 1024})
	o := c.MustAlloc(32, nil)
	slot := c.NewRoot(o)
	for i := 0; i < 5; i++ {
		st := c.Minor()
		if slot.Get() != o {
			t.Fatal("root slot lost its referent")
		}
		if slot.Get().Addr() != st.Moved[o] {
			t.Fatal("root slot address stale")
		}
	}
}

// TestSetRefRejectsUnknownField guards the offset checks on writes.
func TestSetRefRejectsUnknownField(t *testing.T) {
	c := newTestCollector(t, Config{})
	o := c.MustAlloc(16, []int{0})
	if err := c.SetRef(o, 8, nil); err == nil {
		t.Fatal("expected error writing non-pointer offset")
	}
	if err := c.CopyFields(o, o, 0, 0, -8); err == nil {
		t.Fatal("expected error for negative copy length")
	}
}

// TestCopyFieldsSkipsNonPointerSlots ensures byte ranges that do not map
// to a pointer field are ignored rather than corrupted.
func TestCopyFieldsSkipsNonPointerSlots(t *testing.T) {
	c := newTestCollector(t, Config{PromotionAge: 100})
	src := c.MustAlloc(32, []int{0, 24})
	dst := c.MustAlloc(32, []int{0, 8})
	v0 := c.MustAlloc(8, nil)
	v1 := c.MustAlloc(8, nil)
	_ = c.SetRef(src, 0, v0)
	_ = c.SetRef(src, 24, v1)
	if err := c.CopyFields(src, dst, 0, 0, 32); err != nil {
		t.Fatal(err)
	}
	if got, _ := dst.RefAt(0); got != v0 {
		t.Fatal("slot 0 not copied")
	}
	if got, ok := dst.RefAt(8); ok && got != nil {
		t.Fatal("slot 8 should be untouched")
	}
}
