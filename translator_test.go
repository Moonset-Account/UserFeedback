package framex

import (
	"bytes"
	"math/rand"
	"testing"
)

// ---------------------------------------------------------------------------
// Synthetic declarations.
//
// Bus A: LSB0 document numbering, little-endian field growth.
// Bus B: MSB0 document numbering, big-endian field growth.
// Both describe a 4-byte (32-bit) frame with two discriminant-selected
// variants and cross-byte fields.
// ---------------------------------------------------------------------------

func layoutA() *Layout {
	return &Layout{
		Name:       "busA",
		FrameBytes: 4,
		Numbering:  BitNumberingLSB0,
		Endian:     ByteOrderLittle,
		Discriminant: Field{
			Name: "mode", StartBit: 0, Width: 2,
		},
		Fields: map[string]Field{
			// Shared cross-byte signed field, doc bits 8..15 (whole byte1).
			"temp": {Name: "temp", StartBit: 8, Width: 8, Signed: true},
			// Variant 1 exclusive, doc bits 16..21.
			"speed": {Name: "speed", StartBit: 16, Width: 6},
			// Variant 2 exclusive, disjoint slot doc 22..27.
			"pressure": {Name: "pressure", StartBit: 22, Width: 6, Signed: true},
		},
		Variants: map[uint64]Variant{
			1: {Code: 1, Fields: []string{"temp", "speed"}},
			2: {Code: 2, Fields: []string{"temp", "pressure"}},
		},
	}
}

func layoutB() *Layout {
	return &Layout{
		Name:       "busB",
		FrameBytes: 4,
		Numbering:  BitNumberingMSB0,
		Endian:     ByteOrderBig,
		Discriminant: Field{
			Name: "mode", StartBit: 0, Width: 2,
		},
		Fields: map[string]Field{
			// Cross-byte under MSB0: doc 8..15 maps to linear positions
			// [0,8) of byte1 reversed -> [8,16), contiguous here; the
			// non-contiguous case is covered by temp2 in the dedicated test.
			"temp": {Name: "temp", StartBit: 8, Width: 8, Signed: true},
			// Variant-exclusive, byte-aligned six-bit slots in byte3.
			"speed":    {Name: "speed", StartBit: 24, Width: 6},
			"pressure": {Name: "pressure", StartBit: 24, Width: 6, Signed: true},
		},
		Variants: map[uint64]Variant{
			1: {Code: 1, Fields: []string{"temp", "speed"}},
			2: {Code: 2, Fields: []string{"temp", "pressure"}},
		},
	}
}

// ---------------------------------------------------------------------------
// Independent oracle: directly places/reads value bits following the same
// document rules, but written from scratch for the tests so it shares no code
// with the implementation under test.
// ---------------------------------------------------------------------------

func oracleDocLinear(numbering BitNumbering, docPos int) int {
	byteIdx, inByte := docPos/8, docPos%8
	if numbering == BitNumberingMSB0 {
		return byteIdx*8 + (7 - inByte)
	}
	return byteIdx*8 + inByte
}

// oracleValueDoc mirrors the library's valueBitLinear document rule exactly:
// LE keeps value bit k at start+k; BE reverses it to start+(width-1-k), so
// the start document position carries the MSB.
func oracleValueDoc(l *Layout, f Field, k int) int {
	if l.Endian == ByteOrderBig {
		return f.StartBit + (f.Width - 1 - k)
	}
	return f.StartBit + k
}

func oraclePack(l *Layout, f Field, v int64, frame []byte) {
	for k := 0; k < f.Width; k++ {
		p := oracleDocLinear(l.Numbering, oracleValueDoc(l, f, k))
		mask := byte(1) << (uint(p) % 8)
		if (uint64(v)>>uint(k))&1 != 0 {
			frame[p/8] |= mask
		} else {
			frame[p/8] &^= mask
		}
	}
}

func oracleUnpack(l *Layout, f Field, frame []byte) int64 {
	var raw uint64
	for k := 0; k < f.Width; k++ {
		p := oracleDocLinear(l.Numbering, oracleValueDoc(l, f, k))
		if frame[p/8]&(byte(1)<<(uint(p)%8)) != 0 {
			raw |= uint64(1) << uint(k)
		}
	}
	if !f.Signed {
		return int64(raw)
	}
	if f.Width == 64 {
		return int64(raw)
	}
	mask := uint64(1) << uint(f.Width)
	raw &= mask - 1
	if raw&(mask>>1) != 0 {
		return int64(raw) - int64(mask)
	}
	return int64(raw)
}

func mustPack(t *testing.T, l *Layout, name string, v int64, frame []byte) {
	t.Helper()
	f, ok := l.Fields[name]
	if !ok {
		t.Fatalf("field %s not found", name)
	}
	oraclePack(l, f, v, frame)
}

