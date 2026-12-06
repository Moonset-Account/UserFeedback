package printercache

import (
	"encoding/json"
	"errors"
	"strings"
	"testing"
)

func TestMultipleDocumentsAndSharedPageDeduplication(t *testing.T) {
	c, _ := mustNewCache(t)
	docAPages := [][]byte{makePattern(64, 0x10), makePattern(96, 0x20)}
	docBPages := [][]byte{makePattern(48, 0x30)}
	mustRegister(t, c, "docA", docAPages...)
	mustRegister(t, c, "docB", docBPages...)

	// Two copies (tasks) of the same document plus a different document.
	mustStartTask(t, c, "copy-1", "docA")
	mustStartTask(t, c, "copy-2", "docA")
	mustStartTask(t, c, "job-B", "docB")

	h1, err := c.FetchPage("copy-1", 0)
	if err != nil {
		t.Fatalf("FetchPage copy-1 p0: %v", err)
	}
	h2, err := c.FetchPage("copy-2", 0)
	if err != nil {
		t.Fatalf("FetchPage copy-2 p0: %v", err)
	}
	assertBytesEqual(t, h1.Data, docAPages[0], "shared page copy-1")
	assertBytesEqual(t, h2.Data, docAPages[0], "shared page copy-2")
	if string(h1.Data) != string(h2.Data) {
		t.Fatal("copies of the same raster page must see identical bytes")
	}
	// Returned handles are independent copies: mutating one must not touch cache.
	h1.Data[0] ^= 0xff
	if h2.Data[0] != docAPages[0][0] {
		t.Fatal("PageHandle data must be an independent copy")
	}

	// The same logical page backs exactly one physical slot with two refs.
	slot := findSlotView(t, c, "docA", 0)
	if slot.Generation != 1 || slot.State != SlotInUse {
		t.Fatalf("unexpected slot: %+v", slot)
	}
	if slot.RefCount != 2 {
		t.Fatalf("shared slot refcount = %d, want 2 (refs %+v)", slot.RefCount, slot.Refs)
	}
	refTasks := map[string]bool{}
	for _, r := range slot.Refs {
		refTasks[r.TaskID] = true
	}
	if !refTasks["copy-1"] || !refTasks["copy-2"] {
		t.Fatalf("slot refs missing copies: %+v", slot.Refs)
	}

	// Fetch remaining pages so all three documents/pages are cached at once.
	if _, err := c.FetchPage("copy-1", 1); err != nil {
		t.Fatalf("FetchPage copy-1 p1: %v", err)
	}
	if _, err := c.FetchPage("job-B", 0); err != nil {
		t.Fatalf("FetchPage job-B p0: %v", err)
	}
	mv := c.MaintenanceSnapshot()
	if len(mv.Slots) != 3 {
		t.Fatalf("expected 3 physical slots (shared p0 dedup), got %d: %+v", len(mv.Slots), mv.Slots)
	}

	// Public status is task-scoped and uses only the task's own page numbers.
	st, err := c.TaskStatus("copy-2")
	if err != nil {
		t.Fatalf("TaskStatus: %v", err)
	}
	if st.State != TaskRunning || len(st.Pages) != 2 {
		t.Fatalf("bad status: %+v", st)
	}
	for i, p := range st.Pages {
		if p.PageNo != i {
			t.Fatalf("public page number %d at index %d: task must use its own numbering", p.PageNo, i)
		}
	}
	if st.Pages[0].State != RefCached {
		t.Fatalf("copy-2 p0 state = %s, want cached", st.Pages[0].State)
	}
	raw, err := json.Marshal(st)
	if err != nil {
		t.Fatal(err)
	}
	s := string(raw)
	if strings.Contains(s, "slot_id") || strings.Contains(s, "generation") {
		t.Fatalf("public status leaks physical identifiers: %s", s)
	}
	if _, err := c.TaskStatus("ghost"); !errors.Is(err, ErrTaskNotFound) {
		t.Fatalf("unknown task status err = %v, want ErrTaskNotFound", err)
	}
	if len(c.ListTaskStatuses()) != 3 {
		t.Fatal("ListTaskStatuses should return all three tasks")
	}
}

