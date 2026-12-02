package tape

import (
	"bytes"
	"errors"
	"io"
	"math/rand"
	"testing"
)

// specItem is the test-side description of one written item.
type specItem struct {
	data []byte
	mark bool
}

func makeTape(spec []specItem) Tape {
	w := NewWriter()
	for _, s := range spec {
		if s.mark {
			w.AppendMark()
		} else {
			w.AppendRecord(s.data)
		}
	}
	return w.Commit()
}

func randomSpec(rng *rand.Rand, n int) []specItem {
	items := make([]specItem, n)
	for i := range items {
		if rng.Intn(3) == 0 {
			items[i].mark = true
			continue
		}
		l := rng.Intn(6) // includes zero-length records
		d := make([]byte, l)
		for j := range d {
			d[j] = byte(rng.Intn(256))
		}
		items[i].data = d
	}
	return items
}

// TestRandomizedReadAndSeek checks the item-by-item model against a full
// forward scan, at every gap, in both directions.
func TestRandomizedReadAndSeek(t *testing.T) {
	rng := rand.New(rand.NewSource(1))
	for trial := 0; trial < 200; trial++ {
		spec := randomSpec(rng, rng.Intn(12))
		tp := makeTape(spec)

		// Full forward scan: item order, EOF flags, lengths and endpoints.
		r := tp.Reader()
		var ends []int64
		off := int64(0)
		for i, s := range spec {
			res, err := r.Read(make([]byte, 3))
			if s.mark {
				if !res.EOF || res.Length != 0 || !errors.Is(err, io.EOF) {
					t.Fatalf("trial %d item %d: mark read = %+v / %v", trial, i, res, err)
				}
			} else {
				if res.EOF || err != nil || res.Length != int64(len(s.data)) {
					t.Fatalf("trial %d item %d: data read = %+v / %v", trial, i, res, err)
				}
				want := s.data
				if len(want) > 3 {
					want = want[:3]
				}
				if !bytes.Equal(res.Data, want) {
					t.Fatalf("trial %d item %d: prefix = %v, want %v", trial, i, res.Data, want)
				}
				off += int64(len(s.data))
			}
			if r.Position() != off {
				t.Fatalf("trial %d item %d: pos = %d, want %d", trial, i, r.Position(), off)
			}
			ends = append(ends, off) // end offset of this item is `off`
		}
		if _, err := r.Read(nil); !errors.Is(err, ErrEOD) {
			t.Fatalf("trial %d: err = %v, want ErrEOD", trial, err)
		}

		// Every record's end is a readable gap in the backward thread: a
		// single backward read returns exactly that record.  A mark's end is
		// the same offset as the next record's start.
		for i, s := range spec {
			end := ends[i]
			if s.mark {
				continue // zero-length; covered by the mark tests
			}
			if len(s.data) == 0 {
				// A zero-length record shares its offset with the gap before
				// it.  Like a mark it can only be addressed from the forward
				// side; SeekBackward deliberately picks the earlier head.
				continue
			}
			b, err := tp.ReaderAt(end, SeekBackward)
			if err != nil {
				t.Fatalf("trial %d: ReaderAt(%d): %v", trial, end, err)
			}
			res, err := b.ReadBackward(make([]byte, 2))
			if err != nil || res.EOF || res.Length != int64(len(s.data)) {
				t.Fatalf("trial %d: backward read at %d = %+v / %v", trial, end, res, err)
			}
			want := s.data
			if len(want) > 2 {
				want = want[:2]
			}
			if !bytes.Equal(res.Data, want) {
				t.Fatalf("trial %d: backward prefix at %d = %v, want %v", trial, end, res.Data, want)
			}
		}

		// SeekMark ordinals agree with repeated NextFileMark walks.
		fwd := tp.Reader()
		var markEnds []int64
		for {
			if err := fwd.NextFileMark(); err != nil {
				break
			}
			markEnds = append(markEnds, fwd.Position())
		}
		for k := 1; k <= len(markEnds); k++ {
			r = tp.Reader()
			if err := r.SeekMark(int64(k), SeekForward); err != nil {
				t.Fatalf("trial %d: SeekMark(%d): %v", trial, k, err)
			}
			if r.Position() != markEnds[k-1] {
				t.Fatalf("trial %d: SeekMark(%d) pos = %d, want %d",
					trial, k, r.Position(), markEnds[k-1])
			}
		}
	}
}