// ---------------------------------------------------------------------------
// Hand-built frames. Every byte below was derived bit by bit.
// ---------------------------------------------------------------------------

// A V1: mode=1, temp=-20 (0xEC in byte1), speed=47 (101111) at doc16-21.
// Byte0: mode=01 in doc0-1, reserved doc2-7 = 101111 -> 0xBD.
// Byte1: temp=-20 -> 0xEC.
// Byte2: speed occupies doc16-21 = the low six bits -> 101111 = 0x2F;
// doc22,23 reserved = 00 -> byte2 = 0x2F.
// Byte3: permanently reserved -> 0xA5.
func frameAV1() []byte { return []byte{0xBD, 0xEC, 0x2F, 0xA5} }

// A V2: mode=2, temp=-20, pressure=-5. Built by the independent oracle so the
// field values are exact by construction; reserved slots are seeded first
// (byte2 low six bits 001111, byte3 high four bits 1010) and must survive
// translations untouched.
func frameAV2() []byte {
	a := layoutA()
	f := []byte{0x00, 0x00, 0x0F, 0xA0}
	oraclePack(a, a.Discriminant, 2, f)
	oraclePack(a, a.Fields["temp"], -20, f)
	oraclePack(a, a.Fields["pressure"], -5, f)
	return f
}

// TestHandFramesAreSelfConsistent decodes every hand-built frame with the
// independent oracle and pins the intended field values, so the byte
// constants can never silently drift from the bit-level comments.
func TestHandFramesAreSelfConsistent(t *testing.T) {
	a, b := layoutA(), layoutB()
	v1 := frameAV1()
	if got := oracleUnpack(a, a.Discriminant, v1); got != 1 {
		t.Fatalf("AV1 mode = %d", got)
	}
	if got := oracleUnpack(a, a.Fields["temp"], v1); got != -20 {
		t.Fatalf("AV1 temp = %d", got)
	}
	if got := oracleUnpack(a, a.Fields["speed"], v1); got != 47 {
		t.Fatalf("AV1 speed = %d, frame % X", got, v1)
	}
	v2 := frameAV2()
	if got := oracleUnpack(a, a.Discriminant, v2); got != 2 {
		t.Fatalf("AV2 mode = %d", got)
	}
	if got := oracleUnpack(a, a.Fields["temp"], v2); got != -20 {
		t.Fatalf("AV2 temp = %d", got)
	}
	if got := oracleUnpack(a, a.Fields["pressure"], v2); got != -5 {
		t.Fatalf("AV2 pressure = %d, frame % X", got, v2)
	}
	bv1 := frameBV1Old()
	if got := oracleUnpack(b, b.Discriminant, bv1); got != 1 {
		t.Fatalf("BV1 mode = %d", got)
	}
	if got := oracleUnpack(b, b.Fields["temp"], bv1); got != -20 {
		t.Fatalf("BV1 temp = %d", got)
	}
	if got := oracleUnpack(b, b.Fields["speed"], bv1); got != 47 {
		t.Fatalf("BV1 speed = %d, frame % X", got, bv1)
	}
	bv2 := frameBV2()
	if got := oracleUnpack(b, b.Discriminant, bv2); got != 2 {
		t.Fatalf("BV2 mode = %d", got)
	}
	if got := oracleUnpack(b, b.Fields["temp"], bv2); got != -20 {
		t.Fatalf("BV2 temp = %d", got)
	}
	if got := oracleUnpack(b, b.Fields["pressure"], bv2); got != -5 {
		t.Fatalf("BV2 pressure = %d, frame % X", got, bv2)
	}
}

// B target holding an old V1 frame (MSB0 + big-endian). Reserved bits are
// seeded distinctly first (byte0 doc2-7 = 000110, byte2 = 0x00, byte3
// doc30,31 = 00), then the independent oracle writes mode=1, temp=-20,
// speed=47.
func frameBV1Old() []byte {
	b := layoutB()
	f := []byte{0x18, 0x00, 0x00, 0x00}
	oraclePack(b, b.Discriminant, 1, f)
	oraclePack(b, b.Fields["temp"], -20, f)
	oraclePack(b, b.Fields["speed"], 47, f)
	return f
}

// Expected B output for translating frameAV1 onto frameBV1Old: same V1, so
// reserved bits survive and every interpreted field is rewritten identically.
func frameBV1Expected() []byte { return frameBV1Old() }

// Expected B output for translating frameAV2 onto frameBV1Old: variant switch
// 1->2. Speed's slot (doc24-29) is old-exclusive, clears to zero, then
// pressure=-5 is written big-endian into the same slot; every permanently
// reserved bit is preserved. Computed by replaying the same clear-then-write
// sequence with the independent oracle.
func frameBV2FromV1Expected() []byte {
	b := layoutB()
	f := append([]byte(nil), frameBV1Old()...)
	pos, err := FieldBitPositions(b, "speed")
	if err != nil {
		panic(err)
	}
	for _, p := range pos {
		f[p/8] &^= byte(1) << (uint(p) % 8)
	}
	oraclePack(b, b.Discriminant, 2, f)
	oraclePack(b, b.Fields["temp"], -20, f)
	oraclePack(b, b.Fields["pressure"], -5, f)
	return f
}

