package archivevalid_test

import (
	"errors"
	"math/rand"
	"reflect"
	"testing"

	av "archivevalid"
)

func testMask(width int) uint64 {
	if width == 64 {
		return ^uint64(0)
	}
	return (uint64(1) << uint(width)) - 1
}

func deterministicSamples(r *rand.Rand, width, n int) []uint64 {
	samples := make([]uint64, n)
	mask := testMask(width)
	for i := range samples {
		if width == 64 {
			samples[i] = r.Uint64()
		} else {
			samples[i] = r.Uint64() & mask
		}
	}
	return samples
}

func requireSegmentsEqual(t *testing.T, want, got []av.SegmentResult) {
	t.Helper()
	if !reflect.DeepEqual(want, got) {
		t.Fatalf("segment groups differ\nwant: %#v\ngot:  %#v", want, got)
	}
}

func testSegmentSpec(segmentBits int, order av.BitOrder) av.SegmentSpec {
	return av.SegmentSpec{
		SegmentBits: segmentBits,
		CRC: av.CRCConfig{
			Width:    16,
			Poly:     0x1021,
			Init:     0x1234,
			BitOrder: order,
		},
	}
}

func TestLayoutRoundTripAndEffectiveBits(t *testing.T) {
	widths := []int{1, 2, 3, 7, 8, 9, 12, 15, 16, 17, 31, 32, 33, 64}
	counts := []int{0, 1, 2, 7, 8, 9, 15, 16, 17, 33}
	r := rand.New(rand.NewSource(0xA17E))

	for _, width := range widths {
		for _, n := range counts {
			samples := deterministicSamples(r, width, n)

			samplePage, err := av.EncodePage(1, width, av.LayoutSampleWords, samples)
			if err != nil {
				t.Fatalf("EncodePage sample W=%d N=%d: %v", width, n, err)
			}
			planePage, err := av.EncodePage(1, width, av.LayoutBitPlanes, samples)
			if err != nil {
				t.Fatalf("EncodePage planes W=%d N=%d: %v", width, n, err)
			}

			if err := samplePage.Validate(); err != nil {
				t.Fatalf("sample page W=%d N=%d invalid: %v", width, n, err)
			}
			if err := planePage.Validate(); err != nil {
				t.Fatalf("plane page W=%d N=%d invalid: %v", width, n, err)
			}

			if got, err := av.DecodeSamples(samplePage); err != nil {
				t.Fatalf("DecodeSamples sample W=%d N=%d: %v", width, n, err)
			} else if !reflect.DeepEqual(got, samples) {
				t.Fatalf("sample round trip W=%d N=%d\nwant %#v\ngot  %#v", width, n, samples, got)
			}
			if got, err := av.DecodeSamples(planePage); err != nil {
				t.Fatalf("DecodeSamples planes W=%d N=%d: %v", width, n, err)
			} else if !reflect.DeepEqual(got, samples) {
				t.Fatalf("plane round trip W=%d N=%d\nwant %#v\ngot  %#v", width, n, samples, got)
			}

			equivalent, err := av.PagesHaveSameEffectiveBits(samplePage, planePage)
			if err != nil {
				t.Fatalf("PagesHaveSameEffectiveBits W=%d N=%d: %v", width, n, err)
			}
			if !equivalent {
				t.Fatalf("layouts differ in effective bits W=%d N=%d", width, n)
			}

			wantBits, err := av.SamplesToBitBuffer(samples, width)
			if err != nil {
				t.Fatalf("SamplesToBitBuffer W=%d N=%d: %v", width, n, err)
			}
			sampleBits, _ := samplePage.EffectiveBits()
			planeBits, _ := planePage.EffectiveBits()
			if !sampleBits.Equal(wantBits) || !planeBits.Equal(wantBits) {
				t.Fatalf("effective bit stream mismatch W=%d N=%d", width, n)
			}

			toPlane, err := av.ConvertPageLayout(samplePage, av.LayoutBitPlanes)
			if err != nil {
				t.Fatalf("sample->plane W=%d N=%d: %v", width, n, err)
			}
			backToSample, err := av.ConvertPageLayout(planePage, av.LayoutSampleWords)
			if err != nil {
				t.Fatalf("plane->sample W=%d N=%d: %v", width, n, err)
			}
			if eq, _ := av.PagesHaveSameEffectiveBits(toPlane, planePage); !eq {
				t.Fatalf("converted sample->plane differs W=%d N=%d", width, n)
			}
			if eq, _ := av.PagesHaveSameEffectiveBits(backToSample, samplePage); !eq {
				t.Fatalf("converted plane->sample differs W=%d N=%d", width, n)
			}
		}
	}
}

