package archivevalid

import "math/bits"

// BitOrder describes the direction in which a CRC register consumes the
// canonical logical bit sequence.
type BitOrder int

const (
	// BitOrderMSBFirst feeds the first canonical bit as the most significant
	// input coefficient of a normal (non-reflected) CRC update.
	BitOrderMSBFirst BitOrder = 0

	// BitOrderLSBFirst feeds the first canonical bit as the least significant
	// input coefficient of a reflected CRC update. The caller's normal-form
	// polynomial is reflected internally.
	BitOrderLSBFirst BitOrder = 1
)

// String returns the stable public name of the bit order.
func (o BitOrder) String() string {
	switch o {
	case BitOrderMSBFirst:
		return "msb-first"
	case BitOrderLSBFirst:
		return "lsb-first"
	default:
		return "unknown"
	}
}

// BitBuffer is an ordered sequence of logical bits. Every element of Bits is
// either 0 or 1; the sequence is not packed into bytes because logical
// segments are allowed to end on arbitrary bit boundaries.
type BitBuffer struct {
	bits []byte
}

// NewBitBuffer copies bits and validates that every element is 0 or 1.
func NewBitBuffer(bits []byte) (BitBuffer, error) {
	for i, b := range bits {
		if b > 1 {
			return BitBuffer{}, invalidConfigf("bit %d is not 0 or 1", i)
		}
	}
	return BitBuffer{bits: append([]byte(nil), bits...)}, nil
}

// Len returns the number of logical bits.
func (b BitBuffer) Len() int { return len(b.bits) }

// BitAt returns bit i. The caller is responsible for bounds; Slice and the
// archive range APIs perform validation.
func (b BitBuffer) BitAt(i int) int { return int(b.bits[i]) }

// Bits returns a copy of the underlying 0/1 bit sequence.
func (b BitBuffer) Bits() []byte { return append([]byte(nil), b.bits...) }

// Slice returns the half-open range [start,end). The returned buffer shares
// the underlying storage with b; BitBuffer is treated as immutable after
// construction.
func (b BitBuffer) Slice(start, end int) BitBuffer {
	return BitBuffer{bits: b.bits[start:end]}
}

// Equal reports whether two buffers contain the same ordered bits.
func (b BitBuffer) Equal(other BitBuffer) bool {
	if len(b.bits) != len(other.bits) {
		return false
	}
	for i := range b.bits {
		if b.bits[i] != other.bits[i] {
			return false
		}
	}
	return true
}

// PackMSB packs a 0/1 bit sequence into bytes, placing the first bit at the
// most significant bit of the first byte. Unused trailing bits are zero.
func PackMSB(bitSequence []byte) []byte {
	packed := make([]byte, (len(bitSequence)+7)/8)
	for i, b := range bitSequence {
		if b != 0 {
			packed[i/8] |= 1 << uint(7-i%8)
		}
	}
	return packed
}

// UnpackMSB expands n bits from data using MSB-first byte packing. Bits beyond
// n in the final byte are ignored.
func UnpackMSB(data []byte, n int) []byte {
	out := make([]byte, n)
	for i := 0; i < n; i++ {
		if i/8 < len(data) && data[i/8]&(1<<uint(7-i%8)) != 0 {
			out[i] = 1
		}
	}
	return out
}

// reflectBits returns the width-bit reversal of x.
func reflectBits(x uint64, width int) uint64 {
	if width == 64 {
		return bits.Reverse64(x)
	}
	return bits.Reverse64(x) >> (64 - uint(width))
}

func maskForWidth(width int) uint64 {
	if width == 64 {
		return ^uint64(0)
	}
	return (uint64(1) << uint(width)) - 1
}

func wordBytes(wordBits int) int { return (wordBits + 7) / 8 }

func minInt(a, b int) int {
	if a < b {
		return a
	}
	return b
}

func maxInt(a, b int) int {
	if a > b {
		return a
	}
	return b
}

func cloneBytes(in []byte) []byte {
	if in == nil {
		return nil
	}
	out := make([]byte, len(in))
	copy(out, in)
	return out
}
