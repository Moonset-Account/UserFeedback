package predlock

import (
	"fmt"
	"sort"
)

// PageID identifies a leaf page in the physical ordered-key layout.
type PageID string

// LeafPage is one physical leaf page holding a sorted, unique set of keys.
type LeafPage struct {
	ID   PageID `json:"id"`
	Keys []Key  `json:"keys"`
}

// Gap is a physical gap between two consecutive keys in the leaf key chain.
//
// Low/High are nil for the unbounded ends of the key space. Page is the leaf
// page that owns the gap under next-key attribution (the page holding the
// high boundary key; the first gap is owned by the page holding the first
// key, the final gap by the last page).
type Gap struct {
	ID   string `json:"id"`
	Low  *Key   `json:"low,omitempty"`
	High *Key   `json:"high,omitempty"`
	Page PageID `json:"page"`
}

// Layout is the current physical leaf topology. Version increments on every
// topology mutation so replays can observe gap changes.
type Layout struct {
	Version int        `json:"version"`
	Pages   []LeafPage `json:"pages"`
	Gaps    []Gap      `json:"gaps"`
}

// LayoutChange describes the physical gaps affected by one topology event.
type LayoutChange struct {
	Kind         string   `json:"kind"`
	Before       Layout   `json:"before"`
	After        Layout   `json:"after"`
	AffectedGaps []string `json:"affectedGaps"`
}

// NewLayout builds a Layout from leaf pages. Pages must be ordered by their
// key ranges and keys unique across the whole layout (the synthetic scripts
// always satisfy this).
func NewLayout(pages ...LeafPage) Layout {
	cp := make([]LeafPage, len(pages))
	for i, p := range pages {
		cp[i] = LeafPage{ID: p.ID, Keys: append([]Key(nil), p.Keys...)}
	}
	return Layout{Version: 0, Pages: cp, Gaps: buildGaps(cp)}
}

func cloneLayout(l Layout) Layout {
	cp := Layout{Version: l.Version, Pages: make([]LeafPage, len(l.Pages)), Gaps: append([]Gap(nil), l.Gaps...)}
	for i, p := range l.Pages {
		cp.Pages[i] = LeafPage{ID: p.ID, Keys: append([]Key(nil), p.Keys...)}
	}
	// Gap pointers are immutable keys; copy them anyway for full isolation.
	for i := range cp.Gaps {
		if cp.Gaps[i].Low != nil {
			k := *cp.Gaps[i].Low
			cp.Gaps[i].Low = &k
		}
		if cp.Gaps[i].High != nil {
			k := *cp.Gaps[i].High
			cp.Gaps[i].High = &k
		}
	}
	return cp
}

type keyOwner struct {
	key  Key
	page PageID
}

func buildGaps(pages []LeafPage) []Gap {
	entries := make([]keyOwner, 0)
	for _, p := range pages {
		for _, k := range p.Keys {
			entries = append(entries, keyOwner{key: k, page: p.ID})
		}
	}
	sort.SliceStable(entries, func(i, j int) bool { return entries[i].key < entries[j].key })

	gaps := make([]Gap, 0, len(entries)+1)
	n := len(entries)
	for i := 0; i <= n; i++ {
		var low, high *Key
		var owner PageID
		if i > 0 {
			k := entries[i-1].key
			low = &k
		}
		if i < n {
			k := entries[i].key
			high = &k
			owner = entries[i].page
		} else if n > 0 {
			owner = entries[n-1].page
		}
		gaps = append(gaps, Gap{ID: gapID(low, high), Low: low, High: high, Page: owner})
	}
	return gaps
}

func gapID(low, high *Key) string {
	ls := "-inf"
	if low != nil {
		ls = low.String()
	}
	hs := "+inf"
	if high != nil {
		hs = high.String()
	}
	return "gap(" + ls + "," + hs + ")"
}

func gapIndex(l Layout, id string) int {
	for i := range l.Gaps {
		if l.Gaps[i].ID == id {
			return i
		}
	}
	return -1
}

func affectedGapIDs(before, after Layout) []string {
	old := make(map[string]Gap, len(before.Gaps))
	for _, g := range before.Gaps {
		old[g.ID] = g
	}
	neu := make(map[string]Gap, len(after.Gaps))
	for _, g := range after.Gaps {
		neu[g.ID] = g
	}
	seen := map[string]bool{}
	var out []string
	add := func(id string) {
		if id == "" || seen[id] {
			return
		}
		seen[id] = true
		out = append(out, id)
	}
	for id, og := range old {
		ng, ok := neu[id]
		if !ok || ng.Page != og.Page {
			add(id)
		}
	}
	for id := range neu {
		if _, ok := old[id]; !ok {
			add(id)
		}
	}
	sort.Strings(out)
	return out
}

func (l *Layout) pageIndex(id PageID) int {
	for i := range l.Pages {
		if l.Pages[i].ID == id {
			return i
		}
	}
	return -1
}

func (l *Layout) hasPage(id PageID) bool { return l.pageIndex(id) >= 0 }

// checkSplit validates a split without mutating.
func (l Layout) checkSplit(page PageID, at Key, newPage PageID) error {
	pi := l.pageIndex(page)
	if pi < 0 {
		return fmt.Errorf("split-leaf: page %q does not exist", page)
	}
	if newPage == "" {
		return fmt.Errorf("split-leaf: newPage is required")
	}
	if l.hasPage(newPage) {
		return fmt.Errorf("split-leaf: new page %q already exists", newPage)
	}
	p := &l.Pages[pi]
	left, right := splitKeys(p.Keys, at)
	if len(left) == 0 || len(right) == 0 {
		return fmt.Errorf("split-leaf: threshold %d must divide page %q into two non-empty sides", int64(at), page)
	}
	return nil
}