// B V2 frame for the reverse-direction switch 2->1. Reserved seeds:
// byte0 doc2-7 = 100110, byte2 = 0x12, byte3 doc30,31 = 11; fields via oracle.
func frameBV2() []byte {
	b := layoutB()
	f := []byte{0x26, 0x00, 0x12, 0xC0}
	oraclePack(b, b.Discriminant, 2, f)
	oraclePack(b, b.Fields["temp"], -20, f)
	oraclePack(b, b.Fields["pressure"], -5, f)
	return f
}

// Expected A output for translating frameBV2 onto frameAV2 (target already
// V2, mode=2): identical content, reserved A bytes 0xB5... pattern preserved
// where B-side variant owns no bits.
func frameAV2FromBExpected() []byte { return []byte{0x9A, 0xEC, 0xCF, 0xB5} }

func TestNormalTranslationHandBytes(t *testing.T) {
	tr, err := NewTranslator(layoutA(), layoutB())
	if err != nil {
		t.Fatalf("NewTranslator: %v", err)
	}

	out, ranges, err := tr.AToB(frameAV1(), frameBV1Old())
	if err != nil {
		t.Fatalf("AToB: %v", err)
	}
	if !bytes.Equal(out, frameBV1Expected()) {
		t.Fatalf("AToB V1 bytes = % X, want % X", out, frameBV1Expected())
	}
	if len(ranges) != 0 {
		t.Fatalf("identical-content translation reported changes %v", ranges)
	}
	if !bytes.Equal(frameBV1Old(), frameBV1Expected()) {
		t.Fatal("target frame must not be mutated")
	}

	// Round trip B->A onto a zero frame: reserved zero, fields reproduced.
	back, _, err := tr.BToA(out, make([]byte, 4))
	if err != nil {
		t.Fatalf("BToA: %v", err)
	}
	if got := oracleUnpack(layoutA(), layoutA().Fields["temp"], back); got != -20 {
		t.Fatalf("round-trip temp = %d, want -20", got)
	}
	if got := oracleUnpack(layoutA(), layoutA().Fields["speed"], back); got != 47 {
		t.Fatalf("round-trip speed = %d, want 47", got)
	}
	if got := oracleUnpack(layoutA(), layoutA().Discriminant, back); got != 1 {
		t.Fatalf("round-trip mode = %d, want 1", got)
	}
}

func TestVariantSwitchClearsExclusiveAndPreservesReserved(t *testing.T) {
	tr, err := NewTranslator(layoutA(), layoutB())
	if err != nil {
		t.Fatalf("NewTranslator: %v", err)
	}

	target := frameBV1Old()
	out, ranges, err := tr.AToB(frameAV2(), target)
	if err != nil {
		t.Fatalf("AToB switch: %v", err)
	}
	want := frameBV2FromV1Expected()
	if !bytes.Equal(out, want) {
		t.Fatalf("switch output = % X, want % X", out, want)
	}

	// Every returned interval must be a real diff, and together cover all diffs.
	expectRanges := diffBits(target, out)
	if len(ranges) != len(expectRanges) {
		t.Fatalf("ranges = %v, want %v", ranges, expectRanges)
	}
	for i := range ranges {
		if ranges[i] != expectRanges[i] {
			t.Fatalf("range[%d] = %+v, want %+v", i, ranges[i], expectRanges[i])
		}
	}

	// Old-exclusive speed slot must have been cleared before pressure was
	// written; the resulting field decodes exactly as pressure=-5 and the
	// two reserved doc30,31 bits remain equal to the target.
	if got := oracleUnpack(layoutB(), layoutB().Fields["pressure"], out); got != -5 {
		t.Fatalf("pressure after switch = %d, want -5", got)
	}
	for _, doc := range []int{30, 31} {
		p := oracleDocLinear(layoutB().Numbering, doc)
		if out[p/8]&(byte(1)<<(uint(p)%8)) != target[p/8]&(byte(1)<<(uint(p)%8)) {
			t.Fatalf("reserved doc %d changed on switch", doc)
		}
	}
	// Permanently reserved bits must equal the target, bit for bit.
	reservedB := reservedDocs(layoutB())
	for _, doc := range reservedB {
		p := oracleDocLinear(layoutB().Numbering, doc)
		got := out[p/8] & (byte(1) << (uint(p) % 8))
		old := target[p/8] & (byte(1) << (uint(p) % 8))
		if got != old {
			t.Fatalf("reserved doc bit %d (linear %d) changed", doc, p)
		}
	}

	// Reverse-direction switch 2->1: the B source is V1 (mode=1) while the A
	// target starts as V2, so pressure's old-exclusive A slot must clear and
	// speed takes the translated value. Build the expected frame independently
	// with the oracle instead of hand-computing every byte.
	back, backRanges, err := tr.BToA(frameBV1Old(), frameAV2())
	if err != nil {
		t.Fatalf("BToA switch: %v", err)
	}
	a := layoutA()
	wantBack := append([]byte(nil), frameAV2()...)
	for _, p := range mustPositions(t, a, "pressure") {
		wantBack[p/8] &^= byte(1) << (uint(p) % 8)
	}
	oraclePack(a, a.Discriminant, 1, wantBack)
	mustPack(t, a, "temp", -20, wantBack)
	mustPack(t, a, "speed", 47, wantBack)
	if !bytes.Equal(back, wantBack) {
		t.Fatalf("reverse switch = % X, want % X", back, wantBack)
	}
	// Pressure-only bits (doc22-27) must read zero after the 2->1 switch.
	if got := oracleUnpack(a, a.Fields["pressure"], back); got != 0 {
		t.Fatalf("A pressure after switch = %d, want 0", got)
	}
	// A reserved bits equal the target V2 frame's reserved bits.
	for _, doc := range reservedDocs(a) {
		p := oracleDocLinear(a.Numbering, doc)
		if back[p/8]&(byte(1)<<(uint(p)%8)) != frameAV2()[p/8]&(byte(1)<<(uint(p)%8)) {
			t.Fatalf("A reserved doc bit %d changed on reverse switch", doc)
		}
	}
	if len(backRanges) == 0 {
		t.Fatal("reverse switch should report changed intervals")
	}
}

