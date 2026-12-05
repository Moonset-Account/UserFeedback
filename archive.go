package archivevalid

import (
	"fmt"
	"sort"
	"sync"
)

// StoredPage pairs an archive-local page identifier with its page value.
type StoredPage struct {
	ID   uint64
	Page Page
}

// Archive is an ordered collection of pages and a caller-defined logical
// segment grid. Page order is the order in which effective bit streams are
// concatenated. The zero value is not usable; construct one with NewArchive.
type Archive struct {
	mu     sync.RWMutex
	spec   SegmentSpec
	nextID uint64
	pages  map[uint64]Page
	order  []uint64
}

// NewArchive creates an empty logical archive with the supplied segment and
// CRC parameters.
func NewArchive(spec SegmentSpec) (*Archive, error) {
	if err := spec.Validate(); err != nil {
		return nil, err
	}
	return &Archive{
		spec:  spec,
		pages: make(map[uint64]Page),
	}, nil
}

// Spec returns a copy of the archive's segmentation configuration.
func (a *Archive) Spec() SegmentSpec { return a.spec }

// AddPage appends p and assigns a non-zero archive-local ID.
func (a *Archive) AddPage(p Page) (uint64, error) {
	if err := p.Validate(); err != nil {
		return 0, err
	}
	a.mu.Lock()
	defer a.mu.Unlock()

	a.nextID++
	id := a.nextID
	a.pages[id] = clonePage(p)
	a.order = append(a.order, id)
	return id, nil
}

// AddPageWithID appends p using the caller-supplied non-zero ID.
func (a *Archive) AddPageWithID(id uint64, p Page) error {
	if id == 0 {
		return invalidPagef("page id must be non-zero")
	}
	if err := p.Validate(); err != nil {
		return err
	}
	a.mu.Lock()
	defer a.mu.Unlock()
	if _, exists := a.pages[id]; exists {
		return fmt.Errorf("%w: id %d", ErrDuplicatePageID, id)
	}
	a.pages[id] = clonePage(p)
	a.order = append(a.order, id)
	if id > a.nextID {
		a.nextID = id
	}
	return nil
}

// GetPage returns a defensive copy of the stored page.
func (a *Archive) GetPage(id uint64) (Page, bool) {
	a.mu.RLock()
	defer a.mu.RUnlock()
	p, ok := a.pages[id]
	if !ok {
		return Page{}, false
	}
	return clonePage(p), true
}

// ListPages returns all stored pages in logical concatenation order.
func (a *Archive) ListPages() []StoredPage {
	a.mu.RLock()
	defer a.mu.RUnlock()
	out := make([]StoredPage, 0, len(a.order))
	for _, id := range a.order {
		out = append(out, StoredPage{ID: id, Page: clonePage(a.pages[id])})
	}
	return out
}

// PageCount returns the number of stored pages.
func (a *Archive) PageCount() int {
	a.mu.RLock()
	defer a.mu.RUnlock()
	return len(a.order)
}

// TotalBits returns the sum of all pages' effective bit lengths.
func (a *Archive) TotalBits() (int, error) {
	a.mu.RLock()
	defer a.mu.RUnlock()
	_, total, err := a.spansLocked()
	return total, err
}

// ReadRange reads the half-open global logical bit range [start,end). It
// returns the canonical bits and a receipt identifying every page and byte
// range touched.
func (a *Archive) ReadRange(start, end int) (BitBuffer, ReadReceipt, error) {
	a.mu.RLock()
	defer a.mu.RUnlock()
	spans, total, err := a.spansLocked()
	if err != nil {
		return BitBuffer{}, ReadReceipt{}, err
	}
	if start < 0 || end < start || end > total {
		return BitBuffer{}, ReadReceipt{}, rangeErrorf("[%d,%d) is outside [0,%d)", start, end, total)
	}
	return readLogicalRange(spans, start, end, "read-range")
}

// BuildSegments recomputes every logical segment over the complete volume.
func (a *Archive) BuildSegments() ([]SegmentResult, error) {
	results, _, err := a.BuildSegmentsWithReceipt()
	return results, err
}

