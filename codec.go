package channelbinding

// codec.go implements the typed, length-prefixed canonical encoding used before
// digesting a binding context.
//
// Every field is encoded as a TLV triple:
//
//	[tag:1 byte][length:unsigned varint][payload:length bytes]
//
// Scalars use fixed-width big-endian payloads; structured values are themselves
// sequences of TLVs wrapped in an outer TLV. The encoding is deterministic:
// maps are never iterated for encoding, party roles are sorted by role value,
// and confirmed choices are sorted by key. Extension order is semantic
// (the joint acknowledgment order) and is therefore preserved.

import "encoding/binary"

// DomainSeparator separates this protocol model's preimage from other uses of
// SHA-256. It is itself encoded as a tagged length-prefixed string.
const DomainSeparator = "channel-binding.local/v1"

// TLV tags for the canonical binding preimage. Tags are stable once released.
const (
	tagDomain     byte = 0x01
	tagGeneration byte = 0x02
	tagParty      byte = 0x03
	tagRole       byte = 0x04
	tagNonce      byte = 0x05
	tagSelection  byte = 0x06
	tagChoice     byte = 0x07
	tagKey        byte = 0x08
	tagValue      byte = 0x09
	tagExtensions byte = 0x0A
	tagExtension  byte = 0x0B
	tagExtID      byte = 0x0C
	tagExtVersion byte = 0x0D
	tagExtOrder   byte = 0x0E
	tagExtData    byte = 0x0F
	tagEventID    byte = 0x20
	tagSender     byte = 0x21
	tagKind       byte = 0x22
	tagFragment   byte = 0x23
	tagFragIndex  byte = 0x24
	tagFragTotal  byte = 0x25
	tagAckRole    byte = 0x26
)

// tlvBuf is a append-only canonical TLV writer.
type tlvBuf struct {
	b []byte
}

// appendTLV writes one tagged value: tag, uvarint payload length, payload.
func (w *tlvBuf) appendTLV(tag byte, payload []byte) {
	w.b = append(w.b, tag)
	var lenBuf [binary.MaxVarintLen64]byte
	n := binary.PutUvarint(lenBuf[:], uint64(len(payload)))
	w.b = append(w.b, lenBuf[:n]...)
	w.b = append(w.b, payload...)
}

func (w *tlvBuf) u64(tag byte, v uint64) {
	var p [8]byte
	binary.BigEndian.PutUint64(p[:], v)
	w.appendTLV(tag, p[:])
}

func (w *tlvBuf) u8(tag byte, v byte) {
	w.appendTLV(tag, []byte{v})
}

func (w *tlvBuf) raw(tag byte, p []byte) {
	w.appendTLV(tag, p)
}

func (w *tlvBuf) text(tag byte, s string) {
	w.appendTLV(tag, []byte(s))
}

func (w *tlvBuf) bytes() []byte {
	return w.b
}

// tlvField is one parsed top-level (or nested) TLV field.
type tlvField struct {
	Tag     byte
	Payload []byte
}

// readTLV parses exactly one TLV from b, returning the field and the number of
// bytes consumed. It is used by tests to assert the typed/length framing.
func readTLV(b []byte) (tlvField, int, error) {
	if len(b) < 2 {
		return tlvField{}, 0, ErrCodecTruncated
	}
	tag := b[0]
	n, nlen := readUvarint(b[1:])
	if nlen == 0 {
		return tlvField{}, 0, ErrCodecTruncated
	}
	headerLen := 1 + nlen
	if uint64(len(b)) < uint64(headerLen)+n {
		return tlvField{}, 0, ErrCodecTruncated
	}
	payload := append([]byte(nil), b[headerLen:headerLen+int(n)]...)
	return tlvField{Tag: tag, Payload: payload}, headerLen + int(n), nil
}

// readUvarint decodes an unsigned varint from the start of b, returning the
// value and the number of bytes consumed (0 means the input is truncated).
func readUvarint(b []byte) (uint64, int) {
	var v uint64
	var shift uint
	for i, c := range b {
		if i >= binary.MaxVarintLen64 {
			return 0, 0
		}
		if c < 0x80 {
			return v | uint64(c)<<shift, i + 1
		}
		v |= uint64(c&0x7f) << shift
		shift += 7
	}
	return 0, 0
}

func uvarintLen(v uint64) int {
	n := 1
	for v >= 0x80 {
		v >>= 7
		n++
	}
	return n
}
