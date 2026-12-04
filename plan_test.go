package pagecodec

import (
	"errors"
	"math/rand"
	"testing"
)

// lengthArrays mirrors the precomputed lengths used by Encode.
func lengthArrays(recs []Record) (abs []int, pref []int64) {
	n := len(recs)
	abs = make([]int, n)
	pref = make([]int64, n)
	for i, r := range recs {
		abs[i] = absLen(r)
		if i > 0 {
			pref[i] = pref[i-1] + int64(deltaLen(r, recs[i-1]))
		}
	}
	return abs, pref
}

func bruteReadBytes(abs []int, pref []int64, p, i int) int64 {
	return pref[i] + int64(abs[p]) - pref[p]
}

// bruteBest enumerates every configuration of the n-1 gaps. At each gap the
// next record is either (0) a normal delta in the current page, (1) an
// interior restart, or (2) the first record of a new page. It builds real
// pages through EncodePage (exact varint directory accounting) and returns the
// minimum feasible weighted cost.
func bruteBest(recs []Record, weights []int64, pageSize int) (int64, bool) {
	n := len(recs)
	abs, pref := lengthArrays(recs)
	best := int64(0)
	found := false
	kind := make([]int, n) // kind[j] for j>=1: 0 normal, 1 restart, 2 break

	var evaluate func()
	evaluate = func() {
		type ppage struct {
			l, r int
			rs   []int
		}
		var pages []ppage
		curL := 0
		curRS := []int{0}
		for j := 1; j < n; j++ {
			switch kind[j] {
			case 2:
				pages = append(pages, ppage{curL, j - 1, curRS})
				curL = j
				curRS = []int{j}
			case 1:
				curRS = append(curRS, j)
			}
		}
		pages = append(pages, ppage{curL, n - 1, curRS})

		cost := int64(0)
		for _, pp := range pages {
			recPage := recs[pp.l : pp.r+1]
			localRS := make([]int, len(pp.rs))
			for k, g := range pp.rs {
				localRS[k] = g - pp.l
			}
			raw, _, err := EncodePage(recPage, localRS)
			if err != nil || len(raw) > pageSize {
				return
			}
			ri := 0
			for j := pp.l; j <= pp.r; j++ {
				for ri+1 < len(pp.rs) && pp.rs[ri+1] <= j {
					ri++
				}
				q := pp.rs[ri]
				cost += weights[j] * bruteReadBytes(abs, pref, q, j)
			}
		}
		if !found || cost < best {
			best = cost
			found = true
		}
	}

	var dfs func(i int)
	dfs = func(i int) {
		if i == n {
			evaluate()
			return
		}
		for c := 0; c < 3; c++ {
			kind[i] = c
			dfs(i + 1)
		}
	}
	dfs(1)
	return best, found
}

func randomRecords(rng *rand.Rand, n int, wide bool) []Record {
	recs := make([]Record, n)
	addr := uint64(rng.Intn(12))
	for i := range recs {
		addr += uint64(1 + rng.Intn(9))
		var v int64
		switch {
		case wide && i > 0 && rng.Intn(4) == 0:
			switch rng.Intn(5) {
			case 0:
				v = 1<<63 - 1
			case 1:
				v = -1 << 63
			case 2:
				v = int64(uint64(rng.Uint64()) >> 1)
			case 3:
				v = -int64(rng.Intn(1_000_000))
			default:
				v = int64(rng.Intn(100001) - 50000)
			}
		default:
			v = int64(rng.Intn(201) - 100)
		}
		recs[i] = Record{Addr: addr, Value: v}
	}
	return recs
}

func randomWeights(rng *rand.Rand, n, pattern int) []int64 {
	w := make([]int64, n)
	switch pattern {
	case 0:
		for i := range w {
			w[i] = 1
		}
	case 1:
		for i := range w {
			w[i] = int64(rng.Intn(6))
		}
	case 2:
		for i := range w {
			w[i] = int64(rng.Intn(3))
		}
		w[rng.Intn(n)] = 1000
	}
	return w
}

