package rowmap

import (
	"errors"
	"math"
	"strings"
	"testing"
)

func mustNew(t *testing.T, chunks ...Chunk) *Mapping {
	t.Helper()
	m, err := New(chunks...)
	if err != nil {
		t.Fatalf("New: %v", err)
	}
	return m
}

func mustRead(t *testing.T, m *Mapping, start, count uint64) []Entry {
	t.Helper()
	e, err := m.Read(start, count)
	if err != nil {
		t.Fatalf("Read(%d,%d): %v", start, count, err)
	}
	return e
}

// wantSrcs checks entries against expected sources (-1 means padding) and
// verifies that positions are contiguous starting at the first entry's Pos.
func wantSrcs(t *testing.T, got []Entry, want []int64) {
	t.Helper()
	if len(got) != len(want) {
		t.Fatalf("got %d entries, want %d", len(got), len(want))
	}
	if len(got) == 0 {
		return
	}
	base := got[0].Pos
	for i, w := range want {
		e := got[i]
		if e.Pos != base+uint64(i) {
			t.Fatalf("entry %d has pos %d, want %d", i, e.Pos, base+uint64(i))
		}
		if w < 0 {
			if !e.Padding || e.Src != 0 {
				t.Fatalf("entry %d = %+v, want padding", i, e)
			}
			continue
		}
		if e.Padding || e.Src != uint64(w) {
			t.Fatalf("entry %d = %+v, want src %d", i, e, w)
		}
	}
}

func TestNewValidation(t *testing.T) {
	cases := []struct {
		name   string
		chunks []Chunk
		errIs  error
	}{
		{"unknown kind", []Chunk{{Kind: 0, Len: 1}}, ErrInvalidChunk},
		{"indirect length", []Chunk{{Kind: ChunkIndirect, Len: 3, Indices: []uint64{1, 2}}}, ErrIndirectLength},
		{"identity overflow", []Chunk{{Kind: ChunkIdentity, Len: 4, Src: math.MaxUint64 - 2}}, ErrInvalidChunk},
		{"length overflow", []Chunk{
			{Kind: ChunkPadding, Len: math.MaxUint64},
			{Kind: ChunkPadding, Len: 2},
		}, ErrLengthOverflow},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			_, err := New(tc.chunks...)
			if !errors.Is(err, tc.errIs) {
				t.Fatalf("err = %v, want errors.Is %v", err, tc.errIs)
			}
		})
	}
}

func TestNewCopiesAndSkipsEmpty(t *testing.T) {
	data := []uint64{5, 5, 7}
	m := mustNew(t,
		PaddingRun(0),
		IdentityRun(0, 0),
		IndirectRun(data),
		PaddingRun(2),
	)
	data[0] = 99 // must not leak into the mapping
	if m.Len() != 5 {
		t.Fatalf("Len = %d, want 5", m.Len())
	}
	if m.NumChunks() != 2 {
		t.Fatalf("NumChunks = %d, want 2", m.NumChunks())
	}
	got := mustRead(t, m, 0, 5)
	wantSrcs(t, got, []int64{5, 5, 7, -1, -1})
}

func TestAtAndReadWindows(t *testing.T) {
	m := mustNew(t,
		IdentityRun(10, 3),
		IndirectRun([]uint64{42, 0, 42}),
		PaddingRun(2),
		IdentityRun(100, 1),
	)
	if m.Len() != 9 {
		t.Fatalf("Len = %d", m.Len())
	}
	wantSrcs(t, mustRead(t, m, 0, 9), []int64{10, 11, 12, 42, 0, 42, -1, -1, 100})

	// Windows are global and may start/stop inside compressed runs.
	wantSrcs(t, mustRead(t, m, 6, 3), []int64{-1, -1, 100})
	wantSrcs(t, mustRead(t, m, 4, 2), []int64{0, 42})
	wantSrcs(t, mustRead(t, m, 9, 0), nil)

	e, err := m.At(5)
	if err != nil || e.Padding || e.Src != 42 || e.Pos != 5 {
		t.Fatalf("At(5) = %+v, %v", e, err)
	}

	if _, err := m.Read(10, 0); !errors.Is(err, ErrRange) {
		t.Fatalf("Read past end: %v", err)
	}
	if _, err := m.Read(8, 2); !errors.Is(err, ErrRange) {
		t.Fatalf("Read overflow window: %v", err)
	}
	if _, err := m.At(9); !errors.Is(err, ErrRange) {
		t.Fatalf("At out of range: %v", err)
	}
	if _, err := m.Read(0, math.MaxUint64); !errors.Is(err, ErrRange) {
		t.Fatalf("huge window: %v", err)
	}
}

