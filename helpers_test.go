package printercache

import (
	"bytes"
	"testing"
)

// makePattern builds deterministic synthetic raster bytes so tests can verify
// strip reads, pre-erasure digests and cross-restart content identity without
// any real document or external data.
func makePattern(n int, seed byte) []byte {
	b := make([]byte, n)
	for i := range b {
		b[i] = byte((i*31 + int(seed)*17 + (i>>3)*7) & 0xff)
	}
	return b
}

func mustNewCache(t *testing.T, opts ...Option) (*Cache, string) {
	t.Helper()
	dir := t.TempDir()
	c, err := NewCache(dir, opts...)
	if err != nil {
		t.Fatalf("NewCache(%s): %v", dir, err)
	}
	t.Cleanup(func() { _ = c.Close() })
	return c, dir
}

func mustRegister(t *testing.T, c *Cache, docID string, pages ...[]byte) {
	t.Helper()
	if err := c.RegisterDocument(docID, pages); err != nil {
		t.Fatalf("RegisterDocument(%s): %v", docID, err)
	}
}

func mustStartTask(t *testing.T, c *Cache, taskID, docID string) {
	t.Helper()
	if err := c.StartTask(taskID, docID); err != nil {
		t.Fatalf("StartTask(%s,%s): %v", taskID, docID, err)
	}
}

// findSlotView returns the maintenance slot view backing a logical doc page.
func findSlotView(t *testing.T, c *Cache, docID string, pageNo int) SlotView {
	t.Helper()
	mv := c.MaintenanceSnapshot()
	for _, s := range mv.Slots {
		if s.DocID == docID && s.DocPageNo == pageNo {
			return s
		}
	}
	t.Fatalf("no slot for doc %q page %d; snapshot: %+v", docID, pageNo, mv.Slots)
	return SlotView{}
}

func findSlotByID(t *testing.T, c *Cache, slotID string) SlotView {
	t.Helper()
	for _, s := range c.MaintenanceSnapshot().Slots {
		if s.SlotID == slotID {
			return s
		}
	}
	t.Fatalf("slot %s not found", slotID)
	return SlotView{}
}

func findRequest(t *testing.T, c *Cache, requestID string) RequestView {
	t.Helper()
	for _, r := range c.Requests() {
		if r.RequestID == requestID {
			return r
		}
	}
	t.Fatalf("request %s not found", requestID)
	return RequestView{}
}

func assertBytesEqual(t *testing.T, got, want []byte, what string) {
	t.Helper()
	if !bytes.Equal(got, want) {
		t.Fatalf("%s bytes mismatch: got %d bytes, want %d", what, len(got), len(want))
	}
}

func assertRangesEqual(t *testing.T, got, want []Range, what string) {
	t.Helper()
	gotN := normalizeRanges(got)
	wantN := normalizeRanges(want)
	if len(gotN) != len(wantN) {
		t.Fatalf("%s = %v, want %v", what, gotN, wantN)
	}
	for i := range wantN {
		if gotN[i] != wantN[i] {
			t.Fatalf("%s = %v, want %v", what, gotN, wantN)
		}
	}
}
