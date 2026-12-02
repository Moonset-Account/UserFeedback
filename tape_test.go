package tape

import (
	"bytes"
	"errors"
	"io"
	"testing"
)

// build constructs a committed tape from a compact spec: byte slices are data
// records and marks are file marks.
type mark struct{}

func build(spec ...interface{}) Tape {
	w := NewWriter()
	for _, s := range spec {
		switch v := s.(type) {
		case []byte:
			w.AppendRecord(v)
		case string:
			w.AppendRecord([]byte(v))
		case mark:
			w.AppendMark()
		}
	}
	return w.Commit()
}

func seq(n int) []byte {
	b := make([]byte, n)
	for i := range b {
		b[i] = byte('a' + i%26)
	}
	return b
}

// mustRead reads one item and treats io.EOF (a file mark) as a normal
// outcome, failing on any other error.
func mustRead(t *testing.T, r *Reader, buf []byte) ReadResult {
	t.Helper()
	res, err := r.Read(buf)
	if err != nil && !errors.Is(err, io.EOF) {
		t.Fatalf("Read: unexpected error %v", err)
	}
	return res
}

func mustReadBack(t *testing.T, r *Reader, buf []byte) ReadResult {
	t.Helper()
	res, err := r.ReadBackward(buf)
	if err != nil && !errors.Is(err, io.EOF) {
		t.Fatalf("ReadBackward: unexpected error %v", err)
	}
	return res
}

func TestReadShortBufferSkipsWholeRecord(t *testing.T) {
	long, short := seq(101), seq(37)
	tp := build(long, short)
	r := tp.Reader()

	res := mustRead(t, r, make([]byte, 5))
	if res.EOF {
		t.Fatal("data record must not report EOF")
	}
	if res.Length != 101 {
		t.Fatalf("Length = %d, want 101", res.Length)
	}
	if !bytes.Equal(res.Data, long[:5]) {
		t.Fatalf("Data = %q, want prefix %q", res.Data, long[:5])
	}
	// A short buffer must not leave the head inside the record: the next
	// read sees the following item, not the rest of this one.
	res = mustRead(t, r, nil)
	if res.EOF || res.Length != 37 {
		t.Fatalf("second read = %+v, want the 37-byte record", res)
	}
	if r.Position() != tp.Size() {
		t.Fatalf("position = %d, want EOD %d", r.Position(), tp.Size())
	}
	if _, err := r.Read(nil); !errors.Is(err, ErrEOD) {
		t.Fatalf("read at EOD: err = %v, want ErrEOD", err)
	}
}

func TestReadBackwardShortBuffer(t *testing.T) {
	long := seq(80)
	tp := build(long)
	r := tp.Reader()
	if _, err := r.Read(nil); err != nil {
		t.Fatalf("Read: %v", err)
	}
	res := mustReadBack(t, r, make([]byte, 3))
	if res.Length != 80 || !bytes.Equal(res.Data, long[:3]) {
		t.Fatalf("backward read = %+v, want prefix of 80-byte record", res)
	}
	if _, err := r.ReadBackward(nil); !errors.Is(err, ErrBOD) {
		t.Fatalf("err = %v, want ErrBOD", err)
	}
}

func TestConsecutiveMarksAreEmptyFiles(t *testing.T) {
	r2 := seq(10)
	tp := build("r1", mark{}, mark{}, mark{}, r2)
	r := tp.Reader()

	res := mustRead(t, r, make([]byte, 4))
	if res.EOF || res.Length != 2 || string(res.Data) != "r1" {
		t.Fatalf("first read = %+v", res)
	}
	// Three consecutive marks -> three EOFs. Two adjacent empty files lie
	// between the first and third mark.
	for i := 0; i < 3; i++ {
		res, err := r.Read(nil)
		if !res.EOF || res.Length != 0 || !errors.Is(err, io.EOF) {
			t.Fatalf("mark %d: res=%+v err=%v, want EOF", i, res, err)
		}
		// Marks are zero-length, so the physical offset never moves; the
		// thread advances one item per mark.
		if r.Position() != 2 || r.Thread() != 2+i {
			t.Fatalf("after mark %d head = (%d,%d), want (2,%d)",
				i, r.Position(), r.Thread(), 2+i)
		}
	}
	res = mustRead(t, r, make([]byte, 10))
	if res.EOF || res.Length != 10 || !bytes.Equal(res.Data, r2) {
		t.Fatalf("read after empty files = %+v", res)
	}
	if _, err := r.Read(nil); !errors.Is(err, ErrEOD) {
		t.Fatalf("err = %v, want ErrEOD", err)
	}
}

