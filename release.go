package filterflow

import "sort"

// VersionStatus summarizes whether an installed filter version can be released
// and, if not, which partitions still pin it.
type VersionStatus struct {
	Version Version
	// Releasable is true when every partition that installed the version has
	// durably acknowledged past the last position the version covers, and the
	// version is not the newest filter still in use.
	Releasable bool
	// Pinned lists, per partition, where the version sits in the timeline and
	// the boundary that must advance before it can be released.
	Pinned []PartitionPin
	// Released reports whether the version has already been retired.
	Released bool
}

// PartitionPin describes one partition's outstanding obligation for a version.
type PartitionPin struct {
	Partition PartitionID
	// Until is the exclusive upper bound of the positions the version covers
	// in this partition. When Final is true the version is still the current
	// filter and the bound is the append tail plus one.
	Until Position
	// Final is true when this is the newest version in the partition, i.e. it
	// still evaluates newly appended positions.
	Final bool
	// Boundary is the partition's current durable boundary.
	Boundary Position
	// Ready is true when the boundary has passed the last position the version
	// covers (Until-1), or the version covers no appended position at all.
	Ready bool
}

// Releasability reports whether a filter version can be released. The newest
// version of every partition is never releasable, because it is the filter new
// positions will use. An older version is releasable once the durable boundary
// of every partition that installed it has passed the position just before the
// next version's cutover.
func (d *Dispatcher) Releasability(version Version) (VersionStatus, error) {
	d.mu.RLock()
	parts := make([]*partition, 0, len(d.order))
	for _, id := range d.order {
		parts = append(parts, d.parts[id])
	}
	released := d.released[version]
	d.mu.RUnlock()

	st := VersionStatus{Version: version, Released: released}
	installed := false
	for _, p := range parts {
		p.mu.Lock()
		until, final, ok := p.versionUntil(version)
		if ok {
			installed = true
			pin := PartitionPin{Partition: p.id, Until: until, Final: final}
			b, err := p.boundary()
			if err != nil {
				p.mu.Unlock()
				return VersionStatus{}, err
			}
			pin.Boundary = b
			// The version covers [start, until-1]. It can be released only
			// once those positions all exist and are durably settled; a
			// position not yet appended would still be evaluated with the
			// released predicate.
			pin.Ready = !final && p.high >= until-1 && b >= until-1
			st.Pinned = append(st.Pinned, pin)
		}
		p.mu.Unlock()
	}
	if !installed {
		return VersionStatus{}, ErrReleaseUnknown
	}
	if released {
		// Already retired: report it as such rather than as a fresh candidate.
		st.Releasable = true
		return st, nil
	}
	st.Releasable = true
	for _, pin := range st.Pinned {
		if !pin.Ready {
			st.Releasable = false
			break
		}
	}
	return st, nil
}

// Release retires a filter version across every partition that installed it.
// It succeeds only when every such partition has durably acknowledged past the
// last position the version covers; otherwise it returns ErrNotReleasable and
// leaves the version installed. Once released, the version's predicate is
// dropped and the version is recorded as retired.
func (d *Dispatcher) Release(version Version) error {
	st, err := d.Releasability(version)
	if err != nil {
		return err
	}
	if st.Released {
		return nil
	}
	if !st.Releasable {
		return ErrNotReleasable
	}

	d.mu.Lock()
	defer d.mu.Unlock()
	for _, id := range d.order {
		p := d.parts[id]
		p.mu.Lock()
		p.dropVersion(version)
		p.mu.Unlock()
	}
	d.released[version] = true
	return nil
}

// versionUntil returns the exclusive upper bound of the positions covered by
// version in this partition, and whether the version is the newest entry. The
// last timeline entry extends to infinity, so its bound is the next position
// after the currently appended tail.
// Must be called with p.mu held.
func (p *partition) versionUntil(v Version) (until Position, final bool, ok bool) {
	for i, c := range p.timeline {
		if c.version != v {
			continue
		}
		if i+1 < len(p.timeline) {
			return p.timeline[i+1].at, false, true
		}
		return p.high + 1, true, true
	}
	return 0, false, false
}

// dropVersion retires a version's predicate. The timeline entry is kept so
// FilterAt still reports which version originally evaluated a position, but the
// version can no longer be released twice and its predicate memory is freed.
// Must be called with p.mu held.
func (p *partition) dropVersion(v Version) {
	delete(p.preds, v)
	p.retired[v] = true
}

// ReleasedVersions returns every released version in ascending order.
func (d *Dispatcher) ReleasedVersions() []Version {
	d.mu.RLock()
	defer d.mu.RUnlock()
	out := make([]Version, 0, len(d.released))
	for v := range d.released {
		out = append(out, v)
	}
	sort.Slice(out, func(i, j int) bool { return out[i] < out[j] })
	return out
}
