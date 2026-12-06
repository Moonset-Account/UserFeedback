package cabinet

import (
	"errors"
	"fmt"
	"io"
	"sync"
)

// defaultSegmentSize is the plaintext chunk size used when an application does
// not configure WithSegmentSize. One MiB keeps segment count and directory
// size modest for long recordings.
const defaultSegmentSize int64 = 1 << 20

// Option configures a Cabinet.
type Option func(*cabinetConfig)

type cabinetConfig struct {
	tracker     ReadTracker
	segmentSize int64
}

func defaultConfig() cabinetConfig {
	return cabinetConfig{
		tracker:     nopTracker{},
		segmentSize: defaultSegmentSize,
	}
}

// WithReadTracker installs a recorder that receives every physical read
// range issued by the cabinet (header, trailer, directory and segments).
func WithReadTracker(t ReadTracker) Option {
	return func(c *cabinetConfig) {
		if t != nil {
			c.tracker = t
		}
	}
}

// WithSegmentSize sets the plaintext size of each encrypted segment for
// subsequent SealVersion calls. It must be positive. Small values are useful
// for tests and for fine-grained random reads; production recordings use
// the default one MiB segments.
func WithSegmentSize(size int64) Option {
	return func(c *cabinetConfig) {
		c.segmentSize = size
	}
}

// Cabinet is a randomly readable, segment-encrypted archive container.
//
// A cabinet stores an append-only chain of sealed versions. Each version has
// its own AES-256-GCM data key (derived per version from the KeySet master
// key) and an HMAC-authenticated directory committing total length and
// segment layout. Reads verify the directory and every segment they touch
// before any result bytes are returned.
type Cabinet struct {
	id          ArchiveID
	keys        *KeySet
	store       Store
	tracker     ReadTracker
	segmentSize int64

	// sealMu serializes version appends so that version numbers, chain links
	// and trailer updates stay consistent under concurrent sealers.
	sealMu sync.Mutex
}

// Create initializes a brand-new, empty cabinet on store and writes the first
// verifiable directory for the empty archive (version 1, zero segments,
// total length zero) plus the end-of-file trailer. The store must be empty.
func Create(id ArchiveID, keys *KeySet, store Store, opts ...Option) (*Cabinet, error) {
	if err := validateIdentity(id); err != nil {
		return nil, err
	}
	if keys == nil {
		return nil, fmt.Errorf("%w: nil key set", ErrInvalidKey)
	}
	if store == nil {
		return nil, fmt.Errorf("%w: nil store", ErrInvalidArgument)
	}
	cfg := defaultConfig()
	for _, opt := range opts {
		opt(&cfg)
	}
	if cfg.segmentSize <= 0 {
		return nil, fmt.Errorf("%w: segment size must be positive, got %d",
			ErrInvalidArgument, cfg.segmentSize)
	}

	size, err := store.Size()
	if err != nil {
		return nil, fmt.Errorf("%w: read store size: %v", ErrStore, err)
	}
	if size != 0 {
		return nil, fmt.Errorf("%w: Create requires an empty store (current size %d); use Open for an existing cabinet",
			ErrInvalidContainer, size)
	}

	header, err := encodeContainerHeader(id)
	if err != nil {
		return nil, err
	}
	if n, err := store.WriteAt(header, 0); err != nil || n != len(header) {
		return nil, fmt.Errorf("%w: write container header: n=%d err=%v", ErrStore, n, err)
	}

	c := &Cabinet{
		id:          id,
		keys:        keys,
		store:       store,
		tracker:     cfg.tracker,
		segmentSize: cfg.segmentSize,
	}

	// The empty archive still gets a complete, HMAC-authenticated directory.
	dir := &Directory{
		Version:     1,
		ArchiveID:   string(id),
		TotalLength: 0,
		Segments:    nil,
	}
	record, err := encodeDirectoryRecord(dir, keys.ManifestKey)
	if err != nil {
		return nil, err
	}
	dirOffset := int64(len(header))
	if n, err := store.WriteAt(record, dirOffset); err != nil || n != len(record) {
		return nil, fmt.Errorf("%w: write empty directory: n=%d err=%v", ErrStore, n, err)
	}
	trailerBytes := encodeTrailer(&trailer{
		LatestVersion: 1,
		DirOffset:     dirOffset,
		DirLength:     int64(len(record)),
	})
	trailerOffset := dirOffset + int64(len(record))
	if n, err := store.WriteAt(trailerBytes, trailerOffset); err != nil || n != len(trailerBytes) {
		return nil, fmt.Errorf("%w: write trailer: n=%d err=%v", ErrStore, n, err)
	}
	return c, nil
}

