package rangesketch

import (
	"errors"
	"math/rand"
	"testing"
)

// refRow is a brute-force reference row.
type refRow struct {
	kind   Kind
	lo, hi int
}

func addRef(rows []refRow, s *Sketch, r Row) []refRow {
	n := s.Normalize(r)
	switch n.Kind {
	case KindNull:
		s.AddNull()
	case KindEmpty:
		s.AddEmpty()
	default:
		if err := s.AddInterval(n.Low, n.High); err != nil {
			panic(err)
		}
	}
	return append(rows, refRow{kind: n.Kind, lo: n.Low, hi: n.High})
}

func refQuery(rows []refRow, lo, hi int) QueryResult {
	var q QueryResult
	for _, r := range rows {
		switch r.kind {
		case KindNull:
			q.Intersects.Unknown++
			q.Containing.Unknown++
			q.Contained.Unknown++
		case KindEmpty:
			// Empty ranges relate to nothing.
		default:
			if r.lo < hi && r.hi > lo {
				q.Intersects.Known++
			}
			if r.lo <= lo && r.hi >= hi {
				q.Containing.Known++
			}
			if r.lo >= lo && r.hi <= hi {
				q.Contained.Known++
			}
		}
	}
	return q
}

func mustSketch(t *testing.T, domain int) *Sketch {
	t.Helper()
	s, err := NewSketch(domain)
	if err != nil {
		t.Fatalf("NewSketch(%d): %v", domain, err)
	}
	return s
}

func TestNewSketchDomainBounds(t *testing.T) {
	for _, d := range []int{-3, 0, MaxDomain + 1} {
		if _, err := NewSketch(d); !errors.Is(err, ErrDomainSize) {
			t.Fatalf("NewSketch(%d) err = %v, want ErrDomainSize", d, err)
		}
	}
	for _, d := range []int{1, 2, MaxDomain} {
		s := mustSketch(t, d)
		if s.Domain() != d {
			t.Fatalf("Domain() = %d, want %d", s.Domain(), d)
		}
	}
}

func TestNormalizeTable(t *testing.T) {
	const d = 10
	s := mustSketch(t, d)
	cases := []struct {
		name string
		row  Row
		want Normalized
	}{
		{"null", NullRow(), Normalized{Kind: KindNull}},
		{"explicit empty", EmptyRow(), Normalized{Kind: KindEmpty}},
		{"point", PointRow(3), Normalized{Kind: KindInterval, Low: 3, High: 4}},
		{"closed interval", ClosedInterval(2, 7), Normalized{Kind: KindInterval, Low: 2, High: 8}},
		{"open interval", OpenInterval(2, 7), Normalized{Kind: KindInterval, Low: 3, High: 7}},
		{"closed-open", ClosedOpenInterval(2, 7), Normalized{Kind: KindInterval, Low: 2, High: 7}},
		{"open-closed", OpenClosedInterval(2, 7), Normalized{Kind: KindInterval, Low: 3, High: 8}},
		{"at least", AtLeast(4), Normalized{Kind: KindInterval, Low: 4, High: 10}},
		{"at most", AtMost(6), Normalized{Kind: KindInterval, Low: 0, High: 7}},
		{"whole domain", ClosedInterval(0, d), Normalized{Kind: KindInterval, Low: 0, High: 10}},
		{"clamped below", ClosedInterval(-5, 3), Normalized{Kind: KindInterval, Low: 0, High: 4}},
		{"clamped above", ClosedInterval(4, 99), Normalized{Kind: KindInterval, Low: 4, High: 10}},
		{"open point is empty", OpenInterval(3, 3), Normalized{Kind: KindEmpty}},
		{"reversed is empty", ClosedInterval(7, 2), Normalized{Kind: KindEmpty}},
		{"open low at domain", OpenInterval(d, d+1), Normalized{Kind: KindEmpty}},
		{"zero-width high", Row{Low: Include(3), High: Exclude(3)}, Normalized{Kind: KindEmpty}},
	}
	for _, tc := range cases {
		if got := s.Normalize(tc.row); got != tc.want {
			t.Errorf("%s: Normalize = %+v, want %+v", tc.name, got, tc.want)
		}
	}
}

