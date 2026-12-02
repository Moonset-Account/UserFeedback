package sigcard

import (
	"bytes"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"errors"
	"math"
	"strings"
	"testing"
)

func TestEncodeDecodeSegmentRoundTrip(t *testing.T) {
	t.Parallel()

	cases := []Segment{
		{Number: SegmentPayee, Value: "Acme Payee"},
		{Number: SegmentAmount, Value: "1280.50"},
		{Number: SegmentCurrency, Value: "CNY"},
		{Number: SegmentPayee, Value: "星河商户"},
		{Number: SegmentCurrency, Value: ""},
	}

	for _, tc := range cases {
		tc := tc
		t.Run(tc.Value, func(t *testing.T) {
			t.Parallel()

			frame, err := EncodeSegment(tc)
			if err != nil {
				t.Fatalf("EncodeSegment() error = %v", err)
			}
			if frame[0] != byte(tc.Number) {
				t.Fatalf("segment number byte = %d, want %d", frame[0], tc.Number)
			}
			if got := binary.BigEndian.Uint16(frame[1:3]); int(got) != len(tc.Value) {
				t.Fatalf("length prefix = %d, want %d", got, len(tc.Value))
			}

			got, err := DecodeSegment(frame)
			if err != nil {
				t.Fatalf("DecodeSegment() error = %v", err)
			}
			if got != tc {
				t.Fatalf("decoded segment = %+v, want %+v", got, tc)
			}
		})
	}
}

func TestEncodeFieldsUsesLengthPrefixedCompleteMessage(t *testing.T) {
	t.Parallel()

	fields := FieldSet{
		Payee:    "星河商户", // 4 runes, 12 UTF-8 bytes
		Amount:   "1280.50",
		Currency: "CNY",
	}

	raw, err := EncodeFields(fields)
	if err != nil {
		t.Fatalf("EncodeFields() error = %v", err)
	}

	want := []byte{0x00, 0x0c}
	want = append(want, []byte("星河商户")...)
	want = append(want, 0x00, 0x07)
	want = append(want, []byte("1280.50")...)
	want = append(want, 0x00, 0x03)
	want = append(want, []byte("CNY")...)

	if !bytes.Equal(raw, want) {
		t.Fatalf("canonical bytes mismatch\n got: %x\nwant: %x", raw, want)
	}

	digest, canonical, err := MessageDigest(fields)
	if err != nil {
		t.Fatalf("MessageDigest() error = %v", err)
	}
	if !bytes.Equal(canonical, want) {
		t.Fatalf("MessageDigest canonical bytes differ from EncodeFields result")
	}
	sum := sha256.Sum256(want)
	if digest != hex.EncodeToString(sum[:]) {
		t.Fatalf("digest = %s, want %s", digest, hex.EncodeToString(sum[:]))
	}
}

func TestDecodeSegmentRejectsMalformedFrames(t *testing.T) {
	t.Parallel()

	valid, err := EncodeSegment(Segment{Number: SegmentAmount, Value: "10.00"})
	if err != nil {
		t.Fatal(err)
	}

	cases := []struct {
		name         string
		frame        []byte
		wantSentinel error
	}{
		{name: "short header", frame: []byte{SegmentPayee, 0x00}, wantSentinel: ErrInvalidFrame},
		{name: "unknown segment number", frame: []byte{9, 0x00, 0x00}, wantSentinel: ErrInvalidSegmentNumber},
		{name: "length too large", frame: []byte{SegmentPayee, 0x00, 0x05, 'a', 'b'}, wantSentinel: ErrInvalidFrame},
		{name: "trailing bytes", frame: append(append([]byte(nil), valid...), 'x'), wantSentinel: ErrInvalidFrame},
		{name: "invalid UTF-8", frame: []byte{SegmentPayee, 0x00, 0x01, 0xff}, wantSentinel: ErrInvalidFrame},
	}

	for _, tc := range cases {
		tc := tc
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			_, err := DecodeSegment(tc.frame)
			if err == nil {
				t.Fatal("DecodeSegment() expected error, got nil")
			}
			if !errors.Is(err, tc.wantSentinel) {
				t.Fatalf("error = %v, want errors.Is %v", err, tc.wantSentinel)
			}
		})
	}
}

func TestEncodeSegmentRejectsOutOfRangeAndOversizeValue(t *testing.T) {
	t.Parallel()

	if _, err := EncodeSegment(Segment{Number: 4, Value: "x"}); !errors.Is(err, ErrInvalidSegmentNumber) {
		t.Fatalf("invalid number error = %v, want ErrInvalidSegmentNumber", err)
	}

	longValue := strings.Repeat("x", 65536)
	if _, err := EncodeSegment(Segment{Number: SegmentPayee, Value: longValue}); !errors.Is(err, ErrFieldTooLong) {
		t.Fatalf("oversize error = %v, want ErrFieldTooLong", err)
	}
	if _, _, err := MessageDigest(FieldSet{Payee: longValue}); !errors.Is(err, ErrFieldTooLong) {
		t.Fatalf("digest oversize error = %v, want ErrFieldTooLong", err)
	}
}

func TestSegmentFrameSupportsMaximumUint16Payload(t *testing.T) {
	t.Parallel()

	value := strings.Repeat("z", math.MaxUint16)
	frame, err := EncodeSegment(Segment{Number: SegmentCurrency, Value: value})
	if err != nil {
		t.Fatalf("EncodeSegment() maximum payload error = %v", err)
	}
	got, err := DecodeSegment(frame)
	if err != nil {
		t.Fatalf("DecodeSegment() maximum payload error = %v", err)
	}
	if got.Value != value {
		t.Fatal("maximum-length payload was not preserved")
	}
}
