package archivevalid_test

import (
	"fmt"

	av "archivevalid"
)

// ExampleArchive_ConvertPage shows the minimal validate-and-convert flow.
// It is executed by go test and doubles as an executable API example.
func ExampleArchive_ConvertPage() {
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
		panic(err)
	}

	oldPage, err := av.EncodePage(1, 8, av.LayoutSampleWords, []uint64{1, 2, 3})
	if err != nil {
		panic(err)
	}
	id, err := archive.AddPage(oldPage)
	if err != nil {
		panic(err)
	}

	segments, err := archive.BuildSegments()
	if err != nil {
		panic(err)
	}
	converted, err := archive.ConvertPage(id, av.LayoutBitPlanes)
	if err != nil {
		panic(err)
	}

	fmt.Println(len(segments), converted.Equivalent, converted.Receipt.PagesRead)
	// Output: 2 true [1]
}