func TestAddAndQuerySimple(t *testing.T) {
	s := mustSketch(t, 10)
	addRef(nil, s, NullRow())
	addRef(nil, s, EmptyRow())
	addRef(nil, s, ClosedInterval(1, 5)) // [1,6)
	addRef(nil, s, PointRow(4))          // [4,5)
	addRef(nil, s, AtLeast(8))           // [8,10)

	c := s.Counts()
	if c.Null != 1 || c.Empty != 1 || c.Intervals != 3 {
		t.Fatalf("Counts = %+v", c)
	}

	// Query the point 4 as [4,5).
	q, err := s.QueryInterval(4, 5)
	if err != nil {
		t.Fatal(err)
	}
	if q.Intersects.Known != 2 || q.Intersects.Unknown != 1 {
		t.Errorf("intersects = %+v, want known 2 unknown 1", q.Intersects)
	}
	if q.Containing.Known != 2 || q.Containing.Unknown != 1 {
		t.Errorf("containing = %+v, want known 2 ([1,6) and the point itself)", q.Containing)
	}
	if q.Contained.Known != 1 || q.Contained.Unknown != 1 {
		t.Errorf("contained = %+v, want known 1", q.Contained)
	}

	// Query [0,10): everything non-empty intersects, [1,6) and [4,5) and [8,10) are contained.
	all, err := s.QueryInterval(0, 10)
	if err != nil {
		t.Fatal(err)
	}
	if all.Intersects.Known != 3 {
		t.Errorf("whole domain intersects = %+v", all.Intersects)
	}
	if all.Contained.Known != 3 {
		t.Errorf("whole domain contained = %+v", all.Contained)
	}
	if all.Containing.Known != 0 {
		t.Errorf("whole domain containing = %+v", all.Containing)
	}
	// Empty rows never count as known for any relation.
	if all.Intersects.Known+all.Intersects.Unknown+1 != 5 {
		t.Errorf("counts do not add up: %+v + empty", all)
	}
}

// TestMarginalPairing checks that identical left/right marginals with different
// pairings produce different relation answers. Both data sets have the same
// set of low ends {1,1,2} and the same set of high ends {3,4,5} but pair them
// differently.
func TestMarginalPairing(t *testing.T) {
	d := 8
	pairsA := [][2]int{{1, 3}, {1, 4}, {2, 5}}
	pairsB := [][2]int{{1, 4}, {1, 5}, {2, 3}}

	sa := mustSketch(t, d)
	sb := mustSketch(t, d)
	rowsA := []refRow{}
	rowsB := []refRow{}
	for _, p := range pairsA {
		rowsA = addRef(rowsA, sa, ClosedInterval(p[0], p[1]-1))
	}
	for _, p := range pairsB {
		rowsB = addRef(rowsB, sb, ClosedInterval(p[0], p[1]-1))
	}

	// Confirm marginal distributions match.
	if !eqMarg(margLo(sa), margLo(sb)) || !eqMarg(margHi(sa), margHi(sb)) {
		t.Fatalf("marginals differ: lo %v/%v hi %v/%v", margLo(sa), margLo(sb), margHi(sa), margHi(sb))
	}

	// Query [2,3): only B has a row [2,3) contained in it.
	qA, err := sa.QueryInterval(2, 3)
	if err != nil {
		t.Fatal(err)
	}
	qB, err := sb.QueryInterval(2, 3)
	if err != nil {
		t.Fatal(err)
	}
	if qA.Contained.Known != 0 {
		t.Errorf("A contained = %+v, want 0", qA.Contained)
	}
	if qB.Contained.Known != 1 {
		t.Errorf("B contained = %+v, want 1", qB.Contained)
	}
	if got := refQuery(rowsA, 2, 3); got != qA {
		t.Errorf("A query = %+v, ref %+v", qA, got)
	}
	if got := refQuery(rowsB, 2, 3); got != qB {
		t.Errorf("B query = %+v, ref %+v", qB, got)
	}
}

