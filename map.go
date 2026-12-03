package badsector

import (
	"fmt"
)

// Read reads exactly one logical sector (Geometry.SectorSize bytes) for lba.
// The returned slice is a fresh copy and may be modified by the caller.
// If the sector is marked unreadable, the wrapped ErrUnreadable is returned
// (use errors.Is).
func (d *Disk) Read(lba int) ([]byte, error) {
	d.mu.Lock()
	defer d.mu.Unlock()
	if err := d.checkOpenLocked(); err != nil {
		return nil, err
	}
	if lba < 0 || lba >= d.g.LBACount() {
		return nil, fmt.Errorf("%w: lba %d", ErrInvalidLBA, lba)
	}
	e := d.entries[lba]
	if !e.Readable {
		return nil, fmt.Errorf("%w: lba %d backed by defective %s", ErrUnreadable, lba, e.Backing)
	}
	buf := make([]byte, d.g.SectorSize)
	if _, err := d.f.ReadAt(buf, d.physOffset(e.Backing)); err != nil {
		return nil, fmt.Errorf("read lba %d from %s: %w", lba, e.Backing, err)
	}
	return buf, nil
}

// Write stores exactly one sector of data at lba. If the LBA is currently
// unreadable (its previous backing failed without recovery), Write allocates
// a fresh same-track spare, stores the data there and makes the LBA readable
// again. If no spare remains, ErrSpareExhausted is returned and state is
// unchanged.
func (d *Disk) Write(lba int, data []byte) error {
	d.mu.Lock()
	defer d.mu.Unlock()
	if err := d.checkOpenLocked(); err != nil {
		return err
	}
	if lba < 0 || lba >= d.g.LBACount() {
		return fmt.Errorf("%w: lba %d", ErrInvalidLBA, lba)
	}
	if len(data) != d.g.SectorSize {
		return fmt.Errorf("%w: lba %d got %d bytes want %d",
			ErrBadDataLength, lba, len(data), d.g.SectorSize)
	}

	e := &d.entries[lba]
	if !e.Readable {
		track := lba / d.g.DataPerTrack
		target := d.allocSpareLocked(track)
		if target == nil {
			return fmt.Errorf("%w: track %d for lba %d", ErrSpareExhausted, track, lba)
		}
		e.Backing = *target
		e.Readable = true
		d.rebuildReverseLocked()
		if err := d.saveMetaLocked(); err != nil {
			return err
		}
	}
	if _, err := d.f.WriteAt(data, d.physOffset(e.Backing)); err != nil {
		return fmt.Errorf("write lba %d to %s: %w", lba, e.Backing, err)
	}
	return d.f.Sync()
}

// ReadPhysical reads the raw bytes stored at a physical position. Positions
// known defective (factory or runtime) are rejected with ErrBadPosition: the
// simulator models a failed slot as unreadable media rather than silently
// exposing stale bytes. Use ReadPhysicalRaw for image inspection.
func (d *Disk) ReadPhysical(p Phys) ([]byte, error) {
	d.mu.Lock()
	defer d.mu.Unlock()
	if err := d.checkOpenLocked(); err != nil {
		return nil, err
	}
	if !p.valid(d.g) {
		return nil, fmt.Errorf("%w: %s", ErrInvalidPhys, p)
	}
	if d.bad[p] {
		return nil, fmt.Errorf("%w: %s", ErrBadPosition, p)
	}
	return d.readRawLocked(p)
}

// ReadPhysicalRaw reads the raw sector bytes at p without the defect check.
// It is intended for tests and offline image inspection; it never participates
// in remap decisions.
func (d *Disk) ReadPhysicalRaw(p Phys) ([]byte, error) {
	d.mu.Lock()
	defer d.mu.Unlock()
	if err := d.checkOpenLocked(); err != nil {
		return nil, err
	}
	if !p.valid(d.g) {
		return nil, fmt.Errorf("%w: %s", ErrInvalidPhys, p)
	}
	return d.readRawLocked(p)
}