func TestCancelBlocksFetchButDispatchedPageWaitsForAck(t *testing.T) {
	c, dir := mustNewCache(t)
	page := makePattern(64, 0x11)
	mustRegister(t, c, "d", page, makePattern(64, 0x12), makePattern(64, 0x13))
	mustStartTask(t, c, "t", "d")

	h, err := c.FetchPage("t", 0)
	if err != nil {
		t.Fatal(err)
	}
	assertBytesEqual(t, h.Data, page, "fetched page")
	slot := findSlotView(t, c, "d", 0)

	// Two non-adjacent strips in one dispatch request.
	strips := []Range{{Lo: 0, Hi: 16}, {Lo: 32, Hi: 48}}
	dr, err := c.DispatchStrips("t", 0, strips)
	if err != nil {
		t.Fatalf("DispatchStrips: %v", err)
	}
	if dr.RequestID == "" {
		t.Fatal("dispatch result must carry request id")
	}
	assertRangesEqual(t, dr.Ranges, strips, "dispatch result ranges")

	// The head reads the exact strip bytes from the physical buffer.
	b0, err := c.ReadStrip("t", 0, Range{0, 16})
	if err != nil {
		t.Fatalf("ReadStrip [0,16): %v", err)
	}
	assertBytesEqual(t, b0, page[0:16], "strip [0,16)")
	b1, err := c.ReadStrip("t", 0, Range{32, 48})
	if err != nil {
		t.Fatalf("ReadStrip [32,48): %v", err)
	}
	assertBytesEqual(t, b1, page[32:48], "strip [32,48)")
	bMid, err := c.ReadStrip("t", 0, Range{16, 32})
	if err != nil {
		t.Fatalf("ReadStrip [16,32): %v", err)
	}
	assertBytesEqual(t, bMid, page[16:32], "middle strip")

	// Cancellation immediately blocks every further page acquisition.
	if err := c.CancelTask("t"); err != nil {
		t.Fatalf("CancelTask: %v", err)
	}
	if _, err := c.FetchPage("t", 1); !errors.Is(err, ErrTaskCancelled) {
		t.Fatalf("FetchPage after cancel p1 err = %v, want ErrTaskCancelled", err)
	}
	if _, err := c.FetchPage("t", 2); !errors.Is(err, ErrTaskCancelled) {
		t.Fatalf("FetchPage after cancel p2 err = %v, want ErrTaskCancelled", err)
	}
	if err := c.CancelTask("t"); err != nil {
		t.Fatalf("cancel must be idempotent: %v", err)
	}

	st, _ := c.TaskStatus("t")
	if st.State != TaskCancelled {
		t.Fatalf("task state = %s, want cancelled", st.State)
	}
	if st.Pages[0].State != RefDispatched || len(st.Pages[0].Outstanding) != 2 {
		t.Fatalf("dispatched page must keep waiting with 2 outstanding ranges: %+v", st.Pages[0])
	}

	// Proof is forbidden while strips are unsettled, via both maintenance and
	// task-scoped entries.
	if _, err := c.EraseBuffer(slot.SlotID); !errors.Is(err, ErrStripsOutstanding) {
		t.Fatalf("EraseBuffer before acks err = %v, want ErrStripsOutstanding", err)
	}
	if _, err := c.ErasePage("t", 0); !errors.Is(err, ErrStripsOutstanding) {
		t.Fatalf("ErasePage before acks err = %v, want ErrStripsOutstanding", err)
	}
	var outErr *OutstandingStripsError
	if _, err := c.EraseBuffer(slot.SlotID); !errors.As(err, &outErr) {
		t.Fatalf("expected *OutstandingStripsError, got %T %v", err, err)
	} else {
		assertRangesEqual(t, outErr.Ranges, strips, "error outstanding ranges")
	}

	// First acknowledgement settles only one non-adjacent interval.
	if err := c.AckConsumption(dr.RequestID, []Range{{Lo: 0, Hi: 16}}); err != nil {
		t.Fatalf("Ack first strip: %v", err)
	}
	req := findRequest(t, c, dr.RequestID)
	assertRangesEqual(t, req.Outstanding, []Range{{32, 48}}, "after first ack")
	st, _ = c.TaskStatus("t")
	if st.Pages[0].Settled || len(st.Pages[0].Outstanding) != 1 {
		t.Fatalf("page should still be outstanding: %+v", st.Pages[0])
	}
	if _, err := c.ErasePage("t", 0); !errors.Is(err, ErrStripsOutstanding) {
		t.Fatalf("proof after partial ack err = %v, want ErrStripsOutstanding", err)
	}

	// The second ack settles the remaining interval; the cancelled task's
	// already-dispatched page is now fully consumed and becomes pending erase.
	if err := c.AckConsumption(dr.RequestID, []Range{{Lo: 32, Hi: 48}}); err != nil {
		t.Fatalf("Ack second strip: %v", err)
	}
	st, _ = c.TaskStatus("t")
	if st.Pages[0].State != RefPendingErase || !st.Pages[0].Settled {
		t.Fatalf("page after full ack = %+v, want pending_erase/settled", st.Pages[0])
	}

	rcpt, err := c.ErasePage("t", 0)
	if err != nil {
		t.Fatalf("ErasePage after all strips settled: %v", err)
	}
	if rcpt.SlotID != slot.SlotID || rcpt.Generation != 1 {
		t.Fatalf("receipt binds %s, want %s#1", rcpt.Key(), slot.SlotID)
	}
	if rcpt.Length != 64 || rcpt.ZeroDigest != ZeroDigestFor(64) {
		t.Fatalf("receipt zero evidence wrong: %+v", rcpt)
	}
	if rcpt.DataDigest != DigestBytes(page) {
		t.Fatal("receipt data digest must bind pre-erasure page content")
	}
	if err := rcpt.SelfCheck(); err != nil {
		t.Fatalf("receipt self-check: %v", err)
	}
	if err := c.VerifyReceipt(rcpt); err != nil {
		t.Fatalf("Cache.VerifyReceipt: %v", err)
	}
	if got, err := c.VerifyGeneration(slot.SlotID, 1); err != nil || got.ReceiptID != rcpt.ReceiptID {
		t.Fatalf("VerifyGeneration: got %+v err %v", got, err)
	}
	if err := VerifyReceiptInDir(dir, rcpt); err != nil {
		t.Fatalf("maintenance VerifyReceiptInDir: %v", err)
	}

	// The physical buffer really was zeroed.
	s := c.slots[slot.SlotID]
	for i, b := range s.Data {
		if b != 0 {
			t.Fatalf("buffer byte %d = %d after erasure", i, b)
		}
	}
	// The old generation binding is gone for strip reads.
	if _, err := c.ReadStrip("t", 0, Range{0, 16}); !errors.Is(err, ErrGenerationGone) {
		t.Fatalf("ReadStrip after erase err = %v, want ErrGenerationGone", err)
	}
	mv := c.MaintenanceSnapshot()
	if len(mv.Receipts) != 1 || mv.Slots[0].State != SlotErased {
		t.Fatalf("snapshot after erase wrong: receipts=%d slots=%+v", len(mv.Receipts), mv.Slots)
	}
	// Idempotent erase returns the same receipt.
	again, err := c.EraseBuffer(slot.SlotID)
	if err != nil || again.ReceiptID != rcpt.ReceiptID {
		t.Fatalf("idempotent EraseBuffer: %+v err=%v", again, err)
	}
}