func margLo(s *Sketch) []int64 {
	m := make([]int64, s.domain+1)
	for lo := 0; lo <= s.domain; lo++ {
		for hi := 0; hi <= s.domain; hi++ {
			m[lo] += s.cells[lo*s.width+hi]
		}
	}
	return m
}

func margHi(s *Sketch) []int64 {
	m := make([]int64, s.domain+1)
	for lo := 0; lo <= s.domain; lo++ {
		for hi := 0; hi <= s.domain; hi++ {
			m[hi] += s.cells[lo*s.width+hi]
		}
	}
	return m
}

func eqMarg(a, b []int64) bool {
	if len(a) != len(b) {
		return false
	}
	for i := range a {
		if a[i] != b[i] {
			return false
		}
	}
	return true
}

func TestQueryErrors(t *testing.T) {
	s := mustSketch(t, 5)
	if _, err := s.Query(NullRow()); !errors.Is(err, ErrNullQuery) {
		t.Errorf("null query err = %v", err)
	}
	if _, err := s.Query(EmptyRow()); !errors.Is(err, ErrEmptyQuery) {
		t.Errorf("empty query err = %v", err)
	}
	if _, err := s.QueryInterval(3, 3); !errors.Is(err, ErrOutOfDomain) {
		t.Errorf("empty interval err = %v", err)
	}
	if _, err := s.QueryInterval(-1, 3); !errors.Is(err, ErrOutOfDomain) {
		t.Errorf("negative err = %v", err)
	}
	if _, err := s.QueryInterval(0, 6); !errors.Is(err, ErrOutOfDomain) {
		t.Errorf("too high err = %v", err)
	}
}

func TestAddIntervalValidation(t *testing.T) {
	s := mustSketch(t, 4)
	for _, iv := range [][2]int{{-1, 2}, {3, 5}, {2, 2}, {2, 1}} {
		if err := s.AddInterval(iv[0], iv[1]); !errors.Is(err, ErrOutOfDomain) {
			t.Errorf("AddInterval(%d,%d) err = %v", iv[0], iv[1], err)
		}
	}
	if err := s.AddInterval(0, 4); err != nil {
		t.Errorf("AddInterval(0,4) err = %v", err)
	}
	if c := s.Counts(); c.Intervals != 1 {
		t.Errorf("Counts = %+v", c)
	}
}

func TestMergeAndRetract(t *testing.T) {
	d := 6
	whole := mustSketch(t, d)
	shardA := mustSketch(t, d)
	shardB := mustSketch(t, d)

	rowsA := []refRow{}
	rowsB := []refRow{}
	rowsA = addRef(rowsA, shardA, NullRow())
	rowsA = addRef(rowsA, shardA, ClosedInterval(1, 4))
	rowsB = addRef(rowsB, shardB, EmptyRow())
	rowsB = addRef(rowsB, shardB, PointRow(3))
	rowsB = addRef(rowsB, shardB, OpenInterval(0, 5))

	if err := whole.Merge(shardA); err != nil {
		t.Fatal(err)
	}
	if err := whole.Merge(shardB); err != nil {
		t.Fatal(err)
	}
	all := append(append([]refRow{}, rowsA...), rowsB...)
	for lo := 0; lo <= d; lo++ {
		for hi := lo + 1; hi <= d; hi++ {
			got, err := whole.QueryInterval(lo, hi)
			if err != nil {
				t.Fatal(err)
			}
			if want := refQuery(all, lo, hi); got != want {
				t.Fatalf("merged [%d,%d) = %+v, want %+v", lo, hi, got, want)
			}
		}
	}

	// Retract shardB, leaving only shardA's content.
	if err := whole.Retract(shardB); err != nil {
		t.Fatal(err)
	}

	// Rebuild the expected state in a fresh sketch.
	expect := mustSketch(t, d)
	_ = expect.Merge(shardA)
	for lo := 0; lo <= d; lo++ {
		for hi := lo + 1; hi <= d; hi++ {
			got, _ := whole.QueryInterval(lo, hi)
			want, _ := expect.QueryInterval(lo, hi)
			if got != want {
				t.Fatalf("after retract [%d,%d) = %+v, want %+v", lo, hi, got, want)
			}
		}
	}
	if whole.Counts() != expect.Counts() {
		t.Fatalf("after retract counts = %+v, want %+v", whole.Counts(), expect.Counts())
	}

	// Retracting again must fail and leave state unchanged.
	before := whole.Counts()
	if err := whole.Retract(shardB); !errors.Is(err, ErrUnderflow) {
		t.Fatalf("second retract err = %v, want ErrUnderflow", err)
	}
	if whole.Counts() != before {
		t.Fatalf("underflow retract mutated counts: %+v -> %+v", before, whole.Counts())
	}
}

