package identityclaim

import (
	"crypto/sha256"
	"fmt"
	"hash"
	"io"
	"math/big"
	"unicode/utf8"
)

// parseState is the incremental parser state. The parser keeps all partial
// state in the Decoder, so feeding more bytes later (a resume after a pause)
// continues exactly where it stopped, including mid-map and mid-UTF-8
// character.
type parseState uint8

const (
	stMagic parseState = iota
	stVersion
	stTag
	stIntKind
	stIntData
	stChunkFlags
	stChunkLen
	stChunkData
	stCount
	stDone
)

type countTarget uint8

const (
	ctChunkLen countTarget = iota
	ctArrayCount
	ctMapCount
)

type frameKind uint8

const (
	frArray frameKind = iota
	frMap
)

// pFrame is one open container on the parse stack.
type pFrame struct {
	kind      frameKind
	remaining int
	start     int // absolute offset of the container tag
	items     []*Node
	entries   []MapEntry
	key       *Node // completed map key waiting for its value
}

// Decoder is a streaming ICL1 reader. Feed arbitrary byte chunks in any
// boundaries (even one byte at a time); the parser resumes across calls.
// Call Finish once after the complete original stream has been delivered.
//
// A Decoder is not safe for concurrent use.
type Decoder struct {
	exp Expectations

	// Reservoir of not-yet-consumed bytes. d.pos is the absolute offset of
	// d.buf[0] in the received stream.
	buf []byte
	pos int

	// raw retains every received byte for span slicing and the original
	// digest; recv counts received bytes one by one.
	raw  []byte
	recv int
	hash hash.Hash

	// Parser state.
	st       parseState
	stack    []*pFrame
	root     *Node
	done     bool
	err      error
	finished bool
	result   *Claim

	magicN int

	nodeStart int // absolute offset of the current value's tag

	intKind IntKind
	intNeed int
	intBuf  []byte

	countTarget countTarget

	chunkKind  Kind
	chunkBuf   []byte
	chunkSpans []ChunkSpan
	chunkLast  bool
	frameStart int
	dataStart  int
	chunkNeed  int
}

// NewDecoder creates a streaming decoder for a claim whose issuer-approved
// digests are exp.
func NewDecoder(exp Expectations) *Decoder {
	return &Decoder{
		exp:  exp,
		hash: sha256.New(),
		st:   stMagic,
	}
}

// Progress describes how far the streaming parse has advanced.
type Progress struct {
	// Received is the total number of bytes handed to Feed.
	Received int
	// Consumed is the number of bytes the parser has consumed.
	Consumed int
	// Depth is the number of currently open containers (nested maps/arrays).
	Depth int
	// Complete reports whether the root value has been fully parsed.
	Complete bool
	// State is a human-readable parser state name.
	State string
}

// Progress returns a snapshot of parser progress. It is safe to call between
// Feed calls (the natural pause points).
func (d *Decoder) Progress() Progress {
	return Progress{
		Received: d.recv,
		Consumed: d.pos,
		Depth:    len(d.stack),
		Complete: d.done,
		State:    d.stateName(),
	}
}

func (d *Decoder) stateName() string {
	switch d.st {
	case stMagic:
		return "magic"
	case stVersion:
		return "version"
	case stTag:
		return "value-tag"
	case stIntKind:
		return "integer-kind"
	case stIntData:
		return "integer-payload"
	case stChunkFlags:
		return "chunk-flags"
	case stChunkLen:
		return "chunk-length"
	case stChunkData:
		return "chunk-data"
	case stCount:
		return "container-count"
	case stDone:
		return "done"
	default:
		return "unknown"
	}
}

// Feed delivers the next chunk of received original bytes. Chunk boundaries
// are arbitrary: a chunk may end inside a nested map, inside a chunk frame
// header/payload, or in the middle of a multi-byte UTF-8 character. Feed
// updates the original digest by accounting for every received byte in order.
//
// Feed returns a non-nil error only for hard format violations; a short chunk
// that merely leaves the parser waiting is reported by Progress/Finish, not
// as a Feed error.
func (d *Decoder) Feed(p []byte) error {
	if d.err != nil {
		return d.err
	}
	if d.finished {
		return ErrFinished
	}
	// Account for the original bytes one by one, in receive order, into the
	// streaming SHA-256.
	for i := 0; i < len(p); i++ {
		d.hash.Write(p[i : i+1])
		d.recv++
	}
	d.raw = append(d.raw, p...)
	d.buf = append(d.buf, p...)

	d.pump()
	if d.err != nil {
		return d.err
	}
	if d.done && len(d.buf) != 0 {
		d.failf("%w: %d trailing byte(s) after root value", ErrTrailingData, len(d.buf))
		return d.err
	}
	return nil
}