func TestChunkMergingAndCompression(t *testing.T) {
	m := mustNew(t, IdentityRun(0, 5), IdentityRun(5, 5), PaddingRun(1), PaddingRun(3))
	if m.NumChunks() != 2 {
		t.Fatalf("NumChunks = %d, want 2 after merging", m.NumChunks())
	}
	chunks := m.Chunks()
	if chunks[0].Len != 10 || chunks[0].Src != 0 || chunks[1].Len != 4 {
		t.Fatalf("chunks = %+v", chunks)
	}
	// Mutating a copy from Chunks must not affect the mapping.
	chunks[0].Src = 7
	wantSrcs(t, mustRead(t, m, 0, 4), []int64{0, 1, 2, 3})
}

// TestBillionRowIdentity verifies that a compressed identity mapping with one
// billion rows is not expanded and only the requested window is materialized.
func TestBillionRowIdentity(t *testing.T) {
	const billion = uint64(1_000_000_000)
	m := mustNew(t, IdentityRun(0, billion))
	if m.NumChunks() != 1 {
		t.Fatalf("NumChunks = %d, want 1", m.NumChunks())
	}
	start := billion - 50
	got := mustRead(t, m, start, 50)
	if len(got) != 50 {
		t.Fatalf("len = %d", len(got))
	}
	if got[0].Src != start || got[49].Src != billion-1 {
		t.Fatalf("window bounds: first %d last %d", got[0].Src, got[49].Src)
	}
	if got[0].Pos != start || got[49].Pos != billion-1 {
		t.Fatalf("positions: first %d last %d", got[0].Pos, got[49].Pos)
	}

	// A composed identity over an identity stays one chunk.
	base := mustNew(t, IdentityRun(0, billion))
	shift := mustNew(t, IdentityRun(1_000_000, billion))
	comp, err := base.Compose(shift)
	if err != nil {
		t.Fatalf("Compose: %v", err)
	}
	if comp.NumChunks() != 1 || comp.Len() != billion {
		t.Fatalf("composed chunks = %d len = %d", comp.NumChunks(), comp.Len())
	}
	got = mustRead(t, comp, billion-3, 3)
	wantSrcs(t, got, []int64{
		int64(1_000_000 + billion - 3),
		int64(1_000_000 + billion - 2),
		int64(1_000_000 + billion - 1),
	})
}

// stageMappings builds a filter -> expand -> left-outer-join pipeline.
//
// Because a mapping position is a result row and Src is its upstream row, the
// chain is composed outermost stage first: ComposeAll(join, expand, filter)
// resolves final position j as filter[expand[join[j]]].
func stageMappings(t *testing.T) (join, expand, filter *Mapping) {
	t.Helper()
	// 12 physical rows; keep 2, 7, 7, 11.
	filter = mustNew(t, IndirectRun([]uint64{2, 7, 7, 11}))
	// Expand output (7 rows) indexes the 4 filter rows: 0,1,1,2,3,3,3.
	expand = mustNew(t,
		IdentityRun(0, 1),
		IndirectRun([]uint64{1, 1}),
		IdentityRun(2, 1),
		IndirectRun([]uint64{3, 3, 3}),
	)
	// Join output (11 rows after the left outer join) indexes the 7 expand rows,
	// interleaving a null (padding) marker row after each real row.
	join = mustNew(t,
		IdentityRun(0, 1), PaddingRun(1),
		IdentityRun(1, 1), PaddingRun(1),
		PaddingRun(1),
		IdentityRun(2, 1), PaddingRun(1),
		IdentityRun(3, 3), PaddingRun(1),
	)
	return join, expand, filter
}

