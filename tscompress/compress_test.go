package tscompress

import (
	"math"
	"testing"
)

// bruteOptimal computes the global minimum total bits with an independent
// reference implementation (plain recursion + memoization), used to verify
// the encoder's two-level DP on small instances.
func bruteOptimal(vals []uint64, K, F int) int {
	n := len(vals)
	xd := make([]xorInfo, n-1)
	for i := 1; i < n; i++ {
		xd[i-1] = describeXOR(vals[i] ^ vals[i-1])
	}

	var segCost func(s, e int) int
	segMemo := map[[2]int]int{}
	segCost = func(s, e int) int {
		key := [2]int{s, e}
		if v, ok := segMemo[key]; ok {
			return v
		}
		// States map window key -> min cost after processing up to j.
		cur := map[int]int{noWindow: 0}
		for j := s + 1; j <= e; j++ {
			d := xd[j-1]
			next := map[int]int{}
			for k, c := range cur {
				if d.sig == 0 {
					relax(next, k, c+headerEqual)
					continue
				}
				if k != noWindow {
					L, S := decodeWindowKey(k)
					if contains(L, S, d) {
						relax(next, k, c+headerTag+S)
					}
				}
				relax(next, windowKey(d.leading, d.sig), c+newWindowFixed+d.sig)
			}
			cur = next
		}
		best := inf
		for _, c := range cur {
			if c < best {
				best = c
			}
		}
		segMemo[key] = best
		return best
	}

	var dp func(i int) int
	dpMemo := map[int]int{}
	dp = func(i int) int {
		if i == 0 {
			return 0
		}
		if v, ok := dpMemo[i]; ok {
			return v
		}
		best := inf
		lo := i - 1 - K
		if lo < 0 {
			lo = 0
		}
		for s := lo; s <= i-1; s++ {
			if dp(s) == inf {
				continue
			}
			c := dp(s) + rawValueBits + F + segCost(s, i-1)
			if c < best {
				best = c
			}
		}
		dpMemo[i] = best
		return best
	}
	return dp(n)
}

func TestRoundTripAndRawBits(t *testing.T) {
	// Values chosen so that NaN payloads and both zero bit patterns are
	// exercised alongside ordinary integers.
	vals := []uint64{
		0,
		1 << 63,                          // negative zero bit pattern
		math.Float64bits(math.NaN()),     // canonical quiet NaN
		math.Float64bits(math.NaN()) | 1, // distinct NaN payload
		0x7ff8000000000000,
		0x7ff8000000000001,
		0x0000000000000001,
		0x8000000000000000,
		0xffffffffffffffff,
		42,
		42, // equal adjacent values
		43,
	}
	for _, K := range []int{0, 1, 2, 3, 5, 100} {
		for _, F := range []int{0, 1, 7, 16} {
			a, err := Encode(vals, Options{MaxReplay: K, IndexBits: F})
			if err != nil {
				t.Fatalf("Encode K=%d F=%d: %v", K, F, err)
			}
			got, err := DecodeAll(a)
			if err != nil {
				t.Fatalf("DecodeAll K=%d F=%d: %v", K, F, err)
			}
			if len(got) != len(vals) {
				t.Fatalf("K=%d F=%d length mismatch: got %d want %d", K, F, len(got), len(vals))
			}
			for i := range vals {
				if got[i] != vals[i] {
					t.Fatalf("K=%d F=%d raw-bit mismatch at %d: got %016x want %016x",
						K, F, i, got[i], vals[i])
				}
			}
		}
	}
}

func TestReadAt(t *testing.T) {
	vals := []uint64{10, 10, 11, 12, 255, 256, 1 << 62, 3, 3, 3, 7}
	for _, K := range []int{1, 2, 4} {
		a, err := Encode(vals, Options{MaxReplay: K, IndexBits: 4})
		if err != nil {
			t.Fatalf("Encode: %v", err)
		}
		for i, want := range vals {
			got, err := ReadAt(a, i)
			if err != nil {
				t.Fatalf("ReadAt(%d) K=%d: %v", i, K, err)
			}
			if got != want {
				t.Fatalf("ReadAt(%d) K=%d = %016x want %016x", i, K, got, want)
			}
		}
		if _, err := ReadAt(a, len(vals)); err != ErrOutOfRange {
			t.Fatalf("ReadAt out of range: got %v want ErrOutOfRange", err)
		}
		if _, err := ReadAt(a, -1); err != ErrOutOfRange {
			t.Fatalf("ReadAt(-1): got %v want ErrOutOfRange", err)
		}
	}
}