// ReadFrom feeds r in fixed-size chunks until EOF. It implements io.ReaderFrom
// and is the convenient streaming entry point for files/network connections.
func (d *Decoder) ReadFrom(r io.Reader) (int64, error) {
	var total int64
	buf := make([]byte, 4096)
	for {
		n, rerr := r.Read(buf)
		if n > 0 {
			if ferr := d.Feed(buf[:n]); ferr != nil {
				return total, ferr
			}
			total += int64(n)
		}
		if rerr == io.EOF {
			return total, nil
		}
		if rerr != nil {
			return total, rerr
		}
	}
}

func (d *Decoder) pump() {
	for d.err == nil && !d.done {
		if !d.step() {
			return // need more input; state is preserved for the next Feed
		}
	}
}

// take consumes and returns the front byte of the reservoir.
func (d *Decoder) take() byte {
	b := d.buf[0]
	d.buf = d.buf[1:]
	d.pos++
	return b
}

func (d *Decoder) consume(n int) {
	d.buf = d.buf[n:]
	d.pos += n
}

func (d *Decoder) failf(format string, args ...any) {
	if d.err == nil {
		d.err = fmt.Errorf(format, args...)
	}
}

// step performs one parser transition. It returns false when it needs more
// bytes (no state is lost).
func (d *Decoder) step() bool {
	switch d.st {
	case stMagic:
		if len(d.buf) == 0 {
			return false
		}
		b := d.take()
		if d.magicN >= len(Magic) || Magic[d.magicN] != b {
			d.failf("%w: bad magic byte at original offset %d", ErrMalformed, d.pos-1)
			return false
		}
		d.magicN++
		if d.magicN == len(Magic) {
			d.st = stVersion
		}
		return true

	case stVersion:
		if len(d.buf) == 0 {
			return false
		}
		b := d.take()
		if b != Version {
			d.failf("%w: unsupported version %d at offset %d (want %d)", ErrMalformed, b, d.pos-1, Version)
			return false
		}
		d.st = stTag
		return true

	case stTag:
		if len(d.buf) == 0 {
			return false
		}
		d.nodeStart = d.pos
		tag := d.take()
		switch tag {
		case TagInt:
			d.intKind = 0
			d.intBuf = nil
			d.intNeed = 0
			d.st = stIntKind
		case TagBytes:
			d.chunkKind = KindBytes
			d.resetChunk()
			d.st = stChunkFlags
		case TagText:
			d.chunkKind = KindText
			d.resetChunk()
			d.st = stChunkFlags
		case TagArray:
			d.countTarget = ctArrayCount
			d.st = stCount
		case TagMap:
			d.countTarget = ctMapCount
			d.st = stCount
		default:
			d.failf("%w: unknown value tag 0x%02x at offset %d", ErrMalformed, tag, d.nodeStart)
			return false
		}
		return true

	case stIntKind:
		if len(d.buf) == 0 {
			return false
		}
		b := d.take()
		k := IntKind(b)
		if !k.Valid() {
			d.failf("%w: unknown integer kind %d at offset %d", ErrMalformed, b, d.pos-1)
			return false
		}
		d.intKind = k
		d.intNeed = k.Width()
		d.intBuf = make([]byte, 0, d.intNeed)
		d.st = stIntData
		return true

	case stIntData:
		if len(d.buf) == 0 {
			return false
		}
		k := d.intNeed
		if k > len(d.buf) {
			k = len(d.buf)
		}
		d.intBuf = append(d.intBuf, d.buf[:k]...)
		d.consume(k)
		d.intNeed -= k
		if d.intNeed > 0 {
			return true
		}
		val := decodeFixedInt(d.intBuf, d.intKind)
		n := &Node{
			Kind: KindInt,
			Span: Span{Start: d.nodeStart, End: d.pos},
			Int:  &TypedInt{Kind: d.intKind, Value: val},
		}
		d.completeNode(n)
		return true

	case stChunkFlags:
		if len(d.buf) == 0 {
			return false
		}
		d.frameStart = d.pos
		flags := d.take()
		if flags&^FlagLastChunk != 0 {
			d.failf("%w: reserved chunk flag bits 0x%02x at offset %d", ErrMalformed, flags, d.frameStart)
			return false
		}
		d.chunkLast = flags&FlagLastChunk != 0
		d.st = stChunkLen
		return true

	case stChunkLen:
		v, n, needMore, err := readUvarintPrefix(d.buf, maxChunkLength)
		if err != nil {
			d.failf("%w: chunk length: %v", ErrMalformed, err)
			return false
		}
		if needMore {
			return false
		}
		d.consume(n)
		d.chunkNeed = int(v)
		d.dataStart = d.pos
		d.st = stChunkData
		return true

	case stChunkData:
		if d.chunkNeed > 0 {
			if len(d.buf) == 0 {
				return false
			}
			k := d.chunkNeed
			if k > len(d.buf) {
				k = len(d.buf)
			}
			d.chunkBuf = append(d.chunkBuf, d.buf[:k]...)
			d.consume(k)
			d.chunkNeed -= k
			if d.chunkNeed > 0 {
				return true
			}
		}
		// Frame payload is complete (also handles zero-length frames).
		dataEnd := d.pos
		d.chunkSpans = append(d.chunkSpans, ChunkSpan{
			Frame: Span{Start: d.frameStart, End: dataEnd},
			Data:  Span{Start: d.dataStart, End: dataEnd},
		})
		if d.chunkLast {
			payload := d.chunkBuf
			if d.chunkKind == KindText && !utf8.Valid(payload) {
				d.failf("%w: invalid UTF-8 in text value starting at offset %d", ErrMalformed, d.dataStart)
				return false
			}
			n := &Node{
				Kind:   d.chunkKind,
				Span:   Span{Start: d.nodeStart, End: d.pos},
				Chunks: append([]ChunkSpan(nil), d.chunkSpans...),
			}
			if d.chunkKind == KindBytes {
				n.Bytes = payload
			} else {
				n.Text = string(payload)
			}
			d.completeNode(n)
		} else {
			// More frames of the same chunked value follow.
			d.st = stChunkFlags
		}
		return true

	case stCount:
		maxVal := uint64(maxContainerCount)
		kindName := "container count"
		if d.countTarget == ctChunkLen {
			maxVal = maxChunkLength
			kindName = "chunk length"
		}
		v, n, needMore, err := readUvarintPrefix(d.buf, maxVal)
		if err != nil {
			d.failf("%w: %s: %v", ErrMalformed, kindName, err)
			return false
		}
		if needMore {
			return false
		}
		d.consume(n)
		count := int(v)
		if d.countTarget == ctArrayCount {
			if count == 0 {
				d.completeNode(&Node{Kind: KindArray, Span: Span{Start: d.nodeStart, End: d.pos}})
			} else {
				d.stack = append(d.stack, &pFrame{kind: frArray, remaining: count, start: d.nodeStart})
				d.st = stTag
			}
		} else if d.countTarget == ctMapCount {
			if count == 0 {
				d.completeNode(&Node{Kind: KindMap, Span: Span{Start: d.nodeStart, End: d.pos}})
			} else {
				d.stack = append(d.stack, &pFrame{kind: frMap, remaining: count, start: d.nodeStart})
				d.st = stTag
			}
		}
		return true

	case stDone:
		return false
	}
	return false
}