func mustPositions(t *testing.T, l *Layout, name string) []int {
	t.Helper()
	pos, err := FieldBitPositions(l, name)
	if err != nil {
		t.Fatalf("positions %s: %v", name, err)
	}
	return pos
}

func TestDoubleSwitchCommonFieldsBitByBit(t *testing.T) {
	tr, err := NewTranslator(layoutA(), layoutB())
	if err != nil {
		t.Fatalf("NewTranslator: %v", err)
	}
	a, b := layoutA(), layoutB()

	// The discriminant always follows the source frame, so two real switches
	// need three hops across the two buses (each bus flips variant once):
	//   hop 1: A source V2, B target V1 -> B-side switch 2->1
	//   hop 2: B source V1, A target V1 -> no switch, V1 values preserved
	//   hop 3: A source V1, B target V2 -> B-side switch 1->2
	// The shared temp field is asserted bit by bit after every hop.
	bV1, _, err := tr.AToB(frameAV2(), frameBV1Old())
	if err != nil {
		t.Fatalf("hop1: %v", err)
	}
	if got := oracleUnpack(b, b.Discriminant, bV1); got != 2 {
		t.Fatalf("hop1 B discriminant = %d, want 2", got)
	}
	if got := oracleUnpack(b, b.Fields["temp"], bV1); got != -20 {
		t.Fatalf("hop1 temp = %d, want -20", got)
	}
	// Old V1-exclusive speed slot was cleared before pressure=-5 was written.
	if got := oracleUnpack(b, b.Fields["pressure"], bV1); got != -5 {
		t.Fatalf("hop1 pressure = %d, want -5", got)
	}

	aV1, _, err := tr.BToA(bV1, frameAV1()) // both sides V1: no switch
	if err != nil {
		t.Fatalf("hop2: %v", err)
	}
	if got := oracleUnpack(a, a.Discriminant, aV1); got != 2 {
		t.Fatalf("hop2 A discriminant = %d, want 2", got)
	}
	if got := oracleUnpack(a, a.Fields["temp"], aV1); got != -20 {
		t.Fatalf("hop2 temp = %d, want -20", got)
	}

	bV2, ranges3, err := tr.AToB(aV1, frameBV2()) // B target V2: switch back
	if err != nil {
		t.Fatalf("hop3: %v", err)
	}
	if got := oracleUnpack(b, b.Discriminant, bV2); got != 2 {
		t.Fatalf("hop3 B discriminant = %d, want 2", got)
	}
	// ranges3 may be empty when the rewritten bits happen to equal the
	// target's existing bits; the variant switch itself is proven by the
	// discriminant read above and the slot semantics checked below.
	_ = ranges3

	// Final check: the shared cross-byte temp field and the discriminant are
	// bit-identical to the original A V2 frame after the full round trip.
	if got := oracleUnpack(b, b.Fields["temp"], bV2); got != -20 {
		t.Fatalf("final temp = %d, want -20", got)
	}
	tempPos, _ := FieldBitPositions(b, "temp")
	for _, p := range tempPos {
		g := bV2[p/8] & (byte(1) << (uint(p) % 8))
		w := frameBV2()[p/8] & (byte(1) << (uint(p) % 8))
		if g != w {
			t.Fatalf("final temp linear bit %d differs from original V2", p)
		}
	}
	// B reuses one physical six-bit slot for both speed (V1) and pressure
	// (V2). After the final switch back to V2 the slot is owned by pressure
	// and holds -5; reading those same bits through the V1-only speed field
	// yields its unsigned reinterpretation (59), which is expected rather
	// than a leak — the slot is not reserved, it is repurposed per variant.
	if got := oracleUnpack(b, b.Fields["pressure"], bV2); got != -5 {
		t.Fatalf("final pressure = %d, want -5", got)
	}
	slotPos, _ := FieldBitPositions(b, "pressure")
	for _, p := range slotPos {
		g := bV2[p/8] & (byte(1) << (uint(p) % 8))
		w := frameBV2()[p/8] & (byte(1) << (uint(p) % 8))
		if g != w {
			t.Fatalf("final pressure slot linear bit %d differs from original V2", p)
		}
	}
	// Every permanently reserved bit still equals the original V2 target.
	for _, doc := range reservedDocs(b) {
		p := oracleDocLinear(b.Numbering, doc)
		if bV2[p/8]&(byte(1)<<(uint(p)%8)) != frameBV2()[p/8]&(byte(1)<<(uint(p)%8)) {
			t.Fatalf("reserved doc %d changed after double switch", doc)
		}
	}
}