func TestReplayBoundAndIndex(t *testing.T) {
	// Deterministic pseudo-random values.
	rng := uint64(0x123456789abcdef0)
	next := func() uint64 {
		rng ^= rng << 13
		rng ^= rng >> 7
		rng ^= rng << 17
		return rng
	}
	const n = 60
	vals := make([]uint64, n)
	for i := range vals {
		vals[i] = next()
	}
	for _, K := range []int{0, 1, 5, 17} {
		for _, F := range []int{0, 3, 12} {
			a, err := Encode(vals, Options{MaxReplay: K, IndexBits: F})
			if err != nil {
				t.Fatalf("Encode: %v", err)
			}
			if len(a.index) == 0 {
				t.Fatal("expected at least one restart point")
			}
			// First sample must be a restart point at bit 0.
			if a.index[0].SampleNumber != 0 || a.index[0].BitOffset != 0 {
				t.Fatalf("bad first index entry: %+v", a.index[0])
			}
			for j, e := range a.index {
				// No sample may be more than K differences from a restart.
				if j+1 < len(a.index) {
					gap := a.index[j+1].SampleNumber - e.SampleNumber - 1
					if gap > K {
						t.Fatalf("K=%d segment gap %d exceeds bound", K, gap)
					}
				} else {
					gap := n - 1 - e.SampleNumber
					if gap > K {
						t.Fatalf("K=%d final gap %d exceeds bound", K, gap)
					}
				}
				// Restart entries are full raw values on 64-bit boundaries
				// relative to the start of their own segment.
				if j == 0 && e.BitOffset != 0 {
					t.Fatalf("first restart not at bit 0: %d", e.BitOffset)
				}
			}
			if a.IndexBits() != len(a.index)*F {
				t.Fatalf("index bits: got %d want %d", a.IndexBits(), len(a.index)*F)
			}
			if a.TotalBits() != a.DataBits()+a.IndexBits() {
				t.Fatal("TotalBits accounting mismatch")
			}
			// Every random read stays inside its K-bound segment.
			for i := range vals {
				got, err := ReadAt(a, i)
				if err != nil {
					t.Fatalf("ReadAt(%d): %v", i, err)
				}
				if got != vals[i] {
					t.Fatalf("ReadAt(%d) = %016x want %016x", i, got, vals[i])
				}
			}
		}
	}
}

func TestMatchesBruteForce(t *testing.T) {
	vals := []uint64{0, 0, 1, 1, 1 << 10, 3, 1 << 40, 7, 0}
	for n := 1; n <= len(vals); n++ {
		sub := vals[:n]
		for _, K := range []int{0, 1, 2, 5} {
			for _, F := range []int{0, 2, 9} {
				a, err := Encode(sub, Options{MaxReplay: K, IndexBits: F})
				if err != nil {
					t.Fatalf("Encode: %v", err)
				}
				want := bruteOptimal(sub, K, F)
				if a.TotalBits() != want {
					t.Fatalf("n=%d K=%d F=%d total bits %d, brute force %d",
						n, K, F, a.TotalBits(), want)
				}
			}
		}
	}
}

func TestMatchesBruteForceRandom(t *testing.T) {
	rng := uint64(0xdeadbeefcafe1234)
	next := func() uint64 {
		rng ^= rng << 7
		rng ^= rng >> 9
		return rng
	}
	for trial := 0; trial < 40; trial++ {
		n := 1 + int(rng%8)
		K := int(rng % 4)
		F := int(rng % 12)
		rng = rng*6364136223846793005 + 1442695040888963407
		vals := make([]uint64, n)
		for i := range vals {
			vals[i] = next()
		}
		a, err := Encode(vals, Options{MaxReplay: K, IndexBits: F})
		if err != nil {
			t.Fatalf("Encode: %v", err)
		}
		if want := bruteOptimal(vals, K, F); a.TotalBits() != want {
			t.Fatalf("trial %d vals=%x K=%d F=%d: total %d want %d",
				trial, vals, K, F, a.TotalBits(), want)
		}
		got, err := DecodeAll(a)
		if err != nil {
			t.Fatalf("DecodeAll trial %d: %v", trial, err)
		}
		for i := range vals {
			if got[i] != vals[i] {
				t.Fatalf("trial %d mismatch at %d", trial, i)
			}
		}
	}
}