// resetChunk clears per-chunked-value accumulators when a chunked value tag
// is encountered.
func (d *Decoder) resetChunk() {
	d.chunkBuf = nil
	d.chunkSpans = nil
	d.chunkLast = false
	d.chunkNeed = 0
}

// decodeFixedInt interprets fixed-width big-endian payload according to the
// typed integer kind, applying two's-complement sign extension for signed
// kinds.
func decodeFixedInt(b []byte, k IntKind) *big.Int {
	v := new(big.Int).SetBytes(b)
	if k.Signed() && len(b) > 0 && b[0]&0x80 != 0 {
		width := k.Width()
		v.Sub(v, new(big.Int).Lsh(big.NewInt(1), uint(8*width)))
	}
	return v
}

// completeNode delivers a fully parsed value to the current container frame,
// closing containers when their element/entry count is exhausted.
func (d *Decoder) completeNode(n *Node) {
	if n.Span.End == 0 {
		n.Span.End = d.pos
	}
	if len(d.stack) == 0 {
		d.root = n
		d.done = true
		d.st = stDone
		return
	}
	f := d.stack[len(d.stack)-1]
	switch f.kind {
	case frArray:
		f.items = append(f.items, n)
		f.remaining--
		if f.remaining > 0 {
			d.st = stTag
			return
		}
		closed := &Node{Kind: KindArray, Span: Span{Start: f.start, End: d.pos}, Items: f.items}
		d.stack = d.stack[:len(d.stack)-1]
		d.completeNode(closed)

	case frMap:
		if f.key == nil {
			if n.Kind != KindText && n.Kind != KindBytes {
				d.failf("%w: map key must be text or byte string at offset %d", ErrMalformed, n.Span.Start)
				return
			}
			f.key = n
			d.st = stTag // next value tag
			return
		}
		f.entries = append(f.entries, MapEntry{Key: f.key, Value: n})
		f.key = nil
		f.remaining--
		if f.remaining > 0 {
			d.st = stTag // next key tag
			return
		}
		closed := &Node{Kind: KindMap, Span: Span{Start: f.start, End: d.pos}, Entries: f.entries}
		d.stack = d.stack[:len(d.stack)-1]
		d.completeNode(closed)
	}
}

