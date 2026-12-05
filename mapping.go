package pagemap

import (
	"fmt"
	"sort"
)

// Root is an immutable, complete mapping snapshot for one published version.
// Instances are never mutated after publication; a commit builds a fresh Root.
type Root struct {
	id       VersionID
	parent   VersionID
	pageSize uint64
	// sizes is the fixed logical length of every object. It is carried forward
	// unchanged by hole punching, so logical length always stays as input.
	sizes map[ObjectID]uint64
	// extents sorted by (Object, LogStart); within one object intervals are
	// disjoint and ordered.
	extents []Extent
	// pages is the set of physical pages referenced by any extent.
	pages map[PageID]struct{}
}

// ID returns the version id.
func (r *Root) ID() VersionID { return r.id }

// Parent returns the previous version id (0 for the baseline).
func (r *Root) Parent() VersionID { return r.parent }

// PageSize returns the physical page size of this root.
func (r *Root) PageSize() uint64 { return r.pageSize }

// ObjectSize returns the fixed logical length of obj.
func (r *Root) ObjectSize(obj ObjectID) (uint64, bool) {
	s, ok := r.sizes[obj]
	return s, ok
}

// ObjectIDs returns all known object ids in ascending order.
func (r *Root) ObjectIDs() []ObjectID {
	out := make([]ObjectID, 0, len(r.sizes))
	for id := range r.sizes {
		out = append(out, id)
	}
	sort.Slice(out, func(i, j int) bool { return out[i] < out[j] })
	return out
}

// Extents returns a copy of all extents of obj in logical order. Hole ranges
// are simply absent from the returned list.
func (r *Root) Extents(obj ObjectID) []Extent {
	out := make([]Extent, 0)
	for _, e := range r.extents {
		if e.Object == obj {
			out = append(out, e)
		}
	}
	return out
}

// allExtents returns the internal ordered slice (callers must not mutate).
func (r *Root) allExtents() []Extent { return r.extents }

// referencesPage reports whether any extent in this root maps bytes into p.
func (r *Root) referencesPage(p PageID) bool {
	_, ok := r.pages[p]
	return ok
}

// newBaselineRoot builds and validates the initial root from input mappings.
func newBaselineRoot(pageSize uint64, initial *InitialState) (*Root, error) {
	if initial == nil {
		return nil, ErrInitialRequired
	}
	if pageSize == 0 {
		pageSize = DefaultPageSize
	}
	if len(initial.Sizes) == 0 && len(initial.Extents) > 0 {
		return nil, fmt.Errorf("pagemap: extents require object sizes")
	}
	r := &Root{
		id:       1,
		parent:   0,
		pageSize: pageSize,
		sizes:    make(map[ObjectID]uint64, len(initial.Sizes)),
		pages:    make(map[PageID]struct{}),
	}
	for obj, size := range initial.Sizes {
		if size == 0 {
			return nil, fmt.Errorf("pagemap: object %d has zero logical size", obj)
		}
		r.sizes[obj] = size
	}
	// Copy and sort extents by object then logical start.
	r.extents = make([]Extent, len(initial.Extents))
	copy(r.extents, initial.Extents)
	sortExtents(r.extents)

	// Validate every extent against logical size and physical page geometry.
	pageIntervals := make(map[PageID][]PhysicalRange)
	for i := range r.extents {
		e := r.extents[i]
		if e.Length == 0 {
			return nil, fmt.Errorf("pagemap: zero-length extent for object %d at %d", e.Object, e.LogStart)
		}
		size, ok := r.sizes[e.Object]
		if !ok {
			return nil, fmt.Errorf("pagemap: extent references unknown object %d", e.Object)
		}
		if e.LogStart > size || e.Length > size-e.LogStart {
			return nil, fmt.Errorf("%w: object %d extent [%d,+%d) exceeds size %d",
				ErrMappingCorrupt, e.Object, e.LogStart, e.Length, size)
		}
		if e.PhysOff > pageSize || e.Length > pageSize-e.PhysOff {
			return nil, fmt.Errorf("%w: page %d interval [%d,+%d) outside page size %d",
				ErrMappingCorrupt, e.Page, e.PhysOff, e.Length, pageSize)
		}
		// Logical intervals of one object must be disjoint (mapping input is a
		// fragment table, not overlapping ranges). Extents are sorted by
		// (Object, LogStart), so comparing against earlier extents suffices.
		for j := 0; j < i; j++ {
			o := r.extents[j]
			if o.Object == e.Object &&
				intervalsOverlap(e.LogStart, e.LogEnd(), o.LogStart, o.LogEnd()) {
				return nil, fmt.Errorf("pagemap: overlapping logical extents for object %d", e.Object)
			}
		}
		// Physical intervals inside one page must be disjoint across ALL objects:
		// packed tails share a page but never overlap bytes.
		for _, pr := range pageIntervals[e.Page] {
			if intervalsOverlap(e.PhysOff, e.PhysEnd(), pr.PhysOff, pr.PhysOff+pr.Length) {
				return nil, fmt.Errorf("pagemap: overlapping physical intervals in page %d", e.Page)
			}
		}
		pageIntervals[e.Page] = append(pageIntervals[e.Page], PhysicalRange{
			Object: e.Object, PhysOff: e.PhysOff, Length: e.Length,
		})
		r.pages[e.Page] = struct{}{}
	}
	return r, nil
}