// Open opens an existing cabinet, verifies the container header and the
// latest authenticated directory, and returns a handle ready for reads and
// new version seals.
func Open(id ArchiveID, keys *KeySet, store Store, opts ...Option) (*Cabinet, error) {
	if err := validateIdentity(id); err != nil {
		return nil, err
	}
	if keys == nil {
		return nil, fmt.Errorf("%w: nil key set", ErrInvalidKey)
	}
	if store == nil {
		return nil, fmt.Errorf("%w: nil store", ErrInvalidArgument)
	}
	cfg := defaultConfig()
	for _, opt := range opts {
		opt(&cfg)
	}
	if cfg.segmentSize <= 0 {
		return nil, fmt.Errorf("%w: segment size must be positive, got %d",
			ErrInvalidArgument, cfg.segmentSize)
	}

	c := &Cabinet{
		id:          id,
		keys:        keys,
		store:       store,
		tracker:     cfg.tracker,
		segmentSize: cfg.segmentSize,
	}

	// Read the fixed header prefix to discover the total header length, then
	// read the complete header including the variable-length archive id.
	headerPrefix := make([]byte, headerFixedLen)
	if err := c.readAt(ReadEvent{Kind: ReadKindHeader}, headerPrefix, 0); err != nil {
		return nil, fmt.Errorf("read container header prefix: %w", err)
	}
	headerLen, err := peekHeaderLength(headerPrefix)
	if err != nil {
		return nil, err
	}
	fullHeader := make([]byte, headerLen)
	if err := c.readAt(ReadEvent{Kind: ReadKindHeader}, fullHeader, 0); err != nil {
		return nil, fmt.Errorf("read full container header: %w", err)
	}
	gotID, parsedLen, err := parseContainerHeader(fullHeader)
	if err != nil {
		return nil, err
	}
	if parsedLen != headerLen {
		return nil, fmt.Errorf("%w: header length mismatch", ErrInvalidContainer)
	}
	if gotID != id {
		return nil, fmt.Errorf("%w: header archive id %q does not match requested %q",
			ErrInvalidContainer, gotID, id)
	}

	// Verify the latest directory up front so Open fails on tampered or
	// incomplete containers rather than on the first read.
	if _, err := c.loadLatestDirectory(); err != nil {
		return nil, err
	}
	return c, nil
}

func validateIdentity(id ArchiveID) error {
	if len(id) == 0 {
		return fmt.Errorf("%w: archive id must not be empty", ErrInvalidArgument)
	}
	if len(id) > int(^uint16(0)) {
		return fmt.Errorf("%w: archive id too long", ErrInvalidArgument)
	}
	return nil
}

// readAt performs a full read of p at offset and records each underlying
// ReadAt call through the tracker. It implements the io.ReaderAt full-read
// contract used by the library.
func (c *Cabinet) readAt(template ReadEvent, p []byte, off int64) error {
	if off < 0 {
		return fmt.Errorf("%w: negative read offset %d", ErrInvalidArgument, off)
	}
	got := 0
	for got < len(p) {
		n, err := c.store.ReadAt(p[got:], off+int64(got))
		if n > 0 {
			ev := template
			ev.Offset = off + int64(got)
			ev.Size = int64(n)
			ev.OK = err == nil
			c.tracker.Observe(ev)
			got += n
		}
		if err != nil {
			if errors.Is(err, io.EOF) && got == len(p) {
				return nil
			}
			return fmt.Errorf("%w: physical read at offset %d: %v", ErrStore, off, err)
		}
		if n == 0 {
			return fmt.Errorf("%w: zero-byte read at offset %d", ErrStore, off)
		}
	}
	return nil
}

// readDirectoryAt reads and authenticates one directory record at the given
// location. The returned Directory has its location fields populated.
func (c *Cabinet) readDirectoryAt(offset, length int64) (*Directory, error) {
	if offset < 0 || length <= 0 {
		return nil, fmt.Errorf("%w: bad directory location off=%d len=%d",
			ErrInvalidContainer, offset, length)
	}
	record := make([]byte, length)
	if err := c.readAt(ReadEvent{Kind: ReadKindDirectory}, record, offset); err != nil {
		return nil, err
	}
	d, err := parseDirectoryRecord(record, c.keys.ManifestKey)
	if err != nil {
		return nil, err
	}
	d.DirOffset = offset
	d.DirLength = length
	return d, nil
}