// Finish ends delivery and produces the verified/pending/rejected Claim.
// If the stream is incomplete (including a missing final chunk) it returns
// ErrIncomplete and a nil Claim: no attributes are ever published.
func (d *Decoder) Finish() (*Claim, error) {
	if d.err != nil {
		return nil, d.err
	}
	if d.finished {
		if d.result != nil {
			return d.result, nil
		}
		return nil, ErrFinished
	}
	d.finished = true
	if !d.done || d.root == nil {
		return nil, fmt.Errorf("%w: stream ended while parsing %s (received %d bytes, consumed %d)",
			ErrIncomplete, d.stateName(), d.recv, d.pos)
	}
	if len(d.buf) != 0 {
		return nil, fmt.Errorf("%w: %d unconsumed byte(s)", ErrTrailingData, len(d.buf))
	}
	if d.root.Kind != KindMap {
		return nil, fmt.Errorf("%w: root value is %s", ErrRootNotMap, d.root.Kind)
	}
	d.result = d.buildClaim()
	return d.result, nil
}

// readUvarintPrefix parses a uvarint at the front of b.
//   - needMore=true means b ended inside the encoding (caller should feed
//     more bytes and retry with the same state);
//   - err != nil means the encoding is non-minimal or exceeds maxVal.
func readUvarintPrefix(b []byte, maxVal uint64) (v uint64, n int, needMore bool, err error) {
	var val uint64
	var shift uint
	for i := 0; i < len(b); i++ {
		c := b[i]
		if i >= 10 {
			return 0, 0, false, fmt.Errorf("uvarint too long")
		}
		if c < 0x80 {
			if i > 0 && c == 0 {
				return 0, 0, false, fmt.Errorf("non-minimal uvarint")
			}
			part := uint64(c)
			if shift == 63 && part > 1 {
				return 0, 0, false, fmt.Errorf("uvarint overflows uint64")
			}
			if shift >= 64 {
				return 0, 0, false, fmt.Errorf("uvarint too long")
			}
			val |= part << shift
			if val > maxVal {
				return 0, 0, false, fmt.Errorf("value %d exceeds limit %d", val, maxVal)
			}
			return val, i + 1, false, nil
		}
		if shift >= 63 {
			return 0, 0, false, fmt.Errorf("uvarint too long")
		}
		val |= uint64(c&0x7f) << shift
		shift += 7
	}
	return 0, 0, true, nil
}
