package printercache

import (
	"errors"
	"testing"
)

// restartCache closes c and reopens the same directory, simulating a printer
// process restart with only the durable journal available.
func restartCache(t *testing.T, dir string, opts ...Option) *Cache {
	t.Helper()
	c, err := NewCache(dir, opts...)
	if err != nil {
		t.Fatalf("reopen cache %s: %v", dir, err)
	}
	t.Cleanup(func() { _ = c.Close() })
	return c
}

func TestRestartQuarantineUnprovenStripsThenLateAck(t *testing.T) {
	dir := t.TempDir()
	page := makePattern(64, 0x77)

	c1, err := NewCache(dir)
	if err != nil {
		t.Fatal(err)
	}
	mustRegister(t, c1, "d", page)
	mustStartTask(t, c1, "t", "d")
	if _, err := c1.FetchPage("t", 0); err != nil {
		t.Fatal(err)
	}
	dr, err := c1.DispatchStrips("t", 0, []Range{{Lo: 0, Hi: 16}, {Lo: 32, Hi: 48}})
	if err != nil {
		t.Fatal(err)
	}
	if err := c1.AckConsumption(dr.RequestID, []Range{{Lo: 0, Hi: 16}}); err != nil {
		t.Fatal(err)
	}
	slot := findSlotView(t, c1, "d", 0)
	if err := c1.Close(); err != nil {
		t.Fatal(err)
	}

	// ---- Restart: the second strip has no consumption proof. ----
	c2 := restartCache(t, dir)
	q := c2.Quarantined()
	if len(q) != 1 {
		t.Fatalf("expected 1 quarantine record, got %+v", q)
	}
	if q[0].SlotID != slot.SlotID || q[0].Generation != 1 {
		t.Fatalf("quarantine binds wrong generation: %+v", q[0])
	}
	assertRangesEqual(t, q[0].Ranges, []Range{{32, 48}}, "quarantined ranges")

	sv := findSlotView(t, c2, "d", 0)
	if sv.State != SlotQuarantined {
		t.Fatalf("recovered slot state = %s, want quarantined", sv.State)
	}
	st, err := c2.TaskStatus("t")
	if err != nil {
		t.Fatal(err)
	}
	if st.Pages[0].State != RefDispatched || len(st.Pages[0].Outstanding) != 1 {
		t.Fatalf("recovered public status wrong: %+v", st.Pages[0])
	}

	// Quarantined generations block proof and reuse.
	if _, err := c2.EraseBuffer(slot.SlotID); !errors.Is(err, ErrQuarantined) {
		t.Fatalf("EraseBuffer quarantined: %v", err)
	}
	if _, err := c2.ErasePage("t", 0); !errors.Is(err, ErrQuarantined) {
		t.Fatalf("ErasePage quarantined: %v", err)
	}
	if _, err := c2.ReuseBuffer(slot.SlotID, "d", 0); !errors.Is(err, ErrQuarantined) {
		t.Fatalf("ReuseBuffer quarantined: %v", err)
	}
	if _, err := c2.VerifyGeneration(slot.SlotID, 1); !errors.Is(err, ErrReceiptNotFound) {
		t.Fatalf("no receipt may exist for quarantined gen: %v", err)
	}

	// A new copy can still be served; isolation applies to the old generation,
	// and dedup must not attach new references to a quarantined slot.
	mustStartTask(t, c2, "t2", "d")
	h, err := c2.FetchPage("t2", 0)
	if err != nil {
		t.Fatalf("fetch for new copy after quarantine: %v", err)
	}
	assertBytesEqual(t, h.Data, page, "new copy page")
	mv := c2.MaintenanceSnapshot()
	if len(mv.Slots) != 2 {
		t.Fatalf("new copy must get an isolated fresh slot, slots=%d", len(mv.Slots))
	}
	// slot-1 is quarantined but still matches the logical key; the new copy
	// must be attached to a distinct in-use slot.
	var inUse *SlotView
	for i := range mv.Slots {
		if mv.Slots[i].DocID == "d" && mv.Slots[i].DocPageNo == 0 && mv.Slots[i].State == SlotInUse {
			inUse = &mv.Slots[i]
		}
	}
	if inUse == nil || inUse.SlotID == slot.SlotID {
		t.Fatalf("new copy should use a distinct in-use slot: %+v", mv.Slots)
	}

	// ---- A late consumption receipt for the recovered request proves it. ----
	req := findRequest(t, c2, dr.RequestID)
	assertRangesEqual(t, req.Outstanding, []Range{{32, 48}}, "recovered request outstanding")
	if err := c2.AckConsumption(dr.RequestID, []Range{{Lo: 32, Hi: 48}}); err != nil {
		t.Fatalf("late ack after restart: %v", err)
	}
	if len(c2.Quarantined()) != 0 {
		t.Fatalf("late proof must clear quarantine: %+v", c2.Quarantined())
	}
	if sv := findSlotByID(t, c2, slot.SlotID); sv.State != SlotInUse {
		t.Fatalf("quarantine lift should return slot to in_use, got %s", sv.State)
	}
	rcpt, err := c2.EraseBuffer(slot.SlotID)
	if err != nil {
		t.Fatalf("erase after late ack settles strips: %v", err)
	}
	if err := c2.VerifyReceipt(rcpt); err != nil {
		t.Fatalf("verify recovered-cache receipt: %v", err)
	}
	if err := VerifyReceiptInDir(dir, rcpt); err != nil {
		t.Fatalf("standalone verify after restart: %v", err)
	}

	// ---- Third restart: receipt recovered and still verifiable; no quarantine. ----
	if err := c2.Close(); err != nil {
		t.Fatal(err)
	}
	c3 := restartCache(t, dir)
	if len(c3.Quarantined()) != 0 {
		t.Fatalf("fully settled history must not quarantine: %+v", c3.Quarantined())
	}
	got, ok := c3.FindReceipt(slot.SlotID, 1)
	if !ok {
		t.Fatal("receipt must be recovered from persistent records")
	}
	if err := c3.VerifyReceipt(got); err != nil {
		t.Fatalf("recovered receipt verification: %v", err)
	}
	if err := VerifyReceiptInDir(dir, got); err != nil {
		t.Fatalf("standalone verify of recovered receipt: %v", err)
	}
	slotAfter := c3.MaintenanceSnapshot().Slots
	var foundErased bool
	for _, s := range slotAfter {
		if s.SlotID == slot.SlotID && s.State == SlotErased {
			foundErased = true
		}
	}
	if !foundErased {
		t.Fatalf("erased slot state must be recovered: %+v", slotAfter)
	}
}