func TestSeekDirectionsAcrossMark(t *testing.T) {
	r1, r2, r3 := seq(5), seq(10), seq(20)
	// r1 [0,5), mark at 5, r2 [5,15), mark at 15, r3 [15,35).
	tp := build(r1, mark{}, r2, mark{}, r3)

	r := tp.Reader()
	if err := r.SeekForward(5); err != nil {
		t.Fatalf("SeekForward(5): %v", err)
	}
	if r.Position() != 5 || r.Thread() != 2 {
		t.Fatalf("forward head = (pos %d, thread %d), want (5, 2)", r.Position(), r.Thread())
	}
	res := mustRead(t, r, make([]byte, 15))
	if res.EOF || !bytes.Equal(res.Data, r2) || res.Length != 10 {
		t.Fatalf("forward read = %+v, want r2 past the mark", res)
	}

	r = tp.Reader()
	if err := r.SeekBackward(5); err != nil {
		t.Fatalf("SeekBackward(5): %v", err)
	}
	if r.Position() != 5 || r.Thread() != 1 {
		t.Fatalf("backward head = (pos %d, thread %d), want (5, 1)", r.Position(), r.Thread())
	}
	// Backward stops before the mark: the mark is still ahead, so a forward
	// read sees EOF first and then r2.
	res = mustRead(t, r, nil)
	if !res.EOF {
		t.Fatalf("read after backward seek = %+v, want EOF from the target mark", res)
	}
	res = mustRead(t, r, make([]byte, 10))
	if res.EOF || !bytes.Equal(res.Data, r2) {
		t.Fatalf("read after mark = %+v, want r2", res)
	}

	// At a boundary where a file mark ends, the direction deliberately
	// disagrees; both heads still read exactly one item on the requested side.
	r = tp.Reader()
	if err := r.SeekForward(15); err != nil {
		t.Fatalf("SeekForward(15): %v", err)
	}
	if r.Thread() != 4 {
		t.Fatalf("forward thread at 15 = %d, want 4", r.Thread())
	}
	if err := r.Seek(15, SeekBackward); err != nil {
		t.Fatalf("Seek(15, backward): %v", err)
	}
	if r.Thread() != 3 {
		t.Fatalf("backward thread at 15 = %d, want 3", r.Thread())
	}
	if res = mustRead(t, r, nil); !res.EOF {
		t.Fatalf("backward head reads the mark, got %+v", res)
	}
	if res = mustRead(t, r, make([]byte, 20)); !bytes.Equal(res.Data, r3) {
		t.Fatalf("then r3, got %+v", res)
	}
	// Seeking across tail mark: forward ends past it at EOD.
	if err := r.SeekForward(tp.Size()); err != nil {
		t.Fatalf("SeekForward(size): %v", err)
	}
	res, err := r.Read(nil)
	if !errors.Is(err, ErrEOD) || res.EOF {
		t.Fatalf("read at EOD: res=%+v err=%v", res, err)
	}
}

