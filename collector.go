package younggc

import (
	"errors"
	"fmt"
	"sort"
)

// Config tunes the small runtime. Zero values select defaults.
type Config struct {
	// SemispaceSize is the byte capacity of each nursery half.
	SemispaceSize uint64
	// OldCapacity is the initial byte capacity of the old generation.
	OldCapacity uint64
	// CardSize is the fixed old-generation card granularity.
	CardSize uint64
	// PromotionAge is the number of minor collections an object must
	// survive before it is promoted. Must be >= 1.
	PromotionAge int
}

// MinorStats is the observable result of one minor collection.
type MinorStats struct {
	// Moved maps every live young survivor to its new address. Promoted
	// objects appear here with their old-generation address.
	Moved map[*Object]uint64
	// Freed contains young objects reclaimed in this collection, in
	// allocation order.
	Freed []*Object
	// Promoted contains objects promoted out of the nursery this round.
	Promoted []*Object
	// DirtyCards are the old card numbers that were dirty at the start
	// of this collection and therefore scanned as roots, sorted
	// ascending.
	DirtyCards []int
	// ReadCards lists the old cards whose pointer fields were actually
	// read during this collection. It is a subset of DirtyCards and is
	// what proves the collector did not sweep the whole old heap.
	ReadCards []int
	// NextDirtyCards are the cards left dirty at the end of the round
	// because they hold an old->young reference that the next minor must
	// rescan.
	NextDirtyCards []int
	// CleanCards is the number of old-generation cards that were not
	// scanned this collection.
	CleanCards int
	// ScannedFields counts old pointer fields inspected via dirty cards.
	ScannedFields int
	// NurseryUsedAfter is live bytes in the new semispace.
	NurseryUsedAfter uint64
	// OldUsedAfter is bytes occupied in the old generation.
	OldUsedAfter uint64
}

// Collector is a small copying young-generation collector over a fixed
// card table.
type Collector struct {
	cfg     Config
	nursery *nursery
	old     *oldGen

	roots   []*RootSlot
	objects []*Object

	// remembered holds old objects that currently contain at least one
	// young reference. It is the only place the collector looks for
	// old->young edges besides dirty cards; the rest of the old
	// generation is never touched.
	remembered map[*Object]bool
}

// New builds a collector. It returns an error for nonsensical configs.
func New(cfg Config) (*Collector, error) {
	if cfg.PromotionAge < 1 {
		cfg.PromotionAge = 2
	}
	space := cfg.SemispaceSize
	if space == 0 {
		space = defaultSpaceSize
	}
	if space < ptrSlotSize {
		return nil, fmt.Errorf("younggc: semispace %d smaller than one pointer slot", space)
	}
	cardSize := cfg.CardSize
	if cardSize == 0 {
		cardSize = defaultCardSize
	}
	if cardSize < ptrSlotSize {
		return nil, fmt.Errorf("younggc: card size %d smaller than one pointer slot", cardSize)
	}
	return &Collector{
		cfg:        cfg,
		nursery:    newNursery(space),
		old:        newOldGen(cfg.OldCapacity, cardSize),
		remembered: map[*Object]bool{},
	}, nil
}

// NewRoot registers a root slot. Root slots are scanned on every minor
// collection; a slot's Ref always names the current location of the
// referent.
func (c *Collector) NewRoot(ref *Object) *RootSlot {
	s := &RootSlot{Ref: ref}
	c.roots = append(c.roots, s)
	return s
}

// Alloc creates a young object of the given size with pointer fields at
// the supplied byte offsets. Offsets must be distinct, non-negative,
// aligned to pointer width and leave room for a full pointer slot.
func (c *Collector) Alloc(size int, ptrOffsets []int) (*Object, error) {
	if size <= 0 {
		return nil, fmt.Errorf("younggc: object size must be positive, got %d", size)
	}
	seen := map[int]bool{}
	for _, off := range ptrOffsets {
		if off < 0 || off > size-ptrSlotSize {
			return nil, fmt.Errorf("younggc: pointer offset %d outside object of size %d", off, size)
		}
		if off%ptrSlotSize != 0 {
			return nil, fmt.Errorf("younggc: pointer offset %d not aligned to %d", off, ptrSlotSize)
		}
		if seen[off] {
			return nil, fmt.Errorf("younggc: duplicate pointer offset %d", off)
		}
		seen[off] = true
	}
	addr, ok := c.nursery.from().alloc(size)
	if !ok {
		return nil, ErrNurseryFull
	}
	o := &Object{
		size:       size,
		ptrOffsets: append([]int(nil), ptrOffsets...),
		refs:       make([]*Object, len(ptrOffsets)),
		gen:        Young,
		addr:       addr,
		alive:      true,
	}
	c.objects = append(c.objects, o)
	return o, nil
}