func TestRetractRejectsNegativeEvenWhenTotalsAgree(t *testing.T) {
	// Totals agree, but a specific (lo,hi) bucket would go negative:
	// the check must be per-cell, not just aggregate.
	d := 6
	base := mustSketch(t, d)
	other := mustSketch(t, d)
	if err := base.AddInterval(1, 2); err != nil {
		t.Fatal(err)
	}
	if err := base.AddInterval(3, 4); err != nil {
		t.Fatal(err)
	}
	if err := other.AddInterval(1, 3); err != nil {
		t.Fatal(err)
	}
	if err := other.AddInterval(3, 4); err != nil {
		t.Fatal(err)
	}
	if base.Counts().Intervals != other.Counts().Intervals {
		t.Fatalf("test setup: intervals %d vs %d", base.Counts().Intervals, other.Counts().Intervals)
	}
	before := base.Counts()
	if err := base.Retract(other); !errors.Is(err, ErrUnderflow) {
		t.Fatalf("err = %v, want ErrUnderflow", err)
	}
	if base.Counts() != before {
		t.Fatalf("counts changed on failed retract")
	}
	if n, _ := base.PairCount(1, 2); n != 1 {
		t.Fatalf("bucket [1,2) changed: %d", n)
	}
}

func TestMergeDomainMismatch(t *testing.T) {
	a := mustSketch(t, 3)
	b := mustSketch(t, 4)
	if err := a.Merge(b); !errors.Is(err, ErrDomainMismatch) {
		t.Errorf("Merge err = %v", err)
	}
	if err := a.Retract(b); !errors.Is(err, ErrDomainMismatch) {
		t.Errorf("Retract err = %v", err)
	}
	if err := a.Merge(nil); !errors.Is(err, ErrNilSketch) {
		t.Errorf("Merge(nil) err = %v", err)
	}
}

func TestRetractEmptyShardNoop(t *testing.T) {
	a := mustSketch(t, 5)
	empty := mustSketch(t, 5)
	if err := a.Retract(empty); err != nil {
		t.Fatalf("retracting empty shard: %v", err)
	}
}

func randomRow(r *rand.Rand, d int) Row {
	switch r.Intn(10) {
	case 0:
		return NullRow()
	case 1:
		return EmptyRow()
	case 2:
		return PointRow(r.Intn(d + 1))
	}
	lo := r.Intn(3*d+1) - d
	hi := r.Intn(3*d+1) - d
	loB := Exclude(lo)
	if r.Intn(2) == 0 {
		loB = Include(lo)
	}
	hiB := Exclude(hi)
	if r.Intn(2) == 0 {
		hiB = Include(hi)
	}
	return Row{Low: loB, High: hiB}
}

