package cabinet

import (
	"crypto/hmac"
	"crypto/sha256"
	"encoding/binary"
	"fmt"
)

// On-disk magic values and format version. All multi-byte integers are
// big-endian.
const (
	magicContainer = "CABCAB01" // container header magic (8 bytes)
	magicDirectory = "CABDIR01" // directory record magic (8 bytes)
	magicTrailer   = "CABTRL01" // fixed end-of-file trailer magic (8 bytes)
	formatVersion  = uint16(1)

	trailerSize = 40 // 8 magic + 8 version + 8 dirOffset + 8 dirLength + 4 flags + 4 reserved
	macSize     = sha256.Size

	// Fixed prefix of the container header before the archive id.
	headerFixedLen = 8 + 2 + 2 + 2 // magic, format version, header length, id length
	// Fixed part of a directory body before id/total/count/entries.
	dirFixedPrefixLen = 8 + 2 + 8 + 8 + 8 + 8 + 2 // magic, ver, version, recLen, prevOff, prevLen, idLen
	dirTailFixedLen   = 8 + 4                     // total length + segment count
	// Minimum directory record: fixed prefix (with empty id) + tail + one? zero entries + MAC.
	minDirRecordLen = dirFixedPrefixLen + dirTailFixedLen + macSize
)

// SegmentLayout is the committed physical layout of one encrypted segment.
type SegmentLayout struct {
	// Seq is the zero-based segment sequence number, bound into the AAD.
	Seq uint64
	// PlainLen is the exact plaintext length of the segment.
	PlainLen int64
	// Offset is the absolute byte offset of the segment frame in the store.
	Offset int64
	// FrameLen is the full frame size: nonceSize + PlainLen + gcmTagSize.
	FrameLen int64
}

// Directory is the key-authenticated commitment for one archive version.
// It commits the total plaintext length and the complete segment layout.
type Directory struct {
	Version       uint64
	RecordLength  int64 // total length of this record including its MAC
	PrevDirOffset int64 // absolute offset of the previous version's directory (0 for v1)
	PrevDirLength int64 // length of the previous version's directory record
	ArchiveID     string
	TotalLength   int64
	Segments      []SegmentLayout

	// Location of this record in the store, filled by the loader.
	DirOffset int64
	DirLength int64
}

// VersionInfo is the public, read-only view of one sealed version.
type VersionInfo struct {
	Version      uint64
	ArchiveID    ArchiveID
	TotalLength  int64
	SegmentCount int
	// SegmentSize is the largest committed segment plaintext length. It equals
	// the configured chunk size for all full segments; the final segment may be
	// shorter. It is 0 for an empty archive.
	SegmentSize  int64
	DirectoryOff int64
	DirectoryLen int64
	PrevVersion  uint64
	Segments     []SegmentLayout
}

func (d *Directory) toInfo(prevVersion uint64) VersionInfo {
	var largest int64
	for _, s := range d.Segments {
		if s.PlainLen > largest {
			largest = s.PlainLen
		}
	}
	return VersionInfo{
		Version:      d.Version,
		ArchiveID:    ArchiveID(d.ArchiveID),
		TotalLength:  d.TotalLength,
		SegmentCount: len(d.Segments),
		SegmentSize:  largest,
		DirectoryOff: d.DirOffset,
		DirectoryLen: d.DirLength,
		PrevVersion:  prevVersion,
		Segments:     append([]SegmentLayout(nil), d.Segments...),
	}
}

// ---- primitive encoding helpers ----

func appendU16(b []byte, v uint16) []byte {
	var buf [2]byte
	binary.BigEndian.PutUint16(buf[:], v)
	return append(b, buf[:]...)
}

func appendU32(b []byte, v uint32) []byte {
	var buf [4]byte
	binary.BigEndian.PutUint32(buf[:], v)
	return append(b, buf[:]...)
}

func appendU64(b []byte, v uint64) []byte {
	var buf [8]byte
	binary.BigEndian.PutUint64(buf[:], v)
	return append(b, buf[:]...)
}

