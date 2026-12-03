// Package badsector implements a bad-sector management layer for a block
// device simulator.
//
// A simulated disk is divided into tracks. Each track contains a run of
// DataPerTrack data positions followed by a contiguous run of
// SparePerTrack spare positions. Every physical position holds one sector of
// SectorSize bytes.
//
// At creation time the factory-defective positions are skipped in physical
// order within each track and exactly DataPerTrack logical sectors (LBAs) are
// assigned per track, so factory defects in the data area are compensated by
// the same track's spare area. LBA numbering is fixed per track: track t owns
// LBAs [t*DataPerTrack, (t+1)*DataPerTrack).
//
// At runtime a physical position may be reported defective through
// Disk.InjectFault. If the position currently backs a readable logical
// sector, that one sector is moved to a remaining free spare of the same
// track; all other mappings and every LBA number stay unchanged. The upper
// layer may supply salvaged bytes for the affected sector; without them the
// LBA is marked unreadable. Spare positions can fail too, which cascades the
// affected LBA to another spare until the track's spare pool is exhausted.
//
// The image is a single file: a fixed header, the raw physical sector area and
// a JSON metadata frame (mapping table, factory/runtime defect sets). Every
// mutation is persisted immediately, so closing and reopening the image
// restores mappings, defect sets and sector contents.
package badsector

import (
	"encoding/binary"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"sort"
	"sync"
)

// On-disk container constants.
const (
	magicString   = "BADSECT1" // 8 bytes, stored at offset 0
	metaMagic     = "BSMETA01" // 8-byte trailer magic
	headerSize    = 128
	metaTrailerSz = 12 // 4-byte big-endian metadata length + 8-byte magic
	formatVersion = 1

	maxSectorSize     = 1 << 20
	maxPositionsPerTr = 1 << 16
	maxTracks         = 1 << 16
	maxMetaBytes      = 1 << 24
)

// Sentinel errors. Callers can use errors.Is to classify failures.
var (
	// ErrInvalidGeometry is returned when Geometry fields are not usable.
	ErrInvalidGeometry = errors.New("badsector: invalid geometry")
	// ErrInvalidPhys is returned when a physical position is out of range.
	ErrInvalidPhys = errors.New("badsector: physical position outside disk")
	// ErrInvalidLBA is returned when a logical block address is out of range.
	ErrInvalidLBA = errors.New("badsector: logical block address outside capacity")
	// ErrBadDataLength is returned when sector data has the wrong length.
	ErrBadDataLength = errors.New("badsector: data length must equal geometry sector size")
	// ErrFactoryTooMany is returned at Create when a track has more factory
	// defects than its spare area can compensate.
	ErrFactoryTooMany = errors.New("badsector: factory defects exceed track spare capacity")
	// ErrUnreadable is returned by Read for an LBA that has no readable
	// backing because its media failed without recoverable data.
	ErrUnreadable = errors.New("badsector: logical sector is unreadable")
	// ErrBadPosition is returned by physical reads of a defective position.
	ErrBadPosition = errors.New("badsector: physical position is defective")
	// ErrSpareExhausted is returned when a write/recovery cannot allocate a
	// remaining spare position in the affected track.
	ErrSpareExhausted = errors.New("badsector: no remaining usable spare position in track")
	// ErrInvalidImage is returned when an image file cannot be parsed.
	ErrInvalidImage = errors.New("badsector: invalid image file")
	// ErrImageExists is returned by Create when the image path already exists.
	ErrImageExists = errors.New("badsector: image file already exists")
	// ErrClosed is returned when a Disk is used after Close.
	ErrClosed = errors.New("badsector: disk is closed")
)

// Geometry describes the simulated disk layout.
type Geometry struct {
	// Tracks is the number of tracks.
	Tracks int `json:"tracks"`
	// DataPerTrack is the number of data positions per track and also the
	// number of logical sectors owned by each track.
	DataPerTrack int `json:"data_per_track"`
	// SparePerTrack is the number of contiguous spare positions after the
	// data positions of every track.
	SparePerTrack int `json:"spare_per_track"`
	// SectorSize is the number of bytes per physical/logical sector.
	SectorSize int `json:"sector_size"`
}

