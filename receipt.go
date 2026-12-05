package archivevalid

// ByteRange is a half-open byte interval [Offset, Offset+Length) inside one
// page's Data slice.
type ByteRange struct {
	Offset int `json:"offset"`
	Length int `json:"length"`
}

// PageRead describes the exact logical bits and coalesced physical byte
// accesses used while satisfying one range read.
type PageRead struct {
	PageID uint64 `json:"pageId"`
	Layout Layout `json:"layout"`

	// GlobalStartBit/GlobalEndBit are positions in the archive's concatenated
	// effective bit stream.
	GlobalStartBit int `json:"globalStartBit"`
	GlobalEndBit   int `json:"globalEndBit"`

	// LocalStartBit/LocalEndBit are positions within this page's canonical
	// effective bit stream.
	LocalStartBit int `json:"localStartBit"`
	LocalEndBit   int `json:"localEndBit"`

	// Bits is the number of logical bits read from this page.
	Bits int `json:"bits"`

	// ByteRanges are the coalesced Data byte offsets touched by bit access.
	// Bit extraction may touch a byte only for a mask; the ranges identify
	// the bytes actually inspected.
	ByteRanges []ByteRange `json:"byteRanges,omitempty"`
}

// ReadReceipt records the scope of a logical range read or a recomputation.
// It is returned alongside data and can be used by callers to audit that a
// layout conversion or localized recomputation did not scan the whole volume.
type ReadReceipt struct {
	Operation string     `json:"operation"`
	StartBit  int        `json:"startBit"`
	EndBit    int        `json:"endBit"`
	BitsRead  int        `json:"bitsRead"`
	PagesRead []uint64   `json:"pagesRead"`
	Reads     []PageRead `json:"reads"`
}

// PageCount returns the number of distinct pages touched.
func (r ReadReceipt) PageCount() int { return len(r.PagesRead) }

// ContainsPage reports whether id was read.
func (r ReadReceipt) ContainsPage(id uint64) bool {
	for _, readID := range r.PagesRead {
		if readID == id {
			return true
		}
	}
	return false
}

// RecomputeReport contains the segment residues refreshed for one page and
// the read receipt proving which neighboring pages were needed to complete
// segments crossed by the page boundary.
type RecomputeReport struct {
	PageID   uint64          `json:"pageId"`
	Segments []SegmentResult `json:"segments"`
	Receipt  ReadReceipt     `json:"receipt"`
}

// ReplaceReport is returned by an in-place same-length page replacement.
type ReplaceReport struct {
	PageID        uint64          `json:"pageId"`
	OldDataLength int             `json:"oldDataLength"`
	NewDataLength int             `json:"newDataLength"`
	Recomputed    RecomputeReport `json:"recomputed"`
}

// ConvertReport is returned by a lossless layout conversion. The conversion
// only decodes and re-encodes the named page; global segment residues remain
// valid because the canonical effective bit stream is unchanged.
type ConvertReport struct {
	PageID        uint64      `json:"pageId"`
	OldLayout     Layout      `json:"oldLayout"`
	NewLayout     Layout      `json:"newLayout"`
	OldDataLength int         `json:"oldDataLength"`
	NewDataLength int         `json:"newDataLength"`
	EffectiveBits int         `json:"effectiveBits"`
	Equivalent    bool        `json:"equivalent"`
	Receipt       ReadReceipt `json:"receipt"`
}