// byteReader is a bounds-checked big-endian reader over a byte slice.
type byteReader struct {
	b   []byte
	pos int
}

func newByteReader(b []byte) *byteReader { return &byteReader{b: b} }

func (r *byteReader) remaining() int { return len(r.b) - r.pos }

func (r *byteReader) readByte() (byte, error) {
	if r.pos >= len(r.b) {
		return 0, fmt.Errorf("%w: truncated record", ErrInvalidContainer)
	}
	v := r.b[r.pos]
	r.pos++
	return v, nil
}

func (r *byteReader) readU16() (uint16, error) {
	if r.remaining() < 2 {
		return 0, fmt.Errorf("%w: truncated uint16", ErrInvalidContainer)
	}
	v := binary.BigEndian.Uint16(r.b[r.pos:])
	r.pos += 2
	return v, nil
}

func (r *byteReader) readU32() (uint32, error) {
	if r.remaining() < 4 {
		return 0, fmt.Errorf("%w: truncated uint32", ErrInvalidContainer)
	}
	v := binary.BigEndian.Uint32(r.b[r.pos:])
	r.pos += 4
	return v, nil
}

func (r *byteReader) readU64() (uint64, error) {
	if r.remaining() < 8 {
		return 0, fmt.Errorf("%w: truncated uint64", ErrInvalidContainer)
	}
	v := binary.BigEndian.Uint64(r.b[r.pos:])
	r.pos += 8
	return v, nil
}

func (r *byteReader) readBytes(n int) ([]byte, error) {
	if n < 0 || r.remaining() < n {
		return nil, fmt.Errorf("%w: truncated byte field", ErrInvalidContainer)
	}
	v := append([]byte(nil), r.b[r.pos:r.pos+n]...)
	r.pos += n
	return v, nil
}

// ---- container header ----

func encodeContainerHeader(id ArchiveID) ([]byte, error) {
	if len(id) == 0 {
		return nil, fmt.Errorf("%w: archive id must not be empty", ErrInvalidArgument)
	}
	if len(id) > int(^uint16(0)) {
		return nil, fmt.Errorf("%w: archive id too long", ErrInvalidArgument)
	}
	b := make([]byte, 0, headerFixedLen+len(id))
	b = append(b, magicContainer...)
	b = appendU16(b, formatVersion)
	b = appendU16(b, uint16(headerFixedLen+len(id))) // headerLength
	b = appendU16(b, uint16(len(id)))
	b = append(b, id...)
	return b, nil
}

// peekHeaderLength validates the fixed header prefix and returns the total
// header length (prefix plus archive id). It lets Open issue a single
// full-header read after the fixed prefix.
func peekHeaderLength(p []byte) (int, error) {
	if len(p) < headerFixedLen {
		return 0, fmt.Errorf("%w: header prefix too short", ErrInvalidContainer)
	}
	if string(p[:len(magicContainer)]) != magicContainer {
		return 0, fmt.Errorf("%w: bad container magic", ErrInvalidContainer)
	}
	if ver := binary.BigEndian.Uint16(p[8:10]); ver != formatVersion {
		return 0, fmt.Errorf("%w: unsupported container format version %d", ErrInvalidContainer, ver)
	}
	headerLen := int(binary.BigEndian.Uint16(p[10:12]))
	idLen := int(binary.BigEndian.Uint16(p[12:14]))
	if headerLen != headerFixedLen+idLen {
		return 0, fmt.Errorf("%w: inconsistent header length", ErrInvalidContainer)
	}
	if headerLen <= headerFixedLen {
		return 0, fmt.Errorf("%w: empty archive id", ErrInvalidContainer)
	}
	return headerLen, nil
}

