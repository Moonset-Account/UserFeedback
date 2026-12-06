package blockdelta

import (
	"bytes"
	"math"
	"math/rand"
	"testing"
)

const testBlockSize = 4 // tiny blocks keep payloads easy to reason about

func fillBlock(v byte) []byte {
	return []byte{v, v, v, v}
}

func patternBlock(seed byte) []byte {
	return []byte{seed, seed + 1, seed + 2, seed + 3}
}

// modelVolume is an independent, deliberately simple block-level reference
// implementation used to verify the interval-based library end to end.
type modelVolume struct {
	blockSize uint64
	domainEnd uint64
	alloc     []bool
	zero      []bool // meaningful only when alloc[i]
	data      [][]byte
}

func newModel(blockSize, domainEnd uint64) *modelVolume {
	return &modelVolume{
		blockSize: blockSize,
		domainEnd: domainEnd,
		alloc:     make([]bool, domainEnd),
		zero:      make([]bool, domainEnd),
		data:      make([][]byte, domainEnd),
	}
}

func (m *modelVolume) writeBlock(addr uint64, b []byte) {
	cp := append([]byte(nil), b...)
	m.alloc[addr] = true
	if isAllZero(cp) {
		m.zero[addr] = true
		m.data[addr] = nil
		return
	}
	m.zero[addr] = false
	m.data[addr] = cp
}

func (m *modelVolume) apply(ops []StreamOp) {
	for _, op := range ops {
		for a := op.Start; a < op.End; a++ {
			switch op.Op {
			case OpRelease:
				m.alloc[a] = false
				m.zero[a] = false
				m.data[a] = nil
			case OpZero:
				m.alloc[a] = true
				m.zero[a] = true
				m.data[a] = nil
			case OpWrite:
				off := (a - op.Start) * m.blockSize
				m.writeBlock(a, op.Payload[off:off+m.blockSize])
			}
		}
	}
}

// applyDelta transforms the model with a synthesized segment list and
// returns the resulting model.
func (m *modelVolume) applyDelta(segs []Segment) *modelVolume {
	out := &modelVolume{
		blockSize: m.blockSize,
		domainEnd: m.domainEnd,
		alloc:     append([]bool(nil), m.alloc...),
		zero:      append([]bool(nil), m.zero...),
		data:      make([][]byte, len(m.data)),
	}
	for i := range m.data {
		if m.data[i] != nil {
			out.data[i] = append([]byte(nil), m.data[i]...)
		}
	}
	for _, s := range segs {
		for a := s.Start; a < s.End; a++ {
			switch s.Op {
			case OpRelease:
				out.alloc[a] = false
				out.zero[a] = false
				out.data[a] = nil
			case OpZero:
				out.alloc[a] = true
				out.zero[a] = true
				out.data[a] = nil
			case OpWrite:
				off := (a - s.Start) * m.blockSize
				out.writeBlock(a, s.Payload[off:off+m.blockSize])
			}
		}
	}
	return out
}

func modelsEqual(t *testing.T, got, want *modelVolume) {
	t.Helper()
	if got.domainEnd != want.domainEnd {
		t.Fatalf("domain mismatch %d != %d", got.domainEnd, want.domainEnd)
	}
	for a := uint64(0); a < want.domainEnd; a++ {
		if got.alloc[a] != want.alloc[a] {
			t.Fatalf("block %d allocation mismatch: got %v want %v", a, got.alloc[a], want.alloc[a])
		}
		if got.zero[a] != want.zero[a] {
			t.Fatalf("block %d zero flag mismatch: got %v want %v", a, got.zero[a], want.zero[a])
		}
		if !bytes.Equal(got.data[a], want.data[a]) {
			t.Fatalf("block %d data mismatch: got %v want %v", a, got.data[a], want.data[a])
		}
	}
}

// assertMinimal checks invariants any minimal output must satisfy:
// ascending addresses, full coverage of changed blocks only, no adjacent
// segments sharing an operation class, exact payload lengths.
func assertMinimal(t *testing.T, segs []Segment, blockSize uint64) {
	t.Helper()
	for i, s := range segs {
		if s.Start >= s.End {
			t.Fatalf("segment %d has empty interval", i)
		}
		if i > 0 {
			if segs[i-1].End > s.Start {
				t.Fatalf("segments out of order/overlap at %d", i)
			}
			if segs[i-1].End == s.Start && segs[i-1].Op == s.Op {
				t.Fatalf("adjacent mergeable segments at %d", i)
			}
		}
		switch s.Op {
		case OpWrite:
			if uint64(len(s.Payload)) != (s.End-s.Start)*blockSize {
				t.Fatalf("write payload length mismatch at %d", i)
			}
		case OpZero, OpRelease:
			if s.Payload != nil {
				t.Fatalf("non-write segment carries payload at %d", i)
			}
		default:
			t.Fatalf("unknown op %d", s.Op)
		}
	}
}

