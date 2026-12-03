package younggc

import (
	"math/rand"
	"testing"
)

// shadowState is the test-side model: handles we own plus the root slots.
type shadowState struct {
	c     *Collector
	rng   *rand.Rand
	objs  []*Object
	slots []*RootSlot
}

func (s *shadowState) aliveWithFields() *Object {
	var cand []*Object
	for _, o := range s.objs {
		if o.Alive() && o.Size() > 0 && len(o.PointerOffsets()) > 0 {
			cand = append(cand, o)
		}
	}
	if len(cand) == 0 {
		return nil
	}
	return cand[s.rng.Intn(len(cand))]
}

func (s *shadowState) aliveAny() *Object {
	var cand []*Object
	for _, o := range s.objs {
		if o.Alive() {
			cand = append(cand, o)
		}
	}
	if len(cand) == 0 {
		return nil
	}
	return cand[s.rng.Intn(len(cand))]
}

func (s *shadowState) alloc() {
	size := 8 * (s.rng.Intn(4) + 1)
	offsets := []int{}
	for off := 0; off+ptrSlotSize <= size; off += ptrSlotSize {
		if s.rng.Intn(3) == 0 {
			offsets = append(offsets, off)
		}
	}
	o, err := s.c.Alloc(size, offsets)
	if err == ErrNurseryFull {
		s.c.Minor()
		o, err = s.c.Alloc(size, offsets)
	}
	if err != nil {
		panic(err)
	}
	s.objs = append(s.objs, o)
	if s.rng.Intn(6) == 0 {
		s.slots = append(s.slots, s.c.NewRoot(o))
	}
}

func (s *shadowState) setRef() {
	owner := s.aliveWithFields()
	if owner == nil {
		return
	}
	offs := owner.PointerOffsets()
	off := offs[s.rng.Intn(len(offs))]
	var target *Object
	if s.rng.Intn(4) != 0 {
		target = s.aliveAny()
	}
	if target == nil {
		_ = s.c.SetRef(owner, off, nil)
		return
	}
	_ = s.c.SetRef(owner, off, target)
}

func (s *shadowState) copyFields() {
	src := s.aliveWithFields()
	dst := s.aliveWithFields()
	if src == nil || dst == nil {
		return
	}
	sOffs := src.PointerOffsets()
	dOffs := dst.PointerOffsets()
	so := sOffs[s.rng.Intn(len(sOffs))]
	do := dOffs[s.rng.Intn(len(dOffs))]
	length := ptrSlotSize * (s.rng.Intn(4) + 1)
	_ = s.c.CopyFields(src, dst, so, do, length)
}

func (s *shadowState) churnRoot() {
	if len(s.slots) == 0 {
		return
	}
	slot := s.slots[s.rng.Intn(len(s.slots))]
	if s.rng.Intn(2) == 0 {
		slot.Ref = nil
	} else {
		slot.Ref = s.aliveAny()
	}
}

// reachable walks the object graph from root slots plus every old
// object. The old generation is never collected by a minor, so each old
// object is effectively a root for young reachability.
func (s *shadowState) reachable() map[*Object]bool {
	seen := map[*Object]bool{}
	var walk func(o *Object)
	walk = func(o *Object) {
		if o == nil || !o.Alive() || seen[o] {
			return
		}
		seen[o] = true
		for _, off := range o.PointerOffsets() {
			r, _ := o.RefAt(off)
			walk(r)
		}
	}
	for _, slot := range s.slots {
		walk(slot.Ref)
	}
	for _, o := range s.objs {
		if o.Alive() && o.Gen() == Old {
			walk(o)
		}
	}
	return seen
}

func TestRandomizedShadowModel(t *testing.T) {
	for _, cfg := range []Config{
		{PromotionAge: 2, SemispaceSize: 2048, CardSize: 64, OldCapacity: 64 * 64},
		{PromotionAge: 1, SemispaceSize: 1024, CardSize: 32, OldCapacity: 64 * 16},
		{PromotionAge: 3, SemispaceSize: 4096, CardSize: 128, OldCapacity: 64 * 128},
	} {
		rng := rand.New(rand.NewSource(0x5eed))
		c, err := New(cfg)
		if err != nil {
			t.Fatalf("New(%+v): %v", cfg, err)
		}
		s := &shadowState{c: c, rng: rng}
		for step := 0; step < 400; step++ {
			switch rng.Intn(10) {
			case 0, 1, 2, 3:
				s.alloc()
			case 4, 5, 6:
				s.setRef()
			case 7:
				s.copyFields()
			case 8:
				s.churnRoot()
			case 9:
				verifyRound(t, c, s, cfg, step)
			}
		}
		for i := 0; i < 3; i++ {
			verifyRound(t, c, s, cfg, 1000+i)
		}
	}
}