func TestOneAckCoversMultipleNonAdjacentIntervals(t *testing.T) {
	c, _ := mustNewCache(t)
	page := makePattern(96, 0x42)
	mustRegister(t, c, "d", page)
	mustStartTask(t, c, "t", "d")
	if _, err := c.FetchPage("t", 0); err != nil {
		t.Fatal(err)
	}
	strips := []Range{{Lo: 80, Hi: 96}, {Lo: 0, Hi: 8}, {Lo: 40, Hi: 48}, {Lo: 16, Hi: 24}}
	dr, err := c.DispatchStrips("t", 0, strips)
	if err != nil {
		t.Fatal(err)
	}
	req := findRequest(t, c, dr.RequestID)
	wantDispatched := []Range{{0, 8}, {16, 24}, {40, 48}, {80, 96}}
	assertRangesEqual(t, req.Dispatched, wantDispatched, "normalized dispatched")
	if req.Settled {
		t.Fatal("request must not be settled before ack")
	}
	// A single confirmation covering every non-adjacent interval, in shuffled order.
	ack := []Range{{Lo: 40, Hi: 48}, {Lo: 0, Hi: 8}, {Lo: 80, Hi: 96}, {Lo: 16, Hi: 24}}
	if err := c.AckConsumption(dr.RequestID, ack); err != nil {
		t.Fatalf("grouped ack: %v", err)
	}
	req = findRequest(t, c, dr.RequestID)
	if !req.Settled || len(req.Outstanding) != 0 {
		t.Fatalf("request after grouped ack = %+v", req)
	}
	rcpt, err := c.ErasePage("t", 0)
	if err != nil {
		t.Fatalf("whole-page proof after all strips settled: %v", err)
	}
	if rcpt.Length != 96 || rcpt.ZeroDigest != ZeroDigestFor(96) {
		t.Fatalf("bad receipt: %+v", rcpt)
	}
}

