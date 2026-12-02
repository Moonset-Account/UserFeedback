// Package tape implements a replayable positioning layer over a virtual tape
// archive.
//
// # Physical model
//
// A tape is an ordered sequence of items that abut each other in a physical
// address space.  An item is either
//
//   - a data record: a variable-length payload occupying [Start, End), or
//   - a file mark: a zero-length separator.
//
// Because file marks are zero-length, two marks may share an offset; an item
// sequence such as record, mark, mark, mark, record represents a file that
// ends, two adjacent empty files, and the next file.
//
// The head always rests between two items.  A head position is therefore an
// item boundary: the number of items to its left (the "thread") plus the
// physical offset of that boundary.  The pair matters: at the same offset,
// "before the first of two adjacent marks" and "after the second one" denote
// different threads.
//
// # Reading
//
// Read consumes the whole item immediately to the right of the head.  At a
// data record it returns the payload prefix that fits in the caller's buffer
// together with the record's full length, and the head moves past the whole
// record even when the buffer is short (a short buffer never leaves the head
// inside an item).  At a file mark Read consumes the mark, advances past it,
// and reports io.EOF; a following Read enters the next file.  Consecutive
// marks therefore yield consecutive EOFs, which is how empty files appear.
//
// ReadBackward is the mirror image: it consumes the whole item immediately to
// the left of the head, with the same short-buffer semantics.
//
// # Mark navigation and seeking
//
// NextFileMark moves the head just past the next file mark; PrevFileMark
// moves it just before the previous file mark.  Seeking across file marks is
// direction-sensitive: SeekForward leaves the head after the target mark,
// SeekBackward leaves it before the target mark.  At a position that is not a
// file mark both directions agree.
//
// # Position tickets
//
// Ticket is an opaque, replayable location ticket carrying the thread and the
// identity (global serial, kind, length and payload checksum) of the item
// ending at the head.  Locate resolves a ticket against a tape and fails with
// ErrInvalidTicket once that item no longer describes live tape contents.
//
// Tape.Overwrite discards the tail from a write point and lets the caller
// append a new tail.  Retained prefix items keep their identity, so tickets
// positioned before the write point still resolve; every item of the new tail
// gets a fresh global serial, so a ticket from the old tail is rejected even
// if the new tail happens to place an item at the very same offsets.
package tape

import (
	"errors"
	"hash/fnv"
	"io"
	"sync/atomic"
)

// Errors reported by the package.
var (
	// ErrEOD means end of data: the head is past the last item (forward).
	ErrEOD = errors.New("tape: end of data")
	// ErrBOD means beginning of data: the head is before the first item
	// (backward).
	ErrBOD = errors.New("tape: beginning of data")
	// ErrBadPosition means the requested position is outside the tape or does
	// not fall on an item boundary.
	ErrBadPosition = errors.New("tape: position is not an item boundary")
	// ErrBadDirection means a Direction other than SeekForward or SeekBackward
	// was supplied.
	ErrBadDirection = errors.New("tape: unknown seek direction")
	// ErrBadMarkCount means a mark ordinal of zero or less was supplied.
	ErrBadMarkCount = errors.New("tape: mark count must be positive")
	// ErrInvalidTicket means a ticket no longer describes live tape contents.
	ErrInvalidTicket = errors.New("tape: invalid position ticket")
)

// Direction selects which side of a file mark a seek stops on.
type Direction int

const (
	// SeekForward stops after the target file mark, inside the file the mark
	// opens.
	SeekForward Direction = iota
	// SeekBackward stops before the target file mark, inside the file the
	// mark closes.
	SeekBackward
)

// ReadResult describes one Read or ReadBackward call.
type ReadResult struct {
	// Data is the payload prefix that fit in the caller's buffer.  It is nil
	// when the call consumed a file mark.
	Data []byte
	// Length is the full payload length of the consumed data record, or 0 for
	// a file mark.  Length >= len(Data) always holds, even when the buffer
	// was too small.
	Length int64
	// EOF is true when the call consumed a file mark.
	EOF bool
}

// serialCounter hands out process-wide unique item serials.  Serial 0 is
// reserved and means "no item".
var serialCounter uint64

