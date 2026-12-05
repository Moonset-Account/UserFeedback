package archivevalid

import "fmt"

// Layout identifies the physical sample organization used by a page.
type Layout uint8

const (
	// LayoutSampleWords is the old controller layout: valid samples are
	// stored consecutively, each as a big-endian fixed-width word. Bytes
	// after the required sample words are tail padding and are ignored.
	LayoutSampleWords Layout = 1

	// LayoutBitPlanes is the new controller layout: all N bits of one
	// significance plane are packed MSB-first into bytes, then the next
	// plane is stored. Plane order is significance WordBits-1 down to 0.
	// Unused bits in the last byte of each plane and bytes after the
	// required plane area are padding and are ignored.
	LayoutBitPlanes Layout = 2
)

// Valid reports whether l is a supported layout.
func (l Layout) Valid() bool {
	return l == LayoutSampleWords || l == LayoutBitPlanes
}

// String returns the stable public layout name.
func (l Layout) String() string {
	switch l {
	case LayoutSampleWords:
		return "sample-words"
	case LayoutBitPlanes:
		return "bit-planes"
	default:
		return fmt.Sprintf("unknown-layout(%d)", uint8(l))
	}
}

// Page is one input archive page. Version is carried opaquely for metadata
// and receipts; WordBits and ValidSamples define the logical bit length.
// Data contains the encoded page body in Layout. Extra bytes beyond the
// codec's required area are permitted as tail padding.
type Page struct {
	Version      uint32
	WordBits     int
	ValidSamples int
	Layout       Layout
	Data         []byte
}

// EffectiveBitLength returns the number of canonical logical bits represented
// by the page: WordBits * ValidSamples.
func (p Page) EffectiveBitLength() int {
	return p.WordBits * p.ValidSamples
}

// maxGoInt is the largest value representable by the platform int type.
const maxGoInt = int(^uint(0) >> 1)

// RequiredBytes returns the minimum number of encoded bytes needed for the
// valid samples. A page may contain more bytes as tail padding.
func (p Page) RequiredBytes() int {
	switch p.Layout {
	case LayoutSampleWords:
		return p.ValidSamples * wordBytes(p.WordBits)
	case LayoutBitPlanes:
		return p.WordBits * ((p.ValidSamples + 7) / 8)
	default:
		// Validate reports the unsupported layout; keep this total non-negative.
		return 0
	}
}

// checkedRequiredBytes computes RequiredBytes while rejecting counts that
// could overflow int on 32-bit or 64-bit platforms.
func (p Page) checkedRequiredBytes() (int, error) {
	if p.ValidSamples > maxGoInt/p.WordBits {
		return 0, invalidPagef("WordBits*ValidSamples overflows int: W=%d N=%d", p.WordBits, p.ValidSamples)
	}

	switch p.Layout {
	case LayoutSampleWords:
		wb := wordBytes(p.WordBits)
		if p.ValidSamples > maxGoInt/wb {
			return 0, invalidPagef("sample word byte count overflows int: N=%d wordBytes=%d", p.ValidSamples, wb)
		}
		return p.ValidSamples * wb, nil

	case LayoutBitPlanes:
		if p.ValidSamples > maxGoInt-7 {
			return 0, invalidPagef("plane sample count is too large to round up to bytes: N=%d", p.ValidSamples)
		}
		planeBytes := (p.ValidSamples + 7) / 8
		if planeBytes > 0 && p.WordBits > maxGoInt/planeBytes {
			return 0, invalidPagef("bit-plane byte count overflows int: W=%d planeBytes=%d", p.WordBits, planeBytes)
		}
		return p.WordBits * planeBytes, nil

	default:
		return 0, invalidPagef("unsupported layout %d", uint8(p.Layout))
	}
}

// Validate checks the page geometry and ensures Data contains the complete
// encoded valid area.
func (p Page) Validate() error {
	if p.WordBits < 1 || p.WordBits > 64 {
		return invalidPagef("WordBits must be in [1,64], got %d", p.WordBits)
	}
	if p.ValidSamples < 0 {
		return invalidPagef("ValidSamples must be non-negative, got %d", p.ValidSamples)
	}
	if !p.Layout.Valid() {
		return invalidPagef("unsupported layout %d", uint8(p.Layout))
	}
	required, err := p.checkedRequiredBytes()
	if err != nil {
		return err
	}
	if required < 0 || len(p.Data) < required {
		return invalidPagef("Data has %d bytes but layout %s with %d %d-bit samples requires %d",
			len(p.Data), p.Layout, p.ValidSamples, p.WordBits, required)
	}
	return nil
}

// EncodePage encodes samples into the requested layout. Each sample must fit
// in WordBits. The returned page has exactly the codec-required length; all
// encoding padding bits are zero.
func EncodePage(version uint32, wordBits int, layout Layout, samples []uint64) (Page, error) {
	if wordBits < 1 || wordBits > 64 {
		return Page{}, invalidPagef("WordBits must be in [1,64], got %d", wordBits)
	}
	if !layout.Valid() {
		return Page{}, invalidPagef("unsupported layout %d", uint8(layout))
	}
	mask := maskForWidth(wordBits)
	if wordBits < 64 {
		for i, v := range samples {
			if v > mask {
				return Page{}, invalidPagef("sample %d value %#x does not fit %d bits", i, v, wordBits)
			}
		}
	}

	p := Page{
		Version:      version,
		WordBits:     wordBits,
		ValidSamples: len(samples),
		Layout:       layout,
	}

	switch layout {
	case LayoutSampleWords:
		wb := wordBytes(wordBits)
		p.Data = make([]byte, len(samples)*wb)
		for i, v := range samples {
			for j := 0; j < wb; j++ {
				// Big-endian storage of the fixed-width word.
				p.Data[i*wb+j] = byte(v >> uint(8*(wb-1-j)))
			}
		}

	case LayoutBitPlanes:
		planeBytes := (len(samples) + 7) / 8
		p.Data = make([]byte, wordBits*planeBytes)
		for plane := 0; plane < wordBits; plane++ {
			significance := wordBits - 1 - plane
			base := plane * planeBytes
			for i, v := range samples {
				if v>>uint(significance)&1 == 1 {
					p.Data[base+i/8] |= 1 << uint(7-i%8)
				}
			}
		}
	}
	return p, nil
}

