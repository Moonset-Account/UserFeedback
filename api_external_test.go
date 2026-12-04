package pagecodec_test

import (
	"testing"

	"pagecodec"
)

// TestPublicAPIWorkflow exercises the library exactly as a downstream caller
// would: build records, encode with frequencies and a page cap, verify, and
// read records back through the public Layout/Page APIs.
func TestPublicAPIWorkflow(t *testing.T) {
	recs := []pagecodec.Record{
		{Addr: 1000, Value: 1},
		{Addr: 1001, Value: 2},
		{Addr: 1002, Value: 3},
		{Addr: 1003, Value: -4},
		{Addr: 1004, Value: 100000},
	}
	weights := []int64{10, 1, 1, 1, 100}

	layout, err := pagecodec.Encode(recs, weights, 128)
	if err != nil {
		t.Fatalf("Encode: %v", err)
	}
	if layout.PageCount() == 0 {
		t.Fatal("expected at least one page")
	}
	if err := layout.Verify(); err != nil {
		t.Fatalf("Verify: %v", err)
	}

	// Random read by global index.
	for i, want := range recs {
		got, err := layout.Read(i)
		if err != nil {
			t.Fatalf("Read(%d): %v", i, err)
		}
		if got != want {
			t.Fatalf("Read(%d) = %+v, want %+v", i, got, want)
		}
	}

	// Random read by logical address.
	got, idx, err := layout.ReadByAddr(1004)
	if err != nil || idx != 4 || got != recs[4] {
		t.Fatalf("ReadByAddr(1004) = %+v idx=%d err=%v", got, idx, err)
	}

	// Each encoded page is independently parseable and its directory exposes
	// the actual offsets.
	for pi, pr := range layout.Pages() {
		if len(pr.Bytes) > 128 {
			t.Fatalf("page %d exceeds cap: %d", pi, len(pr.Bytes))
		}
		page, err := pagecodec.DecodePage(pr.Bytes)
		if err != nil {
			t.Fatalf("DecodePage page %d: %v", pi, err)
		}
		recsFromPage, err := page.Records()
		if err != nil {
			t.Fatalf("page Records: %v", err)
		}
		want := recs[pr.Start:pr.End]
		if !recordsEqual(recsFromPage, want) {
			t.Fatalf("page %d records mismatch", pi)
		}
		if page.RestartCount() != len(pr.Restarts) {
			t.Fatalf("page %d restart count mismatch", pi)
		}
		for j, rp := range pr.Restarts {
			off, err := page.RestartOffset(j)
			if err != nil {
				t.Fatal(err)
			}
			if off != rp.Offset {
				t.Fatalf("page %d restart %d offset %d vs plan %d", pi, j, off, rp.Offset)
			}
		}
	}

	// Standalone EncodePage + DecodePage round trip.
	raw, offsets, err := pagecodec.EncodePage(recs, []int{0, 2})
	if err != nil {
		t.Fatal(err)
	}
	if len(offsets) != 2 || offsets[0] != 0 {
		t.Fatalf("bad offsets: %v", offsets)
	}
	page, err := pagecodec.DecodePage(raw)
	if err != nil {
		t.Fatal(err)
	}
	full, err := page.Records()
	if err != nil {
		t.Fatal(err)
	}
	if !recordsEqual(full, recs) {
		t.Fatal("standalone page round trip mismatch")
	}
}

func recordsEqual(a, b []pagecodec.Record) bool {
	if len(a) != len(b) {
		return false
	}
	for i := range a {
		if a[i] != b[i] {
			return false
		}
	}
	return true
}

func TestPublicAPIErrors(t *testing.T) {
	if _, err := pagecodec.Encode([]pagecodec.Record{{Addr: 1, Value: 0}}, nil, -1); err == nil {
		t.Error("negative page size must error")
	}
	if _, err := pagecodec.Encode(
		[]pagecodec.Record{{Addr: 2, Value: 0}, {Addr: 2, Value: 1}}, nil, 64); err == nil {
		t.Error("duplicate addresses must error")
	}
	if _, err := pagecodec.DecodePage(nil); err == nil {
		t.Error("nil page must error")
	}
}