func nextSerial() uint64 { return atomic.AddUint64(&serialCounter, 1) }

func payloadSum(p []byte) uint64 {
	h := fnv.New64a()
	_, _ = h.Write(p)
	return h.Sum64()
}

// item is a committed tape element.  Marks have mark=true, zero length and no
// data; records carry data, a serial and a checksum of the payload.
type item struct {
	mark   bool
	serial uint64
	start  int64
	end    int64
	data   []byte
	sum    uint64
}

func newRecord(off int64, payload []byte) item {
	p := append([]byte(nil), payload...)
	return item{
		serial: nextSerial(),
		start:  off,
		end:    off + int64(len(p)),
		data:   p,
		sum:    payloadSum(p),
	}
}

func newMark(off int64) item {
	return item{mark: true, serial: nextSerial(), start: off, end: off}
}

// Writer builds a tape.  A Writer is not safe for concurrent use.
type Writer struct {
	items []item
	size  int64
}

// NewWriter returns an empty Writer.
func NewWriter() *Writer { return &Writer{} }

// AppendRecord appends a variable-length data record and returns the head
// position after it.  A nil payload is a valid empty record.
func (w *Writer) AppendRecord(payload []byte) int64 {
	w.items = append(w.items, newRecord(w.size, payload))
	w.size = w.items[len(w.items)-1].end
	return w.size
}

// AppendMark appends a file mark and returns the head position after it.
func (w *Writer) AppendMark() int64 {
	w.items = append(w.items, newMark(w.size))
	return w.size
}

// Size returns the current extent of the tape under construction.
func (w *Writer) Size() int64 { return w.size }

// Commit seals the tape.  The returned Tape is an immutable value; the Writer
// must not be reused for the same tape afterwards unless appended items are
// intended to be part of a later Commit.
func (w *Writer) Commit() Tape {
	items := make([]item, len(w.items))
	copy(items, w.items)
	return Tape{items: items, size: w.size}
}

// Tape is an immutable committed tape image.  The zero value is a valid empty
// tape.
type Tape struct {
	items []item
	size  int64
}

// Size returns the physical extent of the tape.
func (t Tape) Size() int64 { return t.size }

// ItemCount returns the number of items (records plus marks) on the tape.
func (t Tape) ItemCount() int { return len(t.items) }

// MarkCount returns the number of file marks on the tape.
func (t Tape) MarkCount() int {
	n := 0
	for _, it := range t.items {
		if it.mark {
			n++
		}
	}
	return n
}

// Overwrite returns a Writer that starts at physical offset at, keeping the
// part of the tape that lies strictly before it and discarding the rest.
// The write point may fall on an item boundary or inside a data record; in
// the latter case the record is truncated to the bytes before at.  File marks
// are never split.
//
// Retained items keep their identity.  Appended items receive fresh global
// serials, so old-tail tickets cannot resolve against a new tail even when it
// reuses the same offsets.
func (t Tape) Overwrite(at int64) (*Writer, error) {
	if at < 0 || at > t.size {
		return nil, ErrBadPosition
	}
	items := make([]item, 0, len(t.items)+1)
	for _, it := range t.items {
		if it.end <= at {
			items = append(items, it)
			continue
		}
		if it.start >= at {
			break
		}
		// at lies inside this record: truncate it and stop.
		data := append([]byte(nil), it.data[:at-it.start]...)
		items = append(items, item{
			serial: it.serial,
			start:  it.start,
			end:    at,
			data:   data,
			sum:    payloadSum(data),
		})
		break
	}
	return &Writer{items: items, size: at}, nil
}

// countEndLE returns the number of items whose end is <= pos.
func countEndLE(items []item, pos int64) int {
	lo, hi := 0, len(items)
	for lo < hi {
		m := lo + (hi-lo)/2
		if items[m].end <= pos {
			lo = m + 1
		} else {
			hi = m
		}
	}
	return lo
}

// countStartLT returns the number of items whose start is < pos.
func countStartLT(items []item, pos int64) int {
	lo, hi := 0, len(items)
	for lo < hi {
		m := lo + (hi-lo)/2
		if items[m].start < pos {
			lo = m + 1
		} else {
			hi = m
		}
	}
	return lo
}