func TestOverlappingAndOutOfOrderAcks(t *testing.T) {
	c, _ := mustNewCache(t)
	page0 := makePattern(128, 0x07)
	page1 := makePattern(128, 0x08)
	mustRegister(t, c, "d", page0, page1)
	mustStartTask(t, c, "t", "d")
	_, _ = c.FetchPage("t", 0)
	dr, err := c.DispatchStrips("t", 0, []Range{{Lo: 0, Hi: 128}})
	if err != nil {
		t.Fatal(err)
	}
	// Overlapping partial confirmations merge.
	for _, ack := range [][]Range{
		{{Lo: 0, Hi: 40}},
		{{Lo: 30, Hi: 70}},
		{{Lo: 60, Hi: 90}},
	} {
		if err := c.AckConsumption(dr.RequestID, ack); err != nil {
			t.Fatalf("partial ack %v: %v", ack, err)
		}
	}
	req := findRequest(t, c, dr.RequestID)
	assertRangesEqual(t, req.Outstanding, []Range{{90, 128}}, "outstanding after overlapping acks")
	if err := c.AckConsumption(dr.RequestID, []Range{{Lo: 90, Hi: 128}}); err != nil {
		t.Fatal(err)
	}
	if _, err := c.ErasePage("t", 0); err != nil {
		t.Fatalf("erase after chained coverage: %v", err)
	}

	// On a fresh active page, an ack for an interval that was never dispatched
	// is rejected.
	if _, err := c.FetchPage("t", 1); err != nil {
		t.Fatalf("fetch p1: %v", err)
	}
	dr2, err := c.DispatchStrips("t", 1, []Range{{Lo: 0, Hi: 16}})
	if err != nil {
		t.Fatalf("dispatch p1: %v", err)
	}
	if err := c.AckConsumption(dr2.RequestID, []Range{{Lo: 16, Hi: 32}}); !errors.Is(err, ErrAckNotDispatched) {
		t.Fatalf("undispatched ack err = %v, want ErrAckNotDispatched", err)
	}
	// The correctly-covered strip still settles and can be proven.
	if err := c.AckConsumption(dr2.RequestID, []Range{{Lo: 0, Hi: 16}}); err != nil {
		t.Fatalf("valid ack p1: %v", err)
	}
	if _, err := c.ErasePage("t", 1); err != nil {
		t.Fatalf("erase p1: %v", err)
	}
}