// parseContainerHeader validates the header and returns the archive id and the
// total header length.
func parseContainerHeader(p []byte) (ArchiveID, int, error) {
	if len(p) < headerFixedLen {
		return "", 0, fmt.Errorf("%w: header too short", ErrInvalidContainer)
	}
	if string(p[:len(magicContainer)]) != magicContainer {
		return "", 0, fmt.Errorf("%w: bad container magic", ErrInvalidContainer)
	}
	r := newByteReader(p)
	if _, err := r.readBytes(len(magicContainer)); err != nil {
		return "", 0, err
	}
	ver, err := r.readU16()
	if err != nil {
		return "", 0, err
	}
	if ver != formatVersion {
		return "", 0, fmt.Errorf("%w: unsupported container format version %d", ErrInvalidContainer, ver)
	}
	headerLen, err := r.readU16()
	if err != nil {
		return "", 0, err
	}
	idLen, err := r.readU16()
	if err != nil {
		return "", 0, err
	}
	if int(headerLen) != headerFixedLen+int(idLen) {
		return "", 0, fmt.Errorf("%w: inconsistent header length", ErrInvalidContainer)
	}
	if len(p) < int(headerLen) {
		return "", 0, fmt.Errorf("%w: truncated header", ErrInvalidContainer)
	}
	idBytes, err := r.readBytes(int(idLen))
	if err != nil {
		return "", 0, err
	}
	if len(idBytes) == 0 {
		return "", 0, fmt.Errorf("%w: empty archive id", ErrInvalidContainer)
	}
	return ArchiveID(string(idBytes)), int(headerLen), nil
}

// ---- directory record ----

// encodeDirectoryBody encodes the authenticated directory body (without MAC).
// d.RecordLength must already be set to the final record length; the field is
// fixed-width so filling it before encoding does not change the body size.
func encodeDirectoryBody(d *Directory) []byte {
	b := make([]byte, 0, dirFixedPrefixLen+len(d.ArchiveID)+dirTailFixedLen+len(d.Segments)*32)
	b = append(b, magicDirectory...)
	b = appendU16(b, formatVersion)
	b = appendU64(b, d.Version)
	b = appendU64(b, uint64(d.RecordLength))
	b = appendU64(b, uint64(d.PrevDirOffset))
	b = appendU64(b, uint64(d.PrevDirLength))
	b = appendU16(b, uint16(len(d.ArchiveID)))
	b = append(b, d.ArchiveID...)
	b = appendU64(b, uint64(d.TotalLength))
	b = appendU32(b, uint32(len(d.Segments)))
	for _, s := range d.Segments {
		b = appendU64(b, s.Seq)
		b = appendU64(b, uint64(s.PlainLen))
		b = appendU64(b, uint64(s.Offset))
		b = appendU64(b, uint64(s.FrameLen))
	}
	return b
}

// encodeDirectoryRecord builds the complete directory record
// (canonical body || HMAC-SHA256) and sets d.RecordLength.
func encodeDirectoryRecord(d *Directory, manifestKey []byte) ([]byte, error) {
	if d.Version == 0 {
		return nil, fmt.Errorf("%w: directory version must be >= 1", ErrInvalidArgument)
	}
	if len(d.ArchiveID) == 0 || len(d.ArchiveID) > int(^uint16(0)) {
		return nil, fmt.Errorf("%w: bad archive id in directory", ErrInvalidArgument)
	}
	// Determine the fixed record length, then encode with the self-reported
	// length filled in, then authenticate the exact bytes.
	prototype := encodeDirectoryBody(d)
	d.RecordLength = int64(len(prototype) + macSize)
	body := encodeDirectoryBody(d)
	if len(body) != len(prototype) {
		return nil, fmt.Errorf("%w: directory encoding length changed", ErrInvalidContainer)
	}
	mac := hmacSHA256(manifestKey, body)
	record := make([]byte, 0, len(body)+macSize)
	record = append(record, body...)
	record = append(record, mac...)
	return record, nil
}