// atGap reports whether pos is an item boundary of the tape.
func (t Tape) atGap(pos int64) bool {
	if pos < 0 || pos > t.size {
		return false
	}
	if pos == t.size {
		return true
	}
	k := countEndLE(t.items, pos)
	if k == 0 {
		return pos == 0
	}
	return t.items[k-1].end == pos
}

// thread returns the head thread index at the gap pos for the given
// direction.  Forward heads sit after every item ending at pos (so they leave
// a zero-length mark behind); backward heads sit before every item starting at
// pos (so the mark is ahead).
func (t Tape) thread(pos int64, dir Direction) (int, error) {
	if !t.atGap(pos) {
		return 0, ErrBadPosition
	}
	switch dir {
	case SeekForward:
		return countEndLE(t.items, pos), nil
	case SeekBackward:
		return countStartLT(t.items, pos), nil
	default:
		return 0, ErrBadDirection
	}
}

// Reader returns a reader positioned at the beginning of the tape.
func (t Tape) Reader() *Reader { return &Reader{t: t} }

// ReaderAt returns a reader at the given position.  The position must be an
// item boundary; Direction chooses the thread when several zero-length items
// share the offset.
func (t Tape) ReaderAt(pos int64, dir Direction) (*Reader, error) {
	idx, err := t.thread(pos, dir)
	if err != nil {
		return nil, err
	}
	return &Reader{t: t, index: idx, pos: pos}, nil
}

// Reader is a positioned view of a Tape.  It is not safe for concurrent use.
type Reader struct {
	t     Tape
	index int   // number of items to the left of the head
	pos   int64 // physical offset of the gap at the head
}

// Position returns the physical offset of the head.
func (r *Reader) Position() int64 { return r.pos }

// Thread returns the number of items to the left of the head.  Two heads at
// the same Position may have different threads when zero-length marks share
// that offset.
func (r *Reader) Thread() int { return r.index }

// AtEOD reports whether the head is past the last item.
func (r *Reader) AtEOD() bool { return r.index >= len(r.t.items) }

// AtBOD reports whether the head is before the first item.
func (r *Reader) AtBOD() bool { return r.index == 0 }

func consume(it item, buf []byte, res *ReadResult) {
	res.Length = it.end - it.start
	n := len(buf)
	if int64(n) > res.Length {
		n = int(res.Length)
	}
	if n > 0 {
		res.Data = append([]byte(nil), it.data[:n]...)
	}
}

// Read consumes the item immediately to the right of the head.  See the
// package documentation for the short-buffer and file-mark semantics.
func (r *Reader) Read(buf []byte) (ReadResult, error) {
	var res ReadResult
	if r.index >= len(r.t.items) {
		return res, ErrEOD
	}
	it := r.t.items[r.index]
	r.index++
	r.pos = it.end
	if it.mark {
		res.EOF = true
		return res, io.EOF
	}
	consume(it, buf, &res)
	return res, nil
}

// ReadBackward consumes the item immediately to the left of the head, with
// the same result and short-buffer semantics as Read.
func (r *Reader) ReadBackward(buf []byte) (ReadResult, error) {
	var res ReadResult
	if r.index == 0 {
		return res, ErrBOD
	}
	it := r.t.items[r.index-1]
	r.index--
	r.pos = it.start
	if it.mark {
		res.EOF = true
		return res, io.EOF
	}
	consume(it, buf, &res)
	return res, nil
}

// NextFileMark moves the head just past the next file mark, skipping any data
// records in between.  It returns ErrEOD if no mark lies ahead.
func (r *Reader) NextFileMark() error {
	for j := r.index; j < len(r.t.items); j++ {
		if r.t.items[j].mark {
			r.index = j + 1
			r.pos = r.t.items[j].end
			return nil
		}
	}
	return ErrEOD
}

// PrevFileMark moves the head just before the previous file mark, skipping any
// data records in between.  It returns ErrBOD if no mark lies behind.
func (r *Reader) PrevFileMark() error {
	for j := r.index - 1; j >= 0; j-- {
		if r.t.items[j].mark {
			r.index = j
			r.pos = r.t.items[j].start
			return nil
		}
	}
	return ErrBOD
}

