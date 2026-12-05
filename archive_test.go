package archivevalid_test

import (
	"errors"
	"reflect"
	"testing"

	av "archivevalid"
)

func mustEncodePage(t *testing.T, version uint32, width int, layout av.Layout, samples []uint64) av.Page {
	t.Helper()
	p, err := av.EncodePage(version, width, layout, samples)
	if err != nil {
		t.Fatalf("EncodePage(%s, W=%d, N=%d): %v", layout, width, len(samples), err)
	}
	return p
}

func pageReadByID(t *testing.T, receipt av.ReadReceipt, id uint64) av.PageRead {
	t.Helper()
	for _, read := range receipt.Reads {
		if read.PageID == id {
			return read
		}
	}
	t.Fatalf("receipt %+v does not contain page %d", receipt, id)
	return av.PageRead{}
}

func intsEqual(want, got []int) bool {
	return reflect.DeepEqual(want, got)
}

func TestSegmentCrossesPageBoundaryAndRangeReceipt(t *testing.T) {
	spec := av.SegmentSpec{
		SegmentBits: 13,
		CRC: av.CRCConfig{
			Width:    16,
			Poly:     0x1021,
			Init:     0xFFFF,
			BitOrder: av.BitOrderMSBFirst,
		},
	}
	archive, err := av.NewArchive(spec)
	if err != nil {
		t.Fatal(err)
	}

	page1 := mustEncodePage(t, 1, 8, av.LayoutSampleWords, []uint64{0x01, 0x02, 0x03})
	page2 := mustEncodePage(t, 1, 8, av.LayoutSampleWords, []uint64{0x04, 0x05})
	if err := archive.AddPageWithID(1, page1); err != nil {
		t.Fatal(err)
	}
	if err := archive.AddPageWithID(2, page2); err != nil {
		t.Fatal(err)
	}

	bits1, err := page1.EffectiveBits()
	if err != nil {
		t.Fatal(err)
	}
	bits2, err := page2.EffectiveBits()
	if err != nil {
		t.Fatal(err)
	}
	combinedBits := append(bits1.Bits(), bits2.Bits()...)
	combined, err := av.NewBitBuffer(combinedBits)
	if err != nil {
		t.Fatal(err)
	}
	wantAll, err := av.ComputeSegments(combined, spec)
	if err != nil {
		t.Fatal(err)
	}
	gotAll, err := archive.BuildSegments()
	if err != nil {
		t.Fatal(err)
	}
	requireSegmentsEqual(t, wantAll, gotAll)
	if len(wantAll) != 4 {
		t.Fatalf("expected segments lengths 13,13,13,1, got %#v", wantAll)
	}
	if wantAll[1].StartBit != 13 || wantAll[1].EndBit != 26 {
		t.Fatalf("segment 1 does not straddle page boundary at bit 24: %#v", wantAll[1])
	}

	segment1, receipt, err := archive.RecomputeSegment(1)
	if err != nil {
		t.Fatal(err)
	}
	if segment1 != wantAll[1] {
		t.Fatalf("RecomputeSegment(1) = %#v, want %#v", segment1, wantAll[1])
	}
	if receipt.BitsRead != 13 || !receipt.ContainsPage(1) || !receipt.ContainsPage(2) {
		t.Fatalf("segment receipt scope wrong: %+v", receipt)
	}
	read1 := pageReadByID(t, receipt, 1)
	read2 := pageReadByID(t, receipt, 2)
	if read1.GlobalStartBit != 13 || read1.GlobalEndBit != 24 || read1.LocalStartBit != 13 || read1.LocalEndBit != 24 {
		t.Fatalf("page 1 segment read range wrong: %+v", read1)
	}
	if read2.GlobalStartBit != 24 || read2.GlobalEndBit != 26 || read2.LocalStartBit != 0 || read2.LocalEndBit != 2 {
		t.Fatalf("page 2 segment read range wrong: %+v", read2)
	}

	recomputePage1, err := archive.RecomputePage(1)
	if err != nil {
		t.Fatal(err)
	}
	if got := segmentIndexes(recomputePage1.Segments); !intsEqual([]int{0, 1}, got) {
		t.Fatalf("page 1 intersects segments %v, want [0 1]", got)
	}
	if !reflect.DeepEqual(recomputePage1.Segments, wantAll[0:2]) {
		t.Fatalf("page 1 recomputation differs from full build")
	}
	if !reflect.DeepEqual(recomputePage1.Receipt.PagesRead, []uint64{1, 2}) {
		t.Fatalf("page 1 receipt pages = %v, want [1 2]", recomputePage1.Receipt.PagesRead)
	}

	recomputePage2, err := archive.RecomputePage(2)
	if err != nil {
		t.Fatal(err)
	}
	if got := segmentIndexes(recomputePage2.Segments); !intsEqual([]int{1, 2, 3}, got) {
		t.Fatalf("page 2 intersects segments %v, want [1 2 3]", got)
	}
	if !reflect.DeepEqual(recomputePage2.Segments, wantAll[1:4]) {
		t.Fatalf("page 2 recomputation differs from full build")
	}

	rangeBits, rangeReceipt, err := archive.ReadRange(20, 30)
	if err != nil {
		t.Fatal(err)
	}
	if !reflect.DeepEqual(rangeBits.Bits(), combinedBits[20:30]) {
		t.Fatalf("ReadRange(20,30) bits mismatch")
	}
	if rangeReceipt.BitsRead != 10 || !reflect.DeepEqual(rangeReceipt.PagesRead, []uint64{1, 2}) {
		t.Fatalf("range receipt wrong: %+v", rangeReceipt)
	}
	rangePage1 := pageReadByID(t, rangeReceipt, 1)
	if !reflect.DeepEqual(rangePage1.ByteRanges, []av.ByteRange{{Offset: 2, Length: 1}}) {
		t.Fatalf("page 1 exact byte ranges = %+v", rangePage1.ByteRanges)
	}
	rangePage2 := pageReadByID(t, rangeReceipt, 2)
	if !reflect.DeepEqual(rangePage2.ByteRanges, []av.ByteRange{{Offset: 0, Length: 1}}) {
		t.Fatalf("page 2 exact byte ranges = %+v", rangePage2.ByteRanges)
	}

	if _, _, err := archive.ReadRange(0, 41); !errors.Is(err, av.ErrRangeOutOfBounds) {
		t.Fatalf("out-of-range error = %v, want ErrRangeOutOfBounds", err)
	}
	if _, _, err := archive.RecomputeSegment(4); !errors.Is(err, av.ErrRangeOutOfBounds) {
		t.Fatalf("bad segment error = %v, want ErrRangeOutOfBounds", err)
	}
}

