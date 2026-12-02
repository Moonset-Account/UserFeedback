package sigcard

import (
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"fmt"
	"math"
	"unicode/utf8"
)

// Logical segment numbers. The card receives exactly three length-prefixed
// fields for one instruction: payee, amount and currency.
const (
	SegmentPayee    = 1
	SegmentAmount   = 2
	SegmentCurrency = 3
	segmentCount    = 3
)

// FieldSet is the complete business message assembled from three segments.
// Values are preserved as exact UTF-8 strings; no normalization is performed
// because the digest must cover the bytes actually received.
type FieldSet struct {
	Payee    string
	Amount   string
	Currency string
}

// Segment is one numbered transport segment. Number is one of the
// Segment* constants and Value is the exact field payload.
type Segment struct {
	Number int
	Value  string
}

// EncodeFields encodes the complete message as three consecutive big-endian
// uint16 length-prefixed UTF-8 fields:
//
//	len(payee) payee len(amount) amount len(currency) currency
//
// This byte stream is the canonical message covered by MessageDigest.
func EncodeFields(f FieldSet) ([]byte, error) {
	if len(f.Payee) > math.MaxUint16 || len(f.Amount) > math.MaxUint16 || len(f.Currency) > math.MaxUint16 {
		return nil, fmt.Errorf("%w: each field must be at most %d bytes", ErrFieldTooLong, math.MaxUint16)
	}

	size := 6 + len(f.Payee) + len(f.Amount) + len(f.Currency)
	out := make([]byte, 0, size)
	out = appendLengthPrefixedString(out, f.Payee)
	out = appendLengthPrefixedString(out, f.Amount)
	out = appendLengthPrefixedString(out, f.Currency)
	return out, nil
}

func appendLengthPrefixedString(dst []byte, value string) []byte {
	var length [2]byte
	binary.BigEndian.PutUint16(length[:], uint16(len(value)))
	dst = append(dst, length[:]...)
	dst = append(dst, value...)
	return dst
}

// EncodeSegment encodes one numbered segment frame:
//
//	segmentNumber(1 byte) + payloadLength(2 bytes, big endian) + field bytes
//
// The payload length is the length prefix of the business field carried by
// this segment.
func EncodeSegment(segment Segment) ([]byte, error) {
	if segment.Number < SegmentPayee || segment.Number > SegmentCurrency {
		return nil, fmt.Errorf("%w: got %d", ErrInvalidSegmentNumber, segment.Number)
	}
	if len(segment.Value) > math.MaxUint16 {
		return nil, fmt.Errorf("%w: segment %d value has %d bytes", ErrFieldTooLong, segment.Number, len(segment.Value))
	}

	out := make([]byte, 0, 3+len(segment.Value))
	out = append(out, byte(segment.Number))
	var length [2]byte
	binary.BigEndian.PutUint16(length[:], uint16(len(segment.Value)))
	out = append(out, length[:]...)
	out = append(out, segment.Value...)
	return out, nil
}

// DecodeSegment parses exactly one EncodeSegment frame. Trailing bytes and
// truncated frames are rejected so a stream boundary mistake cannot be
// silently accepted.
func DecodeSegment(frame []byte) (Segment, error) {
	if len(frame) < 3 {
		return Segment{}, fmt.Errorf("%w: need at least 3 header bytes, got %d", ErrInvalidFrame, len(frame))
	}

	number := int(frame[0])
	if number < SegmentPayee || number > SegmentCurrency {
		return Segment{}, fmt.Errorf("%w: segment number %d", ErrInvalidSegmentNumber, number)
	}

	payloadLength := int(binary.BigEndian.Uint16(frame[1:3]))
	if len(frame) != 3+payloadLength {
		return Segment{}, fmt.Errorf(
			"%w: header declares %d payload bytes but frame has %d total bytes",
			ErrInvalidFrame, payloadLength, len(frame),
		)
	}

	value := string(frame[3:])
	if !utf8.ValidString(value) {
		return Segment{}, fmt.Errorf("%w: segment %d payload is not valid UTF-8", ErrInvalidFrame, number)
	}

	return Segment{Number: number, Value: value}, nil
}

// MessageDigest returns the lowercase hex SHA-256 digest of the canonical
// length-prefixed complete message and the canonical bytes themselves.
func MessageDigest(fields FieldSet) (digest string, canonical []byte, err error) {
	canonical, err = EncodeFields(fields)
	if err != nil {
		return "", nil, err
	}
	sum := sha256.Sum256(canonical)
	return hex.EncodeToString(sum[:]), canonical, nil
}