func TestReuseGateOnlyPendingReferencesAndGenerationReceipts(t *testing.T) {
	c, _ := mustNewCache(t, WithMaxBuffers(1))
	p0 := makePattern(32, 0x01)
	p1 := makePattern(32, 0x02)
	mustRegister(t, c, "d", p0, p1)
	mustStartTask(t, c, "t", "d")

	if _, err := c.FetchPage("t", 0); err != nil {
		t.Fatal(err)
	}
	slotID := "slot-1"
	if s := findSlotView(t, c, "d", 0); s.SlotID != slotID || s.Generation != 1 {
		t.Fatalf("initial slot = %+v", s)
	}

	// The active cached reference blocks pool allocation and explicit reuse.
	if _, err := c.FetchPage("t", 1); !errors.Is(err, ErrBufferPoolExhausted) {
		t.Fatalf("Fetch p1 with full pool err = %v, want ErrBufferPoolExhausted", err)
	}
	if _, err := c.ReuseBuffer(slotID, "d", 1); !errors.Is(err, ErrReferencesActive) {
		t.Fatalf("ReuseBuffer active err = %v, want ErrReferencesActive", err)
	}
	var actErr *ReferencesActiveError
	if _, err := c.ReuseBuffer(slotID, "d", 1); !errors.As(err, &actErr) || len(actErr.Refs) != 1 {
		t.Fatalf("expected one active ref detail, got %v", err)
	}

	// Release the never-dispatched page reference -> pending erasure.
	if err := c.ReleasePage("t", 0); err != nil {
		t.Fatalf("ReleasePage: %v", err)
	}
	st, _ := c.TaskStatus("t")
	if st.Pages[0].State != RefPendingErase {
		t.Fatalf("p0 state = %s, want pending_erase", st.Pages[0].State)
	}

	// Fetching p1 now reuses the only slot: old generation is zeroed with a
	// receipt bound to gen 1, then the physical generation bumps to 2.
	h1, err := c.FetchPage("t", 1)
	if err != nil {
		t.Fatalf("FetchPage p1 after release: %v", err)
	}
	assertBytesEqual(t, h1.Data, p1, "reused slot page p1")
	slot := findSlotView(t, c, "d", 1)
	if slot.SlotID != slotID || slot.Generation != 2 || slot.State != SlotInUse {
		t.Fatalf("slot after reuse = %+v, want %s gen2 in_use", slot, slotID)
	}
	if slot.RefCount != 1 || slot.Refs[0].TaskID != "t" || slot.Refs[0].PageNo != 1 {
		t.Fatalf("reused slot refs = %+v", slot.Refs)
	}

	oldRcpt, ok := c.FindReceipt(slotID, 1)
	if !ok {
		t.Fatal("gen1 erasure receipt must be retained for historical verification")
	}
	if oldRcpt.DataDigest != DigestBytes(p0) || oldRcpt.ZeroDigest != ZeroDigestFor(32) {
		t.Fatalf("gen1 receipt evidence wrong: %+v", oldRcpt)
	}
	if err := c.VerifyReceipt(oldRcpt); err != nil {
		t.Fatalf("verify old gen receipt after reuse: %v", err)
	}
	if _, err := c.VerifyGeneration(slotID, 2); !errors.Is(err, ErrReceiptNotFound) {
		t.Fatalf("gen2 must not have an erasure receipt yet, err = %v", err)
	}

	// Gen2's live reference still blocks another reuse.
	if _, err := c.ReuseBuffer(slotID, "d", 0); !errors.Is(err, ErrReferencesActive) {
		t.Fatalf("ReuseBuffer with live gen2 ref err = %v", err)
	}
	if err := c.ReleasePage("t", 1); err != nil {
		t.Fatalf("ReleasePage p1: %v", err)
	}
	prior, err := c.ReuseBuffer(slotID, "d", 0)
	if err != nil {
		t.Fatalf("ReuseBuffer after all pending: %v", err)
	}
	if prior == nil || prior.Generation != 2 {
		t.Fatalf("ReuseBuffer must return gen2 wipe receipt, got %+v", prior)
	}
	if err := c.VerifyReceipt(prior); err != nil {
		t.Fatalf("verify gen2 receipt: %v", err)
	}
	if s := c.MaintenanceSnapshot(); len(s.Receipts) != 2 {
		t.Fatalf("expected receipts for gen1 and gen2, got %d", len(s.Receipts))
	}
	for _, r := range c.Receipts() {
		if err := VerifyReceiptInDir(c.Dir(), r); err != nil {
			t.Fatalf("standalone verify %s: %v", r.Key(), err)
		}
	}
	// Both task references were bound to generations that were zeroed: p0 on
	// the gen1 -> gen2 reuse, p1 when ReuseBuffer wiped gen2. The slot now
	// carries gen3 bound to doc page 0 at the buffer level.
	st, _ = c.TaskStatus("t")
	if st.Pages[0].State != RefErased || st.Pages[1].State != RefErased {
		t.Fatalf("states after reuse cycle: p0=%s p1=%s", st.Pages[0].State, st.Pages[1].State)
	}
	slotFinal := findSlotByID(t, c, slotID)
	if slotFinal.Generation != 3 || slotFinal.State != SlotInUse || slotFinal.DocPageNo != 0 {
		t.Fatalf("final slot = %+v, want gen3 in_use bound to doc page 0", slotFinal)
	}
}

