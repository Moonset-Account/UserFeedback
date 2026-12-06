package printercache

import (
	"bytes"
	"errors"
	"fmt"
	"sync"
	"testing"
	"time"
)

// TestConcurrentSharedPageInterleaving hammers one shared raster page from
// many task copies: concurrent fetch, strip dispatch and grouped/partial acks
// on the same physical generation. The final single proof must coordinate all
// references. Run under `go test -race`.
func TestConcurrentSharedPageInterleaving(t *testing.T) {
	c, _ := mustNewCache(t)
	page := makePattern(256, 0x9c)
	mustRegister(t, c, "shared", page)
	const n = 16
	for i := 0; i < n; i++ {
		mustStartTask(t, c, fmt.Sprintf("task-%02d", i), "shared")
	}

	var wg sync.WaitGroup
	errCh := make(chan error, n*4)
	for i := 0; i < n; i++ {
		wg.Add(1)
		go func(i int) {
			defer wg.Done()
			tid := fmt.Sprintf("task-%02d", i)
			h, err := c.FetchPage(tid, 0)
			if err != nil {
				errCh <- fmt.Errorf("%s fetch: %w", tid, err)
				return
			}
			if !bytes.Equal(h.Data, page) {
				errCh <- fmt.Errorf("%s data mismatch", tid)
				return
			}
			// Each copy dispatches the whole page as two non-adjacent-ish halves.
			dr, err := c.DispatchStrips(tid, 0, []Range{{Lo: 0, Hi: 128}, {Lo: 128, Hi: 256}})
			if err != nil {
				errCh <- fmt.Errorf("%s dispatch: %w", tid, err)
				return
			}
			if err := c.AckConsumption(dr.RequestID, []Range{{Lo: 0, Hi: 128}}); err != nil {
				errCh <- fmt.Errorf("%s ack1: %w", tid, err)
				return
			}
			if err := c.AckConsumption(dr.RequestID, []Range{{Lo: 128, Hi: 256}}); err != nil {
				errCh <- fmt.Errorf("%s ack2: %w", tid, err)
				return
			}
		}(i)
	}
	wg.Wait()
	close(errCh)
	for err := range errCh {
		t.Error(err)
	}
	if t.Failed() {
		return
	}

	slot := findSlotView(t, c, "shared", 0)
	if slot.RefCount != n {
		t.Fatalf("shared slot refs = %d, want %d", slot.RefCount, n)
	}
	if len(slot.Outstanding) != 0 {
		t.Fatalf("all strips must be settled: outstanding %v", slot.Outstanding)
	}
	rcpt, err := c.EraseBuffer(slot.SlotID)
	if err != nil {
		t.Fatalf("coordinated erase after all copies settled: %v", err)
	}
	if rcpt.Generation != 1 || rcpt.Length != 256 {
		t.Fatalf("unexpected receipt %+v", rcpt)
	}
	if err := c.VerifyReceipt(rcpt); err != nil {
		t.Fatalf("verify: %v", err)
	}
	mv := c.MaintenanceSnapshot()
	if len(mv.Receipts) != 1 {
		t.Fatalf("one shared physical generation -> one receipt, got %d", len(mv.Receipts))
	}
}

