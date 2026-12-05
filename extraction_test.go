package dicerng

import (
	"encoding/hex"
	"encoding/json"
	"fmt"
	"math/big"
	"math/rand"
	"strings"
	"testing"
)

// runSequence feeds rolls to a fresh extractor and returns the complete
// output together with the final recovery record.
func runSequence(t *testing.T, rolls []Roll) ([]byte, Record) {
	t.Helper()
	e := New()
	var out []byte
	for _, r := range rolls {
		b, err := e.Add(r)
		if err != nil {
			t.Fatalf("Add(%+v) unexpected error: %v", r, err)
		}
		out = append(out, b...)
	}
	return out, e.Snapshot()
}

// alternatingRolls builds the ceremony pattern: witnesses alternate d6 and
// d10 throws, each with a continuous sequence number.
func alternatingRolls(n int, startSides int, rng *rand.Rand) []Roll {
	rolls := make([]Roll, n)
	sides := startSides
	for i := range rolls {
		rolls[i] = Roll{Seq: i + 1, Sides: sides, Value: 1 + rng.Intn(sides)}
		if sides == 6 {
			sides = 10
		} else {
			sides = 6
		}
	}
	return rolls
}

// outcome identifies one end-to-end result of an exhaustive enumeration:
// the emitted bytes plus the residual interval state.
type outcome struct {
	out string
	x   int
	m   int
}

// TestExhaustiveUniformity enumerates every possible roll sequence and
// verifies the two uniformity properties that matter:
//
//  1. every reachable (output, residual) outcome has the same number of
//     input sequences leading to it, i.e. the whole induced distribution is
//     uniform on its outcomes;
//  2. conditionally on a byte existing at output position p, each of the
//     256 byte values appears equally often.
func TestExhaustiveUniformity(t *testing.T) {
	cases := []struct {
		name  string
		sides []int
	}{
		{"all d6, 4 rolls", []int{6, 6, 6, 6}},
		{"all d10, 4 rolls", []int{10, 10, 10, 10}},
		{"alternating d6/d10, 6 rolls", []int{6, 10, 6, 10, 6, 10}},
		{"alternating d10/d6, 6 rolls", []int{10, 6, 10, 6, 10, 6}},
	}

	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			counts := make(map[outcome]int)
			var freq [][256]int
			var posCount []int
			total := 1
			for _, s := range tc.sides {
				total *= s
			}

			var recurse func(depth int, e *Extractor, prefix []byte)
			recurse = func(depth int, e *Extractor, prefix []byte) {
				if depth == len(tc.sides) {
					x, m := e.Residual()
					if x < 0 || m < 1 || x >= m {
						t.Fatalf("residual invariant broken: x=%d m=%d", x, m)
					}
					counts[outcome{string(prefix), x, m}]++
					for p, b := range prefix {
						for len(freq) <= p {
							freq = append(freq, [256]int{})
							posCount = append(posCount, 0)
						}
						freq[p][b]++
						posCount[p]++
					}
					return
				}
				sides := tc.sides[depth]
				for v := 1; v <= sides; v++ {
					child := *e // Extractor holds only scalar fields
					b, err := child.Add(Roll{Seq: depth + 1, Sides: sides, Value: v})
					if err != nil {
						t.Fatalf("Add depth=%d v=%d: %v", depth, v, err)
					}
					recurse(depth+1, &child, append(append([]byte{}, prefix...), b...))
				}
			}
			recurse(0, New(), nil)

			if len(counts) == 0 {
				t.Fatal("no outcomes enumerated")
			}
			want := -1
			for _, c := range counts {
				if want == -1 {
					want = c
				} else if c != want {
					t.Fatalf("outcome multiplicities differ: got %d and %d", want, c)
				}
			}
			sum := 0
			for _, c := range counts {
				sum += c
			}
			if sum != total {
				t.Fatalf("enumerated %d sequences, want %d", sum, total)
			}

			for p := range freq {
				if posCount[p]%256 != 0 {
					t.Fatalf("position %d count %d not divisible by 256", p, posCount[p])
				}
				wantFreq := posCount[p] / 256
				for b := 0; b < 256; b++ {
					if freq[p][b] != wantFreq {
						t.Fatalf("position %d byte %d frequency %d, want %d", p, b, freq[p][b], wantFreq)
					}
				}
			}
		})
	}
}