// MustAlloc is Alloc that panics on error. Intended for tests and setup.
func (c *Collector) MustAlloc(size int, ptrOffsets []int) *Object {
	o, err := c.Alloc(size, ptrOffsets)
	if err != nil {
		panic(err)
	}
	return o
}

// SetRef writes a single pointer field, mirroring a one-slot store. If
// the owning object is old and the value is young, the containing card
// is dirtied and the object is remembered so a later minor finds it.
func (c *Collector) SetRef(o *Object, offset int, ref *Object) error {
	i := o.fieldIndex(offset)
	if i < 0 {
		return fmt.Errorf("younggc: object has no pointer field at offset %d", offset)
	}
	o.refs[i] = ref
	c.noteWrite(o, offset, ref)
	c.reconcileRemembered(o)
	return nil
}

// CopyFields copies a run of pointer fields from src to dst, starting at
// srcOff and dstOff, for length bytes. It models a segment move with
// overlap: all source values are snapshotted before any write, giving
// memmove semantics even when the ranges alias. Only byte offsets that
// are pointer fields on both objects are transferred. Young values
// written into old cards dirty those cards.
func (c *Collector) CopyFields(src, dst *Object, srcOff, dstOff, length int) error {
	if length < 0 {
		return errors.New("younggc: negative copy length")
	}
	if srcOff < 0 || dstOff < 0 {
		return fmt.Errorf("younggc: negative copy offset src=%d dst=%d", srcOff, dstOff)
	}
	type pair struct {
		dst int
		val *Object
	}
	var pending []pair
	for p := 0; p+ptrSlotSize <= length; p += ptrSlotSize {
		so, do := srcOff+p, dstOff+p
		si, di := src.fieldIndex(so), dst.fieldIndex(do)
		if si < 0 || di < 0 {
			continue
		}
		pending = append(pending, pair{dst: do, val: src.refs[si]})
	}
	for _, q := range pending {
		i := dst.fieldIndex(q.dst)
		dst.refs[i] = q.val
		c.noteWrite(dst, q.dst, q.val)
	}
	c.reconcileRemembered(dst)
	return nil
}

// noteWrite applies the old-generation write barrier for one field.
func (c *Collector) noteWrite(owner *Object, offset int, val *Object) {
	if owner.gen != Old || val == nil || val.gen != Young {
		return
	}
	c.old.markDirtyField(owner, offset)
}

// reconcileRemembered keeps the remembered set exact for one old object.
func (c *Collector) reconcileRemembered(o *Object) {
	if o == nil || o.gen != Old {
		return
	}
	if o.anyYoungRef() {
		c.remembered[o] = true
		return
	}
	delete(c.remembered, o)
}