func ancestorFromModel(m *modelVolume) []AncestorBlock {
	var out []AncestorBlock
	for a := uint64(0); a < m.domainEnd; a++ {
		if !m.alloc[a] {
			continue
		}
		if m.zero[a] {
			out = append(out, AncestorBlock{Address: a})
			continue
		}
		out = append(out, AncestorBlock{Address: a, Data: append([]byte(nil), m.data[a]...)})
	}
	return out
}

// TestBasicStateMatrix walks every left-state/right-state combination.
func TestBasicStateMatrix(t *testing.T) {
	const domain = 12
	// Build ancestor with: 0 hole, 1 allocated-zero, 2..3 data (two values),
	// rest holes.
	anc := []AncestorBlock{
		{Address: 1},
		{Address: 2, Data: fillBlock(0x10)},
		{Address: 3, Data: fillBlock(0x20)},
	}
	base, err := NewVolume(testBlockSize, domain, anc)
	if err != nil {
		t.Fatalf("NewVolume: %v", err)
	}

	mBase := newModel(testBlockSize, domain)
	mBase.alloc[1] = true
	mBase.zero[1] = true
	mBase.writeBlock(2, fillBlock(0x10))
	mBase.writeBlock(3, fillBlock(0x20))

	// Each stream independently targets every block with one of the three
	// operations, exercising all state transitions from every starting state.
	leftOps := []StreamOp{
		{Op: OpWrite, Start: 0, End: 1, Payload: fillBlock(0x31)}, // hole -> data
		{Op: OpZero, Start: 2, End: 3},                            // data -> zero
		{Op: OpRelease, Start: 3, End: 4},                         // data -> hole
		{Op: OpRelease, Start: 1, End: 2},                         // zero -> hole
	}
	rightOps := []StreamOp{
		{Op: OpZero, Start: 0, End: 1},                            // hole -> zero
		{Op: OpWrite, Start: 1, End: 2, Payload: fillBlock(0x41)}, // hole -> data
		{Op: OpRelease, Start: 2, End: 3},                         // zero -> hole
		{Op: OpWrite, Start: 3, End: 4, Payload: fillBlock(0x42)}, // hole -> data
	}

	left := base.Clone()
	right := base.Clone()
	if err := left.Apply(leftOps); err != nil {
		t.Fatalf("left apply: %v", err)
	}
	if err := right.Apply(rightOps); err != nil {
		t.Fatalf("right apply: %v", err)
	}
	segs, err := Synthesize(left, right, nil)
	if err != nil {
		t.Fatalf("Synthesize: %v", err)
	}
	assertMinimal(t, segs, testBlockSize)

	mLeft := newModel(testBlockSize, domain)
	for a := uint64(0); a < domain; a++ {
		mLeft.alloc[a] = mBase.alloc[a]
		mLeft.zero[a] = mBase.zero[a]
		mLeft.data[a] = append([]byte(nil), mBase.data[a]...)
	}
	mLeft.apply(leftOps)
	mRight := newModel(testBlockSize, domain)
	for a := uint64(0); a < domain; a++ {
		mRight.alloc[a] = mBase.alloc[a]
		mRight.zero[a] = mBase.zero[a]
		mRight.data[a] = append([]byte(nil), mBase.data[a]...)
	}
	mRight.apply(rightOps)

	got := mLeft.applyDelta(segs)
	modelsEqual(t, got, mRight)

	// Spot-check expected classes block by block.
	wantClass := map[uint64]uint8{
		0: OpZero,    // left data -> right allocated zero (reads equal, state differs)
		1: OpWrite,   // left hole -> right data 41
		2: OpRelease, // left zero -> right hole
		3: OpWrite,   // left hole -> right data 42
	}
	covered := map[uint64]bool{}
	for _, s := range segs {
		for a := s.Start; a < s.End; a++ {
			if wantClass[a] != s.Op {
				t.Fatalf("block %d class = %d, want %d", a, s.Op, wantClass[a])
			}
			covered[a] = true
		}
	}
	if len(covered) != len(wantClass) {
		t.Fatalf("covered %v want %v", covered, wantClass)
	}
}