func TestSameEffectiveStreamGivesSameSegmentCRCsBothOrders(t *testing.T) {
	samples := []uint64{0x000, 0x123, 0xABC, 0xFFF, 0x555} // 12-bit words
	specs := []av.SegmentSpec{
		testSegmentSpec(11, av.BitOrderMSBFirst),
		testSegmentSpec(11, av.BitOrderLSBFirst),
		{
			SegmentBits: 7,
			CRC:         av.CRCConfig{Width: 8, Poly: 0x07, Init: 0xA5, BitOrder: av.BitOrderMSBFirst},
		},
		{
			SegmentBits: 13,
			CRC:         av.CRCConfig{Width: 8, Poly: 0x31, Init: 0x00, BitOrder: av.BitOrderLSBFirst},
		},
	}

	samplePage, err := av.EncodePage(7, 12, av.LayoutSampleWords, samples)
	if err != nil {
		t.Fatal(err)
	}
	planePage, err := av.EncodePage(7, 12, av.LayoutBitPlanes, samples)
	if err != nil {
		t.Fatal(err)
	}

	for i, spec := range specs {
		want, err := av.ComputePageSegments(samplePage, spec)
		if err != nil {
			t.Fatalf("spec %d sample segments: %v", i, err)
		}
		got, err := av.ComputePageSegments(planePage, spec)
		if err != nil {
			t.Fatalf("spec %d plane segments: %v", i, err)
		}
		requireSegmentsEqual(t, want, got)

		if spec.SegmentBits == 11 {
			if len(want) != 6 { // 60 bits => five full 11-bit segments plus 5 tail bits.
				t.Fatalf("expected 6 segments, got %d: %#v", len(want), want)
			}
			for j, result := range want {
				if result.Index != j || result.StartBit != j*11 {
					t.Fatalf("bad segment coordinates: %#v", result)
				}
				wantLength := 11
				if j == 5 {
					wantLength = 5
				}
				if result.BitLength != wantLength || result.Complete != (wantLength == 11) {
					t.Fatalf("bad segment length/complete at %d: %#v", j, result)
				}
			}
		}
	}
}