// BuildSegmentsWithReceipt performs a full-volume read and returns both the
// segment residues and the read receipt.
func (a *Archive) BuildSegmentsWithReceipt() ([]SegmentResult, ReadReceipt, error) {
	a.mu.RLock()
	defer a.mu.RUnlock()
	spans, total, err := a.spansLocked()
	if err != nil {
		return nil, ReadReceipt{}, err
	}
	bits, receipt, err := readLogicalRange(spans, 0, total, "build-all")
	if err != nil {
		return nil, receipt, err
	}
	results, err := ComputeSegments(bits, a.spec)
	if err != nil {
		return nil, receipt, err
	}
	return results, receipt, nil
}

// RecomputeSegment recomputes one global segment. The receipt records the
// pages that contribute bits to that segment.
func (a *Archive) RecomputeSegment(index int) (SegmentResult, ReadReceipt, error) {
	a.mu.RLock()
	defer a.mu.RUnlock()

	spans, total, err := a.spansLocked()
	if err != nil {
		return SegmentResult{}, ReadReceipt{}, err
	}
	segmentCount := (total + a.spec.SegmentBits - 1) / a.spec.SegmentBits
	if index < 0 || index >= segmentCount {
		return SegmentResult{}, ReadReceipt{}, rangeErrorf("segment index %d is outside [0,%d)", index, segmentCount)
	}

	start := index * a.spec.SegmentBits
	end := minInt(start+a.spec.SegmentBits, total)
	bits, receipt, err := readLogicalRange(spans, start, end, "recompute-segment")
	if err != nil {
		return SegmentResult{}, receipt, err
	}
	return makeSegmentResult(index, start, end, bits, a.spec), receipt, nil
}

// RecomputePage recomputes every segment whose global interval intersects the
// named page. A segment crossing a page boundary is completed by reading the
// neighboring pages that contribute to it; pages unrelated to those segments
// are not read.
func (a *Archive) RecomputePage(id uint64) (RecomputeReport, error) {
	a.mu.RLock()
	defer a.mu.RUnlock()
	spans, _, err := a.spansLocked()
	if err != nil {
		return RecomputeReport{}, err
	}
	return recomputePageFromSpans(spans, id, a.spec, "recompute-page")
}

// ReplacePageBytes performs an in-place replacement of only the page body.
// The new body must have exactly the same length as the old body. Page
// metadata and layout are preserved. It then recomputes all segments
// intersecting the page.
func (a *Archive) ReplacePageBytes(id uint64, data []byte) (ReplaceReport, error) {
	a.mu.Lock()
	defer a.mu.Unlock()

	old, ok := a.pages[id]
	if !ok {
		return ReplaceReport{}, fmt.Errorf("%w: id %d", ErrPageNotFound, id)
	}
	if len(data) != len(old.Data) {
		return ReplaceReport{}, fmt.Errorf("%w: page %d data length %d but replacement length %d",
			ErrLengthMismatch, id, len(old.Data), len(data))
	}

	next := old
	next.Data = cloneBytes(data)
	if err := next.Validate(); err != nil {
		return ReplaceReport{}, err
	}
	a.pages[id] = next

	spans, _, err := a.spansLocked()
	if err != nil {
		return ReplaceReport{}, err
	}
	recomputed, err := recomputePageFromSpans(spans, id, a.spec, "replace-page-bytes")
	if err != nil {
		return ReplaceReport{}, err
	}
	return ReplaceReport{
		PageID:        id,
		OldDataLength: len(old.Data),
		NewDataLength: len(next.Data),
		Recomputed:    recomputed,
	}, nil
}

// ReplacePage replaces the complete page value at id. The replacement Data
// must have the same byte length as the existing page Data. The replacement
// is validated before it is installed.
func (a *Archive) ReplacePage(id uint64, next Page) (ReplaceReport, error) {
	a.mu.Lock()
	defer a.mu.Unlock()

	old, ok := a.pages[id]
	if !ok {
		return ReplaceReport{}, fmt.Errorf("%w: id %d", ErrPageNotFound, id)
	}
	if len(next.Data) != len(old.Data) {
		return ReplaceReport{}, fmt.Errorf("%w: page %d data length %d but replacement data length %d",
			ErrLengthMismatch, id, len(old.Data), len(next.Data))
	}
	if err := next.Validate(); err != nil {
		return ReplaceReport{}, err
	}

	next.Data = cloneBytes(next.Data)
	a.pages[id] = next

	spans, _, err := a.spansLocked()
	if err != nil {
		return ReplaceReport{}, err
	}
	recomputed, err := recomputePageFromSpans(spans, id, a.spec, "replace-page")
	if err != nil {
		return ReplaceReport{}, err
	}
	return ReplaceReport{
		PageID:        id,
		OldDataLength: len(old.Data),
		NewDataLength: len(next.Data),
		Recomputed:    recomputed,
	}, nil
}