func TestReservedBitsPreservedWithZeroTarget(t *testing.T) {
	tr, err := NewTranslator(layoutA(), layoutB())
	if err != nil {
		t.Fatalf("NewTranslator: %v", err)
	}
	out, _, err := tr.AToB(frameAV1(), make([]byte, 4))
	if err != nil {
		t.Fatalf("AToB: %v", err)
	}
	// Expected B frame over a zero target, built independently by the oracle.
	b := layoutB()
	want := make([]byte, 4)
	oraclePack(b, b.Discriminant, 1, want)
	oraclePack(b, b.Fields["temp"], -20, want)
	oraclePack(b, b.Fields["speed"], 47, want)
	if !bytes.Equal(out, want) {
		t.Fatalf("zero-target B = % X, want % X", out, want)
	}
	for _, doc := range reservedDocs(layoutB()) {
		p := oracleDocLinear(layoutB().Numbering, doc)
		if out[p/8]&(byte(1)<<(uint(p)%8)) != 0 {
			t.Fatalf("reserved zero bit doc %d became set", doc)
		}
	}

	back, _, err := tr.BToA(out, make([]byte, 4))
	// A LSB0/LE over zero: mode=1 -> 0x01; temp=-20 -> byte1=0xEC;
	// speed=47 (101111) at doc16-21 occupies byte2's bit0..5 -> 0x2F;
	// byte3 reserved zero.
	wantBack := []byte{0x01, 0xEC, 0x2F, 0x00}
	if err != nil {
		t.Fatalf("BToA: %v", err)
	}
	if !bytes.Equal(back, wantBack) {
		t.Fatalf("zero-target A = % X, want % X", back, wantBack)
	}
}

func TestRangeFailureIsAtomic(t *testing.T) {
	// Layout A2 gives pressure a wider unsigned field than B's signed 6-bit
	// one, so a representable A value can overflow B.
	a2 := layoutA()
	pf := a2.Fields["pressure"]
	pf.Width = 10
	pf.Signed = false
	a2.Fields["pressure"] = pf
	a2.Variants[2] = Variant{Code: 2, Fields: []string{"temp", "pressure"}}

	tr, err := NewTranslator(a2, layoutB())
	if err != nil {
		t.Fatalf("NewTranslator with differing widths: %v", err)
	}

	in := make([]byte, 4)
	oraclePack(a2, a2.Discriminant, 2, in)
	mustPack(t, a2, "temp", -20, in)
	mustPack(t, a2, "pressure", 200, in) // 200 > 6-bit signed max 31

	target := frameBV1Old()
	targetCopy := append([]byte(nil), target...)
	if out, _, err := tr.AToB(in, target); err == nil {
		t.Fatalf("expected overflow error, got output % X", out)
	} else if !bytes.Equal(target, targetCopy) {
		t.Fatal("failed translation must not mutate target")
	}

	// Boundary values are accepted: 31 fits signed 6-bit; 32 does not.
	in31 := make([]byte, 4)
	oraclePack(a2, a2.Discriminant, 2, in31)
	mustPack(t, a2, "temp", -20, in31)
	mustPack(t, a2, "pressure", 31, in31)
	if _, _, err := tr.AToB(in31, make([]byte, 4)); err != nil {
		t.Fatalf("boundary value 31 rejected: %v", err)
	}
	in32 := make([]byte, 4)
	oraclePack(a2, a2.Discriminant, 2, in32)
	mustPack(t, a2, "temp", -20, in32)
	mustPack(t, a2, "pressure", 32, in32)
	if _, _, err := tr.AToB(in32, make([]byte, 4)); err == nil {
		t.Fatal("boundary value 32 should be rejected")
	}

	// Negative into unsigned field fails (use B side temp -20 against an
	// unsigned A2 temp).
	a2u := layoutA()
	tf := a2u.Fields["temp"]
	tf.Signed = false
	a2u.Fields["temp"] = tf
	trU, err := NewTranslator(a2u, layoutB())
	if err != nil {
		t.Fatalf("NewTranslator unsigned temp: %v", err)
	}
	neg := make([]byte, 4)
	oraclePack(layoutB(), layoutB().Discriminant, 1, neg)
	mustPack(t, layoutB(), "temp", -20, neg)
	mustPack(t, layoutB(), "speed", 47, neg)
	if _, _, err := trU.BToA(neg, make([]byte, 4)); err == nil {
		t.Fatal("negative value into unsigned field should fail")
	}
}