// TestKnownAnswers pins hand-computed results of the range construction.
func TestKnownAnswers(t *testing.T) {
	// All faces show 1: the merged value stays 0. After three rolls
	// (d6,d10,d6) the range is 360 >= 256, value 0 sits in the prefix and
	// emits byte 0; the quotient collapses to range 1. The fourth d10 roll
	// (face 5, zero-based 4) then leaves residual 4 on range 10.
	rolls := []Roll{
		{Seq: 1, Sides: 6, Value: 1},
		{Seq: 2, Sides: 10, Value: 1},
		{Seq: 3, Sides: 6, Value: 1},
		{Seq: 4, Sides: 10, Value: 5},
	}
	out, rec := runSequence(t, rolls)
	if hex.EncodeToString(out) != "00" {
		t.Fatalf("output = %x, want 00", out)
	}
	if rec.ResidualValue != 4 || rec.ResidualRange != 10 {
		t.Fatalf("residual = (%d,%d), want (4,10)", rec.ResidualValue, rec.ResidualRange)
	}
	if rec.CommittedRolls != 4 || rec.OutputPosition != 1 {
		t.Fatalf("record = %+v", rec)
	}

	// Maximum faces: after d6=6,d10=10,d6=6 the merged value is 359 on
	// range 360, which falls in the 104-value tail (>= 256) and emits
	// nothing; residual becomes 103 on range 104. The d10=10 roll merges
	// to 1039 on range 1040 and again lands in the 16-value tail.
	rolls = []Roll{
		{Seq: 1, Sides: 6, Value: 6},
		{Seq: 2, Sides: 10, Value: 10},
		{Seq: 3, Sides: 6, Value: 6},
		{Seq: 4, Sides: 10, Value: 10},
	}
	out, rec = runSequence(t, rolls)
	if len(out) != 0 {
		t.Fatalf("output = %x, want empty", out)
	}
	if rec.ResidualValue != 15 || rec.ResidualRange != 16 {
		t.Fatalf("residual = (%d,%d), want (15,16)", rec.ResidualValue, rec.ResidualRange)
	}
}

// TestExtractBytesDirect exercises the prefix, tail and quotient-reuse
// branches, including multi-byte emission from one wide interval.
func TestExtractBytesDirect(t *testing.T) {
	// m = 65536 = 256*256: every value is in the prefix and the quotient
	// after the first byte still spans 256 values, so a second byte comes
	// out. The bytes are the little-endian base-256 digits of x.
	out, rx, rm := extractBytes(258, 65536)
	if len(out) != 2 || out[0] != 0x02 || out[1] != 0x01 || rx != 0 || rm != 1 {
		t.Fatalf("(258,65536) -> out=%v residual=(%d,%d)", out, rx, rm)
	}

	// m = 300: prefix [0,256), tail of 44 values.
	if out, rx, rm := extractBytes(100, 300); len(out) != 1 || out[0] != 100 || rx != 0 || rm != 1 {
		t.Fatalf("(100,300) -> out=%v residual=(%d,%d)", out, rx, rm)
	}
	if out, rx, rm := extractBytes(255, 300); len(out) != 1 || out[0] != 255 || rx != 0 || rm != 1 {
		t.Fatalf("(255,300) -> out=%v residual=(%d,%d)", out, rx, rm)
	}
	if out, rx, rm := extractBytes(256, 300); len(out) != 0 || rx != 0 || rm != 44 {
		t.Fatalf("(256,300) -> out=%v residual=(%d,%d)", out, rx, rm)
	}
	if out, rx, rm := extractBytes(299, 300); len(out) != 0 || rx != 43 || rm != 44 {
		t.Fatalf("(299,300) -> out=%v residual=(%d,%d)", out, rx, rm)
	}

	// Narrow intervals never emit.
	if out, rx, rm := extractBytes(255, 255); len(out) != 0 || rx != 255 || rm != 255 {
		t.Fatalf("(255,255) -> out=%v residual=(%d,%d)", out, rx, rm)
	}

	// Large interval exercising a tail followed by quotient continuation:
	// m = 1_000_000, q = 3906, threshold 999936, tail 64. Value in the
	// prefix with a quotient wide enough (3906 >= 256) to emit again.
	out, rx, rm = extractBytes(65792, 1_000_000) // 65792 = 257*256 + 0
	if len(out) != 2 || out[0] != 0 || out[1] != 1 {
		t.Fatalf("large prefix -> out=%v", out)
	}
	if rx != 1 || rm != 15 { // 65792/256 = 257; 257 -> byte 1, quotient 1
		t.Fatalf("large prefix residual = (%d,%d), want (1,15)", rx, rm)
	}
	if out, rx, rm = extractBytes(999999, 1_000_000); len(out) != 0 || rx != 63 || rm != 64 {
		t.Fatalf("large tail -> out=%v residual=(%d,%d), want (63,64)", out, rx, rm)
	}
}