func (g Geometry) validate() error {
	if g.Tracks <= 0 || g.DataPerTrack <= 0 || g.SparePerTrack < 0 || g.SectorSize <= 0 {
		return fmt.Errorf("%w: tracks=%d data_per_track=%d spare_per_track=%d sector_size=%d",
			ErrInvalidGeometry, g.Tracks, g.DataPerTrack, g.SparePerTrack, g.SectorSize)
	}
	if g.Tracks > maxTracks || g.DataPerTrack > maxPositionsPerTr || g.SparePerTrack > maxPositionsPerTr || g.SectorSize > maxSectorSize {
		return fmt.Errorf("%w: geometry exceeds supported limits", ErrInvalidGeometry)
	}
	return nil
}

// SlotsPerTrack returns the total physical positions (data + spare) in a track.
func (g Geometry) SlotsPerTrack() int { return g.DataPerTrack + g.SparePerTrack }

// LBACount returns the total number of logical sectors.
func (g Geometry) LBACount() int { return g.Tracks * g.DataPerTrack }

// PhysicalSlots returns the total number of physical positions on the disk.
func (g Geometry) PhysicalSlots() int { return g.Tracks * g.SlotsPerTrack() }

// DataBytes returns the size of the raw physical sector area in bytes.
func (g Geometry) DataBytes() int64 {
	return int64(g.PhysicalSlots()) * int64(g.SectorSize)
}

// Phys identifies one physical slot: Track and the slot ordinal inside that
// track. Slots [0, DataPerTrack) are data positions; slots
// [DataPerTrack, DataPerTrack+SparePerTrack) are the contiguous spare area.
type Phys struct {
	Track int `json:"track"`
	Slot  int `json:"slot"`
}

// String renders the position as "track:slot".
func (p Phys) String() string { return fmt.Sprintf("%d:%d", p.Track, p.Slot) }

func (p Phys) valid(g Geometry) bool {
	return p.Track >= 0 && p.Track < g.Tracks &&
		p.Slot >= 0 && p.Slot < g.SlotsPerTrack()
}

// Index returns the global physical ordinal used by the raw image area.
func (p Phys) Index(g Geometry) int { return p.Track*g.SlotsPerTrack() + p.Slot }

// ParsePhys converts a global physical ordinal back to a Phys.
func ParsePhys(g Geometry, index int) (Phys, error) {
	if err := g.validate(); err != nil {
		return Phys{}, err
	}
	if index < 0 || index >= g.PhysicalSlots() {
		return Phys{}, fmt.Errorf("%w: global index %d", ErrInvalidPhys, index)
	}
	n := g.SlotsPerTrack()
	return Phys{Track: index / n, Slot: index % n}, nil
}

// Entry is the persisted mapping state of one logical sector.
type Entry struct {
	// LBA is the fixed logical block address (array index).
	LBA int `json:"lba"`
	// Readable is false when the sector's backing media failed and no
	// recovered data was supplied.
	Readable bool `json:"readable"`
	// Backing is the current physical position for a readable sector. For an
	// unreadable sector it records the defective position that failed.
	Backing Phys `json:"backing"`
}

// FaultResult describes the outcome of one InjectFault notification.
type FaultResult struct {
	// Phys is the defective physical position that was reported.
	Phys Phys
	// Duplicate is true when the position was already known defective; the
	// notification was replayed and changed nothing.
	Duplicate bool
	// AffectedLBA is the logical sector hosted by Phys at notification time,
	// or -1 when the position hosted no logical sector (e.g. a free spare).
	AffectedLBA int
	// RemappedTo is the spare position the affected sector was moved to, or
	// nil when no remap happened.
	RemappedTo *Phys
	// Recovered is true when salvaged bytes were supplied and stored.
	Recovered bool
	// Unreadable is true when the affected LBA is now marked unreadable.
	Unreadable bool
	// SpareExhausted is true when the track had no remaining usable spare.
	SpareExhausted bool
}

// persistedMeta is the JSON metadata frame appended after the raw area.
type persistedMeta struct {
	Version    int      `json:"version"`
	Geometry   Geometry `json:"geometry"`
	FactoryBad []Phys   `json:"factory_bad"`
	RuntimeBad []Phys   `json:"runtime_bad"`
	Entries    []Entry  `json:"entries"`
}

// Disk is a bad-sector-managed block device image. All methods are safe for
// concurrent use.
type Disk struct {
	path       string
	g          Geometry
	f          *os.File
	mu         sync.Mutex
	closed     bool
	metaOffset int64

	// bad is the union of factory and runtime defective positions.
	bad map[Phys]bool
	// factoryBad is the sorted, de-duplicated factory defect list.
	factoryBad []Phys
	// entries is indexed by LBA; len == Geometry.LBACount.
	entries []Entry
	// reverse maps a current readable backing Phys to its LBA.
	reverse map[Phys]int
}