// TestZeroVsHoleAllocation verifies explicit-zero and hole read identically
// but produce different operations because allocation state is part of the
// target.
func TestZeroVsHoleAllocation(t *testing.T) {
	const domain = 4
	base, err := NewVolume(testBlockSize, domain, nil)
	if err != nil {
		t.Fatal(err)
	}
	left := base.Clone()
	right := base.Clone()
	if err := left.Apply([]StreamOp{{Op: OpWrite, Start: 0, End: 2, Payload: bytes.Repeat([]byte{0xAB}, 8)}}); err != nil {
		t.Fatal(err)
	}
	// Same read content (zeros) but opposite allocation states.
	if err := left.Apply([]StreamOp{
		{Op: OpZero, Start: 0, End: 1},
		{Op: OpRelease, Start: 1, End: 2},
	}); err != nil {
		t.Fatal(err)
	}
	if err := right.Apply([]StreamOp{
		{Op: OpRelease, Start: 0, End: 1},
		{Op: OpZero, Start: 1, End: 2},
	}); err != nil {
		t.Fatal(err)
	}
	segs, err := Synthesize(left, right, nil)
	if err != nil {
		t.Fatal(err)
	}
	assertMinimal(t, segs, testBlockSize)
	if len(segs) != 2 {
		t.Fatalf("got %d segments, want 2: %+v", len(segs), segs)
	}
	if segs[0].Start != 0 || segs[0].Op != OpRelease {
		t.Fatalf("segment 0 = %+v, want release at 0", segs[0])
	}
	if segs[1].Start != 1 || segs[1].Op != OpZero {
		t.Fatalf("segment 1 = %+v, want zero at 1", segs[1])
	}
}

// TestExplicitZeroWriteNormalizes checks a zero-filled write behaves as an
// allocated zero block, not as data.
func TestExplicitZeroWriteNormalizes(t *testing.T) {
	const domain = 2
	base, _ := NewVolume(testBlockSize, domain, nil)
	left := base.Clone()
	right := base.Clone()
	if err := left.Apply([]StreamOp{{Op: OpZero, Start: 0, End: 2}}); err != nil {
		t.Fatal(err)
	}
	if err := right.Apply([]StreamOp{{Op: OpWrite, Start: 0, End: 2, Payload: make([]byte, 8)}}); err != nil {
		t.Fatal(err)
	}
	segs, err := Synthesize(left, right, nil)
	if err != nil {
		t.Fatal(err)
	}
	if len(segs) != 0 {
		t.Fatalf("allocated-zero states must compare equal, got %+v", segs)
	}
}

// TestSameDataNoOp ensures identical payloads on both sides need no segment.
func TestSameDataNoOp(t *testing.T) {
	const domain = 3
	pay := bytes.Repeat([]byte{1, 2, 3, 4}, 3)
	base, _ := NewVolume(testBlockSize, domain, []AncestorBlock{
		{Address: 0, Data: patternBlock(1)},
		{Address: 1, Data: patternBlock(1)},
		{Address: 2, Data: patternBlock(1)},
	})
	left := base.Clone()
	right := base.Clone()
	if err := left.Apply([]StreamOp{{Op: OpWrite, Start: 0, End: 3, Payload: pay}}); err != nil {
		t.Fatal(err)
	}
	if err := right.Apply([]StreamOp{{Op: OpWrite, Start: 0, End: 3, Payload: pay}}); err != nil {
		t.Fatal(err)
	}
	segs, err := Synthesize(left, right, nil)
	if err != nil {
		t.Fatal(err)
	}
	if len(segs) != 0 {
		t.Fatalf("identical branches must yield no ops, got %+v", segs)
	}
}