// loadLatestDirectory reads the trailer and the latest directory, verifies
// the HMAC and validates the committed layout against the store size.
func (c *Cabinet) loadLatestDirectory() (*Directory, error) {
	size, err := c.store.Size()
	if err != nil {
		return nil, fmt.Errorf("%w: get store size: %v", ErrStore, err)
	}
	if size < trailerSize {
		return nil, fmt.Errorf("%w: store size %d is smaller than trailer %d",
			ErrInvalidContainer, size, trailerSize)
	}
	trailerBytes := make([]byte, trailerSize)
	trailerOffset := size - trailerSize
	if err := c.readAt(ReadEvent{Kind: ReadKindTrailer}, trailerBytes, trailerOffset); err != nil {
		return nil, err
	}
	tr, err := decodeTrailer(trailerBytes)
	if err != nil {
		return nil, err
	}
	if tr.DirOffset > size || tr.DirLength > size-tr.DirOffset {
		return nil, fmt.Errorf("%w: trailer directory pointer [off=%d len=%d] outside store size %d",
			ErrInvalidContainer, tr.DirOffset, tr.DirLength, size)
	}
	d, err := c.readDirectoryAt(tr.DirOffset, tr.DirLength)
	if err != nil {
		return nil, err
	}
	if d.Version != tr.LatestVersion {
		return nil, fmt.Errorf("%w: trailer latest version %d does not match directory version %d",
			ErrInvalidContainer, tr.LatestVersion, d.Version)
	}
	if err := d.validateLayout(size, c.id); err != nil {
		return nil, err
	}
	return d, nil
}

// loadDirectoryForVersion returns the authenticated directory for version.
// Version 0 selects the latest version. Older directories are reached through
// the HMAC-bound predecessor chain.
func (c *Cabinet) loadDirectoryForVersion(version uint64) (*Directory, error) {
	latest, err := c.loadLatestDirectory()
	if err != nil {
		return nil, err
	}
	if version == 0 || latest.Version == version {
		return latest, nil
	}

	size, err := c.store.Size()
	if err != nil {
		return nil, fmt.Errorf("%w: get store size: %v", ErrStore, err)
	}
	cur := latest
	for cur.PrevDirOffset != 0 {
		if cur.PrevDirLength <= 0 {
			return nil, fmt.Errorf("%w: directory v%d has bad predecessor length",
				ErrInvalidContainer, cur.Version)
		}
		prev, err := c.readDirectoryAt(cur.PrevDirOffset, cur.PrevDirLength)
		if err != nil {
			return nil, err
		}
		if err := prev.validateLayout(size, c.id); err != nil {
			return nil, err
		}
		if prev.Version >= cur.Version {
			return nil, fmt.Errorf("%w: version chain is not descending at v%d -> v%d",
				ErrInvalidContainer, cur.Version, prev.Version)
		}
		if prev.Version == version {
			return prev, nil
		}
		cur = prev
	}
	return nil, fmt.Errorf("%w: archive %s has no version %d",
		ErrVersionNotFound, c.id, version)
}

// LatestInfo verifies the latest directory and returns its committed metadata.
func (c *Cabinet) LatestInfo() (VersionInfo, error) {
	d, err := c.loadLatestDirectory()
	if err != nil {
		return VersionInfo{}, err
	}
	return d.toInfo(0), nil
}

// Versions walks the authenticated version chain from newest to oldest and
// returns the metadata for every version, oldest first. Each directory is
// independently HMAC-verified and layout-validated.
func (c *Cabinet) Versions() ([]VersionInfo, error) {
	latest, err := c.loadLatestDirectory()
	if err != nil {
		return nil, err
	}
	size, err := c.store.Size()
	if err != nil {
		return nil, fmt.Errorf("%w: get store size: %v", ErrStore, err)
	}

	newestFirst := make([]*Directory, 0, 4)
	cur := latest
	for {
		newestFirst = append(newestFirst, cur)
		if cur.PrevDirOffset == 0 {
			break
		}
		prev, err := c.readDirectoryAt(cur.PrevDirOffset, cur.PrevDirLength)
		if err != nil {
			return nil, err
		}
		if err := prev.validateLayout(size, c.id); err != nil {
			return nil, err
		}
		cur = prev
	}

	infos := make([]VersionInfo, 0, len(newestFirst))
	for i := len(newestFirst) - 1; i >= 0; i-- {
		d := newestFirst[i]
		var prevVersion uint64
		if i+1 < len(newestFirst) {
			prevVersion = newestFirst[i+1].Version
		}
		infos = append(infos, d.toInfo(prevVersion))
	}
	return infos, nil
}