// greedyCost mimics a shortsighted encoder that, for each non-zero XOR,
// picks the immediately cheaper legal choice, never accounting for the
// window it leaves behind.
func greedyCost(vals []uint64, K, F int) int {
	n := len(vals)
	xd := make([]xorInfo, n-1)
	for i := 1; i < n; i++ {
		xd[i-1] = describeXOR(vals[i] ^ vals[i-1])
	}
	total := 0
	for s := 0; s < n; {
		e := s + K
		if e > n-1 {
			e = n - 1
		}
		total += rawValueBits + F
		window := noWindow
		for j := s + 1; j <= e; j++ {
			d := xd[j-1]
			if d.sig == 0 {
				total += headerEqual
				continue
			}
			newCost := newWindowFixed + d.sig
			reuseCost := inf
			if window != noWindow {
				L, S := decodeWindowKey(window)
				if contains(L, S, d) {
					reuseCost = headerTag + S
				}
			}
			if reuseCost < newCost {
				total += reuseCost // window unchanged
			} else {
				total += newCost
				window = windowKey(d.leading, d.sig)
			}
		}
		s = e + 1
	}
	return total
}

func TestDPBeatsGreedyLargeWindow(t *testing.T) {
	// Case A: a wide window W0=(16,8) (bits 40..47) established by the
	// first XOR; the second XOR fits it and reuse (10 bits) is cheaper
	// immediately than a fresh narrow window (15 bits).
	x1 := uint64(0xFF) << 40
	x2 := uint64(1) << 44
	valsA := []uint64{0, x1, x1 ^ x2}
	a, err := Encode(valsA, Options{MaxReplay: 10, IndexBits: 0})
	if err != nil {
		t.Fatalf("Encode A: %v", err)
	}
	// new window for x1: 14 + 8 = 22; reuse W0 for x2: 2 + 8 = 10.
	if got, want := a.TotalBits(), 64+22+10; got != want {
		t.Fatalf("case A total bits %d want %d", got, want)
	}
	// The marker at bit 64+22 must be the "10" reuse header.
	r := &bitsReader{buf: a.data, pos: 86}
	tag0, _ := r.readBit()
	tag1, _ := r.readBit()
	if tag0 != 1 || tag1 != 0 {
		t.Fatalf("case A expected reuse marker 10, got %d%d", tag0, tag1)
	}
	got, err := DecodeAll(a)
	if err != nil {
		t.Fatalf("DecodeAll A: %v", err)
	}
	for i := range valsA {
		if got[i] != valsA[i] {
			t.Fatalf("case A mismatch at %d: %016x vs %016x", i, got[i], valsA[i])
		}
	}

	// Case B: reusing the wide window saves the header now but leaves the
	// wide window active, so the next difference is more expensive than
	// paying for a narrow window up front.
	//	x1 = 0xFF<<40 -> W0=(16,8), new cost 22
	//	x2 = 1<<44    -> fits W0: reuse 10 now, or fresh W2=(19,1) cost 15
	//	x3 = 1<<44    -> under W0 reuse costs 10 again; under W2 reuse 3
	// Greedy (reuse now): 22 + 10 + 10 = 42 difference bits.
	// Optimal (new narrow at x2): 22 + 15 + 3 = 40 difference bits.
	valsB := []uint64{0, x1, x1 ^ x2, x1}
	aB, err := Encode(valsB, Options{MaxReplay: 10, IndexBits: 0})
	if err != nil {
		t.Fatalf("Encode B: %v", err)
	}
	if want := bruteOptimal(valsB, 10, 0); aB.TotalBits() != want {
		t.Fatalf("case B total %d brute force %d", aB.TotalBits(), want)
	}
	if got, want := aB.TotalBits(), 64+40; got != want {
		t.Fatalf("case B total bits %d want %d", got, want)
	}
	gc := greedyCost(valsB, 10, 0)
	if gc != 64+42 {
		t.Fatalf("case B greedy cost %d want %d", gc, 64+42)
	}
	if gc <= aB.TotalBits() {
		t.Fatalf("case B greedy=%d dp=%d (expected DP strictly better)", gc, aB.TotalBits())
	}
	gotB, err := DecodeAll(aB)
	if err != nil {
		t.Fatalf("DecodeAll B: %v", err)
	}
	for i := range valsB {
		if gotB[i] != valsB[i] {
			t.Fatalf("case B mismatch at %d: %016x vs %016x", i, gotB[i], valsB[i])
		}
	}
}