// TestMergeRules checks same-class neighbors join while different classes or
// no-op gaps keep segments apart, including exact payload bytes.
func TestMergeRules(t *testing.T) {
	const domain = 8
	base, _ := NewVolume(testBlockSize, domain, nil)
	// Left: every block allocated data so every target transition is real.
	left := base.Clone()
	leftPay := bytes.Repeat([]byte{0x5A}, int(domain*testBlockSize))
	if err := left.Apply([]StreamOp{{Op: OpWrite, Start: 0, End: domain, Payload: leftPay}}); err != nil {
		t.Fatal(err)
	}
	right := base.Clone()
	if err := right.Apply([]StreamOp{
		// 0..1 release (mergeable run)
		{Op: OpRelease, Start: 0, End: 2},
		// 2 zero -> breaks run
		{Op: OpZero, Start: 2, End: 3},
		// 3..4 write (two different payload blocks, same class, must merge)
		{Op: OpWrite, Start: 3, End: 4, Payload: fillBlock(0x70)},
		{Op: OpWrite, Start: 4, End: 5, Payload: fillBlock(0x71)},
		// 5 unchanged hole-vs... left is data here; make right data identical
		// to left so block 5 is a no-op gap.
		{Op: OpWrite, Start: 5, End: 6, Payload: fillBlock(0x5A)},
		// 6..7 another release run, separated by the gap at 5
		{Op: OpRelease, Start: 6, End: 8},
	}); err != nil {
		t.Fatal(err)
	}
	segs, err := Synthesize(left, right, nil)
	if err != nil {
		t.Fatal(err)
	}
	assertMinimal(t, segs, testBlockSize)
	want := []Segment{
		{Start: 0, End: 2, Op: OpRelease},
		{Start: 2, End: 3, Op: OpZero},
		{Start: 3, End: 5, Op: OpWrite},
		{Start: 6, End: 8, Op: OpRelease},
	}
	if len(segs) != len(want) {
		t.Fatalf("got %+v want %+v", segs, want)
	}
	for i := range want {
		if segs[i].Start != want[i].Start || segs[i].End != want[i].End || segs[i].Op != want[i].Op {
			t.Fatalf("segment %d got %+v want %+v", i, segs[i], want[i])
		}
	}
	// Verify merged write payload byte by byte.
	wantPay := append(fillBlock(0x70), fillBlock(0x71)...)
	if !bytes.Equal(segs[2].Payload, wantPay) {
		t.Fatalf("merged payload = %v want %v", segs[2].Payload, wantPay)
	}

	// End-to-end against the reference model.
	mLeft := newModel(testBlockSize, domain)
	mLeft.apply([]StreamOp{{Op: OpWrite, Start: 0, End: domain, Payload: leftPay}})
	mRight := newModel(testBlockSize, domain)
	mRight.apply([]StreamOp{
		{Op: OpRelease, Start: 0, End: 2},
		{Op: OpZero, Start: 2, End: 3},
		{Op: OpWrite, Start: 3, End: 4, Payload: fillBlock(0x70)},
		{Op: OpWrite, Start: 4, End: 5, Payload: fillBlock(0x71)},
		{Op: OpWrite, Start: 5, End: 6, Payload: fillBlock(0x5A)},
		{Op: OpRelease, Start: 6, End: 8},
	})
	modelsEqual(t, mLeft.applyDelta(segs), mRight)
}

// TestRepeatedNarrowOverwrite hammers one narrow region with overlapping
// ordered operations; only the final state may matter for the diff.
func TestRepeatedNarrowOverwrite(t *testing.T) {
	const domain = 6
	base, _ := NewVolume(testBlockSize, domain, nil)
	left := base.Clone()
	right := base.Clone()

	leftOps := []StreamOp{
		{Op: OpWrite, Start: 2, End: 4, Payload: bytes.Repeat([]byte{1}, 8)},
		{Op: OpWrite, Start: 2, End: 3, Payload: fillBlock(2)},
		{Op: OpZero, Start: 2, End: 4},
		{Op: OpWrite, Start: 3, End: 4, Payload: fillBlock(3)},
		{Op: OpRelease, Start: 2, End: 3},
	}
	rightOps := []StreamOp{
		{Op: OpRelease, Start: 2, End: 4},
		{Op: OpWrite, Start: 2, End: 4, Payload: bytes.Repeat([]byte{9}, 8)},
		{Op: OpWrite, Start: 2, End: 3, Payload: fillBlock(8)},
		{Op: OpZero, Start: 3, End: 4},
	}
	if err := left.Apply(leftOps); err != nil {
		t.Fatal(err)
	}
	if err := right.Apply(rightOps); err != nil {
		t.Fatal(err)
	}
	segs, err := Synthesize(left, right, nil)
	if err != nil {
		t.Fatal(err)
	}
	assertMinimal(t, segs, testBlockSize)

	mLeft := newModel(testBlockSize, domain)
	mLeft.apply(leftOps)
	mRight := newModel(testBlockSize, domain)
	mRight.apply(rightOps)
	modelsEqual(t, mLeft.applyDelta(segs), mRight)

	// Explicit expectation: block 2 left hole -> right data 8 (write);
	// block 3 left data 3 -> right zero (zero).
	want := []Segment{
		{Start: 2, End: 3, Op: OpWrite},
		{Start: 3, End: 4, Op: OpZero},
	}
	if len(segs) != len(want) {
		t.Fatalf("got %+v want %+v", segs, want)
	}
	for i := range want {
		if segs[i].Start != want[i].Start || segs[i].End != want[i].End || segs[i].Op != want[i].Op {
			t.Fatalf("segment %d got %+v want %+v", i, segs[i], want[i])
		}
	}
	if !bytes.Equal(segs[0].Payload, fillBlock(8)) {
		t.Fatalf("payload = %v", segs[0].Payload)
	}
}