func TestSharedPageErasureWaitsForAllCopies(t *testing.T) {
	c, _ := mustNewCache(t)
	page := makePattern(48, 0x55)
	mustRegister(t, c, "shared", page)
	mustStartTask(t, c, "a", "shared")
	mustStartTask(t, c, "b", "shared")
	ha, err := c.FetchPage("a", 0)
	if err != nil {
		t.Fatal(err)
	}
	hb, err := c.FetchPage("b", 0)
	if err != nil {
		t.Fatal(err)
	}
	assertBytesEqual(t, ha.Data, page, "copy a")
	assertBytesEqual(t, hb.Data, page, "copy b")
	slot := findSlotView(t, c, "shared", 0)
	if slot.RefCount != 2 {
		t.Fatalf("expected shared refcount 2, got %d", slot.RefCount)
	}

	// Each copy reads a different half of the same physical buffer.
	da, err := c.DispatchStrips("a", 0, []Range{{Lo: 0, Hi: 24}})
	if err != nil {
		t.Fatal(err)
	}
	db, err := c.DispatchStrips("b", 0, []Range{{Lo: 24, Hi: 48}})
	if err != nil {
		t.Fatal(err)
	}
	if err := c.AckConsumption(da.RequestID, []Range{{Lo: 0, Hi: 24}}); err != nil {
		t.Fatal(err)
	}
	stA, _ := c.TaskStatus("a")
	if stA.Pages[0].State != RefPendingErase {
		t.Fatalf("copy a should be pending after its strip settles: %s", stA.Pages[0].State)
	}

	// Copy b still has an outstanding strip: proof and reuse both blocked.
	if _, err := c.EraseBuffer(slot.SlotID); !errors.Is(err, ErrStripsOutstanding) {
		t.Fatalf("erase with copy b outstanding: %v", err)
	}
	if _, err := c.ReuseBuffer(slot.SlotID, "shared", 0); !errors.Is(err, ErrReferencesActive) {
		t.Fatalf("reuse with copy b active: %v", err)
	}

	if err := c.AckConsumption(db.RequestID, []Range{{Lo: 24, Hi: 48}}); err != nil {
		t.Fatal(err)
	}
	rcpt, err := c.EraseBuffer(slot.SlotID)
	if err != nil {
		t.Fatalf("erase only after every copy settled: %v", err)
	}
	if rcpt.Generation != 1 || rcpt.Length != 48 {
		t.Fatalf("unexpected receipt %+v", rcpt)
	}
	mv := c.MaintenanceSnapshot()
	if len(mv.Receipts) != 1 {
		t.Fatalf("shared physical page must produce exactly one proof, got %d", len(mv.Receipts))
	}
	slotAfter := findSlotView(t, c, "shared", 0)
	for _, r := range slotAfter.Refs {
		if r.State != RefErased {
			t.Fatalf("all shared refs must be erased, got %+v", r)
		}
	}
	if err := VerifyReceiptInDir(c.Dir(), rcpt); err != nil {
		t.Fatalf("maintenance verify: %v", err)
	}
	// Handles returned earlier keep their independent synthetic copies.
	assertBytesEqual(t, ha.Data, page, "handle a unaffected by wipe")
	assertBytesEqual(t, hb.Data, page, "handle b unaffected by wipe")
}

