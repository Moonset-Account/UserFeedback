package blockarc

import (
	"bytes"
	"fmt"
	"strconv"
	"strings"
)

// Tar header field offsets and widths (ustar layout, which this profile uses
// for its 512-byte physical header blocks).
const (
	offName     = 0
	lenName     = 100
	offSize     = 124
	lenSize     = 12
	offMtime    = 136
	lenMtime    = 12
	offChksum   = 148
	lenChksum   = 8
	offTypeflag = 156
	offMagic    = 257
	lenMagic    = 6
	offVersion  = 263
	lenVersion  = 2
	offPrefix   = 345
	lenPrefix   = 155
)

// Typeflags recognized by the sequential reader.
const (
	typeRegular0   byte = '0'
	typeRegularNUL byte = 0x00
	typeLocalPAX   byte = 'x'
	typeGlobalPAX  byte = 'g'
	typeEndZero    byte = 0 // an all-zero block is the end marker
)

// headerInfo is the decoded view of one 512-byte header block.
type headerInfo struct {
	offset     int64
	name       string
	prefix     string
	size       int64
	mtime      int64
	typeflag   byte
	checksum   int64
	checksumOK bool
	magic      string
}

// decodeHeader validates and decodes a full 512-byte header block starting at
// offset. The block must carry the ustar magic; numeric fields use octal ASCII
// as in tar.
func decodeHeader(block []byte, offset int64) (*headerInfo, error) {
	if len(block) != BlockSize {
		return nil, fmt.Errorf("%w: internal header length %d", ErrInvalidArchive, len(block))
	}

	magic := string(block[offMagic : offMagic+lenMagic])
	if magic != "ustar\x00" && magic != "ustar " {
		return nil, fmt.Errorf("%w: unrecognized magic %q at header offset %d",
			ErrInvalidArchive, strings.ToValidUTF8(magic, "?"), offset)
	}

	// Checksum verification: the checksum field itself is treated as spaces
	// while summing the block.
	signed := headerChecksum(block)
	declared, err := parseOctalField(block[offChksum : offChksum+lenChksum])
	if err != nil {
		return nil, fmt.Errorf("%w: bad checksum field at offset %d: %v",
			ErrInvalidArchive, offset+offChksum, err)
	}

	size, err := parseOctalField(block[offSize : offSize+lenSize])
	if err != nil {
		return nil, fmt.Errorf("%w: bad size field at offset %d: %v",
			ErrInvalidArchive, offset+offSize, err)
	}
	if size < 0 {
		return nil, fmt.Errorf("%w: negative size %d at header offset %d",
			ErrInvalidArchive, size, offset)
	}

	mtime, err := parseOctalField(block[offMtime : offMtime+lenMtime])
	if err != nil {
		return nil, fmt.Errorf("%w: bad mtime field at offset %d: %v",
			ErrInvalidArchive, offset+offMtime, err)
	}
	if mtime < 0 {
		return nil, fmt.Errorf("%w: negative mtime %d at header offset %d",
			ErrInvalidArchive, mtime, offset)
	}

	name := decodeCString(block[offName : offName+lenName])
	prefix := decodeCString(block[offPrefix : offPrefix+lenPrefix])

	return &headerInfo{
		offset:     offset,
		name:       name,
		prefix:     prefix,
		size:       size,
		mtime:      mtime,
		typeflag:   block[offTypeflag],
		checksum:   declared,
		checksumOK: declared == signed,
		magic:      magic,
	}, nil
}

// fullName returns prefix/name when a ustar prefix is present, else name.
func (h *headerInfo) fullName() string {
	if h.prefix != "" && h.name != "" {
		return h.prefix + "/" + h.name
	}
	if h.prefix != "" {
		return h.prefix
	}
	return h.name
}

// headerChecksum computes the unsigned byte sum of the block with the checksum
// field normalized to eight spaces, matching the tar checksum algorithm.
func headerChecksum(block []byte) int64 {
	var sum int64
	for i, b := range block {
		if i >= offChksum && i < offChksum+lenChksum {
			sum += ' '
			continue
		}
		sum += int64(b)
	}
	return sum
}

// parseOctalField decodes a fixed-width tar octal field. The field may be
// NUL- or space-padded and may contain a trailing NUL.
func parseOctalField(field []byte) (int64, error) {
	s := strings.TrimRight(string(field), "\x00 ")
	s = strings.TrimLeft(s, " ")
	if s == "" {
		return 0, nil
	}
	v, err := strconv.ParseInt(s, 8, 64)
	if err != nil {
		return 0, err
	}
	return v, nil
}

// decodeCString returns the UTF-8-ish content of a fixed field up to the first
// NUL. Bytes are preserved as a Go string (which may hold invalid UTF-8);
// callers that need display can use strings.ToValidUTF8.
func decodeCString(field []byte) string {
	if i := bytes.IndexByte(field, 0); i >= 0 {
		field = field[:i]
	}
	return string(field)
}

// isZeroBlock reports whether a full 512-byte block contains only NUL bytes.
func isZeroBlock(block []byte) bool {
	for _, b := range block {
		if b != 0 {
			return false
		}
	}
	return true
}

// blockPadding returns the zero-padding length needed after a payload of size
// so that the next record starts on a 512-byte boundary relative to the
// record's header start.
func blockPadding(size int64) int64 {
	r := size % BlockSize
	if r == 0 {
		return 0
	}
	return BlockSize - r
}
