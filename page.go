package pagecodec

import (
	"encoding/binary"
	"errors"
	"sort"
)

// TrailerLen is the fixed width of the uint32 little-endian directory-length
// trailer appended to every page.
const TrailerLen = 4

// ErrPage is returned when a page byte slice is malformed.
var ErrPage = errors.New("pagecodec: invalid page")

// RestartPoint locates one restart record inside a Layout page. Record is the
// global index of the restart in the original record sequence; Offset is the
// actual byte offset of the restart record from the first byte of the page.
// The standalone EncodePage function instead returns the offsets directly, in
// the same order as its restartLocal argument (those indices are local to the
// supplied record slice).
type RestartPoint struct {
	Record int
	Offset int
}

// Page is a decoded page. The raw bytes are retained so callers can decode a
// span starting at any restart offset without touching the rest of the page.
type Page struct {
	raw     []byte
	data    []byte // DataSection: raw[:len(raw)-TrailerLen-dirLen]
	offsets []int  // restart offsets, sorted ascending
	count   int
}

// EncodePage encodes one standalone page containing recs. restartLocal lists
// the local indices of restart records; it must be sorted, unique, in range,
// and must contain 0 (the first record of every page is a restart).
//
// It returns the complete page bytes (data + variable-length restart directory
// + fixed trailer) and the actual byte offset of every restart, in the same
// order as restartLocal. The caller is responsible for checking that the
// returned page fits the configured page size.
func EncodePage(recs []Record, restartLocal []int) (page []byte, offsets []int, err error) {
	if len(recs) == 0 {
		return nil, nil, errors.New("pagecodec: cannot encode an empty page")
	}
	rs := make([]int, len(restartLocal))
	copy(rs, restartLocal)
	sort.Ints(rs)
	isRestart := make([]bool, len(recs))
	prev := -1
	for _, k := range rs {
		if k < 0 || k >= len(recs) {
			return nil, nil, &InvalidInputError{Index: k, Reason: "restart index out of range"}
		}
		if k == prev {
			return nil, nil, &InvalidInputError{Index: k, Reason: "duplicate restart index"}
		}
		prev = k
		isRestart[k] = true
	}
	if !isRestart[0] {
		return nil, nil, errors.New("pagecodec: first record of a page must be a restart")
	}

	var data []byte
	offsets = make([]int, 0, len(rs))
	for i, r := range recs {
		if isRestart[i] {
			offsets = append(offsets, len(data))
			data = appendAbsRecord(data, r)
		} else {
			data = appendDeltaRecord(data, r, recs[i-1])
		}
	}

	var dir []byte
	dir = appendUvarint(dir, uint64(len(rs)))
	for _, off := range offsets {
		dir = appendUvarint(dir, uint64(off))
	}

	page = make([]byte, 0, len(data)+len(dir)+TrailerLen)
	page = append(page, data...)
	page = append(page, dir...)
	var trailer [TrailerLen]byte
	binary.LittleEndian.PutUint32(trailer[:], uint32(len(dir)))
	page = append(page, trailer[:]...)
	return page, offsets, nil
}

// DecodePage parses a complete page produced by EncodePage (or by Encode).
// It validates the trailer, the directory varints and the offset invariants.
func DecodePage(raw []byte) (*Page, error) {
	if len(raw) < TrailerLen {
		return nil, ErrPage
	}
	dirLen := int(binary.LittleEndian.Uint32(raw[len(raw)-TrailerLen:]))
	if dirLen <= 0 || dirLen > len(raw)-TrailerLen {
		return nil, ErrPage
	}
	dirStart := len(raw) - TrailerLen - dirLen
	dir := raw[dirStart : len(raw)-TrailerLen]
	data := raw[:dirStart]

	n, consumed, err := readUvarint(dir)
	if err != nil {
		return nil, ErrPage
	}
	if n > uint64(len(data)+1) { // at most one restart per record, plus slack
		return nil, ErrPage
	}
	offsets := make([]int, 0, int(n))
	pos := consumed
	for i := 0; i < int(n); i++ {
		off, n2, err := readUvarint(dir[pos:])
		if err != nil {
			return nil, ErrPage
		}
		pos += n2
		o := int(off)
		if o < 0 || o >= len(data) {
			return nil, ErrPage
		}
		if i > 0 && o <= offsets[i-1] {
			return nil, ErrPage
		}
		offsets = append(offsets, o)
	}
	if pos != len(dir) {
		return nil, ErrPage // trailing bytes in directory region
	}
	if len(offsets) == 0 || offsets[0] != 0 {
		return nil, ErrPage // first restart must sit at the start of data
	}
	return &Page{raw: raw, data: data, offsets: offsets, count: len(offsets)}, nil
}

// RestartCount returns the number of restart entries in the directory.
func (p *Page) RestartCount() int { return p.count }

// RestartOffset returns the actual page offset of restart ordinal k.
func (p *Page) RestartOffset(k int) (int, error) {
	if k < 0 || k >= len(p.offsets) {
		return 0, &InvalidInputError{Index: k, Reason: "restart ordinal out of range"}
	}
	return p.offsets[k], nil
}

// RestartOffsets returns a copy of the restart offsets in directory order.
func (p *Page) RestartOffsets() []int {
	out := make([]int, len(p.offsets))
	copy(out, p.offsets)
	return out
}

// DataSection returns the encoded record bytes (without directory/trailer).
// The returned slice aliases the page bytes.
func (p *Page) DataSection() []byte { return p.data }

// Records fully decodes every record in the page. Restart records are decoded
// absolutely at their directory offsets; all other records are decoded as
// deltas against their immediate predecessor.
func (p *Page) Records() ([]Record, error) {
	restartAt := make(map[int]bool, len(p.offsets))
	for _, o := range p.offsets {
		restartAt[o] = true
	}
	var out []Record
	pos := 0
	var prev Record
	for pos < len(p.data) {
		var r Record
		var n int
		var err error
		if restartAt[pos] {
			r, n, err = readAbsRecord(p.data[pos:])
		} else {
			if len(out) == 0 {
				return nil, ErrPage // data must start with a restart
			}
			r, n, err = readDeltaRecord(p.data[pos:], prev)
		}
		if err != nil || n <= 0 {
			return nil, ErrPage
		}
		out = append(out, r)
		prev = r
		pos += n
	}
	return out, nil
}

// decodeSpan decodes count records starting at byte offset start, where the
// first record at start is a restart (absolute) and every following record up
// to count-1 is a normal delta. It returns the last decoded record (the
// target). This is the bounded random-read path: bytes before start and bytes
// after the target are never touched.
func decodeSpan(pageBytes []byte, start, count int) (Record, error) {
	if count <= 0 || start < 0 || start > len(pageBytes) {
		return Record{}, ErrPage
	}
	r, n, err := readAbsRecord(pageBytes[start:])
	if err != nil || n <= 0 {
		return Record{}, err
	}
	pos := start + n
	cur := r
	for k := 1; k < count; k++ {
		if pos >= len(pageBytes) {
			return Record{}, ErrPage
		}
		d, n2, err := readDeltaRecord(pageBytes[pos:], cur)
		if err != nil || n2 <= 0 {
			return Record{}, err
		}
		cur = d
		pos += n2
	}
	return cur, nil
}