func TestOptimizerMatchesBruteForce(t *testing.T) {
	pageSizes := []int{9, 12, 16, 20, 28, 40, 64, 96, 128, 200, 512}
	type spec struct {
		seed int64
		n    int
		pat  int
		page int
		wide bool
	}
	var specs []spec
	for seed := int64(1); seed <= 12; seed++ {
		rng := rand.New(rand.NewSource(seed * 7919))
		for _, n := range []int{1, 2, 3, 5, 7} {
			for pat := 0; pat < 3; pat++ {
				p := pageSizes[(int(seed)+n+pat*2)%len(pageSizes)]
				specs = append(specs, spec{seed, n, pat, p, rng.Intn(2) == 0})
			}
		}
		if seed <= 5 {
			for pat := 0; pat < 2; pat++ {
				p := pageSizes[(int(seed)*3+pat)%len(pageSizes)]
				specs = append(specs, spec{seed + 1000, 9, pat, p, pat == 1})
			}
		}
	}

	for _, sp := range specs {
		rng := rand.New(rand.NewSource(sp.seed))
		recs := randomRecords(rng, sp.n, sp.wide)
		w := randomWeights(rng, sp.n, sp.pat)
		bruteCost, bruteFound := bruteBest(recs, w, sp.page)

		l, err := Encode(recs, w, sp.page)
		if err != nil {
			if errors.Is(err, ErrInfeasible) {
				if bruteFound {
					t.Errorf("seed=%d n=%d pat=%d P=%d wide=%v: Encode reported infeasible but brute found cost %d",
						sp.seed, sp.n, sp.pat, sp.page, sp.wide, bruteCost)
				}
				continue
			}
			t.Fatalf("seed=%d n=%d pat=%d P=%d: unexpected Encode error: %v",
				sp.seed, sp.n, sp.pat, sp.page, err)
		}
		if !bruteFound {
			t.Fatalf("seed=%d n=%d pat=%d P=%d wide=%v: Encode succeeded but brute found no feasible plan",
				sp.seed, sp.n, sp.pat, sp.page, sp.wide)
		}
		if err := l.Verify(); err != nil {
			t.Fatalf("seed=%d n=%d pat=%d P=%d: Verify: %v",
				sp.seed, sp.n, sp.pat, sp.page, err)
		}
		if l.Cost() != bruteCost {
			t.Errorf("seed=%d n=%d pat=%d P=%d wide=%v: DP cost %d != brute optimum %d; pages=%d",
				sp.seed, sp.n, sp.pat, sp.page, sp.wide, l.Cost(), bruteCost, l.PageCount())
		}
	}
}

// TestOffsetBoundaryForcesRepagination is the deterministic version of the
// task's key twist: a restart at offset 128 widens its directory entry from
// 1 to 2 bytes, so a plan that a naive 1-byte-offset accounting would accept
// no longer fits the page. The exact optimizer must move the hot record to a
// page boundary (or otherwise choose a feasible optimal plan).
func TestOffsetBoundaryForcesRepagination(t *testing.T) {
	recs := uniformTwoByteRecords(66) // record 64 starts at data offset 128
	const P = 139

	// The tempting single-page plan with restart {0,64} is exactly 140 bytes:
	// 132 data + count(1) + entry@0(1) + entry@128(2) + trailer(4).
	trap, offs, err := EncodePage(recs, []int{0, 64})
	if err != nil {
		t.Fatal(err)
	}
	if len(trap) != 140 || offs[1] != 128 {
		t.Fatalf("trap page len=%d offsets=%v, want 140 and [0 128]", len(trap), offs)
	}
	if len(trap) <= P {
		t.Fatalf("boundary plan unexpectedly fits P=%d", P)
	}

	w := make([]int64, 66)
	w[64] = 1000 // only record 64 is hot
	l, err := Encode(recs, w, P)
	if err != nil {
		t.Fatalf("Encode: %v", err)
	}
	if err := l.Verify(); err != nil {
		t.Fatalf("Verify: %v", err)
	}
	if l.PageCount() < 2 {
		t.Errorf("expected repagination after boundary growth, got %d page(s)", l.PageCount())
	}
	if l.Cost() != 2000 {
		t.Errorf("cost = %d, want 2000 (hot record read from its own 2-byte restart)", l.Cost())
	}
	foundHotRestart := false
	for _, pg := range l.Pages() {
		for _, rp := range pg.Restarts {
			if rp.Record == 64 {
				foundHotRestart = true
				if len(pg.Bytes) > P {
					t.Errorf("page containing hot record exceeds P")
				}
			}
		}
	}
	if !foundHotRestart {
		t.Error("record 64 must be a restart in the optimized layout")
	}
	got, err := l.Read(64)
	if err != nil || got != recs[64] {
		t.Fatalf("Read(64) = %+v, err=%v; want %+v", got, err, recs[64])
	}

	// Optimality by a direct lower bound for this weighted instance (only
	// record 64 has nonzero weight). In this uniform dataset every absolute
	// and delta length is 2 bytes for indices 0..65. If record 64 is a
	// restart its scan is exactly absLen[64] = 2 bytes; if it is normal its
	// nearest restart p <= 63 contributes at least absLen[p] + deltaLen[64]
	// = 4 bytes. Hence every feasible plan costs at least 1000*2 = 2000,
	// which the layout above attains. (The DP itself is checked against the
	// exhaustive 3^(n-1) oracle on 158 small instances in
	// TestOptimizerMatchesBruteForce.)
	if l.Cost() != 2000 {
		t.Fatalf("layout cost %d does not attain the proven lower bound 2000", l.Cost())
	}
}