func TestSeekMarkOrdinal(t *testing.T) {
	r2, r3 := seq(3), seq(3)
	// "r1" [0,2), mark 2, r2 [2,5), mark 5, r3 [5,8).
	tp := build("r1", mark{}, r2, mark{}, r3)

	// Counting is relative to the head: the second mark ahead of the start
	// is the one at offset 5.
	r := tp.Reader()
	if err := r.SeekMark(2, SeekForward); err != nil {
		t.Fatalf("SeekMark(2,fwd): %v", err)
	}
	if r.Position() != 5 || r.Thread() != 4 {
		t.Fatalf("head = (%d,%d), want (5,4)", r.Position(), r.Thread())
	}
	mustRead(t, r, make([]byte, 3)) // r3
	if err := r.SeekMark(1, SeekForward); !errors.Is(err, ErrEOD) {
		t.Fatalf("mark ahead of pos 5: err = %v, want ErrEOD", err)
	}

	// From mid-tape only the remaining marks are counted.
	r = tp.Reader()
	mustRead(t, r, make([]byte, 4)) // r1 -> pos 2, before the first mark
	if err := r.SeekMark(1, SeekForward); err != nil {
		t.Fatalf("SeekMark(1,fwd): %v", err)
	}
	if r.Position() != 2 || r.Thread() != 2 {
		t.Fatalf("head = (%d,%d), want (2,2)", r.Position(), r.Thread())
	}
	mustRead(t, r, make([]byte, 3)) // r2 -> pos 5
	mustRead(t, r, nil)             // mark at 5 -> past it
	if err := r.SeekMark(1, SeekForward); !errors.Is(err, ErrEOD) {
		t.Fatalf("no mark ahead: err = %v, want ErrEOD", err)
	}

	// Backward counts marks strictly behind the head and stops before them.
	r = tp.Reader()
	if err := r.Seek(tp.Size(), SeekForward); err != nil {
		t.Fatalf("Seek(size): %v", err)
	}
	if err := r.SeekMark(1, SeekBackward); err != nil {
		t.Fatalf("SeekMark(1,back): %v", err)
	}
	if r.Position() != 5 || r.Thread() != 3 {
		t.Fatalf("head = (%d,%d), want (5,3)", r.Position(), r.Thread())
	}
	// Backward counting never leaves the tape, so n larger than the number
	// of marks behind the head is an error.
	if err := r.SeekMark(2, SeekBackward); !errors.Is(err, ErrBOD) {
		t.Fatalf("err = %v, want ErrBOD", err)
	}
	if err := r.SeekMark(0, SeekForward); !errors.Is(err, ErrBadMarkCount) {
		t.Fatalf("err = %v, want ErrBadMarkCount", err)
	}
	if err := r.SeekMark(1, Direction(99)); !errors.Is(err, ErrBadDirection) {
		t.Fatalf("err = %v, want ErrBadDirection", err)
	}
}

func TestSeekBoundaryValidation(t *testing.T) {
	tp := build(seq(10), seq(6))
	r := tp.Reader()
	for _, pos := range []int64{-1, tp.Size() + 1, 3, 12} {
		if err := r.Seek(pos, SeekForward); !errors.Is(err, ErrBadPosition) {
			t.Fatalf("Seek(%d): err = %v, want ErrBadPosition", pos, err)
		}
	}
	if err := r.Seek(0, SeekForward); err != nil {
		t.Fatalf("Seek(0): %v", err)
	}
	if r.Thread() != 0 {
		t.Fatalf("thread at start = %d", r.Thread())
	}
	mustRead(t, r, nil)
	if r.Position() != 10 || r.Thread() != 1 {
		t.Fatalf("head = (%d,%d), want (10,1)", r.Position(), r.Thread())
	}
}

func TestEmptyDataRecordIsNotAMark(t *testing.T) {
	tp := build([]byte{}, mark{}, "x")
	r := tp.Reader()
	res := mustRead(t, r, nil)
	if res.EOF || res.Length != 0 {
		t.Fatalf("empty record read = %+v, want non-EOF zero length", res)
	}
	res = mustRead(t, r, nil)
	if !res.EOF {
		t.Fatalf("mark read = %+v, want EOF", res)
	}
}

