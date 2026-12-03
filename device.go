package securepage

import (
	"fmt"
	"sync"
)

// Device is the minimal durable storage contract used by Store.
//
// Each WritePageSlot call is one atomic fixed-length page write, and each
// WriteRootSlot call is one atomic root-slot write. A slot either contains the
// complete old frame or the complete new frame after a power failure; a
// partially written frame is not observable through this contract.
type Device interface {
	WritePageSlot(slot uint64, page []byte) error
	ReadPageSlot(slot uint64) ([]byte, error)

	WriteRootSlot(slot uint64, record []byte) error
	ReadRootSlot(slot uint64) ([]byte, error)

	Close() error
}

// MemoryDevice is an in-process atomic-slot device used by tests and by
// callers that do not need disk persistence.
type MemoryDevice struct {
	mu     sync.Mutex
	pages  map[uint64][]byte
	roots  map[uint64][]byte
	closed bool
}

// NewMemoryDevice creates an empty memory device.
func NewMemoryDevice() *MemoryDevice {
	return &MemoryDevice{
		pages: make(map[uint64][]byte),
		roots: make(map[uint64][]byte),
	}
}

// WritePageSlot atomically stores a copy of one page slot.
func (d *MemoryDevice) WritePageSlot(slot uint64, page []byte) error {
	d.mu.Lock()
	defer d.mu.Unlock()
	if d.closed {
		return ErrStoreClosed
	}
	stored := append(make([]byte, 0, len(page)), page...)
	d.pages[slot] = stored
	return nil
}

// ReadPageSlot returns a copy of one page slot.
func (d *MemoryDevice) ReadPageSlot(slot uint64) ([]byte, error) {
	d.mu.Lock()
	defer d.mu.Unlock()
	if d.closed {
		return nil, ErrStoreClosed
	}
	page, ok := d.pages[slot]
	if !ok {
		return nil, fmt.Errorf("%w: page slot %d", ErrSlotNotFound, slot)
	}
	return append(make([]byte, 0, len(page)), page...), nil
}

// WriteRootSlot atomically stores a copy of one root record slot.
func (d *MemoryDevice) WriteRootSlot(slot uint64, record []byte) error {
	d.mu.Lock()
	defer d.mu.Unlock()
	if d.closed {
		return ErrStoreClosed
	}
	stored := append(make([]byte, 0, len(record)), record...)
	d.roots[slot] = stored
	return nil
}

// ReadRootSlot returns a copy of one root record slot.
func (d *MemoryDevice) ReadRootSlot(slot uint64) ([]byte, error) {
	d.mu.Lock()
	defer d.mu.Unlock()
	if d.closed {
		return nil, ErrStoreClosed
	}
	record, ok := d.roots[slot]
	if !ok {
		return nil, fmt.Errorf("%w: root slot %d", ErrSlotNotFound, slot)
	}
	return append(make([]byte, 0, len(record)), record...), nil
}

// Close marks the memory device closed.
func (d *MemoryDevice) Close() error {
	d.mu.Lock()
	defer d.mu.Unlock()
	d.closed = true
	return nil
}

// FaultDevice wraps a Device and simulates power loss at a write boundary.
//
// CrashAfter has these meanings for a sequence starting at zero:
//   - CrashAfter == 0: lose power before the first wrapped write.
//   - CrashAfter == k > 0: let the first k writes complete durably, then lose
//     power before the next wrapped write or immediately after the k-th write
//     if no next write occurs in the operation.
//
// The underlying device receives every write that is allowed to complete. The
// fault only stops further writes and reports ErrPowerLost. A new Store opened
// over the same base device performs recovery.
type FaultDevice struct {
	Base       Device
	CrashAfter int

	mu      sync.Mutex
	writes  int
	powered bool
}

// NewFaultDevice wraps base with the supplied boundary.
func NewFaultDevice(base Device, crashAfter int) *FaultDevice {
	return &FaultDevice{Base: base, CrashAfter: crashAfter, powered: true}
}

// WriteCount returns the number of writes that completed through the wrapper.
func (f *FaultDevice) WriteCount() int {
	f.mu.Lock()
	defer f.mu.Unlock()
	return f.writes
}

// Powered reports whether the simulated device still has power.
func (f *FaultDevice) Powered() bool {
	f.mu.Lock()
	defer f.mu.Unlock()
	return f.powered
}

func (f *FaultDevice) beforeWrite() error {
	f.mu.Lock()
	defer f.mu.Unlock()
	if !f.powered {
		return fmt.Errorf("%w: device is powered off", ErrPowerLost)
	}
	if f.CrashAfter == 0 {
		f.powered = false
		return fmt.Errorf("%w: before write %d", ErrPowerLost, f.writes+1)
	}
	if f.writes >= f.CrashAfter {
		f.powered = false
		return fmt.Errorf("%w: before write %d", ErrPowerLost, f.writes+1)
	}
	return nil
}

func (f *FaultDevice) afterWrite() error {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.writes++
	if f.writes == f.CrashAfter {
		f.powered = false
		return fmt.Errorf("%w: after durable write %d", ErrPowerLost, f.writes)
	}
	return nil
}

// WritePageSlot forwards one atomic page write unless the fault boundary is
// reached.
func (f *FaultDevice) WritePageSlot(slot uint64, page []byte) error {
	if err := f.beforeWrite(); err != nil {
		return err
	}
	if err := f.Base.WritePageSlot(slot, page); err != nil {
		return err
	}
	return f.afterWrite()
}

// ReadPageSlot forwards a read. Reads are not persistent-write boundaries and
// do not count toward CrashAfter.
func (f *FaultDevice) ReadPageSlot(slot uint64) ([]byte, error) {
	return f.Base.ReadPageSlot(slot)
}

// WriteRootSlot forwards one atomic root-slot write unless the fault boundary
// is reached.
func (f *FaultDevice) WriteRootSlot(slot uint64, record []byte) error {
	if err := f.beforeWrite(); err != nil {
		return err
	}
	if err := f.Base.WriteRootSlot(slot, record); err != nil {
		return err
	}
	return f.afterWrite()
}

// ReadRootSlot forwards a root read.
func (f *FaultDevice) ReadRootSlot(slot uint64) ([]byte, error) {
	return f.Base.ReadRootSlot(slot)
}

// Close closes the wrapped device.
func (f *FaultDevice) Close() error {
	return f.Base.Close()
}