func TestComposeInterleavedPipeline(t *testing.T) {
	join, expand, filter := stageMappings(t)
	out, err := ComposeAll(join, expand, filter)
	if err != nil {
		t.Fatalf("ComposeAll: %v", err)
	}
	if out.Len() != 11 {
		t.Fatalf("Len = %d, want 11", out.Len())
	}
	// Hand trace: join[j] -> expand -> filter (physical row).
	// j0: 0 -> 0 -> 2
	// j1: pad
	// j2: 1 -> 1 -> 7
	// j3: pad
	// j4: pad
	// j5: 2 -> 1 -> 7
	// j6: pad
	// j7: 3 -> 2 -> 7
	// j8: 4 -> 3 -> 11
	// j9: 5 -> 3 -> 11
	// j10: pad
	wantSrcs(t, mustRead(t, out, 0, out.Len()), []int64{
		2, -1, 7, -1, -1, 7, -1, 7, 11, 11, -1,
	})
}

func TestComposePaddingInsideIndirect(t *testing.T) {
	// next has padding in the middle; an indirect source mapping that points
	// at it must convert padding to padding positions while keeping
	// duplicates of real rows.
	next := mustNew(t, IdentityRun(0, 2), PaddingRun(1), IdentityRun(3, 2))
	a := mustNew(t, IndirectRun([]uint64{0, 2, 4, 2, 0}))
	out, err := a.Compose(next)
	if err != nil {
		t.Fatalf("Compose: %v", err)
	}
	got := mustRead(t, out, 0, out.Len())
	// next[0]=0, next[2]=padding, next[4]=4, next[2]=padding, next[0]=0.
	wantSrcs(t, got, []int64{0, -1, 4, -1, 0})
	// Adjacent padding runs should have merged.
	chunks := out.Chunks()
	for i := 1; i < len(chunks); i++ {
		if chunks[i].Kind == ChunkPadding && chunks[i-1].Kind == ChunkPadding {
			t.Fatalf("unmerged padding chunks: %+v", chunks)
		}
	}
}

func TestComposeErrors(t *testing.T) {
	a := mustNew(t, IdentityRun(0, 3))
	next := mustNew(t, IdentityRun(0, 2))
	if _, err := a.Compose(next); !errors.Is(err, ErrComposeSource) {
		t.Fatalf("want ErrComposeSource, got %v", err)
	}
	b := mustNew(t, IndirectRun([]uint64{0, 5}))
	if _, err := b.Compose(next); !errors.Is(err, ErrComposeSource) {
		t.Fatalf("indirect out of range: %v", err)
	}
	if _, err := a.Compose(nil); !errors.Is(err, ErrNilMapping) {
		t.Fatalf("nil next: %v", err)
	}
	if _, err := ComposeAll(); !errors.Is(err, ErrNoMappings) {
		t.Fatalf("no mappings: %v", err)
	}
}

func TestComposeAllOrder(t *testing.T) {
	// maps[0] applied first: output = last[ first[i] ].
	first := mustNew(t, IndirectRun([]uint64{1, 0, 1}))
	second := mustNew(t, IndirectRun([]uint64{10, 20}))
	out, err := ComposeAll(first, second)
	if err != nil {
		t.Fatal(err)
	}
	wantSrcs(t, mustRead(t, out, 0, 3), []int64{20, 10, 20})

	// A single mapping passes through with identical content.
	single, err := ComposeAll(first)
	if err != nil {
		t.Fatal(err)
	}
	wantSrcs(t, mustRead(t, single, 0, 3), []int64{1, 0, 1})
}