func sortExtents(es []Extent) {
	sort.SliceStable(es, func(i, j int) bool {
		if es[i].Object != es[j].Object {
			return es[i].Object < es[j].Object
		}
		return es[i].LogStart < es[j].LogStart
	})
}

func intervalsOverlap(aStart, aEnd, bStart, bEnd uint64) bool {
	return aStart < bEnd && bStart < aEnd
}

// applyHoles returns a fresh root derived from parent with all holes punched.
// The parent is never mutated. Holes in one batch are applied in order; the
// batch is atomic at commit level (one new root).
func applyHoles(parent *Root, holes []Hole) (*Root, error) {
	nr := &Root{
		id:       0, // assigned by Store
		parent:   parent.id,
		pageSize: parent.pageSize,
		sizes:    parent.sizes, // sizes are immutable and shared read-only
		extents:  make([]Extent, 0, len(parent.extents)+len(holes)*2),
		pages:    make(map[PageID]struct{}),
	}
	// Deep-copy extents so splitting never aliases the parent slice.
	nr.extents = append(nr.extents, parent.extents...)

	for _, h := range holes {
		if err := punchOne(nr, h); err != nil {
			return nil, err
		}
	}
	sortExtents(nr.extents)
	for _, e := range nr.extents {
		nr.pages[e.Page] = struct{}{}
	}
	return nr, nil
}