// ConvertPage losslessly converts the named page to target layout. The
// conversion touches only that page and returns a receipt containing only
// that page's read scope. The canonical effective bit stream, and therefore
// every global segment CRC, is unchanged.
func (a *Archive) ConvertPage(id uint64, target Layout) (ConvertReport, error) {
	if !target.Valid() {
		return ConvertReport{}, invalidPagef("target layout %d is unsupported", uint8(target))
	}

	a.mu.Lock()
	defer a.mu.Unlock()

	old, ok := a.pages[id]
	if !ok {
		return ConvertReport{}, fmt.Errorf("%w: id %d", ErrPageNotFound, id)
	}

	spans, _, err := a.spansLocked()
	if err != nil {
		return ConvertReport{}, err
	}
	span, found := findPageSpan(spans, id)
	if !found {
		return ConvertReport{}, fmt.Errorf("%w: id %d", ErrPageNotFound, id)
	}

	// The receipt is generated from the old page through the same logical
	// range reader used by segment recomputation.
	_, receipt, err := readLogicalRange(spans, span.start, span.end, "convert-layout")
	if err != nil {
		return ConvertReport{}, err
	}

	converted, err := ConvertPageLayout(old, target)
	if err != nil {
		return ConvertReport{}, err
	}
	equivalent, err := PagesHaveSameEffectiveBits(old, converted)
	if err != nil {
		return ConvertReport{}, err
	}
	if !equivalent {
		return ConvertReport{}, fmt.Errorf("internal error: conversion of page %d changed effective bits", id)
	}

	a.pages[id] = clonePage(converted)
	return ConvertReport{
		PageID:        id,
		OldLayout:     old.Layout,
		NewLayout:     target,
		OldDataLength: len(old.Data),
		NewDataLength: len(converted.Data),
		EffectiveBits: old.EffectiveBitLength(),
		Equivalent:    true,
		Receipt:       receipt,
	}, nil
}

// pageSpan is a page's position in the concatenated logical stream.
type pageSpan struct {
	id    uint64
	page  Page
	start int
	end   int
}

func (a *Archive) spansLocked() ([]pageSpan, int, error) {
	spans := make([]pageSpan, 0, len(a.order))
	position := 0
	for _, id := range a.order {
		p := a.pages[id]
		if err := p.Validate(); err != nil {
			return nil, 0, fmt.Errorf("page %d: %w", id, err)
		}
		length := p.EffectiveBitLength()
		spans = append(spans, pageSpan{
			id:    id,
			page:  p,
			start: position,
			end:   position + length,
		})
		position += length
	}
	return spans, position, nil
}

func findPageSpan(spans []pageSpan, id uint64) (pageSpan, bool) {
	for _, span := range spans {
		if span.id == id {
			return span, true
		}
	}
	return pageSpan{}, false
}

func readLogicalRange(spans []pageSpan, start, end int, operation string) (BitBuffer, ReadReceipt, error) {
	receipt := ReadReceipt{
		Operation: operation,
		StartBit:  start,
		EndBit:    end,
	}
	bits := make([]byte, 0, end-start)
	pageSeen := make(map[uint64]struct{})

	for _, span := range spans {
		if end <= span.start || start >= span.end {
			continue
		}

		localStart := maxInt(start, span.start) - span.start
		localEnd := minInt(end, span.end) - span.start
		pageBits, pageRead, err := extractPageRange(span.page, localStart, localEnd)
		if err != nil {
			return BitBuffer{}, receipt, fmt.Errorf("page %d: %w", span.id, err)
		}

		pageRead.PageID = span.id
		pageRead.GlobalStartBit = span.start + localStart
		pageRead.GlobalEndBit = span.start + localEnd
		receipt.Reads = append(receipt.Reads, pageRead)
		if _, seen := pageSeen[span.id]; !seen {
			pageSeen[span.id] = struct{}{}
			receipt.PagesRead = append(receipt.PagesRead, span.id)
		}
		bits = append(bits, pageBits...)
	}

	receipt.BitsRead = len(bits)
	return BitBuffer{bits: bits}, receipt, nil
}