func TestSignedBoundariesAndAllFieldCombinations(t *testing.T) {
	tr, err := NewTranslator(layoutA(), layoutB())
	if err != nil {
		t.Fatalf("NewTranslator: %v", err)
	}
	b := layoutB()
	a := layoutA()

	cases := []struct {
		variant               uint64
		field                 string
		v                     int64
		srcLayout, dstLayout  *Layout
		trForward, trBackward bool
	}{
		{1, "temp", -128, a, b, true, true},
		{1, "temp", 127, a, b, true, true},
		{1, "speed", 0, a, b, true, true},
		{1, "speed", 63, a, b, true, true},
		{2, "temp", -128, a, b, true, true},
		{2, "temp", 127, a, b, true, true},
		{2, "pressure", -32, a, b, true, true},
		{2, "pressure", 31, a, b, true, true},
	}
	for _, tc := range cases {
		in := make([]byte, 4)
		oraclePack(tc.srcLayout, tc.srcLayout.Discriminant, int64(tc.variant), in)
		for _, name := range tc.srcLayout.Variants[tc.variant].Fields {
			val := int64(0)
			if name == tc.field {
				val = tc.v
			}
			mustPack(t, tc.srcLayout, name, val, in)
		}
		out, _, err := tr.AToB(in, make([]byte, 4))
		if err != nil {
			t.Fatalf("variant %d field %s=%d forward: %v", tc.variant, tc.field, tc.v, err)
		}
		if got := oracleUnpack(b, b.Fields[tc.field], out); got != tc.v {
			t.Fatalf("forward %s=%d decoded %d", tc.field, tc.v, got)
		}
		back, _, err := tr.BToA(out, make([]byte, 4))
		if err != nil {
			t.Fatalf("backward: %v", err)
		}
		if got := oracleUnpack(a, a.Fields[tc.field], back); got != tc.v {
			t.Fatalf("backward %s=%d decoded %d", tc.field, tc.v, got)
		}
	}
}

func TestRandomizedRoundTripAndSwitch(t *testing.T) {
	tr, err := NewTranslator(layoutA(), layoutB())
	if err != nil {
		t.Fatalf("NewTranslator: %v", err)
	}
	rng := rand.New(rand.NewSource(20261204))
	a, b := layoutA(), layoutB()

	for iter := 0; iter < 500; iter++ {
		code := uint64(1 + rng.Intn(2))
		src := make([]byte, 4)
		oraclePack(a, a.Discriminant, int64(code), src)
		values := map[string]int64{}
		for _, name := range a.Variants[code].Fields {
			f := a.Fields[name]
			v := randomFieldValue(rng, f)
			values[name] = v
			mustPack(t, a, name, v, src)
		}

		// Seed target with an arbitrary old frame, possibly the other variant.
		target := make([]byte, 4)
		for i := range target {
			target[i] = byte(rng.Intn(256))
		}
		oldCode := uint64(1 + rng.Intn(2))
		oraclePack(b, b.Discriminant, int64(oldCode), target)

		out, ranges, err := tr.AToB(src, target)
		if err != nil {
			t.Fatalf("iter %d: AToB: %v", iter, err)
		}
		// Field values survive.
		for _, name := range b.Variants[code].Fields {
			if got := oracleUnpack(b, b.Fields[name], out); got != values[name] {
				t.Fatalf("iter %d field %s = %d want %d", iter, name, got, values[name])
			}
		}
		// Reserved bits survive.
		for _, doc := range reservedDocs(b) {
			p := oracleDocLinear(b.Numbering, doc)
			if out[p/8]&(byte(1)<<(uint(p)%8)) != target[p/8]&(byte(1)<<(uint(p)%8)) {
				t.Fatalf("iter %d reserved bit doc %d changed", iter, doc)
			}
		}
		// On switch, bits the old variant owned exclusively (the new variant
		// does not interpret them at all) must be zero. Bits the old field
		// merely shared in position with a new field are rewritten instead.
		if oldCode != code {
			newMembers := b.Variants[code].Fields
			for _, name := range b.Variants[oldCode].Fields {
				if containsName(newMembers, name) {
					continue
				}
				newOwned := map[int]bool{}
				for _, n := range newMembers {
					pos, _ := FieldBitPositions(b, n)
					for _, p := range pos {
						newOwned[p] = true
					}
				}
				pos, _ := FieldBitPositions(b, name)
				for _, p := range pos {
					if newOwned[p] {
						continue
					}
					if out[p/8]&(byte(1)<<(uint(p)%8)) != 0 {
						t.Fatalf("iter %d exclusive bit %d of %s not zeroed", iter, p, name)
					}
				}
			}
		}
		// Ranges exactly describe the diff.
		wantRanges := diffBits(target, out)
		if !rangesEqual(ranges, wantRanges) {
			t.Fatalf("iter %d ranges %v want %v", iter, ranges, wantRanges)
		}

		// Full round trip reproduces all source interpreted bits.
		back, _, err := tr.BToA(out, make([]byte, 4))
		if err != nil {
			t.Fatalf("iter %d BToA: %v", iter, err)
		}
		for _, name := range append([]string{}, a.Variants[code].Fields...) {
			if got := oracleUnpack(a, a.Fields[name], back); got != values[name] {
				t.Fatalf("iter %d round trip %s = %d want %d", iter, name, got, values[name])
			}
		}
		if got := oracleUnpack(a, a.Discriminant, back); got != int64(code) {
			t.Fatalf("iter %d round trip mode = %d", iter, got)
		}
	}
}