func TestTicketReplay(t *testing.T) {
	tp := build(seq(12), seq(30), mark{}, seq(7))
	r := tp.Reader()
	mustRead(t, r, nil)
	tk := r.Ticket()
	if !tk.Valid() {
		t.Fatal("ticket must be valid")
	}

	fresh := tp.Reader()
	if err := fresh.SeekTicket(tk); err != nil {
		t.Fatalf("SeekTicket: %v", err)
	}
	if fresh.Position() != r.Position() || fresh.Thread() != r.Thread() {
		t.Fatalf("ticket replay position = (%d,%d), want (%d,%d)",
			fresh.Position(), fresh.Thread(), r.Position(), r.Thread())
	}
	res := mustRead(t, fresh, make([]byte, 2))
	if res.Length != 30 || !bytes.Equal(res.Data, seq(30)[:2]) {
		t.Fatalf("replayed read = %+v, want next record", res)
	}

	if _, err := tp.Locate(Ticket{}); !errors.Is(err, ErrInvalidTicket) {
		t.Fatalf("zero ticket: err = %v, want ErrInvalidTicket", err)
	}
	// A ticket positioned on a mark replays to the mark.
	r = tp.Reader()
	if err := r.SeekForward(42); err != nil {
		t.Fatalf("SeekForward(42): %v", err)
	}
	mk := r.Ticket()
	got, err := tp.Locate(mk)
	if err != nil {
		t.Fatalf("Locate(mark ticket): %v", err)
	}
	if got.Position() != 42 || got.Thread() != 3 {
		t.Fatalf("mark ticket -> (%d,%d), want (42,3)", got.Position(), got.Thread())
	}
}

func TestOverwriteRejectsOldTailEvenAtSameOffsets(t *testing.T) {
	old := build(seq(5), seq(5), seq(5)) // size 15
	r := old.Reader()
	mustRead(t, r, nil) // r1
	tkPos5 := r.Ticket()
	mustRead(t, r, nil) // r2
	tkPos10 := r.Ticket()
	mustRead(t, r, nil) // r3
	tkPos15 := r.Ticket()

	// Rewrite from offset 5 with an identically sized tail: offsets 5, 10,
	// 15 are all reused verbatim.
	ow, err := old.Overwrite(5)
	if err != nil {
		t.Fatalf("Overwrite: %v", err)
	}
	ow.AppendRecord(seq(5))
	ow.AppendRecord(seq(5))
	fresh := ow.Commit()

	// The ticket at the write point refers only to the retained prefix and
	// still resolves.
	if _, err := fresh.Locate(tkPos5); err != nil {
		t.Fatalf("prefix ticket at write point: %v", err)
	}
	// Tickets naming old-tail items are rejected although the offsets exist.
	for name, tk := range map[string]Ticket{"old r2 end": tkPos10, "old r3 end": tkPos15} {
		if _, err := fresh.Locate(tk); !errors.Is(err, ErrInvalidTicket) {
			t.Fatalf("%s: err = %v, want ErrInvalidTicket", name, err)
		}
	}
	// Tickets taken on the new tape do resolve.
	nr := fresh.Reader()
	mustRead(t, nr, nil)
	tk := nr.Ticket()
	mustRead(t, nr, nil)
	ntk := nr.Ticket()
	if _, err := fresh.Locate(tk); err != nil {
		t.Fatalf("new ticket: %v", err)
	}
	if _, err := fresh.Locate(ntk); err != nil {
		t.Fatalf("new tail ticket: %v", err)
	}
}

func TestOverwriteSplitsRecordAndDropsTail(t *testing.T) {
	long, tail := seq(100), seq(10)
	old := build(long, tail)
	r := old.Reader()
	mustRead(t, r, nil) // long
	tkAt100 := r.Ticket()

	ow, err := old.Overwrite(40)
	if err != nil {
		t.Fatalf("Overwrite(40): %v", err)
	}
	if ow.Size() != 40 {
		t.Fatalf("writer size = %d, want 40", ow.Size())
	}
	ow.AppendRecord(seq(60)) // reaches offset 100 again
	ow.AppendRecord(seq(10)) // reaches offset 110, same as old tape size
	fresh := ow.Commit()

	if _, err := fresh.Locate(tkAt100); !errors.Is(err, ErrInvalidTicket) {
		t.Fatalf("old ticket at reused offset 100: err = %v, want ErrInvalidTicket", err)
	}
	// The retained prefix was truncated at 40; reading backward recovers it.
	nr := fresh.Reader()
	if err := nr.SeekForward(40); err != nil {
		t.Fatalf("SeekForward(40): %v", err)
	}
	res := mustReadBack(t, nr, make([]byte, 2))
	if res.Length != 40 || !bytes.Equal(res.Data, long[:2]) {
		t.Fatalf("truncated prefix readback = %+v, want 40-byte prefix", res)
	}
	if _, err := old.Overwrite(old.Size() + 1); !errors.Is(err, ErrBadPosition) {
		t.Fatalf("err = %v, want ErrBadPosition", err)
	}
}

