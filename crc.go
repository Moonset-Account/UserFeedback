package archivevalid

// CRCConfig is the caller-supplied CRC definition for every logical segment.
//
// Poly is the width-bit polynomial without the implicit x^Width term. For
// BitOrderLSBFirst the conventional normal-form polynomial is reflected by
// the engine. Init is the register value before the segment. XorOut is applied
// after optional output reflection; the logical validation layer primarily
// compares Remainder values, which are the un-finalized register residues.
type CRCConfig struct {
	Width         int
	Poly          uint64
	Init          uint64
	BitOrder      BitOrder
	ReflectOutput bool
	XorOut        uint64
}

// Validate checks the CRC parameters.
func (c CRCConfig) Validate() error {
	if c.Width < 1 || c.Width > 64 {
		return invalidConfigf("CRC Width must be in [1,64], got %d", c.Width)
	}
	mask := maskForWidth(c.Width)
	if c.Poly&^mask != 0 {
		return invalidConfigf("Poly %#x does not fit in %d bits", c.Poly, c.Width)
	}
	if c.Init&^mask != 0 {
		return invalidConfigf("Init %#x does not fit in %d bits", c.Init, c.Width)
	}
	if c.XorOut&^mask != 0 {
		return invalidConfigf("XorOut %#x does not fit in %d bits", c.XorOut, c.Width)
	}
	if c.BitOrder != BitOrderMSBFirst && c.BitOrder != BitOrderLSBFirst {
		return invalidConfigf("unknown BitOrder %d", c.BitOrder)
	}
	return nil
}

// rawSumRange computes the raw register remainder over bits[start:end].
// The caller must have validated c and the range.
func (c CRCConfig) rawSumRange(bits []byte, start, end int) uint64 {
	mask := maskForWidth(c.Width)
	crc := c.Init & mask
	reflectedPoly := reflectBits(c.Poly, c.Width)

	for i := start; i < end; i++ {
		bit := 0
		if bits[i] != 0 {
			bit = 1
		}

		switch c.BitOrder {
		case BitOrderMSBFirst:
			crc ^= uint64(bit) << uint(c.Width-1)
			if crc&(uint64(1)<<uint(c.Width-1)) != 0 {
				crc = ((crc << 1) ^ c.Poly) & mask
			} else {
				crc = (crc << 1) & mask
			}

		case BitOrderLSBFirst:
			crc ^= uint64(bit)
			if crc&1 != 0 {
				crc = (crc >> 1) ^ reflectedPoly
			} else {
				crc >>= 1
			}
			crc &= mask
		}
	}
	return crc
}

// Finalize applies optional output reflection and XorOut.
func (c CRCConfig) Finalize(raw uint64) uint64 {
	if c.ReflectOutput {
		raw = reflectBits(raw, c.Width)
	}
	return raw ^ (c.XorOut & maskForWidth(c.Width))
}

// Remainder returns the raw CRC register residue for the complete buffer.
func (c CRCConfig) Remainder(b BitBuffer) (uint64, error) {
	if err := c.Validate(); err != nil {
		return 0, err
	}
	return c.rawSumRange(b.bits, 0, len(b.bits)), nil
}

// Checksum returns the finalized CRC value for the complete buffer.
func (c CRCConfig) Checksum(b BitBuffer) (uint64, error) {
	raw, err := c.Remainder(b)
	if err != nil {
		return 0, err
	}
	return c.Finalize(raw), nil
}

// SegmentSpec defines fixed-bit logical segmentation and the CRC used for
// each segment. SegmentBits must be positive. The final segment is retained
// even when it is shorter than SegmentBits.
type SegmentSpec struct {
	SegmentBits int
	CRC         CRCConfig
}

// Validate checks the segment and CRC configuration.
func (s SegmentSpec) Validate() error {
	if s.SegmentBits <= 0 {
		return invalidConfigf("SegmentBits must be positive, got %d", s.SegmentBits)
	}
	return s.CRC.Validate()
}

// SegmentResult is one logical fixed-bit segment's CRC result.
type SegmentResult struct {
	// Index is the zero-based segment index in global logical bit order.
	Index int `json:"index"`
	// StartBit and EndBit are half-open positions in the global effective
	// bit stream.
	StartBit int `json:"startBit"`
	EndBit   int `json:"endBit"`
	// BitLength is EndBit-StartBit.
	BitLength int `json:"bitLength"`
	// Complete is true when the segment has exactly SegmentBits bits.
	Complete bool `json:"complete"`
	// Remainder is the raw caller-configured CRC register residue.
	Remainder uint64 `json:"remainder"`
	// Checksum is Remainder after optional output reflection and XorOut.
	Checksum uint64 `json:"checksum"`
}

// ComputeSegments partitions one layout-independent effective bit buffer into
// fixed-bit segments and computes one CRC remainder per segment.
func ComputeSegments(bits BitBuffer, spec SegmentSpec) ([]SegmentResult, error) {
	if err := spec.Validate(); err != nil {
		return nil, err
	}
	total := bits.Len()
	if total == 0 {
		return []SegmentResult{}, nil
	}

	results := make([]SegmentResult, 0, (total+spec.SegmentBits-1)/spec.SegmentBits)
	for start, index := 0, 0; start < total; index++ {
		end := minInt(start+spec.SegmentBits, total)
		raw := spec.CRC.rawSumRange(bits.bits, start, end)
		results = append(results, SegmentResult{
			Index:     index,
			StartBit:  start,
			EndBit:    end,
			BitLength: end - start,
			Complete:  end-start == spec.SegmentBits,
			Remainder: raw,
			Checksum:  spec.CRC.Finalize(raw),
		})
		start += spec.SegmentBits
	}
	return results, nil
}

// ComputePageSegments is a convenience wrapper that decodes one page and
// computes its segment residues using segment boundaries starting at the
// page's first effective bit. For an archive whose pages share one global
// segment grid, use Archive.BuildSegments or Archive.RecomputePage instead.
func ComputePageSegments(p Page, spec SegmentSpec) ([]SegmentResult, error) {
	bits, err := p.EffectiveBits()
	if err != nil {
		return nil, err
	}
	return ComputeSegments(bits, spec)
}