// Create creates a new image at path with the given geometry and factory
// defects. The path must not already exist. Factory defects are de-duplicated
// and validated; if any track contains more defective positions than its spare
// count, Create returns ErrFactoryTooMany and removes the partial file.
func Create(path string, g Geometry, factoryBad []Phys) (*Disk, error) {
	if err := g.validate(); err != nil {
		return nil, err
	}
	fb, err := normalizePhysList(g, factoryBad)
	if err != nil {
		return nil, err
	}

	f, err := os.OpenFile(path, os.O_RDWR|os.O_CREATE|os.O_EXCL, 0o644)
	if err != nil {
		if errors.Is(err, os.ErrExist) {
			return nil, fmt.Errorf("%w: %s", ErrImageExists, path)
		}
		return nil, err
	}

	d := &Disk{
		path:       path,
		g:          g,
		f:          f,
		metaOffset: headerSize + g.DataBytes(),
		bad:        make(map[Phys]bool),
		reverse:    make(map[Phys]int),
		factoryBad: fb,
		entries:    make([]Entry, g.LBACount()),
	}
	for _, p := range fb {
		d.bad[p] = true
	}
	for i := range d.entries {
		d.entries[i].LBA = i
	}

	if err := d.formatInitialLocked(); err != nil {
		_ = f.Close()
		_ = os.Remove(path)
		return nil, err
	}
	if err := d.writeHeaderLocked(); err != nil {
		_ = f.Close()
		_ = os.Remove(path)
		return nil, err
	}
	// Extend the file over the raw physical area; the zero-filled region is
	// the initial sector contents (all logical sectors read as zero).
	if err := f.Truncate(d.metaOffset); err != nil {
		_ = f.Close()
		_ = os.Remove(path)
		return nil, err
	}
	d.rebuildReverseLocked()
	if err := d.saveMetaLocked(); err != nil {
		_ = f.Close()
		_ = os.Remove(path)
		return nil, err
	}
	if err := f.Sync(); err != nil {
		_ = f.Close()
		_ = os.Remove(path)
		return nil, err
	}
	return d, nil
}

// Open opens an existing image previously created by Create and restores the
// mapping, defect sets and persisted sector contents.
func Open(path string) (*Disk, error) {
	f, err := os.OpenFile(path, os.O_RDWR, 0o644)
	if err != nil {
		return nil, err
	}
	d, err := openFromFile(path, f)
	if err != nil {
		_ = f.Close()
		return nil, err
	}
	return d, nil
}