// parseDirectoryRecord verifies the keyed MAC and decodes the record. The MAC
// is checked with a constant-time comparison before any field is trusted.
func parseDirectoryRecord(record []byte, manifestKey []byte) (*Directory, error) {
	if len(record) < minDirRecordLen {
		return nil, fmt.Errorf("%w: directory record too short (%d bytes)", ErrInvalidContainer, len(record))
	}
	bodyLen := len(record) - macSize
	body := record[:bodyLen]
	gotMAC := record[bodyLen:]
	wantMAC := hmacSHA256(manifestKey, body)
	if !hmac.Equal(gotMAC, wantMAC) {
		return nil, fmt.Errorf("%w: HMAC mismatch", ErrDirectoryAuth)
	}

	r := newByteReader(body)
	magic, err := r.readBytes(len(magicDirectory))
	if err != nil {
		return nil, err
	}
	if string(magic) != magicDirectory {
		return nil, fmt.Errorf("%w: bad directory magic", ErrInvalidContainer)
	}
	ver, err := r.readU16()
	if err != nil {
		return nil, err
	}
	if ver != formatVersion {
		return nil, fmt.Errorf("%w: unsupported directory format version %d", ErrInvalidContainer, ver)
	}
	d := &Directory{}
	version, err := r.readU64()
	if err != nil {
		return nil, err
	}
	d.Version = version
	recordLength, err := r.readU64()
	if err != nil {
		return nil, err
	}
	d.RecordLength = int64(recordLength)
	if d.RecordLength != int64(len(record)) {
		return nil, fmt.Errorf("%w: self-reported record length %d != actual %d",
			ErrInvalidContainer, d.RecordLength, len(record))
	}
	prevOff, err := r.readU64()
	if err != nil {
		return nil, err
	}
	d.PrevDirOffset = int64(prevOff)
	prevLen, err := r.readU64()
	if err != nil {
		return nil, err
	}
	d.PrevDirLength = int64(prevLen)
	idLen, err := r.readU16()
	if err != nil {
		return nil, err
	}
	idBytes, err := r.readBytes(int(idLen))
	if err != nil {
		return nil, err
	}
	d.ArchiveID = string(idBytes)
	total, err := r.readU64()
	if err != nil {
		return nil, err
	}
	d.TotalLength = int64(total)
	count32, err := r.readU32()
	if err != nil {
		return nil, err
	}
	count := int(count32)
	// Each entry is 32 bytes; reject impossible counts before allocating.
	if count > r.remaining()/32 {
		return nil, fmt.Errorf("%w: segment count %d exceeds record", ErrInvalidContainer, count)
	}
	d.Segments = make([]SegmentLayout, 0, count)
	for i := 0; i < count; i++ {
		seq, err := r.readU64()
		if err != nil {
			return nil, err
		}
		plainLen, err := r.readU64()
		if err != nil {
			return nil, err
		}
		off, err := r.readU64()
		if err != nil {
			return nil, err
		}
		frameLen, err := r.readU64()
		if err != nil {
			return nil, err
		}
		d.Segments = append(d.Segments, SegmentLayout{
			Seq:      seq,
			PlainLen: int64(plainLen),
			Offset:   int64(off),
			FrameLen: int64(frameLen),
		})
	}
	if r.remaining() != 0 {
		return nil, fmt.Errorf("%w: %d trailing bytes in directory body", ErrInvalidContainer, r.remaining())
	}
	return d, nil
}