// Minor performs one copying minor collection.
func (c *Collector) Minor() MinorStats {
	stats := MinorStats{Moved: map[*Object]uint64{}}

	// Clear per-round move flags for everything still tracked.
	for _, o := range c.objects {
		o.moved = false
		o.promoted = false
	}

	to := c.nursery.to()
	to.reset()

	var work []*Object
	visit := func(o *Object) {
		if o == nil || !o.alive || o.gen != Young || o.moved {
			return
		}
		c.moveYoung(o, &stats)
		// Every moved object (copied or promoted) is scanned for
		// outgoing references, because promotion does not stop a
		// promoted object from still holding young pointers.
		work = append(work, o)
	}

	// 1. Roots.
	for _, s := range c.roots {
		visit(s.Ref)
	}

	// 2. Dirty old cards: inspect only the fields those cards index.
	startDirty := c.old.dirtyCards()
	stats.DirtyCards = append([]int(nil), startDirty...)
	readCards := map[int]bool{}
	for _, card := range startDirty {
		for _, f := range c.old.cardRefs[card] {
			stats.ScannedFields++
			readCards[card] = true
			visit(f.obj.ref(f.offset))
		}
	}

	// 3. Transitive scan of survivors (Cheney style), including young
	// edges out of freshly promoted objects. Handles make forward
	// references automatic, so the scan only has to reach targets.
	for i := 0; i < len(work); i++ {
		o := work[i]
		for _, r := range o.refs {
			visit(r)
		}
	}

	// 4. Recompute the remembered set and the dirty table for the next
	// round. Only remembered old objects are inspected, never the whole
	// old heap.
	c.old.clearAllDirty()
	for o := range c.remembered {
		if !o.alive || o.gen != Old {
			delete(c.remembered, o)
			continue
		}
		for i, r := range o.refs {
			if r != nil && r.gen == Young {
				c.old.markDirtyField(o, o.ptrOffsets[i])
			}
		}
		if !o.anyYoungRef() {
			delete(c.remembered, o)
		}
	}

	// 5. Freed set, computed in allocation order, then drop dead objects.
	stats.Freed = c.collectGarbage()

	// 6. Flip nursery: the to-space becomes the new allocation area.
	c.nursery.swap()
	stats.NurseryUsedAfter = c.nursery.from().used

	stats.NextDirtyCards = c.old.dirtyCards()
	stats.ReadCards = sortedCards(readCards)
	stats.CleanCards = c.old.numCards() - len(stats.ReadCards)
	stats.OldUsedAfter = c.old.used
	return stats
}

// moveYoung copies one young object to to-space or promotes it. If the
// semispace cannot hold the survivor, the object is promoted instead, a
// standard evacuation-failure fallback.
func (c *Collector) moveYoung(o *Object, stats *MinorStats) {
	o.age++
	promote := o.age >= c.cfg.PromotionAge
	var addr uint64
	if !promote {
		var ok bool
		addr, ok = c.nursery.to().alloc(o.size)
		if !ok {
			promote = true
		}
	}
	if promote {
		addr = c.old.alloc(o.size)
		o.addr = addr
		o.gen = Old
		o.promoted = true
		stats.Promoted = append(stats.Promoted, o)
		// Index the new old object's pointer fields by card so future
		// dirty scans can find each field without walking the object.
		for i, off := range o.ptrOffsets {
			c.old.indexField(o, off, o.refs[i] != nil && o.refs[i].gen == Young)
		}
		if o.anyYoungRef() {
			c.remembered[o] = true
		}
	} else {
		o.addr = addr
	}
	o.moved = true
	stats.Moved[o] = o.addr
}

// collectGarbage marks unreached young objects dead and returns them in
// allocation order.
func (c *Collector) collectGarbage() []*Object {
	var freed []*Object
	kept := c.objects[:0]
	for _, o := range c.objects {
		if o.gen == Young && !o.moved {
			o.alive = false
			freed = append(freed, o)
			continue
		}
		kept = append(kept, o)
	}
	c.objects = kept
	return freed
}

func sortedCards(m map[int]bool) []int {
	out := make([]int, 0, len(m))
	for k := range m {
		out = append(out, k)
	}
	sort.Ints(out)
	return out
}

// CardCount is the current number of old-generation cards.
func (c *Collector) CardCount() int { return c.old.numCards() }

// CardSize is the configured old-generation card granularity.
func (c *Collector) CardSize() uint64 { return c.old.cardSize }

// CardOf returns the card number containing an address.
func (c *Collector) CardOf(addr uint64) (int, bool) { return c.old.cardOf(addr) }

// NurseryUsed is live bytes in the current semispace.
func (c *Collector) NurseryUsed() uint64 { return c.nursery.from().used }

// OldUsed is bytes occupied in the old generation.
func (c *Collector) OldUsed() uint64 { return c.old.used }

// RememberedCount is the size of the old->young remembered set.
func (c *Collector) RememberedCount() int { return len(c.remembered) }