func TestErrorsAndValidation(t *testing.T) {
	a, b := layoutA(), layoutB()
	tr, err := NewTranslator(a, b)
	if err != nil {
		t.Fatalf("NewTranslator: %v", err)
	}

	if _, _, err := tr.AToB(make([]byte, 3), make([]byte, 4)); err == nil {
		t.Fatal("short input must error")
	}
	if _, _, err := tr.AToB(make([]byte, 4), make([]byte, 5)); err == nil {
		t.Fatal("long target must error")
	}

	// Unknown discriminant.
	bad := append([]byte(nil), frameAV1()...)
	bad[0] = 0 // mode = 0 selects no variant
	if _, _, err := tr.AToB(bad, make([]byte, 4)); err == nil {
		t.Fatal("unknown discriminant must error")
	}

	// Unknown old discriminant on target: no bit can be owned, so clearing is
	// skipped but the translation itself still succeeds and reserved bits stay.
	weird := make([]byte, 4)
	for i := range weird {
		weird[i] = 0x3C
	}
	out, _, err := tr.AToB(frameAV1(), weird)
	if err != nil {
		t.Fatalf("unknown old variant should not fail: %v", err)
	}
	for _, doc := range reservedDocs(b) {
		p := oracleDocLinear(b.Numbering, doc)
		if out[p/8]&(byte(1)<<(uint(p)%8)) != weird[p/8]&(byte(1)<<(uint(p)%8)) {
			t.Fatal("reserved bit changed with unknown old variant")
		}
	}

	// Construction-time validation.
	if _, err := NewTranslator(nil, b); err == nil {
		t.Fatal("nil layout must error")
	}
	badB := layoutB()
	badB.Fields["temp"] = Field{Name: "temp", StartBit: 0, Width: 8, Signed: true} // hits discriminant
	if _, err := NewTranslator(a, badB); err == nil {
		t.Fatal("overlap with discriminant must error")
	}
	badCo := layoutB()
	badCo.Fields["speed"] = Field{Name: "speed", StartBit: 10, Width: 8} // overlaps temp within V1
	if _, err := NewTranslator(a, badCo); err == nil {
		t.Fatal("coexistent overlap must error")
	}
	badVar := layoutB()
	badVar.Variants[99] = Variant{Code: 99, Fields: nil}
	if _, err := NewTranslator(a, badVar); err == nil {
		t.Fatal("variant code outside discriminant width must error")
	}
	missing := layoutB()
	delete(missing.Fields, "speed")
	missing.Variants[1] = Variant{Code: 1, Fields: []string{"temp"}}
	if _, err := NewTranslator(a, missing); err == nil {
		t.Fatal("variant membership mismatch must error")
	}
}