// validateLayout checks internal consistency and that every committed range
// lies inside the store. It is called after MAC verification so that a
// malformed-but-authenticated record (which cannot arise from this library,
// but could from a buggy peer) is still rejected.
func (d *Directory) validateLayout(storeSize int64, expectedID ArchiveID) error {
	if d.ArchiveID != string(expectedID) {
		return fmt.Errorf("%w: directory archive id %q != expected %q",
			ErrInvalidContainer, d.ArchiveID, expectedID)
	}
	if d.Version == 0 {
		return fmt.Errorf("%w: directory version is zero", ErrInvalidContainer)
	}
	if d.TotalLength < 0 || d.RecordLength <= 0 {
		return fmt.Errorf("%w: negative total length or bad record length", ErrInvalidContainer)
	}
	if d.PrevDirOffset < 0 || d.PrevDirLength < 0 {
		return fmt.Errorf("%w: negative predecessor pointer", ErrInvalidContainer)
	}
	if d.DirOffset < 0 || d.DirLength <= 0 {
		return fmt.Errorf("%w: directory location not set", ErrInvalidContainer)
	}
	if d.DirOffset > storeSize || d.DirLength > storeSize-d.DirOffset {
		return fmt.Errorf("%w: directory record outside store (off=%d len=%d size=%d)",
			ErrInvalidContainer, d.DirOffset, d.DirLength, storeSize)
	}

	var sumPlain int64
	for i, s := range d.Segments {
		if s.Seq != uint64(i) {
			return fmt.Errorf("%w: segment sequence gap at index %d: got %d",
				ErrInvalidContainer, i, s.Seq)
		}
		if s.PlainLen <= 0 {
			return fmt.Errorf("%w: segment %d has non-positive plaintext length", ErrInvalidContainer, i)
		}
		wantFrame := int64(nonceSize+gcmTagSize) + s.PlainLen
		if s.FrameLen != wantFrame {
			return fmt.Errorf("%w: segment %d frame length %d != expected %d",
				ErrInvalidContainer, i, s.FrameLen, wantFrame)
		}
		if s.Offset < 0 || s.FrameLen <= 0 || s.Offset > storeSize || s.FrameLen > storeSize-s.Offset {
			return fmt.Errorf("%w: segment %d frame outside store", ErrInvalidContainer, i)
		}
		if i > 0 {
			prev := d.Segments[i-1]
			if s.Offset != prev.Offset+prev.FrameLen {
				return fmt.Errorf("%w: segment %d is not contiguous with previous frame", ErrInvalidContainer, i)
			}
		}
		sumPlain += s.PlainLen
	}
	if sumPlain != d.TotalLength {
		return fmt.Errorf("%w: summed plaintext length %d != committed total %d",
			ErrInvalidContainer, sumPlain, d.TotalLength)
	}
	if len(d.Segments) > 0 {
		last := d.Segments[len(d.Segments)-1]
		frameEnd := last.Offset + last.FrameLen
		if d.DirOffset != frameEnd {
			return fmt.Errorf("%w: directory offset %d does not follow last segment frame ending %d",
				ErrInvalidContainer, d.DirOffset, frameEnd)
		}
	}
	return nil
}

// ---- trailer ----

type trailer struct {
	LatestVersion uint64
	DirOffset     int64
	DirLength     int64
	Flags         uint32
}

func encodeTrailer(t *trailer) []byte {
	b := make([]byte, trailerSize)
	copy(b[0:8], magicTrailer)
	binary.BigEndian.PutUint64(b[8:16], t.LatestVersion)
	binary.BigEndian.PutUint64(b[16:24], uint64(t.DirOffset))
	binary.BigEndian.PutUint64(b[24:32], uint64(t.DirLength))
	binary.BigEndian.PutUint32(b[32:36], t.Flags)
	// b[36:40] reserved zero.
	return b
}

func decodeTrailer(b []byte) (*trailer, error) {
	if len(b) != trailerSize {
		return nil, fmt.Errorf("%w: trailer must be %d bytes, got %d",
			ErrInvalidContainer, trailerSize, len(b))
	}
	if string(b[0:8]) != magicTrailer {
		return nil, fmt.Errorf("%w: bad trailer magic", ErrInvalidContainer)
	}
	t := &trailer{
		LatestVersion: binary.BigEndian.Uint64(b[8:16]),
		DirOffset:     int64(binary.BigEndian.Uint64(b[16:24])),
		DirLength:     int64(binary.BigEndian.Uint64(b[24:32])),
		Flags:         binary.BigEndian.Uint32(b[32:36]),
	}
	if t.LatestVersion == 0 || t.DirOffset < 0 || t.DirLength <= 0 {
		return nil, fmt.Errorf("%w: invalid trailer fields", ErrInvalidContainer)
	}
	return t, nil
}