// TestMerge checks the fold identity x' = x*s + v0 on the interval.
func TestMerge(t *testing.T) {
	if nx, nm := merge(0, 1, 6, 0); nx != 0 || nm != 6 {
		t.Fatalf("merge (0,1,d6,0) = (%d,%d)", nx, nm)
	}
	if nx, nm := merge(4, 10, 10, 9); nx != 49 || nm != 100 {
		t.Fatalf("merge (4,10,d10,9) = (%d,%d)", nx, nm)
	}
	if nx, nm := merge(103, 104, 10, 9); nx != 1039 || nm != 1040 {
		t.Fatalf("merge (103,104,d10,9) = (%d,%d)", nx, nm)
	}
}

// TestDuplicateRollNoExtraBytes verifies that re-confirming the same
// committed roll never produces additional bytes or changes the state.
func TestDuplicateRollNoExtraBytes(t *testing.T) {
	e := New()
	first, err := e.Add(Roll{Seq: 1, Sides: 6, Value: 3})
	if err != nil {
		t.Fatal(err)
	}
	before := e.Snapshot()

	again, err := e.Add(Roll{Seq: 1, Sides: 6, Value: 3})
	if err != nil {
		t.Fatalf("identical re-delivery should be acknowledged: %v", err)
	}
	if len(again) != 0 {
		t.Fatalf("duplicate produced %d extra bytes", len(again))
	}
	if e.Snapshot() != before {
		t.Fatalf("state changed on duplicate: %+v vs %+v", e.Snapshot(), before)
	}
	if len(first) != 0 { // m = 6 after one roll, no byte possible
		t.Fatalf("first roll emitted bytes unexpectedly: %x", first)
	}

	// Repeated duplicates stay idempotent.
	for i := 0; i < 5; i++ {
		if _, err := e.Add(Roll{Seq: 1, Sides: 6, Value: 3}); err != nil {
			t.Fatalf("duplicate %d failed: %v", i, err)
		}
	}
	if e.Snapshot() != before {
		t.Fatal("state changed after repeated duplicates")
	}
}

// TestConflictStopsBeforeCommit verifies that the same sequence number with
// different sides or value is rejected and leaves state at the pre-conflict
// point, after which processing can continue with the correct next roll.
func TestConflictStopsBeforeCommit(t *testing.T) {
	e := New()
	if _, err := e.Add(Roll{Seq: 1, Sides: 6, Value: 3}); err != nil {
		t.Fatal(err)
	}
	before := e.Snapshot()

	conflicts := []Roll{
		{Seq: 1, Sides: 6, Value: 4},  // different value
		{Seq: 1, Sides: 10, Value: 3}, // different sides
		{Seq: 1, Sides: 10, Value: 9}, // both different
	}
	for _, c := range conflicts {
		if _, err := e.Add(c); err != ErrRollConflict {
			t.Fatalf("roll %+v: error = %v, want ErrRollConflict", c, err)
		}
		if e.Snapshot() != before {
			t.Fatalf("state changed on conflict %+v: %+v vs %+v", c, e.Snapshot(), before)
		}
	}

	// The correct next roll still commits normally.
	if _, err := e.Add(Roll{Seq: 2, Sides: 10, Value: 7}); err != nil {
		t.Fatalf("roll after conflict: %v", err)
	}
	if e.CommittedRolls() != 2 {
		t.Fatalf("committed = %d, want 2", e.CommittedRolls())
	}
}