// TestHugeSparseDomain uses a 64-bit-wide domain with tiny touched islands
// far apart. The huge hole gap must remain a single implicit interval and no
// giant allocation may occur.
func TestHugeSparseDomain(t *testing.T) {
	const blockSize = uint64(4096)
	domain := uint64(math.MaxUint64) // [0, 2^64)
	hi := uint64(math.MaxUint64 - 4)
	anc := []AncestorBlock{
		{Address: 0, Data: bytes.Repeat([]byte{0xAA}, int(blockSize))},
		{Address: hi, Data: bytes.Repeat([]byte{0xBB}, int(blockSize))},
	}
	base, err := NewVolume(blockSize, domain, anc)
	if err != nil {
		t.Fatal(err)
	}
	if len(base.blocks.segs) > 8 {
		t.Fatalf("interval representation must stay tiny, got %d segments", len(base.blocks.segs))
	}
	left := base.Clone()
	right := base.Clone()
	if err := left.Apply([]StreamOp{
		{Op: OpZero, Start: 0, End: 1},
		{Op: OpRelease, Start: hi, End: hi + 1},
	}); err != nil {
		t.Fatal(err)
	}
	if err := right.Apply([]StreamOp{
		{Op: OpRelease, Start: 0, End: 1},
		{Op: OpZero, Start: hi, End: hi + 1},
	}); err != nil {
		t.Fatal(err)
	}
	segs, err := Synthesize(left, right, nil)
	if err != nil {
		t.Fatal(err)
	}
	assertMinimal(t, segs, blockSize)
	want := []Segment{
		{Start: 0, End: 1, Op: OpRelease},
		{Start: hi, End: hi + 1, Op: OpZero},
	}
	if len(segs) != 2 {
		t.Fatalf("got %+v want %+v", segs, want)
	}
	for i := range want {
		if segs[i].Start != want[i].Start || segs[i].End != want[i].End || segs[i].Op != want[i].Op || segs[i].Payload != nil {
			t.Fatalf("segment %d got %+v want %+v", i, segs[i], want[i])
		}
	}
	// No materialization proportional to the domain: payload stays empty for
	// these classes and segment count is constant.
	for _, s := range segs {
		if s.Payload != nil {
			t.Fatalf("unexpected payload in %+v", s)
		}
	}

	// Byte-offset helpers must use block addresses correctly at the high edge.
	wantOff := hi * blockSize
	if off := segs[1].StartOffset(blockSize); off != wantOff {
		t.Fatalf("high offset = %d want %d", off, wantOff)
	}
	if length := segs[1].LengthBytes(blockSize); length != blockSize {
		t.Fatalf("length = %d want %d", length, blockSize)
	}
}

// TestOppositeBranchOperations focuses on left/right branches performing
// inverse operations on the same blocks.
func TestOppositeBranchOperations(t *testing.T) {
	const domain = 6
	base, _ := NewVolume(testBlockSize, domain, []AncestorBlock{
		{Address: 0, Data: fillBlock(1)},
		{Address: 1},
		{Address: 2, Data: fillBlock(2)},
		{Address: 3, Data: fillBlock(3)},
	})
	left := base.Clone()
	right := base.Clone()
	// Left: data->hole, hole->data, data->zero, zero->release
	if err := left.Apply([]StreamOp{
		{Op: OpRelease, Start: 0, End: 1},
		{Op: OpWrite, Start: 1, End: 2, Payload: fillBlock(4)},
		{Op: OpZero, Start: 2, End: 3},
		{Op: OpRelease, Start: 3, End: 4},
	}); err != nil {
		t.Fatal(err)
	}
	// Right: exact inverses
	if err := right.Apply([]StreamOp{
		{Op: OpWrite, Start: 0, End: 1, Payload: fillBlock(1)}, // effectively same as ancestor data
		{Op: OpRelease, Start: 1, End: 2},
		{Op: OpWrite, Start: 2, End: 3, Payload: fillBlock(2)},
		{Op: OpZero, Start: 3, End: 4},
	}); err != nil {
		t.Fatal(err)
	}
	segs, err := Synthesize(left, right, nil)
	if err != nil {
		t.Fatal(err)
	}
	assertMinimal(t, segs, testBlockSize)
	// Block 0: left hole, right data -> write. Block 1: left data, right hole
	// -> release. Block 2: left zero, right data -> write. Block 3: left hole,
	// right zero -> zero.
	wantClass := []uint8{OpWrite, OpRelease, OpWrite, OpZero}
	if len(segs) != 4 {
		t.Fatalf("got %+v", segs)
	}
	for i, c := range wantClass {
		if segs[i].Start != uint64(i) || segs[i].End != uint64(i+1) || segs[i].Op != c {
			t.Fatalf("segment %d got %+v want class %d", i, segs[i], c)
		}
	}
	if !bytes.Equal(segs[0].Payload, fillBlock(1)) || !bytes.Equal(segs[2].Payload, fillBlock(2)) {
		t.Fatalf("payload mismatch: %+v", segs)
	}
}