func TestScatterWindowConflictsAndPadding(t *testing.T) {
	m := mustNew(t,
		IdentityRun(0, 2),
		IndirectRun([]uint64{0, 5, 0}), // positions 2,4 both hit row 0; pos3 -> 5
		PaddingRun(1),                  // pos5
	)
	vals := []string{"a", "b", "c", "d", "e", "pad"}
	// Window covers 0..5, so the two positions for row 0 are 0 and 4; 4 wins.
	res, err := ScatterWindow(m, 0, 6, vals)
	if err != nil {
		t.Fatal(err)
	}
	if len(res.Dropped) != 1 || res.Dropped[0] != 5 {
		t.Fatalf("Dropped = %v", res.Dropped)
	}
	if len(res.Writes) != 3 {
		t.Fatalf("Writes = %+v", res.Writes)
	}
	writes := map[uint64]ScatterWrite[string]{}
	for _, w := range res.Writes {
		writes[w.Src] = w
	}
	if writes[0].Value != "e" || writes[0].Pos != 4 {
		t.Fatalf("row 0 write = %+v, want value e from pos 4", writes[0])
	}
	if writes[1].Value != "b" || writes[5].Value != "d" {
		t.Fatalf("writes = %+v", writes)
	}
	if len(res.Conflicts) != 1 {
		t.Fatalf("Conflicts = %+v", res.Conflicts)
	}
	c := res.Conflicts[0]
	if c.Src != 0 || c.Winner != 4 || len(c.Positions) != 3 ||
		c.Positions[0] != 0 || c.Positions[1] != 2 || c.Positions[2] != 4 {
		t.Fatalf("conflict = %+v", c)
	}
}

func TestScatterWindowGlobalSliceSemantics(t *testing.T) {
	// Row 0 appears at global positions 0 and 4.
	m := mustNew(t, IndirectRun([]uint64{0, 1, 2, 3, 0, 3, 4}))

	// A slice covering only positions 4..5 must report the write from global
	// position 4, and must not invent a conflict outside its window.
	res, err := ScatterWindow(m, 4, 2, []string{"p4", "p5"})
	if err != nil {
		t.Fatal(err)
	}
	if len(res.Writes) != 2 {
		t.Fatalf("Writes = %+v", res.Writes)
	}
	if res.Writes[0].Src != 0 || res.Writes[0].Pos != 4 || res.Writes[0].Value != "p4" {
		t.Fatalf("row 0 write = %+v", res.Writes[0])
	}
	if len(res.Conflicts) != 0 {
		t.Fatalf("slice should not invent conflicts outside its window: %+v", res.Conflicts)
	}

	// The full window sees both positions for row 0; the later global position
	// wins.
	res, err = ScatterWindow(m, 0, 7, []string{"p0", "p1", "p2", "p3", "p4", "p5", "p6"})
	if err != nil {
		t.Fatal(err)
	}
	if len(res.Conflicts) != 2 {
		t.Fatalf("Conflicts = %+v", res.Conflicts)
	}
	if res.Conflicts[0].Src != 0 || res.Conflicts[0].Winner != 4 ||
		len(res.Conflicts[0].Positions) != 2 {
		t.Fatalf("row 0 conflict = %+v", res.Conflicts[0])
	}
	// Row 3 also collides at positions 3 and 5.
	if res.Conflicts[1].Src != 3 || res.Conflicts[1].Winner != 5 {
		t.Fatalf("row 3 conflict = %+v", res.Conflicts[1])
	}
	for _, w := range res.Writes {
		if w.Src == 0 && (w.Pos != 4 || w.Value != "p4") {
			t.Fatalf("row 0 = %+v", w)
		}
		if w.Src == 3 && (w.Pos != 5 || w.Value != "p5") {
			t.Fatalf("row 3 = %+v", w)
		}
	}
}