func TestOverwriteAtEndAppends(t *testing.T) {
	old := build("a", "b")
	ow, err := old.Overwrite(old.Size())
	if err != nil {
		t.Fatalf("Overwrite(size): %v", err)
	}
	if ow.Size() != old.Size() || len(ow.items) != 2 {
		t.Fatalf("writer = size %d items %d, want %d,2", ow.Size(), len(ow.items), old.Size())
	}
	ow.AppendRecord([]byte("c"))
	fresh := ow.Commit()
	r := fresh.Reader()
	for i, want := range []string{"a", "b", "c"} {
		res := mustRead(t, r, make([]byte, 1))
		if res.EOF || string(res.Data) != want {
			t.Fatalf("item %d = %+v, want %q", i, res, want)
		}
	}
}

func TestOverwriteAtMarkBoundaryKeepsMark(t *testing.T) {
	// record "a" [0,1), mark at 1, record "b" [1,2).  Writing at 1 keeps
	// everything that ends at or before 1: record a and the mark.
	old := build("a", mark{}, "b")
	ow, err := old.Overwrite(1)
	if err != nil {
		t.Fatalf("Overwrite(1): %v", err)
	}
	ow.AppendRecord([]byte("B"))
	fresh := ow.Commit()
	r := fresh.Reader()
	mustRead(t, r, make([]byte, 1)) // a
	if res := mustRead(t, r, nil); !res.EOF {
		t.Fatalf("retained mark missing: %+v", res)
	}
	res := mustRead(t, r, make([]byte, 1))
	if res.EOF || string(res.Data) != "B" {
		t.Fatalf("new record = %+v, want B", res)
	}
}

func TestEmptyTapeAndZeroValue(t *testing.T) {
	var zero Tape
	if zero.Size() != 0 || zero.ItemCount() != 0 {
		t.Fatalf("zero tape = size %d items %d", zero.Size(), zero.ItemCount())
	}
	r := zero.Reader()
	if res, err := r.Read(nil); !errors.Is(err, ErrEOD) || res.EOF {
		t.Fatalf("read from empty tape = %+v / %v", res, err)
	}
	if err := r.Seek(0, SeekForward); err != nil {
		t.Fatalf("Seek(0) on empty tape: %v", err)
	}
	// Marks-only tape: reading yields EOFs then EOD.
	marks := build(mark{}, mark{})
	r = marks.Reader()
	for i := 0; i < 2; i++ {
		if res, err := r.Read(nil); !res.EOF || !errors.Is(err, io.EOF) {
			t.Fatalf("mark %d on marks-only tape = %+v / %v", i, res, err)
		}
	}
	if _, err := r.Read(nil); !errors.Is(err, ErrEOD) {
		t.Fatalf("err = %v, want ErrEOD", err)
	}
}