// TestAnchorBlocks verifies anchors force physical allocation: a target hole
// becomes OpZero, while non-anchored holes stay OpRelease; anchors that need
// no change produce nothing.
func TestAnchorBlocks(t *testing.T) {
	const domain = 8
	base, _ := NewVolume(testBlockSize, domain, nil)
	left := base.Clone()
	right := base.Clone()
	// Left: all allocated data. Right: holes everywhere except 6..7 zero.
	if err := left.Apply([]StreamOp{
		{Op: OpWrite, Start: 0, End: domain, Payload: bytes.Repeat([]byte{0x33}, int(domain*testBlockSize))},
	}); err != nil {
		t.Fatal(err)
	}
	if err := right.Apply([]StreamOp{
		{Op: OpRelease, Start: 0, End: 6},
		{Op: OpZero, Start: 6, End: domain},
	}); err != nil {
		t.Fatal(err)
	}
	anchors := []uint64{1, 2, 5, 7}
	segs, err := Synthesize(left, right, anchors)
	if err != nil {
		t.Fatal(err)
	}
	assertMinimal(t, segs, testBlockSize)

	classOf := map[uint64]uint8{}
	for _, s := range segs {
		for a := s.Start; a < s.End; a++ {
			classOf[a] = s.Op
		}
	}
	for a := uint64(0); a < 6; a++ {
		want := OpRelease
		for _, an := range anchors {
			if an == a {
				want = OpZero
				break
			}
		}
		if classOf[a] != want {
			t.Fatalf("block %d class = %d want %d", a, classOf[a], want)
		}
	}
	// 6..7 are already zero on the right and differ from left data regardless
	// of anchor 7; both must be OpZero, merged into one run.
	if classOf[6] != OpZero || classOf[7] != OpZero {
		t.Fatalf("blocks 6..7 = %d %d", classOf[6], classOf[7])
	}

	// Apply to a model and assert anchor allocation.
	mLeft := newModel(testBlockSize, domain)
	mLeft.apply([]StreamOp{{Op: OpWrite, Start: 0, End: domain, Payload: bytes.Repeat([]byte{0x33}, int(domain*testBlockSize))}})
	got := mLeft.applyDelta(segs)
	for _, a := range anchors {
		if !got.alloc[a] {
			t.Fatalf("anchor %d lost allocation", a)
		}
	}
	if got.alloc[0] || got.alloc[3] || got.alloc[4] {
		t.Fatalf("non-anchored holes must stay unallocated: %+v", got.alloc)
	}
}

// TestAnchorNoChange: anchors on already-matching blocks emit nothing, but an
// anchor whose target is a hole forces an explicit zero write so the result
// stays physically allocated.
func TestAnchorNoChange(t *testing.T) {
	const domain = 3
	base, _ := NewVolume(testBlockSize, domain, []AncestorBlock{
		{Address: 0},
		{Address: 1, Data: fillBlock(5)},
	})
	left := base.Clone()
	right := base.Clone()
	segs, err := Synthesize(left, right, []uint64{0, 1, 2})
	if err != nil {
		t.Fatal(err)
	}
	// Blocks 0 (allocated zero) and 1 (data) already match: nothing for them.
	// Block 2 is a hole on both sides but an anchor, so one OpZero is forced.
	if len(segs) != 1 || segs[0].Start != 2 || segs[0].End != 3 || segs[0].Op != OpZero {
		t.Fatalf("got %+v, want a single forced OpZero on block 2", segs)
	}
}

