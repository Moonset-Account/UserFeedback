package rowmap

import (
	"math/rand"
	"sort"
	"testing"
)

// refEntry is the naive model: one entry per global position.
type refEntry struct {
	src     uint64
	padding bool
}

// refExpand flattens a mapping without using the package's window logic.
func refExpand(t *testing.T, m *Mapping) []refEntry {
	t.Helper()
	out := make([]refEntry, 0, m.Len())
	for _, c := range m.Chunks() {
		for k := uint64(0); k < c.Len; k++ {
			switch c.Kind {
			case ChunkIdentity:
				out = append(out, refEntry{src: c.Src + k})
			case ChunkIndirect:
				out = append(out, refEntry{src: c.Indices[k]})
			default:
				out = append(out, refEntry{padding: true})
			}
		}
	}
	return out
}

func refCompose(a, b []refEntry) []refEntry {
	out := make([]refEntry, len(a))
	for i, e := range a {
		if e.padding {
			out[i] = refEntry{padding: true}
			continue
		}
		if e.src >= uint64(len(b)) {
			panic("reference: compose source out of range")
		}
		out[i] = b[e.src]
	}
	return out
}

// checkEntries verifies a window of count entries starting at start against the
// fully expanded reference.
func checkEntries(t *testing.T, got []Entry, ref []refEntry, start, count uint64) {
	t.Helper()
	if uint64(len(got)) != count {
		t.Fatalf("got %d entries at %d, want %d", len(got), start, count)
	}
	for i, e := range got {
		r := ref[start+uint64(i)]
		if e.Pos != start+uint64(i) {
			t.Fatalf("pos %d: got %d", start+uint64(i), e.Pos)
		}
		if e.Padding != r.padding || e.Src != r.src {
			t.Fatalf("pos %d: got %+v, want %+v", e.Pos, e, r)
		}
	}
}

func randChunks(t *testing.T, r *rand.Rand, n int, maxLen uint64) []Chunk {
	t.Helper()
	chunks := make([]Chunk, 0, n)
	var nextSrc uint64
	for i := 0; i < n; i++ {
		l := uint64(r.Intn(int(maxLen)) + 1)
		switch r.Intn(3) {
		case 0:
			chunks = append(chunks, IdentityRun(nextSrc, l))
			nextSrc += l
		case 1:
			srcs := make([]uint64, l)
			for j := range srcs {
				srcs[j] = uint64(r.Intn(20))
			}
			chunks = append(chunks, IndirectRun(srcs))
		default:
			chunks = append(chunks, PaddingRun(l))
		}
	}
	return chunks
}

// TestRandomReadMatchesModel exercises windowed reads over arbitrary chunk
// layouts, including windows that straddle chunk boundaries.
func TestRandomReadMatchesModel(t *testing.T) {
	r := rand.New(rand.NewSource(1))
	for iter := 0; iter < 300; iter++ {
		m, err := New(randChunks(t, r, r.Intn(8)+1, 6)...)
		if err != nil {
			t.Fatalf("New: %v", err)
		}
		ref := refExpand(t, m)
		if m.Len() != uint64(len(ref)) {
			t.Fatalf("Len = %d, ref %d", m.Len(), len(ref))
		}
		for w := 0; w < 10; w++ {
			start := uint64(r.Intn(len(ref) + 1))
			count := uint64(r.Intn(len(ref) - int(start) + 1))
			got := mustRead(t, m, start, count)
			checkEntries(t, got, ref, start, count)
		}
	}
}

// TestRandomComposeMatchesModel compares Compose with a naive elementwise chain.
func TestRandomComposeMatchesModel(t *testing.T) {
	r := rand.New(rand.NewSource(2))
	for iter := 0; iter < 300; iter++ {
		first, err := New(randChunks(t, r, r.Intn(5)+1, 5)...)
		if err != nil {
			t.Fatalf("first: %v", err)
		}
		// Build a next mapping long enough to cover the first's sources.
		need := uint64(0)
		for _, e := range refExpand(t, first) {
			if !e.padding && e.src+1 > need {
				need = e.src + 1
			}
		}
		nextChunks := randChunks(t, r, r.Intn(5)+1, 7)
		next, err := New(nextChunks...)
		if err != nil {
			t.Fatalf("next: %v", err)
		}
		if next.Len() < need {
			// Pad the next mapping so every source is in range.
			next, err = New(append(nextChunks, PaddingRun(need-next.Len()))...)
			if err != nil {
				t.Fatalf("pad next: %v", err)
			}
		}
		out, err := first.Compose(next)
		if err != nil {
			t.Fatalf("Compose: %v", err)
		}
		want := refCompose(refExpand(t, first), refExpand(t, next))
		if out.Len() != uint64(len(want)) {
			t.Fatalf("composed Len = %d, want %d", out.Len(), len(want))
		}
		checkEntries(t, mustRead(t, out, 0, out.Len()), want, 0, out.Len())
	}
}

