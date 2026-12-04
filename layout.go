// Package framex implements bidirectional translation between two field-layout
// declarations for the same measurement frame carried on two field buses whose
// bit numbering, byte order and variant layouts differ.
//
// All positions are expressed in the declaring bus's document bit numbering:
//   - BitNumberingLSB0: bit 0 of a byte is the least significant bit (1<<0).
//   - BitNumberingMSB0: bit 0 of a byte is the most significant bit (1<<7).
//
// A field occupies `Width` consecutive document-numbered bits starting at
// StartBit. Little-endian fields grow toward the next byte's low document
// positions; big-endian fields grow toward the next byte's high document
// positions. Fields may span multiple bytes. A field is interpreted as a
// signed fixed-width integer when Signed is true, otherwise unsigned.
package framex

// BitNumbering selects how bit positions inside a byte are numbered on a bus.
type BitNumbering int

const (
	// BitNumberingLSB0 numbers the least significant bit of each byte as bit 0.
	BitNumberingLSB0 BitNumbering = iota
	// BitNumberingMSB0 numbers the most significant bit of each byte as bit 7,
	// i.e. document bit 0 is the most significant bit of the byte.
	BitNumberingMSB0
)

// ByteOrder selects how multi-bit, cross-byte fields grow across bytes.
type ByteOrder int

const (
	// ByteOrderLittle grows the field toward the next byte; the first byte
	// holds the least significant part of the value.
	ByteOrderLittle ByteOrder = iota
	// ByteOrderBig grows the field toward the next byte; the first byte holds
	// the most significant part of the value (bit order reversed per byte).
	ByteOrderBig
)

// Field declares one fixed-width measurement field.
type Field struct {
	Name     string
	StartBit int // document-numbered bit position of the field's first bit
	Width    int // number of bits, 1..64
	Signed   bool
}

// Variant declares one member selected by the layout's discriminant field.
type Variant struct {
	// Code is the discriminant value (raw unsigned bit pattern) that selects
	// this variant.
	Code uint64
	// Fields are the field names interpreted while this variant is active.
	// The discriminant field itself is implicitly part of every variant and
	// must not be listed here.
	Fields []string
}

// Layout is one bus's complete frame declaration.
type Layout struct {
	Name         string
	FrameBytes   int
	Numbering    BitNumbering
	Endian       ByteOrder
	Discriminant Field
	Fields       map[string]Field
	Variants     map[uint64]Variant
}

// BitRange is a half-open interval [Lo, Hi) of frame-linear bit positions.
//
// Frame-linear position p addresses byte p/8 at bit offset p%8, where bit
// offset 0 is the byte's least significant bit, independent of the bus's
// document numbering. Returned ranges are the minimal set of disjoint
// intervals covering every bit that changed (or was cleared) during a
// translation; adjacent intervals are merged.
type BitRange struct {
	Lo int
	Hi int // exclusive
}