func openFromFile(path string, f *os.File) (*Disk, error) {
	hdr := make([]byte, headerSize)
	if _, err := io.ReadFull(f, hdr); err != nil {
		return nil, fmt.Errorf("%w: short header: %v", ErrInvalidImage, err)
	}
	if string(hdr[0:8]) != magicString {
		return nil, fmt.Errorf("%w: bad magic", ErrInvalidImage)
	}
	version := binary.BigEndian.Uint32(hdr[8:12])
	if version != formatVersion {
		return nil, fmt.Errorf("%w: unsupported version %d", ErrInvalidImage, version)
	}
	g := Geometry{
		Tracks:        int(binary.BigEndian.Uint32(hdr[12:16])),
		DataPerTrack:  int(binary.BigEndian.Uint32(hdr[16:20])),
		SparePerTrack: int(binary.BigEndian.Uint32(hdr[20:24])),
		SectorSize:    int(binary.BigEndian.Uint32(hdr[24:28])),
	}
	if err := g.validate(); err != nil {
		return nil, fmt.Errorf("%w: %v", ErrInvalidImage, err)
	}
	dataSize := int64(g.DataBytes())
	metaOffset := int64(binary.BigEndian.Uint64(hdr[36:44]))
	if metaOffset != headerSize+dataSize {
		return nil, fmt.Errorf("%w: meta offset mismatch", ErrInvalidImage)
	}

	fi, err := f.Stat()
	if err != nil {
		return nil, err
	}
	size := fi.Size()
	if size < metaOffset+metaTrailerSz {
		return nil, fmt.Errorf("%w: file too short", ErrInvalidImage)
	}
	trailer := make([]byte, metaTrailerSz)
	if _, err := f.ReadAt(trailer, size-metaTrailerSz); err != nil {
		return nil, fmt.Errorf("%w: read trailer: %v", ErrInvalidImage, err)
	}
	if string(trailer[4:12]) != metaMagic {
		return nil, fmt.Errorf("%w: bad metadata trailer", ErrInvalidImage)
	}
	metaLen := int(binary.BigEndian.Uint32(trailer[0:4]))
	if metaLen <= 0 || metaLen > maxMetaBytes {
		return nil, fmt.Errorf("%w: bad metadata length %d", ErrInvalidImage, metaLen)
	}
	metaStart := size - metaTrailerSz - int64(metaLen)
	if metaStart != metaOffset {
		return nil, fmt.Errorf("%w: metadata offset mismatch", ErrInvalidImage)
	}
	metaBytes := make([]byte, metaLen)
	if _, err := f.ReadAt(metaBytes, metaStart); err != nil {
		return nil, fmt.Errorf("%w: read metadata: %v", ErrInvalidImage, err)
	}
	var m persistedMeta
	if err := json.Unmarshal(metaBytes, &m); err != nil {
		return nil, fmt.Errorf("%w: %v", ErrInvalidImage, err)
	}
	if m.Geometry != g {
		return nil, fmt.Errorf("%w: geometry mismatch between header and metadata", ErrInvalidImage)
	}
	if len(m.Entries) != g.LBACount() {
		return nil, fmt.Errorf("%w: entry count %d want %d", ErrInvalidImage, len(m.Entries), g.LBACount())
	}

	d := &Disk{
		path:       path,
		g:          g,
		f:          f,
		metaOffset: metaOffset,
		bad:        make(map[Phys]bool),
		reverse:    make(map[Phys]int),
		entries:    make([]Entry, g.LBACount()),
	}
	fb, err := normalizePhysList(g, m.FactoryBad)
	if err != nil {
		return nil, fmt.Errorf("%w: factory bad list: %v", ErrInvalidImage, err)
	}
	rb, err := normalizePhysList(g, m.RuntimeBad)
	if err != nil {
		return nil, fmt.Errorf("%w: runtime bad list: %v", ErrInvalidImage, err)
	}
	d.factoryBad = fb
	for _, p := range fb {
		d.bad[p] = true
	}
	for _, p := range rb {
		d.bad[p] = true
	}
	for i := 0; i < g.LBACount(); i++ {
		e := m.Entries[i]
		if e.LBA != i {
			return nil, fmt.Errorf("%w: entry %d has lba %d", ErrInvalidImage, i, e.LBA)
		}
		if e.Readable {
			if !e.Backing.valid(g) {
				return nil, fmt.Errorf("%w: lba %d backing out of range", ErrInvalidImage, i)
			}
			if d.bad[e.Backing] {
				return nil, fmt.Errorf("%w: lba %d backed by defective %s", ErrInvalidImage, i, e.Backing)
			}
			if other, ok := d.reverse[e.Backing]; ok {
				return nil, fmt.Errorf("%w: phys %s double-mapped by lba %d and %d", ErrInvalidImage, e.Backing, other, i)
			}
			d.reverse[e.Backing] = i
		}
		d.entries[i] = e
	}
	return d, nil
}

// Close flushes and closes the image file. It is safe to call more than once.
func (d *Disk) Close() error {
	d.mu.Lock()
	defer d.mu.Unlock()
	if d.closed {
		return nil
	}
	d.closed = true
	if err := d.f.Sync(); err != nil {
		_ = d.f.Close()
		return err
	}
	return d.f.Close()
}

// Path returns the image file path.
func (d *Disk) Path() string { return d.path }

// Geometry returns a copy of the disk geometry.
func (d *Disk) Geometry() Geometry {
	d.mu.Lock()
	defer d.mu.Unlock()
	return d.g
}

// SectorSize returns the sector size in bytes.
func (d *Disk) SectorSize() int {
	d.mu.Lock()
	defer d.mu.Unlock()
	return d.g.SectorSize
}

// LBACount returns the number of logical sectors.
func (d *Disk) LBACount() int {
	d.mu.Lock()
	defer d.mu.Unlock()
	return d.g.LBACount()
}

func (d *Disk) checkOpenLocked() error {
	if d.closed {
		return ErrClosed
	}
	return nil
}