// TestConcurrentTaskPipelineWithCancellation runs many independent task
// pipelines concurrently while a canceller and a receipt verifier exercise the
// cache at the same time. Afterwards the journal must replay cleanly.
func TestConcurrentTaskPipelineWithCancellation(t *testing.T) {
	dir := t.TempDir()
	c, err := NewCache(dir)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = c.Close() })

	const workers = 12
	const pagesPerDoc = 3
	const pageSize = 128
	// Every worker owns its own document copy chain, so cancellation of
	// worker-00/01 cannot block another worker's coordinated erase.
	for d := 0; d < workers; d++ {
		pages := make([][]byte, pagesPerDoc)
		for p := range pages {
			pages[p] = makePattern(pageSize, byte(d*7+p*3+1))
		}
		mustRegister(t, c, fmt.Sprintf("doc-%02d", d), pages...)
	}

	stopVerifier := make(chan struct{})
	var vwg sync.WaitGroup
	vwg.Add(1)
	go func() {
		defer vwg.Done()
		for {
			select {
			case <-stopVerifier:
				return
			default:
			}
			mv := c.MaintenanceSnapshot()
			for _, r := range mv.Receipts {
				if err := c.VerifyReceipt(r); err != nil {
					t.Errorf("concurrent verify receipt %s: %v", r.Key(), err)
					return
				}
			}
			_ = c.Quarantined()
			time.Sleep(time.Millisecond)
		}
	}()

	var wg sync.WaitGroup
	errCh := make(chan error, 64)
	for w := 0; w < workers; w++ {
		wg.Add(1)
		go func(w int) {
			defer wg.Done()
			docID := fmt.Sprintf("doc-%02d", w)
			taskID := fmt.Sprintf("worker-%02d", w)
			if err := c.StartTask(taskID, docID); err != nil {
				errCh <- fmt.Errorf("%s start: %w", taskID, err)
				return
			}
			for p := 0; p < pagesPerDoc; p++ {
				h, err := c.FetchPage(taskID, p)
				if err != nil {
					// Cancellation is expected for the targeted tasks; any
					// other error is reported.
					if !errors.Is(err, ErrTaskCancelled) && !errors.Is(err, ErrTaskCompleted) {
						errCh <- fmt.Errorf("%s p%d fetch: %w", taskID, p, err)
					}
					return
				}
				if len(h.Data) != pageSize {
					errCh <- fmt.Errorf("%s p%d bad size", taskID, p)
					return
				}
				dr, err := c.DispatchStrips(taskID, p, []Range{{Lo: 0, Hi: 64}, {Lo: 64, Hi: 128}})
				if err != nil {
					if errors.Is(err, ErrTaskCancelled) {
						return
					}
					errCh <- fmt.Errorf("%s p%d dispatch: %w", taskID, p, err)
					return
				}
				if err := c.AckConsumption(dr.RequestID, []Range{{Lo: 0, Hi: 64}, {Lo: 64, Hi: 128}}); err != nil {
					errCh <- fmt.Errorf("%s p%d ack: %w", taskID, p, err)
					return
				}
				if _, err := c.ErasePage(taskID, p); err != nil {
					errCh <- fmt.Errorf("%s p%d erase: %w", taskID, p, err)
					return
				}
			}
		}(w)
	}

	// Cancel two workers shortly after the pipeline starts.
	wg.Add(1)
	go func() {
		defer wg.Done()
		time.Sleep(2 * time.Millisecond)
		_ = c.CancelTask("worker-00")
		_ = c.CancelTask("worker-01")
	}()

	wg.Wait()
	close(errCh)
	for err := range errCh {
		t.Error(err)
	}
	close(stopVerifier)
	vwg.Wait()

	if t.Failed() {
		return
	}

	// Every receipt produced under concurrency must verify, and the whole
	// journal must replay into a consistent cache.
	for _, r := range c.Receipts() {
		if err := c.VerifyReceipt(r); err != nil {
			t.Fatalf("final verify %s: %v", r.Key(), err)
		}
		if err := VerifyReceiptInDir(dir, r); err != nil {
			t.Fatalf("dir verify %s: %v", r.Key(), err)
		}
	}
	if err := c.Close(); err != nil {
		t.Fatal(err)
	}
	recovered, err := NewCache(dir)
	if err != nil {
		t.Fatalf("replay after concurrent run: %v", err)
	}
	defer recovered.Close()
	for _, r := range recovered.Receipts() {
		if err := recovered.VerifyReceipt(r); err != nil {
			t.Fatalf("recovered verify %s: %v", r.Key(), err)
		}
	}
	if len(recovered.Quarantined()) != 0 {
		t.Fatalf("fully acked concurrent run must have no quarantine: %+v", recovered.Quarantined())
	}
}