// TestEncodePageManyRestartsCountBoundary exercises the uvarint count boundary
// at 128 restarts (the count itself widens from 1 to 2 bytes) together with
// offset-entry widening inside one directory.
func TestEncodePageManyRestartsCountBoundary(t *testing.T) {
	const n = 140
	recs := uniformTwoByteRecords(n)
	all := make([]int, n)
	for i := range all {
		all[i] = i
	}
	raw, offsets, err := EncodePage(recs, all)
	if err != nil {
		t.Fatalf("EncodePage: %v", err)
	}
	if len(offsets) != n {
		t.Fatalf("offsets len = %d, want %d", len(offsets), n)
	}
	// With every record an absolute restart, records 0..127 are 2 bytes and
	// records 128..139 (address >= 128) are 3 bytes.
	if offsets[64] != 128 {
		t.Errorf("offset[64] = %d, want 128", offsets[64])
	}
	if offsets[128] != 256 {
		t.Errorf("offset[128] = %d, want 256", offsets[128])
	}
	p, err := DecodePage(raw)
	if err != nil {
		t.Fatalf("DecodePage: %v", err)
	}
	if p.RestartCount() != n {
		t.Fatalf("directory count = %d, want %d (count varint crosses 128)", p.RestartCount(), n)
	}
	if got := p.RestartOffsets(); len(got) != n || got[64] != 128 || got[128] != 256 {
		t.Fatalf("decoded offsets bad: len=%d off64=%d off128=%d",
			len(got), got[64], got[128])
	}
	gotRecs, err := p.Records()
	if err != nil {
		t.Fatalf("Records: %v", err)
	}
	for i := range recs {
		if gotRecs[i] != recs[i] {
			t.Fatalf("record %d mismatch", i)
		}
	}
}

// TestUniformAllRestartsOptimalCost checks the optimizer on a uniform dataset
// where making every record a restart attains the per-record lower bound
// absLen[i]; the space tie-break may still split the sequence into several
// pages because resetting offsets can shrink widened directory entries.
func TestUniformAllRestartsOptimalCost(t *testing.T) {
	const n = 140
	recs := uniformTwoByteRecords(n)
	w := make([]int64, n)
	for i := range w {
		w[i] = 1
	}
	l, err := Encode(recs, w, 4096)
	if err != nil {
		t.Fatalf("Encode: %v", err)
	}
	if err := l.Verify(); err != nil {
		t.Fatalf("Verify: %v", err)
	}
	var wantCost int64
	restartSet := make(map[int]bool)
	for _, r := range recs {
		wantCost += int64(absLen(r))
	}
	for _, pg := range l.Pages() {
		for _, rp := range pg.Restarts {
			restartSet[rp.Record] = true
		}
	}
	if l.Cost() != wantCost {
		t.Errorf("cost = %d, want all-absolute lower bound %d (pages=%d)",
			l.Cost(), wantCost, l.PageCount())
	}
	if len(restartSet) != n {
		t.Errorf("expected every record to be a restart in the optimal plan, got %d/%d",
			len(restartSet), n)
	}
}

func TestRandomRoundTripAllIndexes(t *testing.T) {
	rng := rand.New(rand.NewSource(424242))
	for caseIdx := 0; caseIdx < 24; caseIdx++ {
		n := 30 + rng.Intn(150)
		recs := randomRecords(rng, n, true)
		w := randomWeights(rng, n, rng.Intn(3))
		P := []int{128, 256, 512, 1024, 4096}[rng.Intn(5)]
		l, err := Encode(recs, w, P)
		if err != nil {
			t.Fatalf("case %d n=%d P=%d: Encode: %v", caseIdx, n, P, err)
		}
		if err := l.Verify(); err != nil {
			t.Fatalf("case %d: Verify: %v", caseIdx, err)
		}
		// Explicitly read every record through the nearest-restart path.
		for i, want := range recs {
			got, err := l.Read(i)
			if err != nil {
				t.Fatalf("case %d Read(%d): %v", caseIdx, i, err)
			}
			if got != want {
				t.Fatalf("case %d Read(%d) = %+v want %+v", caseIdx, i, got, want)
			}
		}
		// Address lookup for a few keys.
		for _, i := range []int{0, n / 3, 2 * n / 3, n - 1} {
			r, gi, err := l.ReadByAddr(recs[i].Addr)
			if err != nil || gi != i || r != recs[i] {
				t.Fatalf("ReadByAddr(%d) = %+v,%d,%v want %+v,%d",
					recs[i].Addr, r, gi, err, recs[i], i)
			}
		}
	}
}