func TestGoldenNewWindowBitLayout(t *testing.T) {
	// Single difference x = 1, new window: "11" + 111111 (lz=63) +
	// 000000 (sig-1=0) + meaningful bit 1. The byte boundaries land at
	// byte 8 = 11 111111 = 0xFF and byte 9 = 000000 10 = 0x02.
	vals := []uint64{0, 1}
	a, err := Encode(vals, Options{MaxReplay: 1, IndexBits: 0})
	if err != nil {
		t.Fatalf("Encode: %v", err)
	}
	want := []byte{0, 0, 0, 0, 0, 0, 0, 0, 0xFF, 0x02}
	if len(a.data) != len(want) {
		t.Fatalf("data length %d want %d", len(a.data), len(want))
	}
	for i := range want {
		if a.data[i] != want[i] {
			t.Fatalf("byte %d = %08b want %08b (full: % x vs % x)",
				i, a.data[i], want[i], a.data, want)
		}
	}
	if a.DataBits() != 79 {
		t.Fatalf("DataBits %d want 79", a.DataBits())
	}
}

func TestGoldenReuseBitLayout(t *testing.T) {
	// 1 -> 0: x=1, new window (63,1), 15 bits.
	// 0 -> 1: x=1 again, fits (63,1): "10" + the single meaningful bit.
	vals := []uint64{1, 0, 1}
	a, err := Encode(vals, Options{MaxReplay: 5, IndexBits: 0})
	if err != nil {
		t.Fatalf("Encode: %v", err)
	}
	// 64 + 15 + 3 = 82 bits -> 11 bytes, last byte with 2 trailing zero
	// bits. Brute force confirms this layout is optimal (a second new
	// window would cost 15 instead of 3).
	if want := bruteOptimal(vals, 5, 0); a.TotalBits() != want || want != 82 {
		t.Fatalf("total %d want 82 (brute %d)", a.TotalBits(), want)
	}
	// The "10" reuse marker starts at bit 79: restart(64) + new window(15).
	r := &bitsReader{buf: a.data, pos: 79}
	tag0, _ := r.readBit()
	tag1, _ := r.readBit()
	middle, err := r.readBits(1)
	if err != nil {
		t.Fatal(err)
	}
	if tag0 != 1 || tag1 != 0 || middle != 1 {
		t.Fatalf("reuse marker = %d%d middle=%d want 10 / 1", tag0, tag1, middle)
	}
	if r.bitPosition() != 82 {
		t.Fatalf("stream should end at bit 82, got %d", r.bitPosition())
	}
	got, err := DecodeAll(a)
	if err != nil {
		t.Fatalf("DecodeAll: %v", err)
	}
	for i := range vals {
		if got[i] != vals[i] {
			t.Fatalf("mismatch at %d", i)
		}
	}
}

func TestAllEqualValues(t *testing.T) {
	vals := make([]uint64, 20)
	for i := range vals {
		vals[i] = 0x0123456789abcdef
	}
	for _, K := range []int{3, 19, 100} {
		a, err := Encode(vals, Options{MaxReplay: K, IndexBits: 2})
		if err != nil {
			t.Fatalf("Encode: %v", err)
		}
		// With K large enough, one restart + 19 single 0-bits is best.
		effectiveK := K
		if effectiveK > len(vals)-1 {
			effectiveK = len(vals) - 1
		}
		segments := (len(vals) + effectiveK) / (effectiveK + 1)
		wantData := segments*rawValueBits + (len(vals)-segments)*headerEqual
		if a.DataBits() != wantData {
			t.Fatalf("K=%d DataBits %d want %d", K, a.DataBits(), wantData)
		}
		got, err := DecodeAll(a)
		if err != nil {
			t.Fatalf("DecodeAll: %v", err)
		}
		for i := range vals {
			if got[i] != vals[i] {
				t.Fatalf("mismatch at %d", i)
			}
		}
	}
}