func TestPaddingMutationsDoNotChangeLogicalSegments(t *testing.T) {
	samples := []uint64{0x000, 0xABC, 0xFFF} // W=12, N=3.
	spec := testSegmentSpec(13, av.BitOrderMSBFirst)

	samplePage, err := av.EncodePage(1, 12, av.LayoutSampleWords, samples)
	if err != nil {
		t.Fatal(err)
	}
	planePage, err := av.EncodePage(1, 12, av.LayoutBitPlanes, samples)
	if err != nil {
		t.Fatal(err)
	}
	wantSample, err := av.ComputePageSegments(samplePage, spec)
	if err != nil {
		t.Fatal(err)
	}
	wantPlane, err := av.ComputePageSegments(planePage, spec)
	if err != nil {
		t.Fatal(err)
	}

	// Sample-words: each 12-bit word occupies two big-endian bytes. The high
	// nibble of the first byte is outside the 12 valid bits.
	mutatedSample := clonePageForTest(samplePage)
	for i := 0; i < mutatedSample.ValidSamples; i++ {
		mutatedSample.Data[2*i] |= 0xF0
	}
	mutatedSample.Data = append(mutatedSample.Data, make([]byte, 32)...)
	for i := len(samplePage.Data); i < len(mutatedSample.Data); i++ {
		mutatedSample.Data[i] = byte(i*31 + 7)
	}
	gotSample, err := av.ComputePageSegments(mutatedSample, spec)
	if err != nil {
		t.Fatalf("segments after sample padding mutation: %v", err)
	}
	requireSegmentsEqual(t, wantSample, gotSample)
	if eq, err := av.PagesHaveSameEffectiveBits(samplePage, mutatedSample); err != nil || !eq {
		t.Fatalf("sample padding changed effective bits: eq=%v err=%v", eq, err)
	}

	// Bit-planes: N=3 means each plane byte uses only its top three bits;
	// the low five bits are padding in every plane's tail byte.
	mutatedPlane := clonePageForTest(planePage)
	for i := range mutatedPlane.Data {
		mutatedPlane.Data[i] |= 0x1F
	}
	mutatedPlane.Data = append(mutatedPlane.Data, []byte{0xDE, 0xAD, 0xBE, 0xEF}...)
	gotPlane, err := av.ComputePageSegments(mutatedPlane, spec)
	if err != nil {
		t.Fatalf("segments after plane padding mutation: %v", err)
	}
	requireSegmentsEqual(t, wantPlane, gotPlane)
	if eq, err := av.PagesHaveSameEffectiveBits(planePage, mutatedPlane); err != nil || !eq {
		t.Fatalf("plane padding changed effective bits: eq=%v err=%v", eq, err)
	}

	// The two padded physical pages still agree logically.
	equivalent, err := av.PagesHaveSameEffectiveBits(mutatedSample, mutatedPlane)
	if err != nil {
		t.Fatal(err)
	}
	if !equivalent {
		t.Fatal("padded sample-word and bit-plane pages do not restore same stream")
	}
}

func TestPageValidationErrors(t *testing.T) {
	valid := av.Page{Version: 1, WordBits: 8, ValidSamples: 1, Layout: av.LayoutSampleWords, Data: []byte{0x42}}

	if err := valid.Validate(); err != nil {
		t.Fatalf("valid page rejected: %v", err)
	}

	cases := []struct {
		name string
		page av.Page
		want error
	}{
		{"zero width", av.Page{WordBits: 0, ValidSamples: 1, Layout: av.LayoutSampleWords, Data: []byte{}}, av.ErrInvalidPage},
		{"width too large", av.Page{WordBits: 65, ValidSamples: 1, Layout: av.LayoutSampleWords, Data: []byte{}}, av.ErrInvalidPage},
		{"negative count", av.Page{WordBits: 8, ValidSamples: -1, Layout: av.LayoutSampleWords}, av.ErrInvalidPage},
		{"bad layout", av.Page{WordBits: 8, ValidSamples: 1, Layout: 99, Data: []byte{}}, av.ErrInvalidPage},
		{"short sample data", av.Page{WordBits: 16, ValidSamples: 2, Layout: av.LayoutSampleWords, Data: []byte{1, 2, 3}}, av.ErrInvalidPage},
		{"short plane data", av.Page{WordBits: 8, ValidSamples: 9, Layout: av.LayoutBitPlanes, Data: make([]byte, 7)}, av.ErrInvalidPage},
		{"overflowing sample count", av.Page{WordBits: 64, ValidSamples: 1 << 62, Layout: av.LayoutSampleWords}, av.ErrInvalidPage},
		{"overflowing plane count", av.Page{WordBits: 1, ValidSamples: 1<<63 - 1, Layout: av.LayoutBitPlanes}, av.ErrInvalidPage},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			err := tc.page.Validate()
			if !errors.Is(err, tc.want) {
				t.Fatalf("Validate error = %v, want errors.Is %v", err, tc.want)
			}
		})
	}

	_, err := av.EncodePage(1, 8, av.LayoutSampleWords, []uint64{0x100})
	if !errors.Is(err, av.ErrInvalidPage) {
		t.Fatalf("overflow encode error = %v, want ErrInvalidPage", err)
	}
}

func clonePageForTest(p av.Page) av.Page {
	data := append([]byte(nil), p.Data...)
	p.Data = data
	return p
}
