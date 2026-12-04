package framex

import "errors"

// docToLinear maps a document-numbered bit position on a frame of frameBytes
// bytes to a frame-linear position (byte*8 + LSB0 offset within the byte).
func docToLinear(numbering BitNumbering, frameBytes, docPos int) (int, error) {
	if docPos < 0 || docPos >= frameBytes*8 {
		return 0, errors.New("framex: bit position outside frame")
	}
	byteIdx := docPos / 8
	inByte := docPos % 8
	switch numbering {
	case BitNumberingLSB0:
		return byteIdx*8 + inByte, nil
	case BitNumberingMSB0:
		return byteIdx*8 + (7 - inByte), nil
	default:
		return 0, errors.New("framex: invalid bit numbering")
	}
}

// signExtend interprets the low width bits of raw as a signed integer.
func signExtend(raw uint64, width uint) int64 {
	if width == 0 {
		return 0
	}
	if width == 64 {
		return int64(raw)
	}
	mask := uint64(1) << width
	raw &= mask - 1
	if raw&(mask>>1) != 0 {
		return int64(raw) - int64(mask)
	}
	return int64(raw)
}

// fieldBitPositions returns the frame-linear positions occupied by a field,
// sorted ascending. The document-numbered bits start..start+width-1 map one to
// one onto linear positions; under MSB0 numbering a cross-byte field produces
// a non-contiguous set (reversed chunk inside each touched byte).
func fieldBitPositions(numbering BitNumbering, frameBytes int, f Field) ([]int, error) {
	if f.Width <= 0 || f.Width > 64 {
		return nil, errors.New("framex: field width must be in 1..64")
	}
	pos := make([]int, f.Width)
	for j := 0; j < f.Width; j++ {
		p, err := docToLinear(numbering, frameBytes, f.StartBit+j)
		if err != nil {
			return nil, err
		}
		pos[j] = p
	}
	sortInts(pos)
	return pos, nil
}

func sortInts(a []int) {
	// Insertion sort is plenty: fields hold at most 64 positions.
	for i := 1; i < len(a); i++ {
		v := a[i]
		j := i - 1
		for j >= 0 && a[j] > v {
			a[j+1] = a[j]
			j--
		}
		a[j+1] = v
	}
}

// valueBitLinear returns the frame-linear position holding bit k (k=0 is the
// LSB) of a field's value. Document bit d_j of the field is start+j:
// little-endian stores value bit j at d_j, big-endian stores value bit
// width-1-j at d_j (the first document bit holds the MSB).
func valueBitLinear(l *Layout, f Field, k int) (int, error) {
	doc := f.StartBit + k
	if l.Endian == ByteOrderBig {
		doc = f.StartBit + (f.Width - 1 - k)
	}
	return docToLinear(l.Numbering, l.FrameBytes, doc)
}

// readField extracts a field's value from frame. Signed fields return the
// int64 representation of their fixed-width two's-complement value; unsigned
// fields carry the raw bit pattern in their low bits.
func readField(l *Layout, f Field, frame []byte) (int64, error) {
	var raw uint64
	for k := 0; k < f.Width; k++ {
		p, err := valueBitLinear(l, f, k)
		if err != nil {
			return 0, err
		}
		if frame[p/8]&(byte(1)<<(uint(p)%8)) != 0 {
			raw |= uint64(1) << uint(k)
		}
	}
	if f.Signed {
		return signExtend(raw, uint(f.Width)), nil
	}
	return int64(raw), nil
}

// validValue reports whether v fits in a fixed-width field.
func validValue(f Field, v int64) bool {
	w := uint(f.Width)
	if f.Signed {
		if w == 64 {
			return true
		}
		limit := int64(1) << (w - 1)
		return v >= -limit && v <= limit-1
	}
	if v < 0 {
		return false
	}
	if w == 64 {
		return uint64(v) <= ^uint64(0)
	}
	return uint64(v) < (uint64(1) << w)
}

// writeField encodes v into the field's bits of frame. The caller is
// responsible for range validation via validValue.
func writeField(l *Layout, f Field, v int64, frame []byte) error {
	raw := uint64(v)
	for k := 0; k < f.Width; k++ {
		p, err := valueBitLinear(l, f, k)
		if err != nil {
			return err
		}
		mask := byte(1) << (uint(p) % 8)
		if raw&(uint64(1)<<uint(k)) != 0 {
			frame[p/8] |= mask
		} else {
			frame[p/8] &^= mask
		}
	}
	return nil
}