// TestRandomScatterMatchesModel compares ScatterWindow (full and sliced+Merge)
// against a naive per-position gather.
func TestRandomScatterMatchesModel(t *testing.T) {
	r := rand.New(rand.NewSource(3))
	for iter := 0; iter < 300; iter++ {
		m, err := New(randChunks(t, r, r.Intn(6)+1, 5)...)
		if err != nil {
			t.Fatalf("iter %d: %v", iter, err)
		}
		l := m.Len()
		values := make([]int, l)
		for i := range values {
			values[i] = i * 7
		}
		ref := refExpand(t, m)
		wantWrites, wantConflicts := naiveScatter(ref, 0, l, values)
		got, err := ScatterWindow(m, 0, l, values)
		if err != nil {
			t.Fatalf("iter %d: %v", iter, err)
		}
		gotWrites := map[uint64]ScatterWrite[int]{}
		for _, w := range got.Writes {
			gotWrites[w.Src] = w
		}
		if len(gotWrites) != len(wantWrites) {
			t.Fatalf("iter %d: %d writes, want %d", iter, len(gotWrites), len(wantWrites))
		}
		for src, want := range wantWrites {
			g := gotWrites[src]
			if g.Pos != want.pos || g.Value != values[want.pos] {
				t.Fatalf("iter %d row %d: got pos %d value %d, want pos %d",
					iter, src, g.Pos, g.Value, want.pos)
			}
		}
		if len(got.Conflicts) != len(wantConflicts) {
			t.Fatalf("iter %d: %d conflicts, want %d", iter, len(got.Conflicts), len(wantConflicts))
		}
		for i, c := range got.Conflicts {
			w := wantConflicts[i]
			if c.Src != w.src || len(c.Positions) != len(w.positions) || c.Winner != w.winner {
				t.Fatalf("iter %d conflict %d: got %+v, want %+v", iter, i, c, w)
			}
			for j := range c.Positions {
				if c.Positions[j] != w.positions[j] {
					t.Fatalf("iter %d conflict %d positions: got %v, want %v",
						iter, i, c.Positions, w.positions)
				}
			}
		}

		// Now split the window into random slices and Merge the pieces; the
		// global-position rule must make this identical to the full scatter.
		if l == 0 {
			continue
		}
		var results []*ScatterResult[int]
		pos := uint64(0)
		for pos < l {
			n := uint64(r.Intn(5) + 1)
			if pos+n > l {
				n = l - pos
			}
			part, err := ScatterWindow(m, pos, n, values[pos:pos+n])
			if err != nil {
				t.Fatalf("iter %d slice: %v", iter, err)
			}
			results = append(results, part)
			pos += n
		}
		merged := Merge(results...)
		if len(merged.Writes) != len(got.Writes) || len(merged.Conflicts) != len(got.Conflicts) {
			t.Fatalf("iter %d: merged writes %d conflicts %d, full %d/%d",
				iter, len(merged.Writes), len(merged.Conflicts), len(got.Writes), len(got.Conflicts))
		}
		for i := range got.Writes {
			if merged.Writes[i] != got.Writes[i] {
				t.Fatalf("iter %d merged write %d = %+v, full %+v", iter, i, merged.Writes[i], got.Writes[i])
			}
		}
		if len(merged.Dropped) != len(got.Dropped) {
			t.Fatalf("iter %d: dropped %v vs %v", iter, merged.Dropped, got.Dropped)
		}
	}
}

type naiveWrite struct {
	pos uint64
}

type naiveConflict struct {
	src       uint64
	positions []uint64
	winner    uint64
}

func naiveScatter(ref []refEntry, start, end uint64, values []int) (map[uint64]naiveWrite, []naiveConflict) {
	posBySrc := map[uint64][]uint64{}
	var srcs []uint64
	for p := start; p < end; p++ {
		e := ref[p]
		if e.padding {
			continue
		}
		if _, ok := posBySrc[e.src]; !ok {
			srcs = append(srcs, e.src)
		}
		posBySrc[e.src] = append(posBySrc[e.src], p)
	}
	sort.Slice(srcs, func(i, j int) bool { return srcs[i] < srcs[j] })
	writes := map[uint64]naiveWrite{}
	var conflicts []naiveConflict
	for _, src := range srcs {
		ps := posBySrc[src]
		winner := ps[len(ps)-1]
		writes[src] = naiveWrite{pos: winner}
		if len(ps) > 1 {
			conflicts = append(conflicts, naiveConflict{src: src, positions: ps, winner: winner})
		}
	}
	return writes, conflicts
}