// punchOne removes [h.Start,h.End) of h.Object from r, splitting overlapping
// extents into the surviving left/right pieces with adjusted physical offsets.
func punchOne(r *Root, h Hole) error {
	size, ok := r.sizes[h.Object]
	if !ok {
		return fmt.Errorf("%w: %d", ErrUnknownObject, h.Object)
	}
	if h.Start >= h.End {
		return fmt.Errorf("%w: object %d [%d,%d)", ErrInvalidHole, h.Object, h.Start, h.End)
	}
	if h.End > size {
		return fmt.Errorf("%w: object %d hole [%d,%d) exceeds size %d",
			ErrHoleOutOfRange, h.Object, h.Start, h.End, size)
	}

	out := make([]Extent, 0, len(r.extents))
	for _, e := range r.extents {
		if e.Object != h.Object {
			out = append(out, e)
			continue
		}
		// No overlap: extent entirely before or after the hole.
		if e.LogEnd() <= h.Start || e.LogStart >= h.End {
			out = append(out, e)
			continue
		}
		// Surviving left piece: [e.LogStart, min(e.LogEnd, h.Start)).
		if e.LogStart < h.Start {
			out = append(out, Extent{
				Object:   e.Object,
				LogStart: e.LogStart,
				Length:   h.Start - e.LogStart,
				Page:     e.Page,
				PhysOff:  e.PhysOff,
			})
		}
		// Surviving right piece: [max(e.LogStart,h.End), e.LogEnd). Its physical
		// start shifts by the number of logical bytes removed at the front.
		if e.LogEnd() > h.End {
			removedFront := h.End - e.LogStart // bytes of this extent before h.End
			out = append(out, Extent{
				Object:   e.Object,
				LogStart: h.End,
				Length:   e.LogEnd() - h.End,
				Page:     e.Page,
				PhysOff:  e.PhysOff + removedFront,
			})
		}
		// The overlapped middle (or whole extent) is dropped -> hole.
	}
	r.extents = out
	return nil
}

// dropEntries computes the reclaim list for the edge parent -> child: pages
// referenced by parent but with zero references in child. For each page it
// records the occupying objects and in-page intervals as they were in parent,
// so callers can see packed sharing.
func dropEntries(parent, child *Root) []ReclaimEntry {
	var entries []ReclaimEntry
	for p := range parent.pages {
		if child.referencesPage(p) {
			continue
		}
		e := ReclaimEntry{
			Page:        p,
			DroppedAt:   child.id,
			FromVersion: parent.id,
		}
		seenObj := make(map[ObjectID]struct{})
		for _, ex := range parent.extents {
			if ex.Page != p {
				continue
			}
			e.OccupiedRanges = append(e.OccupiedRanges, PhysicalRange{
				Object:  ex.Object,
				PhysOff: ex.PhysOff,
				Length:  ex.Length,
			})
			if _, dup := seenObj[ex.Object]; !dup {
				seenObj[ex.Object] = struct{}{}
				e.Users = append(e.Users, ex.Object)
			}
		}
		sort.Slice(e.Users, func(i, j int) bool { return e.Users[i] < e.Users[j] })
		entries = append(entries, e)
	}
	sort.Slice(entries, func(i, j int) bool { return entries[i].Page < entries[j].Page })
	return entries
}

// chainDrops walks the published chain head -> parent -> ... -> baseline and
// returns every page dropped at any edge, keyed by page. This makes the
// reclaim list reconstructable purely from version roots, so a lost/torn plan
// record cannot lose reclaim work.
func chainDrops(roots map[VersionID]*Root, head VersionID) map[PageID]ReclaimEntry {
	out := make(map[PageID]ReclaimEntry)
	cur, ok := roots[head]
	if !ok {
		return out
	}
	for cur != nil && cur.parent != 0 {
		parent, ok := roots[cur.parent]
		if !ok {
			break
		}
		for _, e := range dropEntries(parent, cur) {
			if _, exists := out[e.Page]; !exists {
				out[e.Page] = e
			}
		}
		cur = parent
	}
	return out
}

// rootFromDTO rebuilds an in-memory Root from a journal record.
func rootFromDTO(d *journalRoot) *Root {
	r := &Root{
		id:       d.ID,
		parent:   d.Parent,
		pageSize: d.PageSize,
		sizes:    d.Sizes,
		extents:  make([]Extent, len(d.Extents)),
		pages:    make(map[PageID]struct{}),
	}
	copy(r.extents, d.Extents)
	if r.pageSize == 0 {
		r.pageSize = DefaultPageSize
	}
	for _, e := range r.extents {
		r.pages[e.Page] = struct{}{}
	}
	return r
}

func minU64(a, b uint64) uint64 {
	if a < b {
		return a
	}
	return b
}

func maxU64(a, b uint64) uint64 {
	if a > b {
		return a
	}
	return b
}