func TestSameLengthReplacementRecomputesOnlyIntersectingSegments(t *testing.T) {
	spec := av.SegmentSpec{
		SegmentBits: 32,
		CRC:         av.CRCConfig{Width: 16, Poly: 0x8005, Init: 0x0000, BitOrder: av.BitOrderMSBFirst},
	}
	archive, err := av.NewArchive(spec)
	if err != nil {
		t.Fatal(err)
	}

	pages := make([]av.Page, 4)
	for pageIndex := 0; pageIndex < 4; pageIndex++ {
		samples := make([]uint64, 8)
		for i := range samples {
			samples[i] = uint64(pageIndex*10 + i + 1)
		}
		pages[pageIndex] = mustEncodePage(t, 1, 8, av.LayoutSampleWords, samples)
		if err := archive.AddPageWithID(uint64(pageIndex+1), pages[pageIndex]); err != nil {
			t.Fatal(err)
		}
	}

	before, err := archive.BuildSegments()
	if err != nil {
		t.Fatal(err)
	}
	if len(before) != 8 { // 256 bits / 32 = 8 aligned segments.
		t.Fatalf("expected 8 segments, got %d", len(before))
	}

	oldPage := pages[1] // ID 2, logical interval [64,128).
	oldSamples, err := av.DecodeSamples(oldPage)
	if err != nil {
		t.Fatal(err)
	}
	modifiedSamples := append([]uint64(nil), oldSamples...)
	modifiedSamples[0] = 0x55
	replacement := mustEncodePage(t, oldPage.Version, oldPage.WordBits, oldPage.Layout, modifiedSamples)
	if len(replacement.Data) != len(oldPage.Data) {
		t.Fatalf("test setup length mismatch: %d vs %d", len(replacement.Data), len(oldPage.Data))
	}

	report, err := archive.ReplacePageBytes(2, replacement.Data)
	if err != nil {
		t.Fatal(err)
	}
	if report.OldDataLength != 8 || report.NewDataLength != 8 {
		t.Fatalf("replace lengths = %d/%d, want 8/8", report.OldDataLength, report.NewDataLength)
	}
	if !reflect.DeepEqual(report.Recomputed.Receipt.PagesRead, []uint64{2}) {
		t.Fatalf("replacement receipt read pages %v, want only [2]", report.Recomputed.Receipt.PagesRead)
	}
	if got := segmentIndexes(report.Recomputed.Segments); !intsEqual([]int{2, 3}, got) {
		t.Fatalf("recomputed indices %v, want [2 3]", got)
	}

	after, err := archive.BuildSegments()
	if err != nil {
		t.Fatal(err)
	}
	for i := range before {
		switch i {
		case 2, 3:
			gotResult := report.Recomputed.Segments[i-2]
			if !reflect.DeepEqual(after[i], gotResult) {
				t.Fatalf("reported segment %d does not match full rebuild", i)
			}
		default:
			if !reflect.DeepEqual(after[i], before[i]) {
				t.Fatalf("unrelated segment %d changed after replacing page 2", i)
			}
		}
	}

	// A same-length contract is enforced even for a one-byte different body.
	if _, err := archive.ReplacePageBytes(1, []byte{0}); !errors.Is(err, av.ErrLengthMismatch) {
		t.Fatalf("short replacement error = %v, want ErrLengthMismatch", err)
	}
	if _, err := archive.ReplacePage(1, av.Page{
		Version: 1, WordBits: 8, ValidSamples: 8, Layout: av.LayoutSampleWords, Data: make([]byte, 63),
	}); !errors.Is(err, av.ErrLengthMismatch) {
		t.Fatalf("ReplacePage length error = %v, want ErrLengthMismatch", err)
	}
}