func TestReceiptTamperingAndGenerationChecks(t *testing.T) {
	c, dir := mustNewCache(t)
	page := makePattern(16, 0x01)
	mustRegister(t, c, "d", page)
	mustStartTask(t, c, "t", "d")
	_, _ = c.FetchPage("t", 0)
	dr, _ := c.DispatchStrips("t", 0, []Range{{0, 16}})
	_ = c.AckConsumption(dr.RequestID, []Range{{0, 16}})
	r, err := c.ErasePage("t", 0)
	if err != nil {
		t.Fatal(err)
	}
	if err := VerifyReceiptInDir(dir, r); err != nil {
		t.Fatalf("genuine receipt: %v", err)
	}

	// Claim a different physical generation that was never erased.
	badGen := *r
	badGen.Generation = 2
	if err := VerifyReceiptInDir(dir, &badGen); !errors.Is(err, ErrReceiptNotFound) {
		t.Fatalf("forged generation verify err = %v, want ErrReceiptNotFound", err)
	}
	if _, err := c.VerifyGeneration(r.SlotID, 99); !errors.Is(err, ErrReceiptNotFound) {
		t.Fatalf("VerifyGeneration missing: %v", err)
	}

	// Falsify the zero digest -> cryptographic self-check fails.
	badDigest := *r
	badDigest.ZeroDigest = strings.Repeat("0", 64)
	if err := VerifyReceiptInDir(dir, &badDigest); !errors.Is(err, ErrReceiptInvalid) {
		t.Fatalf("tampered digest err = %v, want ErrReceiptInvalid", err)
	}

	// Reuse the slot and bump generation; the old receipt still verifies.
	if err := c.ReleasePage("t", 0); err != nil {
		// already pending after ack; ReleasePage is idempotent here
	}
	p2 := makePattern(16, 0x02)
	if err := c.RegisterDocument("d2", [][]byte{p2}); err != nil {
		t.Fatal(err)
	}
	if _, err := c.ReuseBuffer(r.SlotID, "d2", 0); err != nil {
		t.Fatalf("reuse after erase (slot already erased): %v", err)
	}
	if err := VerifyReceiptInDir(dir, r); err != nil {
		t.Fatalf("historical gen1 receipt must still verify after reuse: %v", err)
	}
	if got, err := c.VerifyGeneration(r.SlotID, 1); err != nil || got.ReceiptID != r.ReceiptID {
		t.Fatalf("historical VerifyGeneration: %+v %v", got, err)
	}
}

func TestArgumentAndLifecycleBoundaries(t *testing.T) {
	c, _ := mustNewCache(t)

	if err := c.RegisterDocument("", [][]byte{makePattern(4, 1)}); !errors.Is(err, ErrInvalidArgument) {
		t.Fatalf("empty doc id: %v", err)
	}
	if err := c.RegisterDocument("empty", nil); !errors.Is(err, ErrInvalidArgument) {
		t.Fatalf("no pages: %v", err)
	}
	if err := c.RegisterDocument("blank", [][]byte{nil}); !errors.Is(err, ErrInvalidArgument) {
		t.Fatalf("empty page: %v", err)
	}
	mustRegister(t, c, "d", makePattern(8, 1))
	if err := c.StartTask("t", "missing"); !errors.Is(err, ErrDocumentNotFound) {
		t.Fatalf("start unknown doc: %v", err)
	}
	mustStartTask(t, c, "t", "d")
	if err := c.StartTask("t", "d"); !errors.Is(err, ErrInvalidArgument) {
		t.Fatalf("duplicate task: %v", err)
	}
	if _, err := c.FetchPage("ghost", 0); !errors.Is(err, ErrTaskNotFound) {
		t.Fatalf("fetch unknown task: %v", err)
	}
	if _, err := c.FetchPage("t", 3); !errors.Is(err, ErrPageOutOfRange) {
		t.Fatalf("page out of range: %v", err)
	}
	if _, err := c.DispatchStrips("t", 0, []Range{{0, 8}}); !errors.Is(err, ErrRefNotFound) {
		t.Fatalf("dispatch before fetch: %v", err)
	}
	if err := c.AckConsumption("req-nope", []Range{{0, 1}}); !errors.Is(err, ErrRequestNotFound) {
		t.Fatalf("ack unknown request: %v", err)
	}
	if _, err := c.EraseBuffer("slot-nope"); !errors.Is(err, ErrBufferNotFound) {
		t.Fatalf("erase unknown slot: %v", err)
	}
	if _, err := c.ReuseBuffer("slot-nope", "d", 0); !errors.Is(err, ErrBufferNotFound) {
		t.Fatalf("reuse unknown slot: %v", err)
	}

	h, err := c.FetchPage("t", 0)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := c.DispatchStrips("t", 0, []Range{{Lo: 0, Hi: 99}}); !errors.Is(err, ErrInvalidRange) {
		t.Fatalf("range outside buffer: %v", err)
	}
	if _, err := c.DispatchStrips("t", 0, nil); !errors.Is(err, ErrInvalidRange) {
		t.Fatalf("empty strips: %v", err)
	}
	if err := c.AckConsumption("req-nope", nil); !errors.Is(err, ErrRequestNotFound) {
		t.Fatalf("ack unknown request with nil ranges: %v", err)
	}
	if err := c.CompleteTask("t"); err != nil {
		t.Fatalf("CompleteTask: %v", err)
	}
	if _, err := c.FetchPage("t", 0); !errors.Is(err, ErrTaskCompleted) {
		t.Fatalf("fetch after complete: %v", err)
	}
	if err := c.CancelTask("t"); !errors.Is(err, ErrTaskCompleted) {
		t.Fatalf("cancel completed task: %v", err)
	}
	_ = h
}