func TestRewindAcrossTwoAdjacentEmptyFilesReadsLongRecord(t *testing.T) {
	const longLen = 4096
	long := make([]byte, longLen)
	for i := range long {
		long[i] = byte(i * 7)
	}
	// One long record, then three adjacent marks delimiting two empty files,
	// then a short record.
	tp := build(long, mark{}, mark{}, mark{}, "after")
	r := tp.Reader()

	// Forward with a deliberately small buffer: we still leave the record
	// entirely behind us.
	res := mustRead(t, r, make([]byte, 11))
	if res.Length != longLen || !bytes.Equal(res.Data, long[:11]) {
		t.Fatalf("first read = len %d prefix %q", res.Length, res.Data)
	}
	// Walk the three marks -> the two adjacent empty files.
	for i := 0; i < 3; i++ {
		mres, err := r.Read(nil)
		if !mres.EOF || !errors.Is(err, io.EOF) {
			t.Fatalf("mark %d: res=%+v err=%v", i, mres, err)
		}
	}
	if r.Position() != longLen || r.Thread() != 4 {
		t.Fatalf("head after marks = (%d,%d), want (%d,4)", r.Position(), r.Thread(), longLen)
	}
	// A forward read from there enters the short record.
	res = mustRead(t, r, make([]byte, 5))
	if res.EOF || res.Length != 5 || !bytes.Equal(res.Data, []byte("after")) {
		t.Fatalf("read after marks = %+v, want \"after\"", res)
	}

	// Fold back: a backward seek to the same physical offset must choose
	// the thread *before* all zero-length marks, so reading backward finds
	// the long record rather than one of the marks.
	if err := r.SeekBackward(int64(longLen)); err != nil {
		t.Fatalf("SeekBackward: %v", err)
	}
	if r.Position() != longLen || r.Thread() != 1 {
		t.Fatalf("backward head = (%d,%d), want (%d,1)", r.Position(), r.Thread(), longLen)
	}
	back := mustReadBack(t, r, make([]byte, 9))
	if back.EOF || back.Length != longLen || !bytes.Equal(back.Data, long[:9]) {
		t.Fatalf("readback = %+v, want prefix of the long record", back)
	}

	// The mirror-image forward seek from the start stops after all marks at
	// the offset, so a backward read there sees a mark, not the record.
	r = tp.Reader()
	if err := r.SeekForward(int64(longLen)); err != nil {
		t.Fatalf("SeekForward: %v", err)
	}
	if r.Thread() != 4 {
		t.Fatalf("forward thread = %d, want 4", r.Thread())
	}
	mres := mustReadBack(t, r, nil)
	if !mres.EOF {
		t.Fatalf("forward-side readback = %+v, want a mark", mres)
	}

	// Stepping backward over the two empty files one mark at a time and then
	// reading the long record also works.
	r = tp.Reader()
	if err := r.SeekForward(int64(longLen)); err != nil {
		t.Fatalf("SeekForward: %v", err)
	}
	for i := 0; i < 3; i++ {
		if err := r.PrevFileMark(); err != nil {
			t.Fatalf("PrevFileMark %d: %v", i, err)
		}
	}
	res = mustReadBack(t, r, make([]byte, 1))
	if res.Length != longLen || !bytes.Equal(res.Data, long[:1]) {
		t.Fatalf("step-back readback = %+v", res)
	}
}

func TestReadFromMiddleOfFile(t *testing.T) {
	r1, r2, r3 := seq(4), seq(6), seq(8)
	tp := build(r1, mark{}, r2, mark{}, r3)
	r, err := tp.ReaderAt(10, SeekBackward)
	if err != nil {
		t.Fatalf("ReaderAt: %v", err)
	}
	// The record r1 [0,4), mark, r2 [4,10), mark at 10, r3 [10,18).  At
	// offset 10 the two marks?  Only one mark ends at 10 and one starts
	// there, so the backward thread sits before it.
	if r.Thread() != 3 {
		t.Fatalf("thread = %d, want 3", r.Thread())
	}
	res := mustRead(t, r, nil)
	if !res.EOF {
		t.Fatalf("res = %+v, want mark", res)
	}
	// A forward read from the head under SeekBackward semantics at a
	// mark-free boundary behaves identically.
	r = tp.Reader()
	if err := r.SeekForward(10); err != nil {
		t.Fatalf("SeekForward: %v", err)
	}
	// At 10 a mark ends, so the forward thread sits after it; a backward
	// read therefore returns that mark, and then reading forward returns r3.
	if r.Thread() != 4 {
		t.Fatalf("thread = %d, want 4", r.Thread())
	}
	bres := mustReadBack(t, r, nil)
	if !bres.EOF {
		t.Fatalf("readback = %+v, want mark", bres)
	}
}