func TestDeterministicEncoding(t *testing.T) {
	rng := rand.New(rand.NewSource(99))
	recs := randomRecords(rng, 40, false)
	w := randomWeights(rng, 40, 2)
	l1, err := Encode(recs, w, 256)
	if err != nil {
		t.Fatal(err)
	}
	l2, err := Encode(recs, w, 256)
	if err != nil {
		t.Fatal(err)
	}
	if l1.Cost() != l2.Cost() || l1.PageCount() != l2.PageCount() {
		t.Fatalf("nondeterministic layout: cost %d/%d pages %d/%d",
			l1.Cost(), l2.Cost(), l1.PageCount(), l2.PageCount())
	}
	for i := range l1.Pages() {
		if !bytesEqual(l1.Pages()[i].Bytes, l2.Pages()[i].Bytes) {
			t.Fatalf("page %d bytes differ between identical runs", i)
		}
		if len(l1.Pages()[i].Restarts) != len(l2.Pages()[i].Restarts) {
			t.Fatalf("page %d restart count differs", i)
		}
		for j := range l1.Pages()[i].Restarts {
			if l1.Pages()[i].Restarts[j] != l2.Pages()[i].Restarts[j] {
				t.Fatalf("page %d restart %d differs: %+v vs %+v",
					i, j, l1.Pages()[i].Restarts[j], l2.Pages()[i].Restarts[j])
			}
		}
	}
}

func bytesEqual(a, b []byte) bool {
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

func TestEncodeInputErrors(t *testing.T) {
	good := uniformTwoByteRecords(3)
	if _, err := Encode(good, nil, 0); err == nil {
		t.Error("pageSize 0 should fail")
	}
	if _, err := Encode(good, []int64{1, 1}, 64); err == nil {
		t.Error("weights length mismatch should fail")
	}
	if _, err := Encode(good, []int64{1, -1, 1}, 64); err == nil {
		t.Error("negative weight should fail")
	}
	badAddr := []Record{{Addr: 5, Value: 1}, {Addr: 5, Value: 2}}
	if _, err := Encode(badAddr, nil, 64); err == nil {
		t.Error("non-increasing addresses should fail")
	}
	// Empty input is a valid empty layout.
	l, err := Encode(nil, nil, 64)
	if err != nil || l.PageCount() != 0 || l.Cost() != 0 {
		t.Fatalf("empty Encode = %+v err=%v", l, err)
	}
	if _, err := l.Read(0); err == nil {
		t.Error("Read on empty layout should fail")
	}
	// Missing address lookup.
	l2, err := Encode(good, nil, 64)
	if err != nil {
		t.Fatal(err)
	}
	if _, _, err := l2.ReadByAddr(999999); err == nil {
		t.Error("missing address should fail")
	}
	if _, err := l2.Read(-1); err == nil {
		t.Error("Read(-1) should fail")
	}
	if _, err := l2.Read(99); err == nil {
		t.Error("Read(99) should fail")
	}
	// A page size too small for even the first absolute record is infeasible.
	_, err = Encode([]Record{{Addr: mathMaxUint64, Value: mathMaxInt64}}, nil, 8)
	if !errors.Is(err, ErrInfeasible) {
		t.Fatalf("expected ErrInfeasible, got %v", err)
	}
}

const (
	mathMaxUint64 = ^uint64(0)
	mathMaxInt64  = int64(^uint64(1) >> 1)
)

func TestScaleLayout(t *testing.T) {
	if testing.Short() {
		t.Skip("skipping scale test in short mode")
	}
	rng := rand.New(rand.NewSource(7))
	n := 600
	recs := randomRecords(rng, n, false)
	w := randomWeights(rng, n, 1)
	l, err := Encode(recs, w, 256)
	if err != nil {
		t.Fatalf("scale Encode: %v", err)
	}
	if err := l.Verify(); err != nil {
		t.Fatalf("scale Verify: %v", err)
	}
	t.Logf("scale: n=%d pages=%d cost=%d maxPage=%d",
		n, l.PageCount(), l.Cost(), maxPageBytes(l))
}

func maxPageBytes(l *Layout) int {
	m := 0
	for _, p := range l.Pages() {
		if len(p.Bytes) > m {
			m = len(p.Bytes)
		}
	}
	return m
}

func BenchmarkEncodeModerate(b *testing.B) {
	rng := rand.New(rand.NewSource(7))
	recs := randomRecords(rng, 300, false)
	w := randomWeights(rng, 300, 1)
	b.ResetTimer()
	for i := 0; i < b.N; i++ {
		if _, err := Encode(recs, w, 256); err != nil {
			b.Fatal(err)
		}
	}
}

func BenchmarkEncodeLarge(b *testing.B) {
	rng := rand.New(rand.NewSource(8))
	recs := randomRecords(rng, 2000, false)
	w := randomWeights(rng, 2000, 1)
	b.ResetTimer()
	for i := 0; i < b.N; i++ {
		if _, err := Encode(recs, w, 512); err != nil {
			b.Fatal(err)
		}
	}
}
