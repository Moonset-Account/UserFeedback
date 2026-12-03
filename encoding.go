package securepage

import (
	"encoding/binary"
	"hash/crc32"
	"math"
)

const rootMagic = "SPGR0001"

// Root record layout (all integers are big-endian):
//
//	0   8  magic "SPGR0001"
//	8  16  version
//	16 24  NumPages
//	24 28  PageSize
//	28 32  reserved
//	32 64  Root hash
//	64 72  NextPageSlot
//	72 ... NumPages * 32 leaf hashes
//	...    NumPages * 8 page slot IDs
//	last 4 CRC-32-IEEE over every preceding byte
const (
	rootMagicSize       = 8
	rootFixedHeaderSize = 72
	rootCRCSize         = 4
	hashSize            = 32
)

type rootRecord struct {
	Version      uint64
	NumPages     uint64
	PageSize     uint32
	Root         Hash
	NextPageSlot uint64
	LeafHashes   []Hash
	PageSlots    []uint64
}

func rootFrameSize(numPages int) int {
	return rootFixedHeaderSize + numPages*(hashSize+8) + rootCRCSize
}

func encodeRootRecord(r *rootRecord) ([]byte, error) {
	n := int(r.NumPages)
	if n <= 0 || n&(n-1) != 0 {
		return nil, ErrInvalidTreeSize
	}
	if len(r.LeafHashes) != n || len(r.PageSlots) != n {
		return nil, ErrCorruptRootRecord
	}
	if r.PageSize > math.MaxUint32 {
		return nil, ErrInvalidPageSize
	}

	frame := make([]byte, rootFrameSize(n))
	pos := 0
	copy(frame[pos:pos+rootMagicSize], rootMagic)
	pos += rootMagicSize

	binary.BigEndian.PutUint64(frame[pos:], r.Version)
	pos += 8
	binary.BigEndian.PutUint64(frame[pos:], r.NumPages)
	pos += 8
	binary.BigEndian.PutUint32(frame[pos:], r.PageSize)
	pos += 4
	binary.BigEndian.PutUint32(frame[pos:], 0) // reserved
	pos += 4

	copy(frame[pos:pos+hashSize], r.Root[:])
	pos += hashSize
	binary.BigEndian.PutUint64(frame[pos:], r.NextPageSlot)
	pos += 8

	for i := 0; i < n; i++ {
		copy(frame[pos:pos+hashSize], r.LeafHashes[i][:])
		pos += hashSize
	}
	for i := 0; i < n; i++ {
		binary.BigEndian.PutUint64(frame[pos:], r.PageSlots[i])
		pos += 8
	}

	crc := crc32.ChecksumIEEE(frame[:pos])
	binary.BigEndian.PutUint32(frame[pos:], crc)
	pos += rootCRCSize

	if pos != len(frame) {
		return nil, ErrCorruptRootRecord
	}
	return frame, nil
}

func decodeRootRecord(frame []byte) (*rootRecord, error) {
	if len(frame) < rootFixedHeaderSize+rootCRCSize {
		return nil, ErrCorruptRootRecord
	}
	if string(frame[:rootMagicSize]) != rootMagic {
		return nil, fmtCorrupt("bad magic")
	}

	version := binary.BigEndian.Uint64(frame[8:16])
	numPages := binary.BigEndian.Uint64(frame[16:24])
	pageSize := binary.BigEndian.Uint32(frame[24:28])

	if numPages == 0 || numPages&(numPages-1) != 0 || numPages > math.MaxInt32 {
		return nil, fmtCorrupt("invalid page count")
	}
	n := int(numPages)
	expectedSize := rootFrameSize(n)
	if len(frame) != expectedSize {
		return nil, fmtCorrupt("unexpected frame length")
	}

	expectedCRC := binary.BigEndian.Uint32(frame[expectedSize-rootCRCSize:])
	actualCRC := crc32.ChecksumIEEE(frame[:expectedSize-rootCRCSize])
	if expectedCRC != actualCRC {
		return nil, fmtCorrupt("CRC mismatch")
	}

	r := &rootRecord{
		Version:      version,
		NumPages:     numPages,
		PageSize:     pageSize,
		NextPageSlot: binary.BigEndian.Uint64(frame[64:72]),
		LeafHashes:   make([]Hash, n),
		PageSlots:    make([]uint64, n),
	}
	copy(r.Root[:], frame[32:64])

	pos := rootFixedHeaderSize
	for i := 0; i < n; i++ {
		copy(r.LeafHashes[i][:], frame[pos:pos+hashSize])
		pos += hashSize
	}
	for i := 0; i < n; i++ {
		r.PageSlots[i] = binary.BigEndian.Uint64(frame[pos:])
		pos += 8
	}
	return r, nil
}

func fmtCorrupt(reason string) error {
	return &corruptRecordError{reason: reason}
}

type corruptRecordError struct {
	reason string
}

func (e *corruptRecordError) Error() string {
	return ErrCorruptRootRecord.Error() + ": " + e.reason
}

func (e *corruptRecordError) Unwrap() error {
	return ErrCorruptRootRecord
}