func TestClosedCacheRejectsOperations(t *testing.T) {
	dir := t.TempDir()
	c, err := NewCache(dir)
	if err != nil {
		t.Fatal(err)
	}
	if err := c.Close(); err != nil {
		t.Fatal(err)
	}
	if err := c.Close(); err != nil {
		t.Fatalf("double close must be idempotent: %v", err)
	}
	if _, err := c.FetchPage("t", 0); !errors.Is(err, ErrClosed) {
		t.Fatalf("Fetch after close: %v", err)
	}
	// Maintenance reads are snapshot-based and remain callable after close.
	_ = c.MaintenanceSnapshot()
	_ = c.Receipts()
}

func TestRefetchAfterEraseRecyclesErasedSlotGeneration(t *testing.T) {
	c, dir := mustNewCache(t)
	page := makePattern(64, 0x63)
	mustRegister(t, c, "d", page)
	mustStartTask(t, c, "t", "d")

	h1, err := c.FetchPage("t", 0)
	if err != nil {
		t.Fatal(err)
	}
	assertBytesEqual(t, h1.Data, page, "first fetch")
	slot := findSlotView(t, c, "d", 0)

	dr, err := c.DispatchStrips("t", 0, []Range{{Lo: 0, Hi: 64}})
	if err != nil {
		t.Fatal(err)
	}
	if err := c.AckConsumption(dr.RequestID, []Range{{Lo: 0, Hi: 64}}); err != nil {
		t.Fatal(err)
	}
	r1, err := c.ErasePage("t", 0)
	if err != nil {
		t.Fatalf("erase gen1: %v", err)
	}
	if r1.Generation != 1 {
		t.Fatalf("first receipt gen = %d", r1.Generation)
	}

	// Re-fetch the same task-local page after the physical generation was
	// erased: the erased slot is recycled with a new generation and the
	// task reference starts a fresh lifecycle.
	h2, err := c.FetchPage("t", 0)
	if err != nil {
		t.Fatalf("refetch after erase: %v", err)
	}
	assertBytesEqual(t, h2.Data, page, "refetched page")
	slot2 := findSlotByID(t, c, slot.SlotID)
	if slot2.Generation != 2 || slot2.State != SlotInUse {
		t.Fatalf("recycled slot = %+v, want gen2 in_use", slot2)
	}
	st, _ := c.TaskStatus("t")
	if st.Pages[0].State != RefCached {
		t.Fatalf("rebound reference state = %s, want cached", st.Pages[0].State)
	}
	if _, err := c.ReadStrip("t", 0, Range{0, 64}); err != nil {
		t.Fatalf("read strip on new generation: %v", err)
	}
	dr2, err := c.DispatchStrips("t", 0, []Range{{Lo: 0, Hi: 64}})
	if err != nil {
		t.Fatalf("dispatch on gen2: %v", err)
	}
	if err := c.AckConsumption(dr2.RequestID, []Range{{Lo: 0, Hi: 64}}); err != nil {
		t.Fatal(err)
	}
	r2, err := c.ErasePage("t", 0)
	if err != nil {
		t.Fatalf("erase gen2: %v", err)
	}
	if r2.Generation != 2 {
		t.Fatalf("second receipt gen = %d, want 2", r2.Generation)
	}
	// Both physical generations have independently verifiable proofs.
	if _, err := c.VerifyGeneration(slot.SlotID, 1); err != nil {
		t.Fatalf("gen1 receipt must remain verifiable: %v", err)
	}
	if _, err := c.VerifyGeneration(slot.SlotID, 2); err != nil {
		t.Fatalf("gen2 receipt verification: %v", err)
	}
	if err := VerifyReceiptInDir(dir, r1); err != nil {
		t.Fatalf("dir verify gen1: %v", err)
	}
	if err := VerifyReceiptInDir(dir, r2); err != nil {
		t.Fatalf("dir verify gen2: %v", err)
	}
	if len(c.Receipts()) != 2 {
		t.Fatalf("expected two generation receipts, got %d", len(c.Receipts()))
	}
}
