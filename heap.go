package younggc

import (
	"errors"
	"sort"
)

// Address layout for the small runtime. Nursery semispaces and the old
// generation occupy disjoint virtual ranges so a card number can be
// derived from an address without ambiguity.
const (
	nurseryBase uint64 = 0x1000_0000
	oldBase     uint64 = 0x4000_0000

	// ptrSlotSize is the width of an explicit pointer field.
	ptrSlotSize = 8

	defaultSpaceSize uint64 = 1 << 16
	defaultOldCap    uint64 = 1 << 16
	defaultCardSize  uint64 = 64
)

// ErrNurseryFull is returned when the active semispace cannot satisfy an
// allocation. Callers are expected to run a minor collection and retry.
var ErrNurseryFull = errors.New("younggc: nursery semispace is full")

// semiSpace is one half of the copying nursery.
type semiSpace struct {
	base uint64
	size uint64
	used uint64
}

func (s *semiSpace) alloc(size int) (uint64, bool) {
	need := uint64(size)
	if s.used+need > s.size {
		return 0, false
	}
	addr := s.base + s.used
	s.used += need
	return addr, true
}

func (s *semiSpace) reset() { s.used = 0 }

type nursery struct {
	spaces [2]*semiSpace
	cur    int
}

func newNursery(spaceSize uint64) *nursery {
	if spaceSize == 0 {
		spaceSize = defaultSpaceSize
	}
	return &nursery{spaces: [2]*semiSpace{
		{base: nurseryBase, size: spaceSize},
		{base: nurseryBase + spaceSize, size: spaceSize},
	}}
}

func (n *nursery) from() *semiSpace { return n.spaces[n.cur] }
func (n *nursery) to() *semiSpace   { return n.spaces[1-n.cur] }
func (n *nursery) swap()            { n.cur = 1 - n.cur }

// cardField is one indexed pointer field living in a particular old card.
type cardField struct {
	obj    *Object
	offset int
}

// oldGen is a bump-allocated region partitioned into fixed-size cards.
// Objects may span any number of cards; only the cards that actually
// contain pointer fields are indexed, so scanning a dirty card costs the
// fields in that card, never a walk over the whole old heap.
type oldGen struct {
	base     uint64
	cardSize uint64
	cap      uint64 // bytes, always a multiple of cardSize
	used     uint64

	dirty    []bool
	cardRefs [][]cardField
}

func newOldGen(capacity, cardSize uint64) *oldGen {
	if cardSize == 0 {
		cardSize = defaultCardSize
	}
	if capacity == 0 {
		capacity = defaultOldCap
	}
	if capacity < cardSize {
		capacity = cardSize
	}
	capacity = ((capacity + cardSize - 1) / cardSize) * cardSize
	cards := int(capacity / cardSize)
	return &oldGen{
		base:     oldBase,
		cardSize: cardSize,
		cap:      capacity,
		dirty:    make([]bool, cards),
		cardRefs: make([][]cardField, cards),
	}
}

func (g *oldGen) numCards() int { return len(g.dirty) }
func (g *oldGen) cardOf(addr uint64) (int, bool) {
	if addr < g.base || addr >= g.base+g.cap {
		return 0, false
	}
	return int((addr - g.base) / g.cardSize), true
}

func (g *oldGen) ensure(n uint64) {
	for g.used+n > g.cap {
		newCap := g.cap * 2
		newCards := int(newCap / g.cardSize)
		g.dirty = append(g.dirty, make([]bool, newCards-len(g.dirty))...)
		g.cardRefs = append(g.cardRefs, make([][]cardField, newCards-len(g.cardRefs))...)
		g.cap = newCap
	}
}

func (g *oldGen) alloc(size int) uint64 {
	g.ensure(uint64(size))
	addr := g.base + g.used
	g.used += uint64(size)
	return addr
}

// indexField records that one of obj's pointer fields lives in card c.
// The field is addressed by its byte offset so a multi-card object has
// each field discoverable from the single card that holds it.
func (g *oldGen) indexField(obj *Object, offset int, dirty bool) {
	addr := obj.addr + uint64(offset)
	c, ok := g.cardOf(addr)
	if !ok {
		return
	}
	g.cardRefs[c] = append(g.cardRefs[c], cardField{obj: obj, offset: offset})
	if dirty {
		g.dirty[c] = true
	}
}

// markDirtyField dirties the card holding one field and reports whether
// the address mapped into the old generation.
func (g *oldGen) markDirtyField(obj *Object, offset int) bool {
	c, ok := g.cardOf(obj.addr + uint64(offset))
	if !ok {
		return false
	}
	g.dirty[c] = true
	return true
}

func (g *oldGen) dirtyCards() []int {
	out := make([]int, 0, len(g.dirty))
	for c, d := range g.dirty {
		if d {
			out = append(out, c)
		}
	}
	sort.Ints(out)
	return out
}

func (g *oldGen) clearAllDirty() {
	for i := range g.dirty {
		g.dirty[i] = false
	}
}