// TestRandomizedTicketAndOverwrite verifies that, for any write point, tickets
// at or before it resolve and tickets referring to the replaced tail never do,
// even when the new tail reuses identical offsets and payloads.
func TestRandomizedTicketAndOverwrite(t *testing.T) {
	rng := rand.New(rand.NewSource(2))
	staleSeen, keptSeen := 0, 0
	for trial := 0; trial < 150; trial++ {
		spec := randomSpec(rng, 1+rng.Intn(8))
		tp := makeTape(spec)

		// Take a ticket at the head after each item.  Record the physical
		// extent of the item ending at that head, which decides survival.
		type snap struct {
			tk   Ticket
			at   int64
			item int // index of the left item, -1 at BOD
		}
		var snaps []snap
		r := tp.Reader()
		for i := range spec {
			tk := r.Ticket()
			// The ticket's left item is the last preceding item that ends
			// exactly at the head position; -1 means BOD.
			left := -1
			for j := 0; j < i; j++ {
				if itemEnd(spec, j) == r.Position() {
					left = j
					break
				}
			}
			snaps = append(snaps, snap{tk: tk, at: r.Position(), item: left})
			if _, err := r.Read(nil); err != nil && !errors.Is(err, io.EOF) {
				t.Fatalf("trial %d: read: %v", trial, err)
			}
		}

		at := int64(rng.Intn(int(tp.Size()) + 1))
		ow, err := tp.Overwrite(at)
		if err != nil {
			t.Fatalf("trial %d: Overwrite(%d): %v", trial, at, err)
		}
		// Write a tail whose sizes sometimes mirror the original so that new
		// items land on the old offsets.
		newItems := randomSpec(rng, rng.Intn(5))
		if rng.Intn(2) == 0 {
			for i := range newItems {
				if !newItems[i].mark && len(spec) > 0 {
					s := spec[rng.Intn(len(spec))]
					newItems[i].data = make([]byte, len(s.data))
				}
			}
		}
		for _, s := range newItems {
			if s.mark {
				ow.AppendMark()
			} else {
				ow.AppendRecord(s.data)
			}
		}
		fresh := ow.Commit()

		for i, sn := range snaps {
			_, err := fresh.Locate(sn.tk)
			// An item survives a rewrite from `at` iff it ends at or before
			// `at`.  A record truncated at `at` keeps its serial but its end
			// became `at`, so a ticket naming its old (longer) end is stale.
			survives := sn.item < 0 || itemEnd(spec, sn.item) <= at
			if survives {
				if err != nil {
					t.Fatalf("trial %d snap %d (at %d, write %d): retained ticket rejected: %v",
						trial, i, sn.at, at, err)
				}
				keptSeen++
			} else if err == nil {
				t.Fatalf("trial %d snap %d (at %d, write %d): stale ticket accepted",
					trial, i, sn.at, at)
			} else {
				if !errors.Is(err, ErrInvalidTicket) {
					t.Fatalf("trial %d: stale ticket error = %v, want ErrInvalidTicket", trial, err)
				}
				staleSeen++
			}
		}
	}
	// Both branches must actually be exercised by the generated cases.
	if staleSeen == 0 || keptSeen == 0 {
		t.Fatalf("coverage too weak: stale=%d retained=%d", staleSeen, keptSeen)
	}
}

func itemEnd(spec []specItem, i int) int64 {
	var off int64
	for j := 0; j <= i; j++ {
		if !spec[j].mark {
			off += int64(len(spec[j].data))
		}
	}
	return off
}

// TestReadBufferNeverPartial ensures a short buffer never causes a record to
// be split across two reads at any buffer size.
func TestReadBufferNeverPartial(t *testing.T) {
	tp := makeTape([]specItem{{data: seq(50)}, {data: seq(3)}, {mark: true}, {data: seq(17)}})
	for size := 0; size <= 60; size++ {
		r := tp.Reader()
		var seen []int64
		for {
			res, err := r.Read(make([]byte, size))
			if errors.Is(err, ErrEOD) {
				break
			}
			if res.EOF {
				seen = append(seen, -1)
				continue
			}
			seen = append(seen, res.Length)
			if res.Length > int64(size) && len(res.Data) != size {
				t.Fatalf("size %d: prefix got %d bytes, want %d", size, len(res.Data), size)
			}
		}
		if len(seen) != 4 || seen[0] != 50 || seen[1] != 3 || seen[2] != -1 || seen[3] != 17 {
			t.Fatalf("size %d: items = %v", size, seen)
		}
	}
}