func verifyRound(t *testing.T, c *Collector, s *shadowState, cfg Config, step int) {
	t.Helper()
	preGen := make(map[*Object]Gen, len(s.objs))
	preAddr := make(map[*Object]uint64, len(s.objs))
	for _, o := range s.objs {
		if o.Alive() {
			preGen[o] = o.Gen()
			preAddr[o] = o.Addr()
		}
	}
	st := c.Minor()
	reach := s.reachable()

	// Moved must be exactly the young objects that were reachable at the
	// start of this round.
	expected := map[*Object]bool{}
	for _, o := range s.objs {
		if g, ok := preGen[o]; ok && g == Young && reach[o] {
			expected[o] = true
		}
	}
	for o := range expected {
		if _, ok := st.Moved[o]; !ok {
			t.Fatalf("step %d: reachable young %p missing from Moved", step, o)
		}
	}
	for o := range st.Moved {
		if !expected[o] {
			t.Fatalf("step %d: unexpected object %p in Moved", step, o)
		}
	}

	// Freed must be exactly the young objects no longer reachable.
	freedSet := map[*Object]bool{}
	for _, o := range st.Freed {
		freedSet[o] = true
	}
	for _, o := range s.objs {
		g, was := preGen[o]
		if !was {
			continue
		}
		if g == Young && !reach[o] {
			if !freedSet[o] {
				t.Fatalf("step %d: unreachable young %p not freed", step, o)
			}
			if o.Alive() {
				t.Fatalf("step %d: freed object still alive", step)
			}
		} else {
			if !o.Alive() {
				t.Fatalf("step %d: live object %p reported dead", step, o)
			}
		}
	}
	for o := range freedSet {
		if preGen[o] != Young {
			t.Fatalf("step %d: freed non-young object %p", step, o)
		}
	}

	// Old objects never move or die during a minor collection.
	for _, o := range s.objs {
		if g, ok := preGen[o]; ok && g == Old {
			if o.Addr() != preAddr[o] {
				t.Fatalf("step %d: old object moved %#x -> %#x", step, preAddr[o], o.Addr())
			}
			if !o.Alive() {
				t.Fatalf("step %d: old object died", step)
			}
		}
	}

	// Survivors of this round must have distinct addresses.
	addrSeen := map[uint64]bool{}
	for o := range st.Moved {
		a := o.Addr()
		if addrSeen[a] {
			t.Fatalf("step %d: duplicate survivor address %#x", step, a)
		}
		addrSeen[a] = true
	}

	// Generation and promotion invariants.
	for o := range st.Moved {
		if o.Gen() == Young && o.Age() >= cfg.PromotionAge {
			t.Fatalf("step %d: object at age %d still young (threshold %d)", step, o.Age(), cfg.PromotionAge)
		}
	}
	if len(st.Promoted) > 0 {
		for _, o := range st.Promoted {
			if o.Gen() != Old {
				t.Fatalf("step %d: promoted object not old", step)
			}
		}
	}

	// The card table must be self-consistent.
	if st.CleanCards != c.CardCount()-len(st.ReadCards) {
		t.Fatalf("step %d: clean=%d cardCount=%d read=%d", step, st.CleanCards, c.CardCount(), len(st.ReadCards))
	}
	for _, card := range st.ReadCards {
		found := false
		for _, d := range st.DirtyCards {
			if d == card {
				found = true
				break
			}
		}
		if !found {
			t.Fatalf("step %d: read card %d was not dirty at start", step, card)
		}
	}
	// Every old->young edge must be visible to the next round via a
	// dirty card.
	nextDirty := map[int]bool{}
	for _, card := range st.NextDirtyCards {
		nextDirty[card] = true
	}
	for _, o := range s.objs {
		if !o.Alive() || o.Gen() != Old {
			continue
		}
		for _, off := range o.PointerOffsets() {
			r, _ := o.RefAt(off)
			if r != nil && r.Gen() == Young {
				card, ok := c.CardOf(o.Addr() + uint64(off))
				if !ok || !nextDirty[card] {
					t.Fatalf("step %d: old->young edge in card %d not marked dirty for next round", step, card)
				}
			}
		}
	}
	// A minor must never read more cards than were dirty.
	if len(st.ReadCards) > len(st.DirtyCards) {
		t.Fatalf("step %d: read %d cards > dirty %d", step, len(st.ReadCards), len(st.DirtyCards))
	}
}
