package minres

import "sync"

// cut is one cached delegation: the child zone apex, the servers that are
// authoritative for it, and the tick at which the entry expires.
type cut struct {
	zoneName Name
	servers  []string
	expireAt int64
}

// CutCache stores delegation cuts learned during traversal. Lookup always
// returns the deepest cached suffix that is still trusted; an expired cut is
// discarded together with every cut below it, which is what makes the
// resolver fall back to the nearest still-trusted ancestor.
type CutCache struct {
	mu    sync.Mutex
	cuts  map[string]cut
	clock Clock
}

// NewCutCache creates an empty cache bound to clock.
func NewCutCache(clock Clock) *CutCache {
	return &CutCache{cuts: make(map[string]cut), clock: clock}
}

// Put stores a delegation cut for childName with the given TTL.
func (c *CutCache) Put(childName Name, servers []string, ttl int64) {
	c.mu.Lock()
	defer c.mu.Unlock()
	cp := make([]string, len(servers))
	copy(cp, servers)
	c.cuts[childName.String()] = cut{
		zoneName: childName,
		servers:  cp,
		expireAt: c.clock.Now() + ttl,
	}
}

// TrustedStart returns the deepest still-valid cached cut that is a suffix of
// target (the root is represented by ok==false with no entry).
//
// The walk goes from the root downward through cached suffixes, so an
// expired cut can only invalidate its own subtree: the nearest still-trusted
// ancestor above it is preserved and returned. This is the "fall back to the
// nearest trusted ancestor" behaviour on cut expiry.
func (c *CutCache) TrustedStart(target Name) (zone Name, servers []string, ok bool) {
	c.mu.Lock()
	defer c.mu.Unlock()

	now := c.clock.Now()

	// Enumerate cached suffixes of target from the shallowest (closest to the
	// root) to the deepest. The root itself is never cached.
	var chain []cut
	for _, entry := range c.cuts {
		if entry.zoneName.IsSuffixOf(target) {
			chain = append(chain, entry)
		}
	}
	// Order by increasing label count = decreasing proximity to the root.
	for i := 0; i < len(chain); i++ {
		for j := i + 1; j < len(chain); j++ {
			if len(chain[j].zoneName.labels) < len(chain[i].zoneName.labels) {
				chain[i], chain[j] = chain[j], chain[i]
			}
		}
	}

	for _, entry := range chain {
		if entry.expireAt <= now {
			// This cut is stale, and so is everything learned through it.
			// Evict the subtree and stop: the last valid entry (if any) is
			// the nearest trusted ancestor.
			c.evictFromLocked(entry.zoneName)
			break
		}
		zone = entry.zoneName
		servers = entry.servers
		ok = true
	}
	return zone, servers, ok
}

// evictFromLocked removes zone and every cached cut beneath zone.
func (c *CutCache) evictFromLocked(zone Name) {
	for key, entry := range c.cuts {
		if zone.Equal(entry.zoneName) || zone.IsSuffixOf(entry.zoneName) {
			delete(c.cuts, key)
		}
	}
}

// lookupExact returns the still-valid cut stored under name, ignoring suffix
// relationships. It is used by the single-flight learner to reuse a cut.
func (c *CutCache) lookupExact(name Name) (cut, bool) {
	c.mu.Lock()
	defer c.mu.Unlock()
	entry, ok := c.cuts[name.String()]
	if !ok || entry.expireAt <= c.clock.Now() {
		return cut{}, false
	}
	return entry, true
}

// Len returns the number of currently stored (possibly unexpired) entries.
func (c *CutCache) Len() int {
	c.mu.Lock()
	defer c.mu.Unlock()
	return len(c.cuts)
}

// SnapshotZoneNames returns the apex names currently held in the cache.
func (c *CutCache) SnapshotZoneNames() []Name {
	c.mu.Lock()
	defer c.mu.Unlock()
	out := make([]Name, 0, len(c.cuts))
	for _, entry := range c.cuts {
		out = append(out, entry.zoneName)
	}
	return out
}