// extractPageRange extracts canonical local bits [start,end) and records the
// coalesced Data byte offsets inspected while reading those bits.
func extractPageRange(p Page, start, end int) ([]byte, PageRead, error) {
	total := p.EffectiveBitLength()
	if start < 0 || end < start || end > total {
		return nil, PageRead{}, rangeErrorf("local range [%d,%d) outside page bit length %d", start, end, total)
	}

	bits := make([]byte, end-start)
	accessed := make(map[int]struct{})
	for i := start; i < end; i++ {
		offset, mask, err := pageBitLocation(p, i)
		if err != nil {
			return nil, PageRead{}, err
		}
		if p.Data[offset]&mask != 0 {
			bits[i-start] = 1
		}
		accessed[offset] = struct{}{}
	}

	offsets := make([]int, 0, len(accessed))
	for offset := range accessed {
		offsets = append(offsets, offset)
	}
	sort.Ints(offsets)

	ranges := make([]ByteRange, 0, len(offsets))
	for _, offset := range offsets {
		if len(ranges) == 0 || offset > ranges[len(ranges)-1].Offset+ranges[len(ranges)-1].Length {
			ranges = append(ranges, ByteRange{Offset: offset, Length: 1})
		} else {
			ranges[len(ranges)-1].Length++
		}
	}

	return bits, PageRead{
		Layout:        p.Layout,
		LocalStartBit: start,
		LocalEndBit:   end,
		Bits:          end - start,
		ByteRanges:    ranges,
	}, nil
}

func makeSegmentResult(index, start, end int, bits BitBuffer, spec SegmentSpec) SegmentResult {
	raw := spec.CRC.rawSumRange(bits.bits, 0, bits.Len())
	return SegmentResult{
		Index:     index,
		StartBit:  start,
		EndBit:    end,
		BitLength: end - start,
		Complete:  end-start == spec.SegmentBits,
		Remainder: raw,
		Checksum:  spec.CRC.Finalize(raw),
	}
}

func recomputePageFromSpans(spans []pageSpan, id uint64, spec SegmentSpec, operation string) (RecomputeReport, error) {
	span, ok := findPageSpan(spans, id)
	if !ok {
		return RecomputeReport{}, fmt.Errorf("%w: id %d", ErrPageNotFound, id)
	}

	report := RecomputeReport{PageID: id}
	total := 0
	if len(spans) > 0 {
		total = spans[len(spans)-1].end
	}
	if span.end == span.start {
		report.Receipt = ReadReceipt{
			Operation: operation,
			StartBit:  span.start,
			EndBit:    span.end,
			PagesRead: []uint64{id},
			Reads: []PageRead{{
				PageID:         id,
				Layout:         span.page.Layout,
				GlobalStartBit: span.start,
				GlobalEndBit:   span.end,
				LocalStartBit:  0,
				LocalEndBit:    0,
			}},
		}
		return report, nil
	}

	segmentBits := spec.SegmentBits
	firstSegment := span.start / segmentBits
	lastSegment := (span.end - 1) / segmentBits

	// Read the complete union of segments intersecting this page once. The
	// union is contiguous, so one range read gives every neighboring bit
	// needed to close segments that cross the page boundary.
	rangeStart := firstSegment * segmentBits
	rangeEnd := minInt((lastSegment+1)*segmentBits, total)
	bits, receipt, err := readLogicalRange(spans, rangeStart, rangeEnd, operation)
	if err != nil {
		return RecomputeReport{}, err
	}
	report.Receipt = receipt

	report.Segments = make([]SegmentResult, 0, lastSegment-firstSegment+1)
	for index := firstSegment; index <= lastSegment; index++ {
		segmentStart := index * segmentBits
		segmentEnd := minInt(segmentStart+segmentBits, total)
		localStart := segmentStart - rangeStart
		localEnd := segmentEnd - rangeStart
		chunk := BitBuffer{bits: bits.bits[localStart:localEnd]}
		report.Segments = append(report.Segments,
			makeSegmentResult(index, segmentStart, segmentEnd, chunk, spec))
	}
	return report, nil
}

func clonePage(p Page) Page {
	p.Data = cloneBytes(p.Data)
	return p
}