func TestEmptyAndSingle(t *testing.T) {
	a, err := Encode(nil, Options{MaxReplay: 3, IndexBits: 4})
	if err != nil {
		t.Fatalf("Encode empty: %v", err)
	}
	if a.Count() != 0 || a.TotalBits() != 0 || len(a.Index()) != 0 {
		t.Fatalf("empty archive unexpected: %+v", a)
	}
	got, err := DecodeAll(a)
	if err != nil || len(got) != 0 {
		t.Fatalf("decode empty: %v %v", got, err)
	}
	if _, err := ReadAt(a, 0); err != ErrOutOfRange {
		t.Fatalf("ReadAt empty: %v", err)
	}

	one, err := Encode([]uint64{0xdeadbeef}, Options{MaxReplay: 0, IndexBits: 8})
	if err != nil {
		t.Fatalf("Encode single: %v", err)
	}
	if one.DataBits() != 64 || one.TotalBits() != 72 {
		t.Fatalf("single accounting: data=%d total=%d", one.DataBits(), one.TotalBits())
	}
	v, err := ReadAt(one, 0)
	if err != nil || v != 0xdeadbeef {
		t.Fatalf("ReadAt single: v=%x err=%v", v, err)
	}
}

func TestInvalidOptions(t *testing.T) {
	if _, err := Encode([]uint64{1}, Options{MaxReplay: -1, IndexBits: 0}); err != ErrInvalidOption {
		t.Fatalf("negative K: %v", err)
	}
	if _, err := Encode([]uint64{1}, Options{MaxReplay: 1, IndexBits: -1}); err != ErrInvalidOption {
		t.Fatalf("negative F: %v", err)
	}
	if _, err := Encode([]uint64{1}, Options{MaxReplay: 1, IndexBits: 65}); err != ErrInvalidOption {
		t.Fatalf("F > 64: %v", err)
	}
}

func TestTruncatedStream(t *testing.T) {
	vals := []uint64{1, 2, 3, 4, 5}
	a, err := Encode(vals, Options{MaxReplay: 2, IndexBits: 4})
	if err != nil {
		t.Fatalf("Encode: %v", err)
	}
	// Drop the final byte; decoding must surface an error, not panic.
	cut := a.data[:len(a.data)-1]
	bad := &Archive{
		data: cut, index: a.index, count: a.count,
		dataBits: a.dataBits, indexBits: a.indexBits,
		totalBits: a.totalBits, maxReplay: a.maxReplay,
	}
	if _, err := DecodeAll(bad); err == nil {
		t.Fatal("expected error decoding truncated stream")
	}
}

func TestLargeStressRoundTrip(t *testing.T) {
	rng := uint64(0x0123456789abcdef)
	next := func() uint64 {
		rng ^= rng << 13
		rng ^= rng >> 7
		rng ^= rng << 17
		return rng
	}
	const n = 200
	vals := make([]uint64, n)
	for i := range vals {
		vals[i] = next()
		if i > 0 && i%7 == 0 {
			vals[i] = vals[i-1] // force some equal adjacent values
		}
	}
	for _, K := range []int{0, 1, 7, 31, 64, 500} {
		for _, F := range []int{0, 5, 32} {
			a, err := Encode(vals, Options{MaxReplay: K, IndexBits: F})
			if err != nil {
				t.Fatalf("Encode K=%d F=%d: %v", K, F, err)
			}
			got, err := DecodeAll(a)
			if err != nil {
				t.Fatalf("DecodeAll K=%d F=%d: %v", K, F, err)
			}
			for i := range vals {
				if got[i] != vals[i] {
					t.Fatalf("K=%d F=%d mismatch at %d", K, F, i)
				}
			}
			for i := range vals {
				v, err := ReadAt(a, i)
				if err != nil || v != vals[i] {
					t.Fatalf("ReadAt(%d) K=%d F=%d: v=%x err=%v", i, K, F, v, err)
				}
			}
			// Segment length cap under every configuration.
			effK := K
			if effK > n-1 {
				effK = n - 1
			}
			for j := range a.Index() {
				nextStart := n
				if j+1 < len(a.Index()) {
					nextStart = a.Index()[j+1].SampleNumber
				}
				if gap := nextStart - a.Index()[j].SampleNumber - 1; gap > effK {
					t.Fatalf("K=%d gap %d exceeds bound", K, gap)
				}
			}
			if a.TotalBits() != a.DataBits()+len(a.Index())*F {
				t.Fatal("bit accounting mismatch")
			}
		}
	}
}