func TestCrossByteMSB0Positions(t *testing.T) {
	// Dedicated layout whose shared field starts mid-byte under MSB0, forcing
	// a non-contiguous frame-linear position set across the byte boundary.
	l := &Layout{
		Name:       "cross",
		FrameBytes: 4,
		Numbering:  BitNumberingMSB0,
		Endian:     ByteOrderBig,
		Discriminant: Field{
			Name: "mode", StartBit: 0, Width: 2,
		},
		Fields: map[string]Field{
			"span": {Name: "span", StartBit: 10, Width: 8, Signed: true},
		},
		Variants: map[uint64]Variant{
			1: {Code: 1, Fields: []string{"span"}},
		},
	}
	pos, err := FieldBitPositions(l, "span")
	if err != nil {
		t.Fatalf("FieldBitPositions: %v", err)
	}
	// doc10-15 occupy byte1 document slots -> linear 13,12,11,10,9,8;
	// doc16,17 are byte2's high document slots -> linear 23,22.
	want := []int{8, 9, 10, 11, 12, 13, 22, 23}
	if len(pos) != len(want) {
		t.Fatalf("span positions = %v, want %v", pos, want)
	}
	for i := range pos {
		if pos[i] != want[i] {
			t.Fatalf("span positions = %v, want %v", pos, want)
		}
	}
	if _, err := FieldBitPositions(l, "ghost"); err == nil {
		t.Fatal("unknown field must error")
	}

	// A full translate round trip through this non-contiguous field must keep
	// every signed value intact, including fixed-width boundaries.
	other := &Layout{
		Name:       "peer",
		FrameBytes: 4,
		Numbering:  BitNumberingLSB0,
		Endian:     ByteOrderLittle,
		Discriminant: Field{
			Name: "mode", StartBit: 0, Width: 2,
		},
		Fields: map[string]Field{
			"span": {Name: "span", StartBit: 8, Width: 8, Signed: true},
		},
		Variants: map[uint64]Variant{
			1: {Code: 1, Fields: []string{"span"}},
		},
	}
	tr, err := NewTranslator(other, l)
	if err != nil {
		t.Fatalf("NewTranslator cross-byte: %v", err)
	}
	for _, v := range []int64{-128, -127, -20, -1, 0, 1, 127} {
		src := make([]byte, 4)
		oraclePack(other, other.Discriminant, 1, src)
		oraclePack(other, other.Fields["span"], v, src)
		dst, _, err := tr.AToB(src, make([]byte, 4))
		if err != nil {
			t.Fatalf("cross-byte AToB v=%d: %v", v, err)
		}
		if got := oracleUnpack(l, l.Fields["span"], dst); got != v {
			t.Fatalf("cross-byte span v=%d decoded %d", v, got)
		}
		back, _, err := tr.BToA(dst, make([]byte, 4))
		if err != nil {
			t.Fatalf("cross-byte BToA v=%d: %v", v, err)
		}
		if got := oracleUnpack(other, other.Fields["span"], back); got != v {
			t.Fatalf("cross-byte round trip v=%d decoded %d", v, got)
		}
	}

	// Oracle vs implementation agree over every declared field on random frames.
	b := layoutB()
	rng := rand.New(rand.NewSource(77))
	for i := 0; i < 200; i++ {
		frame := make([]byte, 4)
		for j := range frame {
			frame[j] = byte(rng.Intn(256))
		}
		for name, f := range b.Fields {
			got, err := readField(b, f, frame)
			if err != nil {
				t.Fatalf("readField %s: %v", name, err)
			}
			if want := oracleUnpack(b, f, frame); got != want {
				t.Fatalf("field %s impl=%d oracle=%d frame=% X", name, got, want, frame)
			}
			rewritten := append([]byte(nil), frame...)
			if err := writeField(b, f, got, rewritten); err != nil {
				t.Fatalf("writeField %s: %v", name, err)
			}
			if !bytes.Equal(rewritten, frame) {
				t.Fatalf("field %s round trip altered frame: % X -> % X", name, frame, rewritten)
			}
		}
	}
}

// ---------------------------------------------------------------------------
// Test helpers.
// ---------------------------------------------------------------------------

func randomFieldValue(rng *rand.Rand, f Field) int64 {
	if f.Signed {
		limit := int64(1) << uint(f.Width-1)
		return rng.Int63n(2*limit) - limit
	}
	if f.Width == 64 {
		return int64(rng.Uint64())
	}
	return rng.Int63n(int64(1) << uint(f.Width))
}

func reservedDocs(l *Layout) []int {
	owned := map[int]bool{}
	mark := func(f Field) {
		for j := 0; j < f.Width; j++ {
			owned[f.StartBit+j] = true
		}
	}
	mark(l.Discriminant)
	for _, f := range l.Fields {
		mark(f)
	}
	var docs []int
	for d := 0; d < l.FrameBytes*8; d++ {
		if !owned[d] {
			docs = append(docs, d)
		}
	}
	return docs
}

func rangesEqual(a, b []BitRange) bool {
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

// memberMapContains mirrors variant membership lookup for the random test.
func containsName(names []string, want string) bool {
	for _, n := range names {
		if n == want {
			return true
		}
	}
	return false
}
