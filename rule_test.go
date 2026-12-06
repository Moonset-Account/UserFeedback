package adpcmseam_test

import (
	"reflect"
	"testing"

	"adpcmseam"
)

func TestDefaultTablesMatchCanonicalIMA(t *testing.T) {
	r := adpcmseam.DefaultRule()
	if len(r.StepTable) != 89 {
		t.Fatalf("StepTable length = %d, want 89", len(r.StepTable))
	}
	if r.StepTable[0] != 7 || r.StepTable[88] != 32767 {
		t.Fatalf("step table endpoints wrong: [0]=%d [88]=%d", r.StepTable[0], r.StepTable[88])
	}
	wantDeltas := []int{-1, -1, -1, -1, 2, 4, 6, 8, -1, -1, -1, -1, 2, 4, 6, 8}
	if !reflect.DeepEqual(r.IndexDelta, wantDeltas) {
		t.Fatalf("IndexDelta = %v, want %v", r.IndexDelta, wantDeltas)
	}
	if r.SampleMin != -32768 || r.SampleMax != 32767 || r.IndexMin != 0 || r.IndexMax != 88 {
		t.Fatalf("default bounds wrong: %+v", r)
	}

	// DefaultRule must hand out independent slices.
	r2 := adpcmseam.DefaultRule()
	r.StepTable[0] = 999
	r.IndexDelta[0] = 999
	if r2.StepTable[0] != 7 || r2.IndexDelta[0] != -1 {
		t.Fatal("DefaultRule returned shared mutable table slices")
	}
}

// handVector is a single exact decoder vector computed from the canonical
// IMA formula at start index 0 (step=7, base term step>>3 == 0).
type handVector struct {
	name       string
	sample     int32
	index      int
	code       int
	wantSample int32
	wantIndex  int
}

func TestHandComputedVectorsAtIndexZero(t *testing.T) {
	r := adpcmseam.DefaultRule()
	vectors := []handVector{
		{"code0", 0, 0, 0, 0, 0},  // delta 0; index -1 truncated to 0
		{"code1", 0, 0, 1, 1, 0},  // step>>2 = 1
		{"code2", 0, 0, 2, 3, 0},  // step>>1 = 3
		{"code3", 0, 0, 3, 4, 0},  // 3+1
		{"code4", 0, 0, 4, 7, 2},  // step = 7; index +2
		{"code5", 0, 0, 5, 8, 4},  // 7 + 1; index +4
		{"code6", 0, 0, 6, 10, 6}, // 7 + 3; index +6
		{"code7", 0, 0, 7, 11, 8}, // 7 + 3 + 1; index +8
		{"code8", 0, 0, 8, 0, 0},  // negative zero magnitude
		{"code9", 0, 0, 9, -1, 0},
		{"code10", 0, 0, 10, -3, 0},
		{"code11", 0, 0, 11, -4, 0},
		{"code12", 0, 0, 12, -7, 2},
		{"code13", 0, 0, 13, -8, 4},
		{"code14", 0, 0, 14, -10, 6},
		{"code15", 0, 0, 15, -11, 8},
	}
	for _, v := range vectors {
		t.Run(v.name, func(t *testing.T) {
			got := r.Apply(adpcmseam.State{Sample: v.sample, Index: v.index}, v.code)
			if got.Sample != v.wantSample || got.Index != v.wantIndex {
				t.Fatalf("Apply(s=%d,idx=%d,code=%d) = (sample=%d,index=%d), want (sample=%d,index=%d)",
					v.sample, v.index, v.code, got.Sample, got.Index, v.wantSample, v.wantIndex)
			}
		})
	}
}