func TestNaNsAreOpaque(t *testing.T) {
	// Two values with the same float64 numeric value (NaN) but different
	// payloads must be treated as different bit patterns.
	n1 := math.Float64bits(math.NaN())
	n2 := n1 | 0x1234
	if n1 == n2 {
		t.Fatal("test setup error")
	}
	vals := []uint64{n1, n1, n2, n2, n1}
	a, err := Encode(vals, Options{MaxReplay: 4, IndexBits: 0})
	if err != nil {
		t.Fatalf("Encode: %v", err)
	}
	got, err := DecodeAll(a)
	if err != nil {
		t.Fatalf("DecodeAll: %v", err)
	}
	for i := range vals {
		if got[i] != vals[i] {
			t.Fatalf("NaN payload not preserved at %d: %016x vs %016x", i, got[i], vals[i])
		}
	}
}

func TestRestartPlacementAndIndexFee(t *testing.T) {
	// 12 values; with K=0 every sample is a restart point.
	vals := []uint64{5, 9, 5, 9, 5, 9, 5, 9, 5, 9, 5, 9}
	a0, err := Encode(vals, Options{MaxReplay: 0, IndexBits: 3})
	if err != nil {
		t.Fatalf("Encode K=0: %v", err)
	}
	if len(a0.Index()) != len(vals) {
		t.Fatalf("K=0: got %d restart points, want %d", len(a0.Index()), len(vals))
	}
	// Each segment is one raw value: data length is exactly n*64 bits.
	if a0.DataBits() != len(vals)*64 {
		t.Fatalf("K=0 DataBits %d want %d", a0.DataBits(), len(vals)*64)
	}
	// Every index offset points directly at a raw 64-bit value equal to the
	// corresponding sample, and offsets are strictly increasing.
	prevOff := -1
	for _, e := range a0.Index() {
		if e.BitOffset <= prevOff {
			t.Fatalf("index offsets not increasing: %+v", e)
		}
		prevOff = e.BitOffset
		r := &bitsReader{buf: a0.Data(), pos: e.BitOffset}
		raw, err := r.readBits(64)
		if err != nil {
			t.Fatalf("read raw at %d: %v", e.BitOffset, err)
		}
		if raw != vals[e.SampleNumber] {
			t.Fatalf("index entry %+v points at %016x, want %016x",
				e, raw, vals[e.SampleNumber])
		}
	}

	// A higher per-restart fee must never produce more restart points than
	// a lower fee (and total bits must stay optimal at each fee level).
	var prevRestarts = len(vals) + 1
	for _, F := range []int{0, 1, 4, 16, 64} {
		a, err := Encode(vals, Options{MaxReplay: 3, IndexBits: F})
		if err != nil {
			t.Fatalf("Encode F=%d: %v", F, err)
		}
		if len(a.Index()) > prevRestarts {
			t.Fatalf("F=%d restart count %d rose from %d as fee increased",
				F, len(a.Index()), prevRestarts)
		}
		prevRestarts = len(a.Index())
		if want := bruteOptimal(vals, 3, F); a.TotalBits() != want {
			t.Fatalf("F=%d total %d brute force %d", F, a.TotalBits(), want)
		}
		// Replay bound holds for every segment.
		for j := range a.Index() {
			next := len(vals)
			if j+1 < len(a.Index()) {
				next = a.Index()[j+1].SampleNumber
			}
			if gap := next - a.Index()[j].SampleNumber - 1; gap > 3 {
				t.Fatalf("F=%d gap %d exceeds K", F, gap)
			}
		}
	}
}