func (d *Disk) readRawLocked(p Phys) ([]byte, error) {
	buf := make([]byte, d.g.SectorSize)
	if _, err := d.f.ReadAt(buf, d.physOffset(p)); err != nil {
		return nil, fmt.Errorf("read physical %s: %w", p, err)
	}
	return buf, nil
}

// InjectFault reports that physical position p has failed at runtime.
//
// recovered is optional upper-layer salvaged data for the logical sector
// currently hosted by p; when non-nil it must have length SectorSize and is
// written to the replacement spare. When recovered is nil (or empty), the
// affected LBA is marked unreadable.
//
// Behavior:
//   - If p is already defective, the notification is a duplicate: nothing
//     changes and FaultResult.Duplicate is true.
//   - If p hosts no logical sector (a free spare), p is only recorded bad.
//   - Otherwise exactly the affected LBA moves to the first free usable spare
//     of the same track in physical order; all other mappings and LBA
//     numbering are untouched. A spare that fails while hosting a remapped
//     sector cascades the same way.
//   - If no spare exists in the track, a sector with recovered data cannot be
//     relocated and a sector without recovery is already unreadable; in both
//     cases the affected LBA is marked unreadable and
//     FaultResult.SpareExhausted is true. This is a modeled outcome, not a Go
//     error; validation and persistence failures are returned as error.
func (d *Disk) InjectFault(p Phys, recovered []byte) (*FaultResult, error) {
	d.mu.Lock()
	defer d.mu.Unlock()
	if err := d.checkOpenLocked(); err != nil {
		return nil, err
	}
	if !p.valid(d.g) {
		return nil, fmt.Errorf("%w: %s", ErrInvalidPhys, p)
	}
	if recovered != nil && len(recovered) != d.g.SectorSize {
		return nil, fmt.Errorf("%w: recovered data for %s has %d bytes want %d",
			ErrBadDataLength, p, len(recovered), d.g.SectorSize)
	}

	res := &FaultResult{Phys: p, AffectedLBA: -1}

	// Duplicate notification: replay is idempotent and consumes nothing.
	if d.bad[p] {
		res.Duplicate = true
		return res, nil
	}

	// Record the runtime defect before any remap work.
	d.bad[p] = true

	lba, hosted := d.reverse[p]
	if !hosted {
		// Failed position is a free (unused) spare or an unused data slot;
		// no logical sector is affected.
		if err := d.saveMetaLocked(); err != nil {
			return nil, err
		}
		return res, nil
	}
	res.AffectedLBA = lba
	e := &d.entries[lba]

	if len(recovered) == d.g.SectorSize {
		target := d.allocSpareLocked(p.Track)
		if target == nil {
			// Salvaged data exists but the track has nowhere to put it.
			e.Readable = false
			e.Backing = p // retain the failed position for diagnostics
			res.Unreadable = true
			res.SpareExhausted = true
			d.rebuildReverseLocked()
			if err := d.saveMetaLocked(); err != nil {
				return nil, err
			}
			return res, nil
		}
		if _, err := d.f.WriteAt(recovered, d.physOffset(*target)); err != nil {
			return nil, fmt.Errorf("store recovered sector lba %d at %s: %w", lba, *target, err)
		}
		e.Backing = *target
		e.Readable = true
		d.rebuildReverseLocked()
		if err := d.saveMetaLocked(); err != nil {
			return nil, err
		}
		res.RemappedTo = target
		res.Recovered = true
		return res, nil
	}

	// No recoverable data: the affected logical sector is unreadable. Its
	// old backing stays recorded as defective; no spare is consumed until a
	// later Write revives the LBA.
	e.Readable = false
	e.Backing = p
	res.Unreadable = true
	if d.allocSpareLocked(p.Track) == nil {
		res.SpareExhausted = true
	}
	d.rebuildReverseLocked()
	if err := d.saveMetaLocked(); err != nil {
		return nil, err
	}
	return res, nil
}