func TestRestartUnprovenStripsRemainIsolatedAcrossRestarts(t *testing.T) {
	dir := t.TempDir()
	page := makePattern(32, 0x0a)

	c1, err := NewCache(dir)
	if err != nil {
		t.Fatal(err)
	}
	mustRegister(t, c1, "d", page)
	mustStartTask(t, c1, "t", "d")
	if _, err := c1.FetchPage("t", 0); err != nil {
		t.Fatal(err)
	}
	dr, err := c1.DispatchStrips("t", 0, []Range{{Lo: 0, Hi: 32}})
	if err != nil {
		t.Fatal(err)
	}
	slot := findSlotView(t, c1, "d", 0)
	if err := c1.Close(); err != nil {
		t.Fatal(err)
	}

	for restart := 2; restart <= 3; restart++ {
		c := restartCache(t, dir)
		q := c.Quarantined()
		if len(q) != 1 || q[0].SlotID != slot.SlotID {
			t.Fatalf("restart %d: quarantine not stable: %+v", restart, q)
		}
		assertRangesEqual(t, q[0].Ranges, dr.Ranges, "isolated full strip")
		if _, err := c.ErasePage("t", 0); !errors.Is(err, ErrQuarantined) {
			t.Fatalf("restart %d: erase must stay blocked: %v", restart, err)
		}
		if len(c.Receipts()) != 0 {
			t.Fatalf("restart %d: no proof may exist for unconsumed strips", restart)
		}
		if err := c.Close(); err != nil {
			t.Fatal(err)
		}
		// restartCache registers cleanup close; close explicitly then the
		// cleanup's double close is harmless.
	}
}

func TestRestartRecoversCancelledTaskAndReleasedPage(t *testing.T) {
	dir := t.TempDir()
	page := makePattern(40, 0x0b)

	c1, err := NewCache(dir)
	if err != nil {
		t.Fatal(err)
	}
	mustRegister(t, c1, "d", page)
	mustStartTask(t, c1, "t", "d")
	if _, err := c1.FetchPage("t", 0); err != nil {
		t.Fatal(err)
	}
	if err := c1.CancelTask("t"); err != nil {
		t.Fatal(err)
	}
	slot := findSlotView(t, c1, "d", 0)
	if err := c1.Close(); err != nil {
		t.Fatal(err)
	}

	c2 := restartCache(t, dir)
	st, err := c2.TaskStatus("t")
	if err != nil {
		t.Fatal(err)
	}
	if st.State != TaskCancelled {
		t.Fatalf("cancelled state not recovered: %s", st.State)
	}
	if _, err := c2.FetchPage("t", 0); !errors.Is(err, ErrTaskCancelled) {
		t.Fatalf("cancel must survive restart: %v", err)
	}
	// The fetched-but-never-dispatched page was released at cancellation; no
	// strips are outstanding, so the generation is not quarantined and the
	// erasure proof can be issued after restart.
	if len(c2.Quarantined()) != 0 {
		t.Fatalf("never-dispatched cancelled page must not quarantine: %+v", c2.Quarantined())
	}
	rcpt, err := c2.EraseBuffer(slot.SlotID)
	if err != nil {
		t.Fatalf("erase released page after restart: %v", err)
	}
	if err := VerifyReceiptInDir(dir, rcpt); err != nil {
		t.Fatalf("verify post-restart receipt: %v", err)
	}
}

func TestJournalContainsAppendOnlyRecords(t *testing.T) {
	c, dir := mustNewCache(t)
	mustRegister(t, c, "d", makePattern(12, 1))
	mustStartTask(t, c, "t", "d")
	_, _ = c.FetchPage("t", 0)
	dr, _ := c.DispatchStrips("t", 0, []Range{{0, 12}})
	_ = c.AckConsumption(dr.RequestID, []Range{{0, 12}})
	_, _ = c.ErasePage("t", 0)
	if err := c.Close(); err != nil {
		t.Fatal(err)
	}
	receipts, err := ReadReceiptsFromDir(dir)
	if err != nil {
		t.Fatalf("ReadReceiptsFromDir: %v", err)
	}
	if len(receipts) != 1 || receipts[0].Generation != 1 {
		t.Fatalf("journal receipts = %+v", receipts)
	}
	// Reopening must replay the same journal without duplication.
	c2 := restartCache(t, dir)
	if len(c2.Receipts()) != 1 {
		t.Fatalf("replay duplicated receipts: %d", len(c2.Receipts()))
	}
}