// formatInitialLocked assigns the initial LBA->Phys mapping. Per track it
// walks physical positions in order (data region then contiguous spare
// region), skips factory defects and fills exactly DataPerTrack LBAs.
func (d *Disk) formatInitialLocked() error {
	g := d.g
	lba := 0
	for t := 0; t < g.Tracks; t++ {
		need := g.DataPerTrack
		badInTrack := 0
		for p := range d.bad {
			if p.Track == t {
				badInTrack++
			}
		}
		for slot := 0; slot < g.SlotsPerTrack() && need > 0; slot++ {
			p := Phys{Track: t, Slot: slot}
			if d.bad[p] {
				continue
			}
			d.entries[lba] = Entry{LBA: lba, Readable: true, Backing: p}
			lba++
			need--
		}
		if need > 0 {
			return fmt.Errorf("%w: track %d has %d defective positions but only %d spare positions",
				ErrFactoryTooMany, t, badInTrack, g.SparePerTrack)
		}
	}
	return nil
}

func (d *Disk) writeHeaderLocked() error {
	var hdr [headerSize]byte
	copy(hdr[0:8], magicString)
	binary.BigEndian.PutUint32(hdr[8:12], formatVersion)
	binary.BigEndian.PutUint32(hdr[12:16], uint32(d.g.Tracks))
	binary.BigEndian.PutUint32(hdr[16:20], uint32(d.g.DataPerTrack))
	binary.BigEndian.PutUint32(hdr[20:24], uint32(d.g.SparePerTrack))
	binary.BigEndian.PutUint32(hdr[24:28], uint32(d.g.SectorSize))
	binary.BigEndian.PutUint64(hdr[28:36], uint64(d.g.DataBytes()))
	binary.BigEndian.PutUint64(hdr[36:44], uint64(d.metaOffset))
	_, err := d.f.WriteAt(hdr[:], 0)
	return err
}

// saveMetaLocked writes the JSON metadata frame plus its length/magic trailer
// at metaOffset and truncates away any stale tail from a longer previous
// frame. Caller holds d.mu.
func (d *Disk) saveMetaLocked() error {
	runtime := make([]Phys, 0)
	for p := range d.bad {
		isFactory := false
		for _, fp := range d.factoryBad {
			if fp == p {
				isFactory = true
				break
			}
		}
		if !isFactory {
			runtime = append(runtime, p)
		}
	}
	sortPhys(runtime)

	m := persistedMeta{
		Version:    formatVersion,
		Geometry:   d.g,
		FactoryBad: append([]Phys(nil), d.factoryBad...),
		RuntimeBad: runtime,
		Entries:    append([]Entry(nil), d.entries...),
	}
	b, err := json.MarshalIndent(&m, "", "  ")
	if err != nil {
		return err
	}
	if _, err := d.f.WriteAt(b, d.metaOffset); err != nil {
		return fmt.Errorf("write metadata: %w", err)
	}
	var trailer [metaTrailerSz]byte
	binary.BigEndian.PutUint32(trailer[0:4], uint32(len(b)))
	copy(trailer[4:12], metaMagic)
	if _, err := d.f.WriteAt(trailer[:], d.metaOffset+int64(len(b))); err != nil {
		return fmt.Errorf("write metadata trailer: %w", err)
	}
	end := d.metaOffset + int64(len(b)) + metaTrailerSz
	if err := d.f.Truncate(end); err != nil {
		return fmt.Errorf("truncate metadata tail: %w", err)
	}
	return d.f.Sync()
}

func (d *Disk) rebuildReverseLocked() {
	d.reverse = make(map[Phys]int, len(d.entries))
	for _, e := range d.entries {
		if e.Readable {
			d.reverse[e.Backing] = e.LBA
		}
	}
}

func (d *Disk) physOffset(p Phys) int64 {
	return headerSize + int64(p.Index(d.g))*int64(d.g.SectorSize)
}

// normalizePhysList validates, de-duplicates and sorts a physical position
// list in global physical order.
func normalizePhysList(g Geometry, in []Phys) ([]Phys, error) {
	out := make([]Phys, 0, len(in))
	seen := make(map[Phys]bool, len(in))
	for _, p := range in {
		if !p.valid(g) {
			return nil, fmt.Errorf("%w: %s", ErrInvalidPhys, p)
		}
		if seen[p] {
			continue
		}
		seen[p] = true
		out = append(out, p)
	}
	sortPhys(out)
	return out, nil
}

func sortPhys(ps []Phys) {
	sort.Slice(ps, func(i, j int) bool {
		if ps[i].Track != ps[j].Track {
			return ps[i].Track < ps[j].Track
		}
		return ps[i].Slot < ps[j].Slot
	})
}
