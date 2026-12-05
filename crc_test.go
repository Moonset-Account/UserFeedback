package archivevalid_test

import (
	"errors"
	"testing"

	av "archivevalid"
)

func TestCRCKnownVectors(t *testing.T) {
	message := []byte("123456789")

	// CRC-8/SMBUS: width 8, normal poly 0x07, init 0x00, MSB-first.
	msbBits := av.UnpackMSB(message, len(message)*8)
	msbBuffer, err := av.NewBitBuffer(msbBits)
	if err != nil {
		t.Fatal(err)
	}
	crc8 := av.CRCConfig{Width: 8, Poly: 0x07, Init: 0x00, BitOrder: av.BitOrderMSBFirst}
	got8, err := crc8.Checksum(msbBuffer)
	if err != nil {
		t.Fatal(err)
	}
	if got8 != 0xF4 {
		t.Fatalf("CRC-8/SMBUS = %#04x, want 0xF4", got8)
	}

	// CRC-16/CCITT-FALSE: poly 0x1021, init 0xFFFF, MSB-first.
	crc16MSB := av.CRCConfig{Width: 16, Poly: 0x1021, Init: 0xFFFF, BitOrder: av.BitOrderMSBFirst}
	got16, err := crc16MSB.Checksum(msbBuffer)
	if err != nil {
		t.Fatal(err)
	}
	if got16 != 0x29B1 {
		t.Fatalf("CRC-16/CCITT-FALSE = %#06x, want 0x29B1", got16)
	}

	// CRC-16/ARC: normal poly 0x8005, init 0x00, reflected/LSB-first bit
	// sequence. The test expands each message byte from its LSB to MSB so
	// the generic bit engine receives the same serial order as a reflected
	// byte-wise CRC.
	lsbBits := make([]byte, 0, len(message)*8)
	for _, b := range message {
		for bit := 0; bit < 8; bit++ {
			lsbBits = append(lsbBits, byte((b>>uint(bit))&1))
		}
	}
	lsbBuffer, err := av.NewBitBuffer(lsbBits)
	if err != nil {
		t.Fatal(err)
	}
	crc16LSB := av.CRCConfig{Width: 16, Poly: 0x8005, Init: 0x00, BitOrder: av.BitOrderLSBFirst}
	gotARC, err := crc16LSB.Checksum(lsbBuffer)
	if err != nil {
		t.Fatal(err)
	}
	if gotARC != 0xBB3D {
		t.Fatalf("CRC-16/ARC bit-serial = %#06x, want 0xBB3D", gotARC)
	}
}

func TestComputeSegmentsCoordinatesAndEmptyStream(t *testing.T) {
	bits, err := av.NewBitBuffer([]byte{1, 0, 1, 1, 0, 0, 1, 0, 1, 1, 1})
	if err != nil {
		t.Fatal(err)
	}
	spec := av.SegmentSpec{
		SegmentBits: 4,
		CRC:         av.CRCConfig{Width: 8, Poly: 0x07, Init: 0x00, BitOrder: av.BitOrderMSBFirst},
	}
	results, err := av.ComputeSegments(bits, spec)
	if err != nil {
		t.Fatal(err)
	}
	if len(results) != 3 {
		t.Fatalf("len(results)=%d, want 3", len(results))
	}
	wantRanges := [][3]int{{0, 4, 4}, {4, 8, 4}, {8, 11, 3}}
	for i, want := range wantRanges {
		got := results[i]
		if got.Index != i || got.StartBit != want[0] || got.EndBit != want[1] || got.BitLength != want[2] {
			t.Fatalf("segment %d coordinates = %+v, want range %v", i, got, want)
		}
		if got.Complete != (want[2] == 4) {
			t.Fatalf("segment %d Complete=%v", i, got.Complete)
		}
		independent, err := spec.CRC.Remainder(bits.Slice(want[0], want[1]))
		if err != nil {
			t.Fatal(err)
		}
		if got.Remainder != independent {
			t.Fatalf("segment %d remainder %#x does not match direct slice CRC %#x", i, got.Remainder, independent)
		}
	}

	empty, err := av.ComputeSegments(av.BitBuffer{}, spec)
	if err != nil {
		t.Fatal(err)
	}
	if len(empty) != 0 {
		t.Fatalf("empty stream produced %d segments", len(empty))
	}
}

func TestCRCFinalizeReflectionAndXor(t *testing.T) {
	buffer, err := av.NewBitBuffer([]byte{1})
	if err != nil {
		t.Fatal(err)
	}
	cfg := av.CRCConfig{Width: 8, Poly: 0x07, Init: 0x00, BitOrder: av.BitOrderMSBFirst}
	raw, err := cfg.Remainder(buffer)
	if err != nil {
		t.Fatal(err)
	}
	if raw != 0x07 {
		t.Fatalf("raw remainder = %#x, want 0x07", raw)
	}
	if got := cfg.Finalize(raw); got != 0x07 {
		t.Fatalf("default checksum = %#x, want 0x07", got)
	}

	reflected := cfg
	reflected.ReflectOutput = true
	if got := reflected.Finalize(raw); got != 0xE0 {
		t.Fatalf("reflected remainder = %#x, want 0xE0", got)
	}

	xored := cfg
	xored.XorOut = 0xFF
	if got := xored.Finalize(raw); got != 0xF8 {
		t.Fatalf("xor-out checksum = %#x, want 0xF8", got)
	}

	both := reflected
	both.XorOut = 0xFF
	if got := both.Finalize(raw); got != 0x1F {
		t.Fatalf("reflected+xor checksum = %#x, want 0x1F", got)
	}
}

func TestConfigurationValidation(t *testing.T) {
	good := av.SegmentSpec{
		SegmentBits: 8,
		CRC:         av.CRCConfig{Width: 16, Poly: 0x1021, Init: 0xFFFF},
	}
	if err := good.Validate(); err != nil {
		t.Fatalf("good config rejected: %v", err)
	}

	cases := []struct {
		name string
		spec av.SegmentSpec
		want error
	}{
		{"zero segment bits", av.SegmentSpec{SegmentBits: 0, CRC: good.CRC}, av.ErrInvalidConfig},
		{"negative segment bits", av.SegmentSpec{SegmentBits: -1, CRC: good.CRC}, av.ErrInvalidConfig},
		{"crc width zero", av.SegmentSpec{SegmentBits: 8, CRC: av.CRCConfig{Width: 0, Poly: 1}}, av.ErrInvalidConfig},
		{"crc width 65", av.SegmentSpec{SegmentBits: 8, CRC: av.CRCConfig{Width: 65, Poly: 1}}, av.ErrInvalidConfig},
		{"poly overflow", av.SegmentSpec{SegmentBits: 8, CRC: av.CRCConfig{Width: 8, Poly: 0x100}}, av.ErrInvalidConfig},
		{"init overflow", av.SegmentSpec{SegmentBits: 8, CRC: av.CRCConfig{Width: 8, Poly: 7, Init: 0x100}}, av.ErrInvalidConfig},
		{"bad bit order", av.SegmentSpec{SegmentBits: 8, CRC: av.CRCConfig{Width: 8, Poly: 7, BitOrder: av.BitOrder(9)}}, av.ErrInvalidConfig},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			err := tc.spec.Validate()
			if !errors.Is(err, tc.want) {
				t.Fatalf("Validate() error=%v, want errors.Is %v", err, tc.want)
			}
			if _, err := av.NewArchive(tc.spec); !errors.Is(err, tc.want) {
				t.Fatalf("NewArchive error=%v, want %v", err, tc.want)
			}
		})
	}
}
