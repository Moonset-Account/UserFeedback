package securepage

import (
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"sync"
)

// FileDevice stores fixed atomic page slots in pages.bin and fixed atomic
// root-record slots in roots.bin inside one directory.
//
// Each WritePageSlot or WriteRootSlot performs one positioned full-frame
// write followed by fsync. The power-failure atomicity of an individual slot
// is the device guarantee assumed by this package; the file layout keeps the
// two slot classes in separate append-by-version regions.
type FileDevice struct {
	dir          string
	pageFile     *os.File
	rootFile     *os.File
	pageSize     int
	rootSlotSize int

	mu     sync.Mutex
	closed bool
}

// NewFileDevice opens or creates the on-disk slot files in dir.
func NewFileDevice(dir string, pageSize, numPages int) (*FileDevice, error) {
	if pageSize <= 0 {
		return nil, fmt.Errorf("%w: page size must be positive", ErrInvalidPageSize)
	}
	if numPages <= 0 || numPages&(numPages-1) != 0 {
		return nil, fmt.Errorf("%w: %d", ErrInvalidTreeSize, numPages)
	}
	if err := os.MkdirAll(dir, 0o700); err != nil {
		return nil, err
	}

	pagePath := filepath.Join(dir, "pages.bin")
	rootPath := filepath.Join(dir, "roots.bin")
	pageFile, err := os.OpenFile(pagePath, os.O_RDWR|os.O_CREATE, 0o600)
	if err != nil {
		return nil, err
	}
	rootFile, err := os.OpenFile(rootPath, os.O_RDWR|os.O_CREATE, 0o600)
	if err != nil {
		_ = pageFile.Close()
		return nil, err
	}

	return &FileDevice{
		dir:          dir,
		pageFile:     pageFile,
		rootFile:     rootFile,
		pageSize:     pageSize,
		rootSlotSize: rootFrameSize(numPages),
	}, nil
}

// OpenFile opens or recovers a store persisted in dir. The directory is
// created if necessary.
func OpenFile(dir string, options ...Option) (*Store, error) {
	cfg, err := resolveOptions(options)
	if err != nil {
		return nil, err
	}
	device, err := NewFileDevice(dir, cfg.PageSize, cfg.NumPages)
	if err != nil {
		return nil, err
	}
	store, err := Open(device, options...)
	if err != nil {
		_ = device.Close()
		return nil, err
	}
	return store, nil
}

// WritePageSlot writes exactly one fixed-size page frame at slot.
func (d *FileDevice) WritePageSlot(slot uint64, page []byte) error {
	if len(page) != d.pageSize {
		return fmt.Errorf("%w: page slot %d frame length %d, want %d",
			ErrInvalidPageSize, slot, len(page), d.pageSize)
	}

	d.mu.Lock()
	defer d.mu.Unlock()
	if d.closed {
		return ErrStoreClosed
	}

	offset := int64(slot) * int64(d.pageSize)
	n, err := d.pageFile.WriteAt(page, offset)
	if err != nil {
		return err
	}
	if n != len(page) {
		return fmt.Errorf("securepage: short page write: %d/%d bytes", n, len(page))
	}
	return d.pageFile.Sync()
}

// ReadPageSlot reads one fixed-size page frame.
func (d *FileDevice) ReadPageSlot(slot uint64) ([]byte, error) {
	d.mu.Lock()
	defer d.mu.Unlock()
	if d.closed {
		return nil, ErrStoreClosed
	}

	page := make([]byte, d.pageSize)
	offset := int64(slot) * int64(d.pageSize)
	n, err := d.pageFile.ReadAt(page, offset)
	if err != nil {
		if errors.Is(err, io.EOF) && n == 0 {
			return nil, fmt.Errorf("%w: page slot %d", ErrSlotNotFound, slot)
		}
		return nil, err
	}
	if n != len(page) {
		return nil, fmt.Errorf("%w: page slot %d short read: %d/%d",
			ErrCorruptRootRecord, slot, n, len(page))
	}
	return page, nil
}

// WriteRootSlot writes exactly one fixed-size root record slot at slot.
func (d *FileDevice) WriteRootSlot(slot uint64, record []byte) error {
	if len(record) != d.rootSlotSize {
		return fmt.Errorf("%w: root slot %d frame length %d, want %d",
			ErrCorruptRootRecord, slot, len(record), d.rootSlotSize)
	}

	d.mu.Lock()
	defer d.mu.Unlock()
	if d.closed {
		return ErrStoreClosed
	}

	offset := int64(slot) * int64(d.rootSlotSize)
	n, err := d.rootFile.WriteAt(record, offset)
	if err != nil {
		return err
	}
	if n != len(record) {
		return fmt.Errorf("securepage: short root write: %d/%d bytes", n, len(record))
	}
	return d.rootFile.Sync()
}

// ReadRootSlot reads one fixed-size root record slot.
func (d *FileDevice) ReadRootSlot(slot uint64) ([]byte, error) {
	d.mu.Lock()
	defer d.mu.Unlock()
	if d.closed {
		return nil, ErrStoreClosed
	}

	record := make([]byte, d.rootSlotSize)
	offset := int64(slot) * int64(d.rootSlotSize)
	n, err := d.rootFile.ReadAt(record, offset)
	if err != nil {
		if errors.Is(err, io.EOF) && n == 0 {
			return nil, fmt.Errorf("%w: root slot %d", ErrSlotNotFound, slot)
		}
		return nil, err
	}
	if n != len(record) {
		return nil, fmt.Errorf("%w: root slot %d short read: %d/%d",
			ErrCorruptRootRecord, slot, n, len(record))
	}
	return record, nil
}

// Close closes both backing files.
func (d *FileDevice) Close() error {
	d.mu.Lock()
	defer d.mu.Unlock()
	if d.closed {
		return nil
	}
	d.closed = true
	if err := d.pageFile.Close(); err != nil {
		_ = d.rootFile.Close()
		return err
	}
	return d.rootFile.Close()
}