func TestUpdateOrderSampleUsesOldIndexThenIndexTable(t *testing.T) {
	r := adpcmseam.DefaultRule()
	// First code 4 at index 0 uses step table[0]=7 -> sample +7, then the
	// index table moves 0 -> 2. The second code 4 must therefore use
	// step table[2]=9 with delta 9+(9>>3)=10, giving sample 17 and index 4.
	path, err := adpcmseam.Replay(r, []int{4, 4}, adpcmseam.State{Sample: 0, Index: 0})
	if err != nil {
		t.Fatal(err)
	}
	want := []adpcmseam.State{
		{Sample: 0, Index: 0},
		{Sample: 7, Index: 2},
		{Sample: 17, Index: 4},
	}
	if !reflect.DeepEqual(path, want) {
		t.Fatalf("path = %+v, want %+v", path, want)
	}
}

func TestSaturationAndIndexTruncationBoundaries(t *testing.T) {
	r := adpcmseam.DefaultRule()

	cases := []struct {
		name       string
		start      adpcmseam.State
		code       int
		wantSample int32
		wantIndex  int
	}{
		{"positive saturation high code", adpcmseam.State{Sample: 32767, Index: 88}, 7, 32767, 88},
		{"positive saturation sign bit low", adpcmseam.State{Sample: 32767, Index: 88}, 4, 32767, 88},
		{"negative saturation", adpcmseam.State{Sample: -32768, Index: 88}, 12, -32768, 88},
		{"index lower truncation", adpcmseam.State{Sample: 0, Index: 0}, 0, 0, 0},
		// code 7 is the largest POSITIVE magnitude nibble (sign bit clear):
		// raw magnitude at index 88 is 4095+32767+16383+8191=61436, which
		// saturates sample 0 -> 32767; index 88+8=96 truncates to 88.
		{"positive max magnitude saturates from zero", adpcmseam.State{Sample: 0, Index: 88}, 7, 32767, 88},
		// code 15 is the largest NEGATIVE magnitude nibble (sign bit set):
		// 0-61436 saturates to -32768; index likewise truncates to 88.
		{"negative max magnitude saturates from zero", adpcmseam.State{Sample: 0, Index: 88}, 15, -32768, 88},
		// code 0 carries index delta -1 and the base step/8 term: at index 88
		// the sample moves +4095 while the index moves 88 -> 87 (in range).
		{"code0 at max index keeps base step/8", adpcmseam.State{Sample: 0, Index: 88}, 0, 4095, 87},
		{"code8 at max index negative base", adpcmseam.State{Sample: 0, Index: 88}, 8, -4095, 87},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			got := r.Apply(c.start, c.code)
			if got.Sample != c.wantSample || got.Index != c.wantIndex {
				t.Fatalf("Apply(%+v, code=%d) = (%d,%d), want (%d,%d)",
					c.start, c.code, got.Sample, got.Index, c.wantSample, c.wantIndex)
			}
			if got.Sample < r.SampleMin || got.Sample > r.SampleMax {
				t.Fatalf("sample %d outside saturation bounds", got.Sample)
			}
		})
	}
}

func TestReplayRejectsInvalidCodesAndBadRule(t *testing.T) {
	r := adpcmseam.DefaultRule()
	if _, err := adpcmseam.Replay(r, []int{16}, adpcmseam.State{}); err == nil {
		t.Fatal("expected error for code 16")
	}
	bad := adpcmseam.DefaultRule()
	bad.StepTable = bad.StepTable[:10]
	if _, err := adpcmseam.Replay(bad, []int{0}, adpcmseam.State{}); err == nil {
		t.Fatal("expected error for inconsistent rule")
	}
}

func TestNibblePackingRoundTripAndOrder(t *testing.T) {
	data := []byte{0x12, 0xAB}
	highFirst := adpcmseam.NibblesFromBytes(data, true)
	if want := []int{1, 2, 10, 11}; !reflect.DeepEqual(highFirst, want) {
		t.Fatalf("high-first nibbles = %v, want %v", highFirst, want)
	}
	lowFirst := adpcmseam.NibblesFromBytes(data, false)
	if want := []int{2, 1, 11, 10}; !reflect.DeepEqual(lowFirst, want) {
		t.Fatalf("low-first nibbles = %v, want %v", lowFirst, want)
	}
}