// TestStaleReplayAfterMultipleRolls verifies behavior once several rolls
// are committed: the last roll can be acknowledged idempotently, while any
// older sequence number is refused (identical content or not) without a
// state change.
func TestStaleReplayAfterMultipleRolls(t *testing.T) {
	e := New()
	rolls := []Roll{
		{Seq: 1, Sides: 6, Value: 2},
		{Seq: 2, Sides: 10, Value: 7},
		{Seq: 3, Sides: 6, Value: 5},
	}
	for _, r := range rolls {
		if _, err := e.Add(r); err != nil {
			t.Fatal(err)
		}
	}
	before := e.Snapshot()

	// Exact re-delivery of the last roll: idempotent.
	if _, err := e.Add(rolls[2]); err != nil {
		t.Fatalf("last roll re-delivery: %v", err)
	}
	if e.Snapshot() != before {
		t.Fatal("idempotent re-delivery changed state")
	}

	// Older sequence numbers are stale even when their content matches
	// what was originally committed, because the minimal record no longer
	// remembers their exact faces/value.
	if _, err := e.Add(rolls[0]); err != ErrSequenceGap {
		t.Fatalf("old identical roll: error = %v, want ErrSequenceGap", err)
	}
	if _, err := e.Add(Roll{Seq: 2, Sides: 10, Value: 8}); err != ErrSequenceGap {
		t.Fatalf("old conflicting roll: error = %v, want ErrSequenceGap", err)
	}
	if e.Snapshot() != before {
		t.Fatal("stale replay changed state")
	}

	// A same-number conflict on the last roll is still a conflict.
	if _, err := e.Add(Roll{Seq: 3, Sides: 6, Value: 6}); err != ErrRollConflict {
		t.Fatalf("last roll conflict: error = %v, want ErrRollConflict", err)
	}
	if e.Snapshot() != before {
		t.Fatal("conflict changed state")
	}

	// Processing continues with the correct next sequence number.
	if _, err := e.Add(Roll{Seq: 4, Sides: 10, Value: 3}); err != nil {
		t.Fatalf("roll after stale replays: %v", err)
	}
	if e.CommittedRolls() != 4 {
		t.Fatalf("committed = %d, want 4", e.CommittedRolls())
	}
}

// TestInvalidRollsAndGaps covers input validation and sequence ordering.
func TestInvalidRollsAndGaps(t *testing.T) {
	valid := []Roll{
		{Seq: 1, Sides: 6, Value: 1},
		{Seq: 2, Sides: 10, Value: 1},
	}
	invalid := []Roll{
		{Seq: 1, Sides: 20, Value: 1},  // unsupported die
		{Seq: 1, Sides: 6, Value: 0},   // face below range
		{Seq: 1, Sides: 6, Value: 7},   // face above range
		{Seq: 1, Sides: 10, Value: 11}, // face above range
		{Seq: 0, Sides: 6, Value: 1},   // non-positive sequence
		{Seq: -1, Sides: 6, Value: 1},
	}
	for _, bad := range invalid {
		e := New()
		if _, err := e.Add(bad); err != ErrInvalidRoll {
			t.Fatalf("roll %+v: error = %v, want ErrInvalidRoll", bad, err)
		}
		if e.CommittedRolls() != 0 {
			t.Fatalf("invalid roll %+v changed state", bad)
		}
	}

	e := New()
	if _, err := e.Add(valid[0]); err != nil {
		t.Fatal(err)
	}
	// Gap: sequence 3 without 2.
	if _, err := e.Add(Roll{Seq: 3, Sides: 6, Value: 1}); err != ErrSequenceGap {
		t.Fatalf("gap error = %v, want ErrSequenceGap", err)
	}
	// Re-delivering the last committed sequence with identical content is
	// the idempotent duplicate path.
	if _, err := e.Add(Roll{Seq: 1, Sides: 6, Value: 1}); err != nil {
		t.Fatalf("identical last roll re-delivery: %v", err)
	}
	// An older sequence number that is not the last committed one is stale.
	if _, err := e.Add(Roll{Seq: 1, Sides: 6, Value: 2}); err != ErrRollConflict {
		t.Fatalf("stale seq error = %v, want ErrRollConflict", err)
	}
	// Recovery resumes correctly.
	if _, err := e.Add(valid[1]); err != nil {
		t.Fatal(err)
	}
	if e.CommittedRolls() != 2 {
		t.Fatalf("committed = %d, want 2", e.CommittedRolls())
	}
}