// TestRandomDifferential is a deterministic differential test: random
// ancestor plus two random streams, checked against the block-level model
// and the minimality invariants.
func TestRandomDifferential(t *testing.T) {
	const domain = 40
	rng := rand.New(rand.NewSource(20261207))
	for iter := 0; iter < 200; iter++ {
		var anc []AncestorBlock
		for a := uint64(0); a < domain; a++ {
			switch rng.Intn(3) {
			case 0: // hole
			case 1:
				anc = append(anc, AncestorBlock{Address: a})
			case 2:
				b := make([]byte, testBlockSize)
				rng.Read(b)
				if isAllZero(b) {
					b[0] = 1
				}
				anc = append(anc, AncestorBlock{Address: a, Data: b})
			}
		}
		base, err := NewVolume(testBlockSize, domain, anc)
		if err != nil {
			t.Fatalf("iter %d: %v", iter, err)
		}
		mBase := newModel(testBlockSize, domain)
		for _, ab := range anc {
			if ab.Data == nil {
				mBase.alloc[ab.Address] = true
				mBase.zero[ab.Address] = true
			} else {
				mBase.writeBlock(ab.Address, ab.Data)
			}
		}

		mkStreams := func() []StreamOp {
			n := rng.Intn(12)
			ops := make([]StreamOp, n)
			for i := range ops {
				start := uint64(rng.Intn(domain))
				end := start + 1 + uint64(rng.Intn(int(domain-start)))
				op := []uint8{OpRelease, OpZero, OpWrite}[rng.Intn(3)]
				s := StreamOp{Op: op, Start: start, End: end}
				if op == OpWrite {
					s.Payload = make([]byte, (end-start)*testBlockSize)
					rng.Read(s.Payload)
				}
				ops[i] = s
			}
			return ops
		}
		leftOps, rightOps := mkStreams(), mkStreams()

		left, right := base.Clone(), base.Clone()
		if err := left.Apply(leftOps); err != nil {
			t.Fatalf("iter %d left: %v", iter, err)
		}
		if err := right.Apply(rightOps); err != nil {
			t.Fatalf("iter %d right: %v", iter, err)
		}

		var anchors []uint64
		for a := uint64(0); a < domain; a++ {
			if rng.Intn(5) == 0 {
				anchors = append(anchors, a)
			}
		}
		segs, err := Synthesize(left, right, anchors)
		if err != nil {
			t.Fatalf("iter %d synthesize: %v", iter, err)
		}
		assertMinimal(t, segs, testBlockSize)

		mLeft := newModel(testBlockSize, domain)
		copy(mLeft.alloc, mBase.alloc)
		copy(mLeft.zero, mBase.zero)
		for a := range mBase.data {
			mLeft.data[a] = append([]byte(nil), mBase.data[a]...)
		}
		mLeft.apply(leftOps)
		mRight := newModel(testBlockSize, domain)
		copy(mRight.alloc, mBase.alloc)
		copy(mRight.zero, mBase.zero)
		for a := range mBase.data {
			mRight.data[a] = append([]byte(nil), mBase.data[a]...)
		}
		mRight.apply(rightOps)
		// Remember which anchor blocks were holes before the anchor rule is
		// applied; those are exactly the blocks the rule forces an op for.
		anchorHole := map[uint64]bool{}
		for _, an := range anchors {
			if !mRight.alloc[an] {
				anchorHole[an] = true
			}
		}
		// The synthesis contract forces anchor blocks that would otherwise be
		// holes to be physically allocated as zero blocks; reflect that same
		// rule in the reference expectation before comparing.
		for an := range anchorHole {
			mRight.alloc[an] = true
			mRight.zero[an] = true
			mRight.data[an] = nil
		}

		got := mLeft.applyDelta(segs)
		modelsEqual(t, got, mRight)
		for _, an := range anchors {
			if !got.alloc[an] {
				t.Fatalf("iter %d anchor %d unallocated", iter, an)
			}
		}

		// Every changed block must appear in exactly one segment.
		touched := map[uint64]bool{}
		for _, s := range segs {
			for a := s.Start; a < s.End; a++ {
				if touched[a] {
					t.Fatalf("iter %d block %d covered twice", iter, a)
				}
				touched[a] = true
			}
		}
		for a := uint64(0); a < domain; a++ {
			differs := mLeft.alloc[a] != mRight.alloc[a] ||
				mLeft.zero[a] != mRight.zero[a] ||
				!bytes.Equal(mLeft.data[a], mRight.data[a])
			// Anchors additionally require an op when the target was a hole.
			anchorForces := anchorHole[a]
			if differs || anchorForces {
				if !touched[a] {
					t.Fatalf("iter %d changed block %d missing from segments", iter, a)
				}
			} else if touched[a] {
				t.Fatalf("iter %d unchanged block %d emitted", iter, a)
			}
		}
	}
}

// TestPayloadImmutability ensures buffers handed to the library are copied.
func TestPayloadImmutability(t *testing.T) {
	const domain = 2
	pay := bytes.Repeat([]byte{7}, 8)
	base, _ := NewVolume(testBlockSize, domain, nil)
	v := base.Clone()
	if err := v.Apply([]StreamOp{{Op: OpWrite, Start: 0, End: 2, Payload: pay}}); err != nil {
		t.Fatal(err)
	}
	for i := range pay {
		pay[i] = 0xFF
	}
	other := base.Clone()
	segs, err := Synthesize(other, v, nil)
	if err != nil {
		t.Fatal(err)
	}
	if !bytes.Equal(segs[0].Payload, bytes.Repeat([]byte{7}, 8)) {
		t.Fatalf("library retained a mutable caller buffer: %v", segs[0].Payload)
	}
}

