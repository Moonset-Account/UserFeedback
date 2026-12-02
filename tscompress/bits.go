// Package tscompress implements a Gorilla-style bit-level encoder for
// sequences of raw 64-bit sample values, together with restart-point
// indexing that permits random access from any sample number.
//
// All values are treated as opaque uint64 bit patterns: no floating-point
// semantics are ever applied, so the two zero bit patterns and distinct
// NaN bit patterns round-trip by raw-bit comparison.
package tscompress

// bitsWriter accumulates a bit stream, bits being written from the most
// significant bit of the first byte toward the least significant bit.
type bitsWriter struct {
	buf []byte
	// bitPos is the total number of bits already written.
	bitPos int
}

func (w *bitsWriter) writeBit(b uint) {
	if w.bitPos&7 == 0 {
		w.buf = append(w.buf, 0)
	}
	if b&1 == 1 {
		w.buf[w.bitPos>>3] |= 1 << uint(7-(w.bitPos&7))
	}
	w.bitPos++
}

// writeBits writes the low n bits of v (0 <= n <= 64).
func (w *bitsWriter) writeBits(v uint64, n int) {
	for i := n - 1; i >= 0; i-- {
		w.writeBit(uint((v >> uint(i)) & 1))
	}
}

func (w *bitsWriter) lenBits() int { return w.bitPos }

// bitsReader reads back a stream produced by bitsWriter.
type bitsReader struct {
	buf []byte
	pos int
}

func (r *bitsReader) readBit() (uint, error) {
	if r.pos >= len(r.buf)*8 {
		return 0, ErrTruncatedStream
	}
	b := uint((r.buf[r.pos>>3] >> uint(7-(r.pos&7))) & 1)
	r.pos++
	return b, nil
}

// readBits reads n bits (0 <= n <= 64) and returns them in the low bits.
func (r *bitsReader) readBits(n int) (uint64, error) {
	var v uint64
	for i := 0; i < n; i++ {
		b, err := r.readBit()
		if err != nil {
			return 0, err
		}
		v = (v << 1) | uint64(b)
	}
	return v, nil
}

func (r *bitsReader) bitPosition() int { return r.pos }