func TestConvertLayoutReadsOnlyPageAndPreservesSegments(t *testing.T) {
	spec := av.SegmentSpec{
		SegmentBits: 16,
		CRC:         av.CRCConfig{Width: 8, Poly: 0x31, Init: 0xFF, BitOrder: av.BitOrderMSBFirst},
	}
	archive, err := av.NewArchive(spec)
	if err != nil {
		t.Fatal(err)
	}

	original := make([]av.Page, 3)
	for i := 0; i < 3; i++ {
		samples := []uint64{uint64(0x10 + i), uint64(0x20 + i), uint64(0x30 + i), uint64(0x40 + i)}
		original[i] = mustEncodePage(t, 11, 8, av.LayoutSampleWords, samples)
		if err := archive.AddPageWithID(uint64(i+1), original[i]); err != nil {
			t.Fatal(err)
		}
	}
	before, err := archive.BuildSegments()
	if err != nil {
		t.Fatal(err)
	}

	report, err := archive.ConvertPage(2, av.LayoutBitPlanes)
	if err != nil {
		t.Fatal(err)
	}
	if !report.Equivalent || report.OldLayout != av.LayoutSampleWords || report.NewLayout != av.LayoutBitPlanes {
		t.Fatalf("bad conversion report: %+v", report)
	}
	if report.OldDataLength != 4 || report.NewDataLength != 8 {
		t.Fatalf("conversion lengths old=%d new=%d, want 4/8", report.OldDataLength, report.NewDataLength)
	}
	if !reflect.DeepEqual(report.Receipt.PagesRead, []uint64{2}) || len(report.Receipt.Reads) != 1 {
		t.Fatalf("conversion receipt must touch only page 2: %+v", report.Receipt)
	}
	converted, ok := archive.GetPage(2)
	if !ok || converted.Layout != av.LayoutBitPlanes || len(converted.Data) != 8 {
		t.Fatalf("stored converted page wrong: ok=%v page=%+v", ok, converted)
	}
	equivalent, err := av.PagesHaveSameEffectiveBits(original[1], converted)
	if err != nil || !equivalent {
		t.Fatalf("converted page not equivalent: eq=%v err=%v", equivalent, err)
	}

	afterPlane, err := archive.BuildSegments()
	if err != nil {
		t.Fatal(err)
	}
	requireSegmentsEqual(t, before, afterPlane)

	back, err := archive.ConvertPage(2, av.LayoutSampleWords)
	if err != nil {
		t.Fatal(err)
	}
	if back.NewDataLength != 4 || !back.Equivalent {
		t.Fatalf("convert back report wrong: %+v", back)
	}
	afterBack, err := archive.BuildSegments()
	if err != nil {
		t.Fatal(err)
	}
	requireSegmentsEqual(t, before, afterBack)
}

