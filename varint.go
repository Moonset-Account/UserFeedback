package pagecodec

import "errors"

// ErrVarint is returned when a varint cannot be decoded from the given bytes.
var ErrVarint = errors.New("pagecodec: invalid variable-length integer")

// uvarintLen returns the number of LEB128 bytes required to encode x as an
// unsigned variable-length integer. The result is in [1, 10].
func uvarintLen(x uint64) int {
	n := 1
	for x >= 0x80 {
		x >>= 7
		n++
	}
	return n
}

// appendUvarint appends x as an unsigned LEB128 varint.
func appendUvarint(buf []byte, x uint64) []byte {
	for x >= 0x80 {
		buf = append(buf, byte(x)|0x80)
		x >>= 7
	}
	return append(buf, byte(x))
}

// readUvarint decodes one unsigned LEB128 varint from buf. It returns the
// value and the number of consumed bytes.
func readUvarint(buf []byte) (uint64, int, error) {
	var x uint64
	for i := 0; i < len(buf) && i < 10; i++ {
		b := buf[i]
		if i == 9 && (b&0x7f) > 1 {
			return 0, 0, ErrVarint
		}
		x |= uint64(b&0x7f) << (7 * i)
		if b&0x80 == 0 {
			return x, i + 1, nil
		}
	}
	return 0, 0, ErrVarint
}

// zigzagEncode maps a signed int64 to the unsigned value whose varint length
// grows with the magnitude of the signed number (0 -> 0, -1 -> 1, 1 -> 2).
func zigzagEncode(v int64) uint64 {
	return uint64(v)<<1 ^ uint64(v>>63)
}

// zigzagDecode reverses zigzagEncode.
func zigzagDecode(z uint64) int64 {
	return int64(z>>1) ^ -int64(z&1)
}

// svarintLen returns the varint length of a signed integer (zigzag + LEB128).
func svarintLen(v int64) int {
	return uvarintLen(zigzagEncode(v))
}

// appendSvarint appends a zigzag-encoded signed varint.
func appendSvarint(buf []byte, v int64) []byte {
	return appendUvarint(buf, zigzagEncode(v))
}

// readSvarint decodes one zigzag signed varint.
func readSvarint(buf []byte) (int64, int, error) {
	z, n, err := readUvarint(buf)
	if err != nil {
		return 0, 0, err
	}
	return zigzagDecode(z), n, nil
}