func TestScatterWindowLastActualWinsOverPadding(t *testing.T) {
	// Padding positions never participate in conflict resolution.
	m := mustNew(t, IndirectRun([]uint64{7, 8}), PaddingRun(2), IndirectRun([]uint64{8}))
	// row 8 seen at pos1 then pos4 -> pos4 wins.
	res, err := ScatterWindow(m, 0, 5, []int{1, 2, 3, 4, 5})
	if err != nil {
		t.Fatal(err)
	}
	if len(res.Dropped) != 2 || res.Dropped[0] != 2 || res.Dropped[1] != 3 {
		t.Fatalf("Dropped = %v", res.Dropped)
	}
	if len(res.Conflicts) != 1 || res.Conflicts[0].Src != 8 || res.Conflicts[0].Winner != 4 {
		t.Fatalf("Conflicts = %+v", res.Conflicts)
	}
	for _, w := range res.Writes {
		if w.Src == 8 && (w.Pos != 4 || w.Value != 5) {
			t.Fatalf("row 8 = %+v", w)
		}
		if w.Src == 7 && w.Pos != 0 {
			t.Fatalf("row 7 = %+v", w)
		}
	}
}

func TestScatterWindowErrors(t *testing.T) {
	m := mustNew(t, IdentityRun(0, 3))
	if _, err := ScatterWindow[int](m, 0, 2, []int{1}); !errors.Is(err, ErrValuesLength) {
		t.Fatalf("values length: %v", err)
	}
	if _, err := ScatterWindow[int](m, 3, 1, []int{1}); !errors.Is(err, ErrRange) {
		t.Fatalf("window: %v", err)
	}
	if _, err := ScatterWindow[int](nil, 0, 0, nil); !errors.Is(err, ErrRange) {
		t.Fatalf("nil: %v", err)
	}
}

func TestScatterUpdatesOutOfOrder(t *testing.T) {
	m := mustNew(t, IndirectRun([]uint64{2, 3, 2, 3, 4}), PaddingRun(1))
	updates := []Update[string]{
		{Pos: 2, Value: "late"},
		{Pos: 0, Value: "early"},
		{Pos: 1, Value: "x"},
		{Pos: 4, Value: "four"},
		{Pos: 5, Value: "pad"}, // padding position, dropped
		{Pos: 3, Value: "y"},
	}
	res, err := ScatterUpdates(m, updates)
	if err != nil {
		t.Fatal(err)
	}
	if len(res.Dropped) != 1 || res.Dropped[0] != 5 {
		t.Fatalf("Dropped = %v", res.Dropped)
	}
	w := map[uint64]ScatterWrite[string]{}
	for _, x := range res.Writes {
		w[x.Src] = x
	}
	if w[2].Value != "late" || w[2].Pos != 2 {
		t.Fatalf("row 2 = %+v, want late from pos 2", w[2])
	}
	if w[3].Value != "y" || w[3].Pos != 3 {
		t.Fatalf("row 3 = %+v", w[3])
	}
	if w[4].Value != "four" || w[4].Pos != 4 {
		t.Fatalf("row 4 = %+v", w[4])
	}
	if len(res.Conflicts) != 2 {
		t.Fatalf("Conflicts = %+v", res.Conflicts)
	}
	if res.Conflicts[0].Src != 2 || res.Conflicts[0].Winner != 2 ||
		res.Conflicts[0].Positions[0] != 0 || res.Conflicts[0].Positions[1] != 2 {
		t.Fatalf("row 2 conflict = %+v", res.Conflicts[0])
	}
	if res.Conflicts[1].Src != 3 || res.Conflicts[1].Winner != 3 ||
		res.Conflicts[1].Positions[0] != 1 || res.Conflicts[1].Positions[1] != 3 {
		t.Fatalf("row 3 conflict = %+v", res.Conflicts[1])
	}
}