func TestConvertPaddedPageIgnoresPaddingAndReadsOnePage(t *testing.T) {
	spec := av.SegmentSpec{
		SegmentBits: 9,
		CRC:         av.CRCConfig{Width: 16, Poly: 0x1021, Init: 0x0000, BitOrder: av.BitOrderLSBFirst},
	}
	archive, err := av.NewArchive(spec)
	if err != nil {
		t.Fatal(err)
	}

	padded := mustEncodePage(t, 3, 12, av.LayoutSampleWords, []uint64{0x123, 0x456})
	for i := 0; i < len(padded.Data); i++ {
		padded.Data[i] |= 0xF0 // Mutate non-logical high nibble padding in each word.
	}
	padded.Data = append(padded.Data, []byte("tail-padding-bytes")...)
	if err := archive.AddPageWithID(7, padded); err != nil {
		t.Fatal(err)
	}

	before, err := archive.BuildSegments()
	if err != nil {
		t.Fatal(err)
	}
	report, err := archive.ConvertPage(7, av.LayoutBitPlanes)
	if err != nil {
		t.Fatal(err)
	}
	if !report.Equivalent {
		t.Fatal("padded page conversion reported non-equivalent")
	}
	if report.OldDataLength != len(padded.Data) || report.NewDataLength != 12 {
		t.Fatalf("lengths old=%d new=%d; want %d/12", report.OldDataLength, report.NewDataLength, len(padded.Data))
	}
	if !reflect.DeepEqual(report.Receipt.PagesRead, []uint64{7}) {
		t.Fatalf("padded conversion read pages %v", report.Receipt.PagesRead)
	}
	after, err := archive.BuildSegments()
	if err != nil {
		t.Fatal(err)
	}
	requireSegmentsEqual(t, before, after)
}

func TestSingleBitRangeReceiptReportsExactByte(t *testing.T) {
	spec := av.SegmentSpec{SegmentBits: 8, CRC: av.CRCConfig{Width: 8, Poly: 0x07}}
	archive, err := av.NewArchive(spec)
	if err != nil {
		t.Fatal(err)
	}
	page := mustEncodePage(t, 1, 12, av.LayoutSampleWords, []uint64{0xABC})
	if _, err := archive.AddPage(page); err != nil {
		t.Fatal(err)
	}
	bits, receipt, err := archive.ReadRange(0, 1)
	if err != nil {
		t.Fatal(err)
	}
	if bits.BitAt(0) != 1 {
		t.Fatalf("first canonical bit of 0xABC = %d, want 1", bits.BitAt(0))
	}
	if got := receipt.Reads[0].ByteRanges; !reflect.DeepEqual(got, []av.ByteRange{{Offset: 0, Length: 1}}) {
		t.Fatalf("one-bit read byte ranges = %+v, want offset 0 length 1", got)
	}
}