// DecodeSamples restores the valid sample values from either layout. Padding
// bits and trailing padding bytes are masked or ignored.
func DecodeSamples(p Page) ([]uint64, error) {
	if err := p.Validate(); err != nil {
		return nil, err
	}
	samples := make([]uint64, p.ValidSamples)
	mask := maskForWidth(p.WordBits)

	switch p.Layout {
	case LayoutSampleWords:
		wb := wordBytes(p.WordBits)
		for i := 0; i < p.ValidSamples; i++ {
			var v uint64
			base := i * wb
			for j := 0; j < wb; j++ {
				v = (v << 8) | uint64(p.Data[base+j])
			}
			samples[i] = v & mask
		}

	case LayoutBitPlanes:
		planeBytes := (p.ValidSamples + 7) / 8
		for plane := 0; plane < p.WordBits; plane++ {
			significance := p.WordBits - 1 - plane
			base := plane * planeBytes
			for i := 0; i < p.ValidSamples; i++ {
				bit := uint64((p.Data[base+i/8] >> uint(7-i%8)) & 1)
				samples[i] |= bit << uint(significance)
			}
		}
	}
	return samples, nil
}

// SamplesToBitBuffer expands samples into the canonical MSB-first within-word
// bit sequence.
func SamplesToBitBuffer(samples []uint64, wordBits int) (BitBuffer, error) {
	if wordBits < 1 || wordBits > 64 {
		return BitBuffer{}, invalidPagef("WordBits must be in [1,64], got %d", wordBits)
	}
	mask := maskForWidth(wordBits)
	if wordBits < 64 {
		for i, v := range samples {
			if v > mask {
				return BitBuffer{}, invalidPagef("sample %d value %#x does not fit %d bits", i, v, wordBits)
			}
		}
	}
	bits := make([]byte, len(samples)*wordBits)
	for i, v := range samples {
		for k := 0; k < wordBits; k++ {
			significance := wordBits - 1 - k
			bits[i*wordBits+k] = byte((v >> uint(significance)) & 1)
		}
	}
	return BitBuffer{bits: bits}, nil
}

// EffectiveBits decodes the page and returns its canonical effective bit
// stream. All physical padding is excluded.
func (p Page) EffectiveBits() (BitBuffer, error) {
	samples, err := DecodeSamples(p)
	if err != nil {
		return BitBuffer{}, err
	}
	return SamplesToBitBuffer(samples, p.WordBits)
}

// ConvertPageLayout losslessly converts a page's valid samples to target.
// The returned page uses the same version and logical geometry. Physical
// padding is not carried because it has no logical meaning; encoded padding
// bits are zero in the result.
func ConvertPageLayout(p Page, target Layout) (Page, error) {
	if target == p.Layout {
		// Re-encode through the canonical sample representation so the
		// result has normalized padding and an independent round trip.
		samples, err := DecodeSamples(p)
		if err != nil {
			return Page{}, err
		}
		return EncodePage(p.Version, p.WordBits, target, samples)
	}
	samples, err := DecodeSamples(p)
	if err != nil {
		return Page{}, err
	}
	return EncodePage(p.Version, p.WordBits, target, samples)
}

// PagesHaveSameEffectiveBits reports whether two pages restore exactly the
// same canonical effective bit stream. Page versions and physical layouts may
// differ; word widths and valid sample counts must therefore agree through
// their product and bit order.
func PagesHaveSameEffectiveBits(a, b Page) (bool, error) {
	ab, err := a.EffectiveBits()
	if err != nil {
		return false, err
	}
	bb, err := b.EffectiveBits()
	if err != nil {
		return false, err
	}
	return ab.Equal(bb), nil
}

// pageBitLocation returns the byte offset and mask of canonical local bit
// localBit in the page's encoded Data. Local bit zero is the first canonical
// bit: sample zero's most significant valid bit.
func pageBitLocation(p Page, localBit int) (byteOffset int, mask byte, err error) {
	if err = p.Validate(); err != nil {
		return 0, 0, err
	}
	total := p.EffectiveBitLength()
	if localBit < 0 || localBit >= total {
		return 0, 0, rangeErrorf("local bit %d is outside page bit length %d", localBit, total)
	}

	sample := localBit / p.WordBits
	column := localBit % p.WordBits

	switch p.Layout {
	case LayoutSampleWords:
		wb := wordBytes(p.WordBits)
		significance := p.WordBits - 1 - column
		offsetInWord := wb - 1 - significance/8
		byteOffset = sample*wb + offsetInWord
		mask = 1 << uint(significance%8)

	case LayoutBitPlanes:
		planeBytes := (p.ValidSamples + 7) / 8
		plane := column // Plane storage order is MSB significance first.
		byteOffset = plane*planeBytes + sample/8
		mask = 1 << uint(7-sample%8)
	}

	if byteOffset < 0 || byteOffset >= len(p.Data) {
		return 0, 0, invalidPagef("computed byte offset %d is outside %d-byte Data", byteOffset, len(p.Data))
	}
	return byteOffset, mask, nil
}