// TestValidationErrors covers boundary and malformed-input rejections.
func TestValidationErrors(t *testing.T) {
	if _, err := NewVolume(0, 4, nil); err == nil {
		t.Fatal("zero block size must error")
	}
	if _, err := NewVolume(4, 0, nil); err == nil {
		t.Fatal("zero domain must error")
	}
	if _, err := NewVolume(4, 4, []AncestorBlock{{Address: 4}}); err == nil {
		t.Fatal("ancestor outside domain must error")
	}
	if _, err := NewVolume(4, 4, []AncestorBlock{
		{Address: 1, Data: []byte{1, 2}},
	}); err == nil {
		t.Fatal("bad ancestor payload length must error")
	}
	if _, err := NewVolume(4, 4, []AncestorBlock{
		{Address: 1, Data: fillBlock(1)},
		{Address: 1, Data: fillBlock(2)},
	}); err == nil {
		t.Fatal("duplicate ancestor address must error")
	}

	base, _ := NewVolume(testBlockSize, 4, nil)
	v := base.Clone()
	if err := v.Apply([]StreamOp{{Op: OpWrite, Start: 0, End: 2, Payload: []byte{1}}}); err == nil {
		t.Fatal("short write payload must error")
	}
	if err := v.Apply([]StreamOp{{Op: OpRelease, Start: 2, End: 5}}); err == nil {
		t.Fatal("interval beyond domain must error")
	}
	if err := v.Apply([]StreamOp{{Op: OpZero, Start: 3, End: 3}}); err == nil {
		t.Fatal("empty interval must error")
	}
	if err := v.Apply([]StreamOp{{Op: 99, Start: 0, End: 1}}); err == nil {
		t.Fatal("unknown op must error")
	}

	other, _ := NewVolume(testBlockSize+1, 4, nil)
	if _, err := Synthesize(v, other, nil); err == nil {
		t.Fatal("geometry mismatch must error")
	}
	if _, err := Synthesize(v, v, []uint64{4}); err == nil {
		t.Fatal("anchor outside domain must error")
	}
	if _, err := Synthesize(v, v, []uint64{1, 1}); err == nil {
		t.Fatal("duplicate anchor must error")
	}
}

// TestCoverageInvariant stress-checks the internal gap-free tiling after a
// long stream of boundary-aligned and overlapping operations.
func TestCoverageInvariant(t *testing.T) {
	const domain = 32
	base, _ := NewVolume(testBlockSize, domain, nil)
	v := base.Clone()
	rng := rand.New(rand.NewSource(424242))
	ops := []StreamOp{
		// Exact-domain and single-edge operations first.
		{Op: OpRelease, Start: 0, End: domain},
		{Op: OpZero, Start: 0, End: 1},
		{Op: OpZero, Start: domain - 1, End: domain},
	}
	for k := 0; k < 300; k++ {
		start := uint64(rng.Intn(domain))
		end := start + 1 + uint64(rng.Intn(int(domain-start)))
		op := []uint8{OpRelease, OpZero, OpWrite}[rng.Intn(3)]
		s := StreamOp{Op: op, Start: start, End: end}
		if op == OpWrite {
			s.Payload = make([]byte, (end-start)*testBlockSize)
			rng.Read(s.Payload)
		}
		ops = append(ops, s)
	}
	if err := v.Apply(ops); err != nil {
		t.Fatal(err)
	}
	if err := v.blocks.checkCoverage(); err != nil {
		t.Fatalf("coverage invariant broken: %v", err)
	}

	// The clone must remain independent of the ancestor.
	if err := base.blocks.checkCoverage(); err != nil {
		t.Fatalf("ancestor coverage broken: %v", err)
	}
}

// TestCloneIndependence confirms clone streams cannot mutate the ancestor.
func TestCloneIndependence(t *testing.T) {
	const domain = 3
	base, _ := NewVolume(testBlockSize, domain, []AncestorBlock{{Address: 0, Data: fillBlock(1)}})
	c := base.Clone()
	if err := c.Apply([]StreamOp{{Op: OpRelease, Start: 0, End: domain}}); err != nil {
		t.Fatal(err)
	}
	// Only block 0 was allocated in the ancestor, so the left->right diff
	// touches just that block even though the clone stream covered the domain.
	segs, err := Synthesize(base.Clone(), c, nil)
	if err != nil {
		t.Fatal(err)
	}
	if len(segs) != 1 || segs[0].Start != 0 || segs[0].End != 1 || segs[0].Op != OpRelease {
		t.Fatalf("ancestor was mutated by clone stream or diff is wrong: %+v", segs)
	}
	// The ancestor itself must still hold its original data block.
	ancSeg := base.blocks.stateAt(0)
	if ancSeg.state != stateData {
		t.Fatalf("ancestor block 0 state = %d, want data", ancSeg.state)
	}
}