func TestRandomizedAgainstBruteForce(t *testing.T) {
	r := rand.New(rand.NewSource(1))
	for iter := 0; iter < 200; iter++ {
		d := 1 + r.Intn(8)
		s := mustSketch(t, d)
		var rows []refRow
		for i := 0; i < 1+r.Intn(40); i++ {
			rows = addRef(rows, s, randomRow(r, d))
		}
		for lo := 0; lo <= d; lo++ {
			for hi := lo + 1; hi <= d; hi++ {
				got, err := s.QueryInterval(lo, hi)
				if err != nil {
					t.Fatalf("iter %d domain %d query [%d,%d): %v", iter, d, lo, hi, err)
				}
				if want := refQuery(rows, lo, hi); got != want {
					t.Fatalf("iter %d domain %d query [%d,%d): got %+v want %+v", iter, d, lo, hi, got, want)
				}
			}
		}
	}
}

// buildShard adds a batch of rows, returning the resulting sketch and reference rows.
func buildShard(t *testing.T, r *rand.Rand, d, n int) (*Sketch, []refRow) {
	t.Helper()
	s := mustSketch(t, d)
	var rows []refRow
	for i := 0; i < n; i++ {
		rows = addRef(rows, s, randomRow(r, d))
	}
	return s, rows
}

func TestRandomizedMergeRetract(t *testing.T) {
	r := rand.New(rand.NewSource(2))
	for iter := 0; iter < 100; iter++ {
		d := 1 + r.Intn(8)
		shards := 1 + r.Intn(3)
		whole := mustSketch(t, d)
		var refs []*Sketch
		var rowsByShard [][]refRow
		for k := 0; k < shards; k++ {
			sk, rws := buildShard(t, r, d, r.Intn(15))
			if err := whole.Merge(sk); err != nil {
				t.Fatal(err)
			}
			refs = append(refs, sk)
			rowsByShard = append(rowsByShard, rws)
		}
		for lo := 0; lo <= d; lo++ {
			for hi := lo + 1; hi <= d; hi++ {
				got, _ := whole.QueryInterval(lo, hi)
				var all []refRow
				for _, rws := range rowsByShard {
					all = append(all, rws...)
				}
				if want := refQuery(all, lo, hi); got != want {
					t.Fatalf("iter %d merged [%d,%d): %+v vs %+v", iter, lo, hi, got, want)
				}
			}
		}
		// Retract the last shard.
		last := shards - 1
		if err := whole.Retract(refs[last]); err != nil {
			t.Fatalf("iter %d retract: %v", iter, err)
		}
		expect := mustSketch(t, d)
		for k := 0; k < last; k++ {
			if err := expect.Merge(refs[k]); err != nil {
				t.Fatal(err)
			}
		}
		for lo := 0; lo <= d; lo++ {
			for hi := lo + 1; hi <= d; hi++ {
				got, _ := whole.QueryInterval(lo, hi)
				want, _ := expect.QueryInterval(lo, hi)
				if got != want {
					t.Fatalf("iter %d after retract [%d,%d): %+v vs %+v", iter, lo, hi, got, want)
				}
			}
		}
	}
}

func TestPrefixCacheInvalidated(t *testing.T) {
	d := 6
	s := mustSketch(t, d)
	if err := s.AddInterval(1, 4); err != nil {
		t.Fatal(err)
	}
	other := mustSketch(t, d)
	if err := other.AddInterval(2, 3); err != nil {
		t.Fatal(err)
	}
	if err := s.Merge(other); err != nil {
		t.Fatal(err)
	}
	// Populate the prefix cache, then retract to force a rebuild.
	if _, err := s.QueryInterval(2, 5); err != nil {
		t.Fatal(err)
	}
	if err := s.Retract(other); err != nil {
		t.Fatal(err)
	}
	got, err := s.QueryInterval(2, 3)
	if err != nil {
		t.Fatal(err)
	}
	// Only [1,4) remains: it intersects and contains [2,3), but is not contained.
	if got.Intersects.Known != 1 || got.Containing.Known != 1 || got.Contained.Known != 0 {
		t.Fatalf("stale prefix cache: %+v", got)
	}
	if n, err := s.PairCount(2, 3); err != nil || n != 0 {
		t.Fatalf("PairCount(2,3) = %d, %v; want 0", n, err)
	}
}