// TestPowerLossRecoveryEquivalence simulates a crash after every single
// roll: restore from the recovery record and continue. Every restarted run
// must produce exactly the same full output and final residual as reading
// the whole segment in one pass.
func TestPowerLossRecoveryEquivalence(t *testing.T) {
	rng := rand.New(rand.NewSource(42))
	rolls := alternatingRolls(60, 6, rng)

	fullOut, fullRec := runSequence(t, rolls)

	for crashAfter := 0; crashAfter <= len(rolls); crashAfter++ {
		// Phase 1: rolls up to the crash point, then the device loses
		// everything except the recovery record.
		e1 := New()
		var early []byte
		for _, r := range rolls[:crashAfter] {
			b, err := e1.Add(r)
			if err != nil {
				t.Fatal(err)
			}
			early = append(early, b...)
		}
		rec := e1.Snapshot()

		// Phase 2: restore from the record and replay the remainder.
		e2, err := Restore(rec)
		if err != nil {
			t.Fatalf("restore at crash %d: %v", crashAfter, err)
		}
		var late []byte
		for _, r := range rolls[crashAfter:] {
			b, err := e2.Add(r)
			if err != nil {
				t.Fatalf("replay at crash %d, roll %+v: %v", crashAfter, r, err)
			}
			late = append(late, b...)
		}

		got := append(append([]byte{}, early...), late...)
		if hex.EncodeToString(got) != hex.EncodeToString(fullOut) {
			t.Fatalf("crash after %d rolls: output differs", crashAfter)
		}
		if e2.Snapshot() != fullRec {
			t.Fatalf("crash after %d rolls: final record %+v, want %+v",
				crashAfter, e2.Snapshot(), fullRec)
		}
	}
}

// TestRecoveryRecordRoundTrip checks record contents, JSON persistence and
// rejection of inconsistent records.
func TestRecoveryRecordRoundTrip(t *testing.T) {
	rng := rand.New(rand.NewSource(7))
	rolls := alternatingRolls(20, 10, rng)
	_, rec := runSequence(t, rolls)

	if rec.CommittedRolls != 20 || rec.OutputPosition < 0 {
		t.Fatalf("unexpected record %+v", rec)
	}
	if rec.ResidualRange < 1 || rec.ResidualValue < 0 || rec.ResidualValue >= rec.ResidualRange {
		t.Fatalf("residual invariant broken in record %+v", rec)
	}

	raw, err := json.Marshal(rec)
	if err != nil {
		t.Fatal(err)
	}
	var decoded Record
	if err := json.Unmarshal(raw, &decoded); err != nil {
		t.Fatal(err)
	}
	if decoded != rec {
		t.Fatalf("JSON round trip changed record: %+v vs %+v", decoded, rec)
	}
	e, err := Restore(decoded)
	if err != nil {
		t.Fatal(err)
	}
	if e.Snapshot() != rec {
		t.Fatalf("restored snapshot %+v, want %+v", e.Snapshot(), rec)
	}

	// The canonical empty record matches a fresh extractor; note the
	// residual interval always contains at least one point, so its range
	// is 1 rather than the zero value of an uninitialized struct.
	empty, err := Restore(Record{ResidualRange: 1})
	if err != nil {
		t.Fatal(err)
	}
	if empty.Snapshot() != New().Snapshot() {
		t.Fatal("empty record does not restore to New() state")
	}

	bad := []Record{
		{ResidualValue: 0, ResidualRange: 0}, // zero-value struct is not a valid record
		{CommittedRolls: -1, ResidualValue: 0, ResidualRange: 1},
		{OutputPosition: -1, ResidualValue: 0, ResidualRange: 1},
		{ResidualValue: 5, ResidualRange: 5},
		{ResidualValue: -1, ResidualRange: 2},
	}
	for _, b := range bad {
		if _, err := Restore(b); err != ErrInvalidRecord {
			t.Fatalf("record %+v: error = %v, want ErrInvalidRecord", b, err)
		}
	}
}

// referenceBigInt is an independent implementation of the same range
// construction using arbitrary-precision integers. It serves as an oracle
// cross-checking the int-based implementation on random sequences.
func referenceBigInt(t *testing.T, rolls []Roll) ([]byte, int, int) {
	t.Helper()
	x := big.NewInt(0)
	m := big.NewInt(1)
	var out []byte
	base := big.NewInt(256)
	for _, r := range rolls {
		if r.Sides != 6 && r.Sides != 10 {
			t.Fatalf("reference: bad sides %d", r.Sides)
		}
		x.Mul(x, big.NewInt(int64(r.Sides)))
		x.Add(x, big.NewInt(int64(r.Value-1)))
		m.Mul(m, big.NewInt(int64(r.Sides)))
		for m.Cmp(base) >= 0 {
			q := new(big.Int).Quo(m, base)
			threshold := new(big.Int).Mul(base, q)
			if x.Cmp(threshold) < 0 {
				rem := new(big.Int).Rem(x, base)
				out = append(out, byte(rem.Int64()))
				x.Quo(x, base)
				m.Set(q)
			} else {
				x.Sub(x, threshold)
				m.Sub(m, threshold)
			}
		}
	}
	return out, int(x.Int64()), int(m.Int64())
}