func TestArchiveInterleavesLayoutsAndSharesSegmentGrid(t *testing.T) {
	spec := testSegmentSpec(17, av.BitOrderMSBFirst)
	archive, err := av.NewArchive(spec)
	if err != nil {
		t.Fatal(err)
	}

	layouts := []av.Layout{
		av.LayoutSampleWords,
		av.LayoutBitPlanes,
		av.LayoutSampleWords,
		av.LayoutBitPlanes,
	}
	counts := []int{3, 5, 2, 4}
	allBits := make([]byte, 0)

	for i, layout := range layouts {
		samples := make([]uint64, counts[i])
		for j := range samples {
			samples[j] = uint64((i+1)*0x100+j*0x37) & 0x3FF // 10-bit values
		}
		page := mustEncodePage(t, uint32(i+1), 10, layout, samples)
		if err := archive.AddPageWithID(uint64(i+1), page); err != nil {
			t.Fatal(err)
		}
		bits, err := page.EffectiveBits()
		if err != nil {
			t.Fatal(err)
		}
		allBits = append(allBits, bits.Bits()...)
	}

	combined, err := av.NewBitBuffer(allBits)
	if err != nil {
		t.Fatal(err)
	}
	want, err := av.ComputeSegments(combined, spec)
	if err != nil {
		t.Fatal(err)
	}
	got, err := archive.BuildSegments()
	if err != nil {
		t.Fatal(err)
	}
	requireSegmentsEqual(t, want, got)

	// Every localized page recomputation must return the same global residues
	// as the full interleaved-layout volume.
	for id := uint64(1); id <= 4; id++ {
		report, err := archive.RecomputePage(id)
		if err != nil {
			t.Fatalf("RecomputePage(%d): %v", id, err)
		}
		if len(report.Segments) == 0 {
			t.Fatalf("page %d intersects no segments", id)
		}
		for _, result := range report.Segments {
			if !reflect.DeepEqual(result, want[result.Index]) {
				t.Fatalf("page %d recomputed segment %d differs from global build", id, result.Index)
			}
		}
		if !report.Receipt.ContainsPage(id) {
			t.Fatalf("page %d recomputation receipt does not contain the page itself: %+v", id, report.Receipt)
		}
		targetRead := pageReadByID(t, report.Receipt, id)
		if targetRead.Layout != layouts[id-1] {
			t.Fatalf("page %d receipt layout = %s, want %s", id, targetRead.Layout, layouts[id-1])
		}
	}
}

func TestEmptyVolumeAndZeroSamplePage(t *testing.T) {
	spec := av.SegmentSpec{SegmentBits: 8, CRC: av.CRCConfig{Width: 8, Poly: 0x07}}
	archive, err := av.NewArchive(spec)
	if err != nil {
		t.Fatal(err)
	}
	segments, err := archive.BuildSegments()
	if err != nil {
		t.Fatal(err)
	}
	if len(segments) != 0 {
		t.Fatalf("empty archive produced %d segments", len(segments))
	}
	if _, _, err := archive.ReadRange(0, 0); err != nil {
		t.Fatalf("empty ReadRange(0,0): %v", err)
	}
	if _, _, err := archive.RecomputeSegment(0); !errors.Is(err, av.ErrRangeOutOfBounds) {
		t.Fatalf("empty RecomputeSegment error = %v", err)
	}

	zeroPage := av.Page{Version: 1, WordBits: 8, ValidSamples: 0, Layout: av.LayoutBitPlanes}
	id, err := archive.AddPage(zeroPage)
	if err != nil {
		t.Fatal(err)
	}
	if total, err := archive.TotalBits(); err != nil || total != 0 {
		t.Fatalf("zero-sample total = %d, err=%v", total, err)
	}
	report, err := archive.RecomputePage(id)
	if err != nil {
		t.Fatal(err)
	}
	if len(report.Segments) != 0 || !report.Receipt.ContainsPage(id) {
		t.Fatalf("zero-sample page report wrong: %+v", report)
	}
}

func segmentIndexes(results []av.SegmentResult) []int {
	indexes := make([]int, len(results))
	for i, result := range results {
		indexes[i] = result.Index
	}
	return indexes
}