// allocSpareLocked returns the lowest-order free usable spare position in
// track t: a slot in the contiguous spare region that is neither defective
// nor currently a readable sector backing. Returns nil when exhausted.
// Caller holds d.mu.
func (d *Disk) allocSpareLocked(track int) *Phys {
	for slot := d.g.DataPerTrack; slot < d.g.SlotsPerTrack(); slot++ {
		p := Phys{Track: track, Slot: slot}
		if d.bad[p] {
			continue
		}
		if _, used := d.reverse[p]; used {
			continue
		}
		return &p
	}
	return nil
}

// Info returns the mapping/state entry for one LBA.
func (d *Disk) Info(lba int) (Entry, error) {
	d.mu.Lock()
	defer d.mu.Unlock()
	if err := d.checkOpenLocked(); err != nil {
		return Entry{}, err
	}
	if lba < 0 || lba >= d.g.LBACount() {
		return Entry{}, fmt.Errorf("%w: lba %d", ErrInvalidLBA, lba)
	}
	return d.entries[lba], nil
}

// LocateLBA performs logical -> physical location. The returned bool is true
// only when the LBA is currently readable and backed by the returned Phys.
// For an unreadable LBA the returned Phys is the failed backing position and
// the bool is false. Out-of-range LBAs return (Phys{}, false).
func (d *Disk) LocateLBA(lba int) (Phys, bool) {
	d.mu.Lock()
	defer d.mu.Unlock()
	if d.closed || lba < 0 || lba >= d.g.LBACount() {
		return Phys{}, false
	}
	e := d.entries[lba]
	return e.Backing, e.Readable
}

// LocatePhysical performs physical -> logical location. It returns the LBA
// currently backed by p and true only when p hosts a readable logical sector.
// Defective, free-spare and out-of-range positions return (0, false).
func (d *Disk) LocatePhysical(p Phys) (int, bool) {
	d.mu.Lock()
	defer d.mu.Unlock()
	if d.closed || !p.valid(d.g) {
		return 0, false
	}
	lba, ok := d.reverse[p]
	return lba, ok
}

// MapSnapshot returns a copy of all LBA entries in LBA order.
func (d *Disk) MapSnapshot() []Entry {
	d.mu.Lock()
	defer d.mu.Unlock()
	return append([]Entry(nil), d.entries...)
}

// BadPositions returns the sorted union of factory and runtime defective
// physical positions.
func (d *Disk) BadPositions() []Phys {
	d.mu.Lock()
	defer d.mu.Unlock()
	out := make([]Phys, 0, len(d.bad))
	for p := range d.bad {
		out = append(out, p)
	}
	sortPhys(out)
	return out
}

// FactoryBad returns the sorted factory-defect list used at creation.
func (d *Disk) FactoryBad() []Phys {
	d.mu.Lock()
	defer d.mu.Unlock()
	return append([]Phys(nil), d.factoryBad...)
}

// FreeSpares returns the sorted list of currently allocatable spare positions
// in track track (spare-region slots that are neither bad nor in use).
func (d *Disk) FreeSpares(track int) ([]Phys, error) {
	d.mu.Lock()
	defer d.mu.Unlock()
	if err := d.checkOpenLocked(); err != nil {
		return nil, err
	}
	if track < 0 || track >= d.g.Tracks {
		return nil, fmt.Errorf("%w: track %d", ErrInvalidPhys, track)
	}
	out := make([]Phys, 0)
	for slot := d.g.DataPerTrack; slot < d.g.SlotsPerTrack(); slot++ {
		p := Phys{Track: track, Slot: slot}
		if d.bad[p] {
			continue
		}
		if _, used := d.reverse[p]; used {
			continue
		}
		out = append(out, p)
	}
	return out, nil
}