// SealVersion encrypts plaintext as a brand-new archive version and appends
// its segment frames, authenticated directory and trailer.
//
// A fresh encryption context (fresh HKDF-derived version key and a fresh
// nonce-uniqueness guard) is allocated for every call; the same root key is
// never reused under one data key across versions and no GCM nonce is ever
// reused within a version.
func (c *Cabinet) SealVersion(plaintext []byte) (VersionInfo, error) {
	c.sealMu.Lock()
	defer c.sealMu.Unlock()

	// Verify the current commitment before appending a new version.
	latest, err := c.loadLatestDirectory()
	if err != nil {
		return VersionInfo{}, fmt.Errorf("seal version: verify current directory: %w", err)
	}
	size, err := c.store.Size()
	if err != nil {
		return VersionInfo{}, fmt.Errorf("%w: get store size: %v", ErrStore, err)
	}

	nextVersion := latest.Version + 1
	ctx, err := newEncryptionContext(c.id, nextVersion, c.keys.MasterKey)
	if err != nil {
		return VersionInfo{}, err
	}

	segSize := int(c.segmentSize)
	layouts := make([]SegmentLayout, 0)
	writeOffset := size

	for start := 0; start < len(plaintext); {
		end := start + segSize
		if end < start || end > len(plaintext) {
			end = len(plaintext)
		}
		segmentPlain := plaintext[start:end]
		seq := uint64(len(layouts))

		frame, err := ctx.sealSegment(seq, segmentPlain)
		if err != nil {
			return VersionInfo{}, fmt.Errorf("seal segment %d: %w", seq, err)
		}
		n, err := c.store.WriteAt(frame, writeOffset)
		if err != nil {
			return VersionInfo{}, fmt.Errorf("%w: write segment %d at %d: %v",
				ErrStore, seq, writeOffset, err)
		}
		if n != len(frame) {
			return VersionInfo{}, fmt.Errorf("%w: short write of segment %d: %d/%d",
				ErrStore, seq, n, len(frame))
		}
		layouts = append(layouts, SegmentLayout{
			Seq:      seq,
			PlainLen: int64(len(segmentPlain)),
			Offset:   writeOffset,
			FrameLen: int64(len(frame)),
		})
		writeOffset += int64(len(frame))
		start = end
	}

	dir := &Directory{
		Version:       nextVersion,
		PrevDirOffset: latest.DirOffset,
		PrevDirLength: latest.DirLength,
		ArchiveID:     string(c.id),
		TotalLength:   int64(len(plaintext)),
		Segments:      layouts,
	}
	record, err := encodeDirectoryRecord(dir, c.keys.ManifestKey)
	if err != nil {
		return VersionInfo{}, err
	}
	dirOffset := writeOffset
	n, err := c.store.WriteAt(record, dirOffset)
	if err != nil {
		return VersionInfo{}, fmt.Errorf("%w: write directory: %v", ErrStore, err)
	}
	if n != len(record) {
		return VersionInfo{}, fmt.Errorf("%w: short directory write: %d/%d", ErrStore, n, len(record))
	}

	trailerBytes := encodeTrailer(&trailer{
		LatestVersion: nextVersion,
		DirOffset:     dirOffset,
		DirLength:     int64(len(record)),
	})
	trailerOffset := dirOffset + int64(len(record))
	if n, err := c.store.WriteAt(trailerBytes, trailerOffset); err != nil || n != len(trailerBytes) {
		return VersionInfo{}, fmt.Errorf("%w: write new trailer: n=%d err=%v", ErrStore, n, err)
	}

	dir.DirOffset = dirOffset
	dir.DirLength = int64(len(record))
	return dir.toInfo(latest.Version), nil
}

// ReadRange returns the plaintext bytes [start, end) of the latest version.
// The directory and every segment overlapping the range are fully verified
// before the clipped result is assembled and returned; on any failure the
// returned slice is nil and no partial plaintext is exposed.
func (c *Cabinet) ReadRange(start, end int64) ([]byte, error) {
	return c.ReadVersionRange(0, start, end)
}

// ReadVersionRange returns the plaintext bytes [start, end) of the named
// version. Version 0 means the latest version. The same verify-all-then-
// return protocol applies.
func (c *Cabinet) ReadVersionRange(version uint64, start, end int64) ([]byte, error) {
	if start < 0 || end < start {
		return nil, fmt.Errorf("%w: invalid range [%d,%d)", ErrRangeOutOfBounds, start, end)
	}
	dir, err := c.loadDirectoryForVersion(version)
	if err != nil {
		return nil, err
	}
	if end > dir.TotalLength {
		return nil, fmt.Errorf("%w: range [%d,%d) exceeds %s version %d total length %d",
			ErrRangeOutOfBounds, start, end, c.id, dir.Version, dir.TotalLength)
	}
	return c.readRangeFromDirectory(dir, start, end)
}