func TestScatterUpdatesErrors(t *testing.T) {
	m := mustNew(t, IdentityRun(0, 3))
	if _, err := ScatterUpdates(m, []Update[int]{{Pos: 4, Value: 1}}); !errors.Is(err, ErrRange) {
		t.Fatalf("out of range: %v", err)
	}
	if _, err := ScatterUpdates(m, []Update[int]{{Pos: 1, Value: 1}, {Pos: 1, Value: 2}}); !errors.Is(err, ErrDuplicateUpdate) {
		t.Fatalf("duplicate: %v", err)
	}
}

func TestScatterWindowEmpty(t *testing.T) {
	m := mustNew(t, PaddingRun(3))
	res, err := ScatterWindow[int](m, 0, 0, nil)
	if err != nil {
		t.Fatal(err)
	}
	if len(res.Writes) != 0 || len(res.Conflicts) != 0 || len(res.Dropped) != 0 {
		t.Fatalf("empty result = %+v", res)
	}
}

// TestMergeSlicesUsesGlobalPositions checks that independently executed slices
// combine into the same result as one global scatter, including the winning
// position and the full conflict position list.
func TestMergeSlicesUsesGlobalPositions(t *testing.T) {
	// Global positions 0..6: row 0 at 0 and 4, row 6 at 2 and 6.
	m := mustNew(t, IndirectRun([]uint64{0, 1, 6, 3, 0, 5, 6}))
	values := []string{"v0", "v1", "v2", "v3", "v4", "v5", "v6"}

	// Slice A covers [0,3), slice B covers [3,7).  Each is scattered alone.
	a, err := ScatterWindow(m, 0, 3, values[0:3])
	if err != nil {
		t.Fatal(err)
	}
	b, err := ScatterWindow(m, 3, 4, values[3:7])
	if err != nil {
		t.Fatal(err)
	}
	merged := Merge(a, b)

	// Row 0: slices see positions 0 and 4; 4 wins.
	// Row 6: positions 2 and 6; 6 wins.
	got := merged
	if len(got.Writes) != 5 {
		t.Fatalf("Writes = %+v", got.Writes)
	}
	var row0, row6 ScatterWrite[string]
	for _, w := range got.Writes {
		switch w.Src {
		case 0:
			row0 = w
		case 6:
			row6 = w
		}
	}
	if row0.Value != "v4" || row0.Pos != 4 {
		t.Fatalf("row 0 = %+v", row0)
	}
	if row6.Value != "v6" || row6.Pos != 6 {
		t.Fatalf("row 6 = %+v", row6)
	}
	// Merge must aggregate the position lists from both slices.
	if len(got.Conflicts) != 2 {
		t.Fatalf("Conflicts = %+v", got.Conflicts)
	}
	c0 := got.Conflicts[0]
	if c0.Src != 0 || c0.Winner != 4 || len(c0.Positions) != 2 ||
		c0.Positions[0] != 0 || c0.Positions[1] != 4 {
		t.Fatalf("row 0 conflict = %+v", c0)
	}
	c6 := got.Conflicts[1]
	if c6.Src != 6 || c6.Winner != 6 || len(c6.Positions) != 2 ||
		c6.Positions[0] != 2 || c6.Positions[1] != 6 {
		t.Fatalf("row 6 conflict = %+v", c6)
	}

	// Merging with the whole-window scatter yields identical output.
	full, err := ScatterWindow(m, 0, 7, values)
	if err != nil {
		t.Fatal(err)
	}
	if len(full.Writes) != len(got.Writes) {
		t.Fatalf("full writes %d vs merged %d", len(full.Writes), len(got.Writes))
	}
	for i := range full.Writes {
		if full.Writes[i] != got.Writes[i] {
			t.Fatalf("write %d: full %+v merged %+v", i, full.Writes[i], got.Writes[i])
		}
	}
}

func TestErrorMessagesMentionPositions(t *testing.T) {
	m := mustNew(t, IdentityRun(0, 1))
	_, err := m.Read(5, 1)
	if err == nil || !strings.Contains(err.Error(), "outside mapping") {
		t.Fatalf("error = %v", err)
	}
}
