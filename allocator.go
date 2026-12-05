package pagemap

import (
	"sort"
	"sync"
)

// Allocator is the boundary to the block allocator that owns physical pages.
// The mapping library hands reclaimed whole pages back through Release.
//
// Implementations MUST tolerate duplicate Release calls: crash recovery may
// retry a release when the durable "freed" marker was not written after the
// allocator call already succeeded.
type Allocator interface {
	Release(pages []PageID) error
}

// noopAllocator is used when Options.Allocator is nil. Reclaim decisions are
// still tracked durably, but pages are not handed to any real allocator.
type noopAllocator struct{}

func (noopAllocator) Release([]PageID) error { return nil }

// MemAllocator is an in-memory Allocator seeded with the "available empty
// pages" from the problem input. It records every release attempt so tests can
// verify hand-off and idempotent crash retry. Safe for concurrent use.
type MemAllocator struct {
	mu sync.Mutex
	// free is the current free-pool set: initial available pages plus pages
	// returned by Release.
	free map[PageID]struct{}
	// attempts counts Release calls per page (including duplicate retries).
	attempts map[PageID]int
	// releaseLog records every page id passed to Release, in call order.
	releaseLog []PageID
}

// NewMemAllocator creates an allocator whose free pool initially contains
// available (empty) pages.
func NewMemAllocator(available []PageID) *MemAllocator {
	a := &MemAllocator{
		free:     make(map[PageID]struct{}, len(available)+8),
		attempts: make(map[PageID]int),
	}
	for _, p := range available {
		a.free[p] = struct{}{}
	}
	return a
}

// Release implements Allocator. It is idempotent: releasing an already-free
// page keeps it in the free set and increments the attempt counter.
func (a *MemAllocator) Release(pages []PageID) error {
	a.mu.Lock()
	defer a.mu.Unlock()
	for _, p := range pages {
		a.attempts[p]++
		a.releaseLog = append(a.releaseLog, p)
		a.free[p] = struct{}{}
	}
	return nil
}

// IsFree reports whether page is currently in the allocator free pool.
func (a *MemAllocator) IsFree(p PageID) bool {
	a.mu.Lock()
	defer a.mu.Unlock()
	_, ok := a.free[p]
	return ok
}

// FreePages returns the sorted ids of all pages currently in the free pool,
// including the initial available pages and reclaimed pages.
func (a *MemAllocator) FreePages() []PageID {
	a.mu.Lock()
	defer a.mu.Unlock()
	out := make([]PageID, 0, len(a.free))
	for p := range a.free {
		out = append(out, p)
	}
	sort.Slice(out, func(i, j int) bool { return out[i] < out[j] })
	return out
}

// ReleaseAttempts returns how many times Release was called for page.
func (a *MemAllocator) ReleaseAttempts(p PageID) int {
	a.mu.Lock()
	defer a.mu.Unlock()
	return a.attempts[p]
}

// ReleaseLog returns a copy of the ordered Release call log.
func (a *MemAllocator) ReleaseLog() []PageID {
	a.mu.Lock()
	defer a.mu.Unlock()
	out := make([]PageID, len(a.releaseLog))
	copy(out, a.releaseLog)
	return out
}