// SeekMark positions the head relative to the n-th file mark counted in the
// given direction.
//
// With SeekForward it lands just after the n-th mark at or ahead of the head;
// with SeekBackward it lands just before the n-th mark strictly behind the
// head.  n must be positive.
func (r *Reader) SeekMark(n int64, dir Direction) error {
	if n <= 0 {
		return ErrBadMarkCount
	}
	switch dir {
	case SeekForward:
		for j := r.index; j < len(r.t.items); j++ {
			if r.t.items[j].mark {
				n--
				if n == 0 {
					r.index = j + 1
					r.pos = r.t.items[j].end
					return nil
				}
			}
		}
		return ErrEOD
	case SeekBackward:
		for j := r.index - 1; j >= 0; j-- {
			if r.t.items[j].mark {
				n--
				if n == 0 {
					r.index = j
					r.pos = r.t.items[j].start
					return nil
				}
			}
		}
		return ErrBOD
	default:
		return ErrBadDirection
	}
}

// Seek moves the head to the item boundary at pos.  Direction selects the
// thread when file marks share that offset: SeekForward leaves the head after
// the target mark, SeekBackward before it.  At boundaries without file marks
// both directions produce the same head.
func (r *Reader) Seek(pos int64, dir Direction) error {
	idx, err := r.t.thread(pos, dir)
	if err != nil {
		return err
	}
	r.index = idx
	r.pos = pos
	return nil
}

// SeekForward is Seek with SeekForward semantics.
func (r *Reader) SeekForward(pos int64) error { return r.Seek(pos, SeekForward) }

// SeekBackward is Seek with SeekBackward semantics.
func (r *Reader) SeekBackward(pos int64) error { return r.Seek(pos, SeekBackward) }

// Ticket is an opaque, replayable position ticket.  The zero value is invalid.
type Ticket struct {
	valid bool
	index int
	pos   int64

	leftSerial uint64
	leftMark   bool
	leftSum    uint64
	leftLen    int64
}

// Valid reports whether the ticket was produced by Reader.Ticket.
func (t Ticket) Valid() bool { return t.valid }

// Ticket returns a replayable ticket for the current head position.
func (r *Reader) Ticket() Ticket {
	tk := Ticket{valid: true, index: r.index, pos: r.pos}
	if r.index > 0 {
		it := r.t.items[r.index-1]
		tk.leftSerial = it.serial
		tk.leftMark = it.mark
		tk.leftSum = it.sum
		tk.leftLen = it.end - it.start
	}
	return tk
}

// locateIndex validates a ticket against the tape and returns its thread.
func (t Tape) locateIndex(tk Ticket) (int, error) {
	if !tk.valid {
		return 0, ErrInvalidTicket
	}
	if tk.index == 0 {
		if tk.pos != 0 {
			return 0, ErrInvalidTicket
		}
		return 0, nil
	}
	if tk.index > len(t.items) {
		return 0, ErrInvalidTicket
	}
	it := t.items[tk.index-1]
	if it.end != tk.pos ||
		it.mark != tk.leftMark ||
		it.serial != tk.leftSerial ||
		it.sum != tk.leftSum ||
		it.end-it.start != tk.leftLen {
		return 0, ErrInvalidTicket
	}
	// The thread must still be a boundary: the next item starts at pos.
	if tk.index < len(t.items) && t.items[tk.index].start != tk.pos {
		return 0, ErrInvalidTicket
	}
	return tk.index, nil
}

// Locate resolves a ticket to a reader at the recorded position.  It returns
// ErrInvalidTicket when the ticket no longer describes live tape contents
// (for instance after Tape.Overwrite replaced the recorded item).
func (t Tape) Locate(tk Ticket) (*Reader, error) {
	idx, err := t.locateIndex(tk)
	if err != nil {
		return nil, err
	}
	return &Reader{t: t, index: idx, pos: tk.pos}, nil
}

// SeekTicket moves the head to the position recorded in tk, rejecting stale
// tickets.
func (r *Reader) SeekTicket(tk Ticket) error {
	idx, err := r.t.locateIndex(tk)
	if err != nil {
		return err
	}
	r.index = idx
	r.pos = tk.pos
	return nil
}