// involvedSegment describes one segment overlapping a requested range and
// the exact sub-slice needed from its decrypted plaintext.
type involvedSegment struct {
	layout     SegmentLayout
	localStart int64
	localEnd   int64
}

// readRangeFromDirectory implements the two-phase read protocol:
//
//  1. Read and AES-GCM-authenticate every involved segment (AAD checked
//     against the committed archive id/version/sequence/plaintext length).
//     Plaintexts stay in local variables.
//  2. Only after every involved segment succeeds, clip and concatenate the
//     requested bytes into the single returned slice.
//
// Therefore a failure of the last involved segment prevents any earlier
// plaintext from ever being returned to the caller.
func (c *Cabinet) readRangeFromDirectory(dir *Directory, start, end int64) ([]byte, error) {
	if start == end {
		// An empty range needs no segment data; the directory was already
		// verified by the caller.
		return make([]byte, 0), nil
	}

	involved := make([]involvedSegment, 0, 1)
	var plainPos int64
	for _, seg := range dir.Segments {
		segPlainEnd := plainPos + seg.PlainLen
		if start < segPlainEnd && end > plainPos {
			localStart := start - plainPos
			if localStart < 0 {
				localStart = 0
			}
			localEnd := end - plainPos
			if localEnd > seg.PlainLen {
				localEnd = seg.PlainLen
			}
			if localStart < localEnd {
				involved = append(involved, involvedSegment{
					layout:     seg,
					localStart: localStart,
					localEnd:   localEnd,
				})
			}
		}
		plainPos = segPlainEnd
	}
	if len(involved) == 0 {
		// Defensive: a non-empty, in-bounds range must overlap a segment in
		// a validated directory whose lengths sum to TotalLength.
		return make([]byte, 0), nil
	}

	ctx, err := newEncryptionContext(c.id, dir.Version, c.keys.MasterKey)
	if err != nil {
		return nil, err
	}

	// Phase 1: verify all involved segments.
	verified := make([][]byte, len(involved))
	for i, iss := range involved {
		frame := make([]byte, iss.layout.FrameLen)
		event := ReadEvent{
			Kind:       ReadKindSegment,
			Version:    dir.Version,
			SegmentSeq: iss.layout.Seq,
		}
		if err := c.readAt(event, frame, iss.layout.Offset); err != nil {
			return nil, fmt.Errorf("read segment %d at offset %d: %w",
				iss.layout.Seq, iss.layout.Offset, err)
		}
		plain, err := ctx.openSegment(iss.layout.Seq, iss.layout.PlainLen, frame)
		if err != nil {
			return nil, err
		}
		verified[i] = plain
	}

	// Phase 2: assemble the single clipped result.
	result := make([]byte, 0, end-start)
	for i, iss := range involved {
		result = append(result, verified[i][iss.localStart:iss.localEnd]...)
	}
	return result, nil
}

// RangeReader presents one sealed version as an io.ReaderAt over its
// plaintext. Each ReadAt call independently verifies the directory and all
// segments covering the requested interval before returning bytes.
type RangeReader struct {
	c       *Cabinet
	version uint64
	total   int64
}

// NewRangeReader returns an io.ReaderAt-backed random reader for the named
// version. Version 0 selects the latest version.
func (c *Cabinet) NewRangeReader(version uint64) (*RangeReader, error) {
	dir, err := c.loadDirectoryForVersion(version)
	if err != nil {
		return nil, err
	}
	return &RangeReader{c: c, version: dir.Version, total: dir.TotalLength}, nil
}

// Len returns the committed plaintext length of the version.
func (r *RangeReader) Len() int64 { return r.total }

// ReadAt implements io.ReaderAt. A read that extends beyond the version
// length returns ErrRangeOutOfBounds; use io.NewSectionReader for EOF-style
// sequential access.
func (r *RangeReader) ReadAt(p []byte, off int64) (int, error) {
	if off < 0 {
		return 0, fmt.Errorf("%w: negative offset %d", ErrRangeOutOfBounds, off)
	}
	if off >= r.total {
		return 0, io.EOF
	}
	end := off + int64(len(p))
	if end > r.total {
		return 0, fmt.Errorf("%w: ReadAt [%d,%d) exceeds version length %d",
			ErrRangeOutOfBounds, off, end, r.total)
	}
	data, err := r.c.ReadVersionRange(r.version, off, end)
	if err != nil {
		return 0, err
	}
	copy(p, data)
	return len(data), nil
}