// splitKeys partitions sorted keys: keys < at stay left, keys >= at go right.
func splitKeys(keys []Key, at Key) (left, right []Key) {
	for _, k := range keys {
		if k.Compare(at) < 0 {
			left = append(left, k)
		} else {
			right = append(right, k)
		}
	}
	return left, right
}

// split mutates the layout and returns the change description.
func (l *Layout) split(page PageID, at Key, newPage PageID) (*LayoutChange, error) {
	if err := l.checkSplit(page, at, newPage); err != nil {
		return nil, err
	}
	before := cloneLayout(*l)
	pi := l.pageIndex(page)
	p := &l.Pages[pi]
	left, right := splitKeys(p.Keys, at)
	p.Keys = left
	np := LeafPage{ID: newPage, Keys: right}
	l.Pages = append(l.Pages, np)
	// Keep page order aligned with key ranges: insert the new page right
	// after the split page (Pages are ordered by key range in this model).
	copy(l.Pages[pi+2:], l.Pages[pi+1:len(l.Pages)-1])
	l.Pages[pi+1] = np
	l.Version++
	l.Gaps = buildGaps(l.Pages)
	after := cloneLayout(*l)
	return &LayoutChange{Kind: string(EventSplitLeaf), Before: before, After: after, AffectedGaps: affectedGapIDs(before, after)}, nil
}

// checkMerge validates a merge without mutating.
func (l Layout) checkMerge(pageA, pageB, newPage PageID) error {
	ia := l.pageIndex(pageA)
	ib := l.pageIndex(pageB)
	if ia < 0 {
		return fmt.Errorf("merge-leaf: pageA %q does not exist", pageA)
	}
	if ib < 0 {
		return fmt.Errorf("merge-leaf: pageB %q does not exist", pageB)
	}
	if pageA == pageB {
		return fmt.Errorf("merge-leaf: pageA and pageB must be distinct")
	}
	if newPage == "" {
		return fmt.Errorf("merge-leaf: newPage is required")
	}
	if l.hasPage(newPage) {
		return fmt.Errorf("merge-leaf: new page %q already exists", newPage)
	}
	if ia > ib {
		return fmt.Errorf("merge-leaf: %q must be the left page and %q the right page", pageA, pageB)
	}
	a := l.Pages[ia]
	b := l.Pages[ib]
	if len(a.Keys) > 0 && len(b.Keys) > 0 && a.Keys[len(a.Keys)-1].Compare(b.Keys[0]) >= 0 {
		return fmt.Errorf("merge-leaf: pages %q and %q are not ordered disjoint ranges", pageA, pageB)
	}
	return nil
}

// merge mutates the layout and returns the change description.
func (l *Layout) merge(pageA, pageB, newPage PageID) (*LayoutChange, error) {
	if err := l.checkMerge(pageA, pageB, newPage); err != nil {
		return nil, err
	}
	before := cloneLayout(*l)
	ia := l.pageIndex(pageA)
	ib := l.pageIndex(pageB)
	merged := append(append([]Key(nil), l.Pages[ia].Keys...), l.Pages[ib].Keys...)
	sort.Slice(merged, func(i, j int) bool { return merged[i] < merged[j] })

	// Remove the two pages and insert the merged page at the left position.
	removed := map[PageID]bool{pageA: true, pageB: true}
	rest := make([]LeafPage, 0, len(l.Pages)-1)
	for _, p := range l.Pages {
		if !removed[p.ID] {
			rest = append(rest, p)
		}
	}
	mp := LeafPage{ID: newPage, Keys: merged}
	// Insert at position ia (indices of removed pair are adjacent after the
	// ia<ib check plus ordering; find insertion index by key order instead).
	insertAt := 0
	for insertAt < len(rest) && len(rest[insertAt].Keys) > 0 && merged[0] > rest[insertAt].Keys[len(rest[insertAt].Keys)-1] {
		insertAt++
	}
	l.Pages = append(rest, LeafPage{})
	copy(l.Pages[insertAt+1:], l.Pages[insertAt:len(l.Pages)-1])
	l.Pages[insertAt] = mp
	l.Version++
	l.Gaps = buildGaps(l.Pages)
	after := cloneLayout(*l)
	return &LayoutChange{Kind: string(EventMergeLeaf), Before: before, After: after, AffectedGaps: affectedGapIDs(before, after)}, nil
}

// physicalDelete removes key from its page and rebuilds gaps.
func (l *Layout) physicalDelete(k Key) (*LayoutChange, error) {
	pi, ki := -1, -1
	for i := range l.Pages {
		for j, pk := range l.Pages[i].Keys {
			if pk == k {
				pi, ki = i, j
				break
			}
		}
		if pi >= 0 {
			break
		}
	}
	if pi < 0 {
		return nil, fmt.Errorf("physical-delete-key: key %d is not present in the layout", int64(k))
	}
	before := cloneLayout(*l)
	p := &l.Pages[pi]
	p.Keys = append(p.Keys[:ki], p.Keys[ki+1:]...)
	l.Version++
	l.Gaps = buildGaps(l.Pages)
	after := cloneLayout(*l)
	return &LayoutChange{Kind: string(EventPhysicalDeleteKey), Before: before, After: after, AffectedGaps: affectedGapIDs(before, after)}, nil
}