// TestAgainstBigIntOracle compares the implementation against the
// independent arbitrary-precision oracle on many random sequences,
// including non-alternating side orders (the math is side-agnostic).
func TestAgainstBigIntOracle(t *testing.T) {
	rng := rand.New(rand.NewSource(99))
	for trial := 0; trial < 200; trial++ {
		n := 1 + rng.Intn(40)
		rolls := make([]Roll, n)
		for i := range rolls {
			sides := 6
			if rng.Intn(2) == 0 {
				sides = 10
			}
			rolls[i] = Roll{Seq: i + 1, Sides: sides, Value: 1 + rng.Intn(sides)}
		}
		got, rec := runSequence(t, rolls)
		wantOut, wantX, wantM := referenceBigInt(t, rolls)
		if hex.EncodeToString(got) != hex.EncodeToString(wantOut) {
			t.Fatalf("trial %d: output %x != oracle %x", trial, got, wantOut)
		}
		if rec.ResidualValue != wantX || rec.ResidualRange != wantM {
			t.Fatalf("trial %d: residual (%d,%d) != oracle (%d,%d)",
				trial, rec.ResidualValue, rec.ResidualRange, wantX, wantM)
		}
	}
}

// TestChiSquareStatistical runs a large deterministic ceremony and checks
// the emitted byte stream with a chi-square goodness-of-fit test against
// the uniform distribution.
func TestChiSquareStatistical(t *testing.T) {
	rng := rand.New(rand.NewSource(20261206))
	rolls := alternatingRolls(20000, 6, rng)
	out, _ := runSequence(t, rolls)
	if len(out) < 6000 {
		t.Fatalf("only %d bytes emitted, expected several thousand", len(out))
	}
	var freq [256]int
	for _, b := range out {
		freq[b]++
	}
	expected := float64(len(out)) / 256.0
	chi2 := 0.0
	for _, c := range freq {
		d := float64(c) - expected
		chi2 += d * d / expected
	}
	// df = 255; ~5.5 standard deviations above the mean, a deliberately
	// loose bound that a uniform stream passes comfortably.
	const limit = 380.0
	if chi2 > limit {
		t.Fatalf("chi-square = %.2f exceeds %.2f (n=%d)", chi2, limit, len(out))
	}
	t.Logf("chi-square=%.2f over %d bytes (df=255, limit %.1f)", chi2, len(out), limit)
}

// TestNonAlternatingInput documents that the alternation of d6 and d10 is a
// ceremony convention: extraction only needs each roll to be uniform and
// independent, so arbitrary side orders are accepted.
func TestNonAlternatingInput(t *testing.T) {
	rolls := []Roll{
		{Seq: 1, Sides: 6, Value: 2},
		{Seq: 2, Sides: 6, Value: 5},
		{Seq: 3, Sides: 10, Value: 9},
		{Seq: 4, Sides: 10, Value: 1},
	}
	got, rec := runSequence(t, rolls)
	wantOut, wantX, wantM := referenceBigInt(t, rolls)
	if hex.EncodeToString(got) != hex.EncodeToString(wantOut) ||
		rec.ResidualValue != wantX || rec.ResidualRange != wantM {
		t.Fatalf("non-alternating mismatch: %+v vs oracle (%x,%d,%d)", rec, wantOut, wantX, wantM)
	}
}

// TestStringerlessOutcomeKey keeps the exhaustive key builder simple and
// guards against accidental key collisions.
func TestOutcomeKeyDistinct(t *testing.T) {
	keys := map[string]bool{}
	add := func(o outcome) {
		var b strings.Builder
		fmt.Fprintf(&b, "%s|%d|%d", o.out, o.x, o.m)
		keys[b.String()] = true
	}
	add(outcome{out: "\x00", x: 1, m: 2})
	add(outcome{out: "\x00", x: 1, m: 3})
	add(outcome{out: "\x01", x: 1, m: 2})
	if len(keys) != 3 {
		t.Fatalf("outcome keys collided: %v", keys)
	}
}
