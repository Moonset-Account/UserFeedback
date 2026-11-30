package delayq

import (
	"errors"
	"fmt"
	"sync"
	"testing"
	"time"
)

// TestConcurrency_LeasesRaceCalendarPublish runs real goroutines against one
// queue: workers dispatch/ack, a publisher keeps releasing new calendar
// versions and a reclaimer sweeps expired leases. It verifies the queue
// stays internally consistent, every message reaches a terminal state, no
// stale worker ever settles a newer attempt, and the emitted event log passes
// the replay audit without anomalies.
func TestConcurrency_LeasesRaceCalendarPublish(t *testing.T) {
	q := NewQueue(SystemClock{})

	// All-day window so dispatch timing only depends on the leases.
	cal, err := NewCalendar("racer", 1, testZone(), NewWindow(0, 0, 0, 23, 59, 59))
	if err != nil {
		t.Fatal(err)
	}
	if _, err := q.PublishCalendar(cal); err != nil {
		t.Fatal(err)
	}

	const total = 200
	for i := 0; i < total; i++ {
		original := NewLocalClock(NewDate(2026, time.June, 15), 0, 0, 0, 0)
		if _, err := q.Enqueue("racer", IdemKey(fmt.Sprintf("m%04d", i)), nil, original, 30*24*time.Hour); err != nil {
			t.Fatalf("enqueue %d: %v", i, err)
		}
	}

	var (
		wg        sync.WaitGroup
		stop      = make(chan struct{})
		settleErr = make(chan error, 256)
	)

	// Calendar publisher: emits new versions concurrently with everything
	// else. Versions must remain strictly increasing, so conflicts here would
	// indicate a real race in PublishCalendar's version check.
	wg.Add(1)
	go func() {
		defer wg.Done()
		v := 1
		for {
			select {
			case <-stop:
				return
			case <-time.After(time.Millisecond):
				v++
				next, perr := NewCalendar("racer", v, testZone(),
					NewWindow(0, 0, 0, 23, 59, 59))
				if perr != nil {
					settleErr <- perr
					return
				}
				if _, perr := q.PublishCalendar(next); perr != nil && !errors.Is(perr, ErrCalendarConflict) {
					settleErr <- perr
					return
				}
			}
		}
	}()

	// Expired-lease sweeper.
	wg.Add(1)
	go func() {
		defer wg.Done()
		for {
			select {
			case <-stop:
				return
			case <-time.After(2 * time.Millisecond):
				q.ReclaimExpired(0)
			}
		}
	}()

	// Worker pool: each grabbed lease is settled exactly once. Settlement
	// failures (expired/fence/attempt mismatch) are expected for workers that
	// lost their lease; they are recorded but never panic.
	const workers = 8
	var acked int64
	var ackMu sync.Mutex
	for w := 0; w < workers; w++ {
		wg.Add(1)
		go func(id int) {
			defer wg.Done()
			worker := WorkerID(fmt.Sprintf("w%d", id))
			for {
				lease, _, derr := q.Dispatch(worker, 5*time.Millisecond)
				if errors.Is(derr, ErrNoReadyMessage) {
					ackMu.Lock()
					done := acked >= total
					ackMu.Unlock()
					if done {
						return
					}
					time.Sleep(time.Millisecond)
					continue
				}
				if derr != nil {
					settleErr <- derr
					return
				}
				// Variable work so some leases expire before settlement.
				time.Sleep(time.Duration((id*3 + int(lease.Fence)%7)) * time.Millisecond)
				ref := AttemptRef{
					Tenant: "racer", Key: leaseKeyOf(lease.Attempt),
					Attempt: lease.Attempt, Fence: lease.Fence, Worker: worker,
				}
				if aerr := q.Ack(ref); aerr == nil {
					ackMu.Lock()
					acked++
					ackMu.Unlock()
				} else if !errors.Is(aerr, ErrLeaseExpired) &&
					!errors.Is(aerr, ErrFenceMismatch) &&
					!errors.Is(aerr, ErrAttemptMismatch) &&
					!errors.Is(aerr, ErrWrongState) {
					settleErr <- aerr
					return
				}
			}
		}(w)
	}

	// Overall bounded wait: drive until all messages are terminal.
	deadline := time.Now().Add(10 * time.Second)
	for time.Now().Before(deadline) {
		s := q.Stats()
		if s.Acked+s.Expired == total && s.Leased == 0 && s.Queued == 0 {
			break
		}
		time.Sleep(5 * time.Millisecond)
	}
	close(stop)
	wg.Wait()
	close(settleErr)
	for e := range settleErr {
		t.Fatalf("unexpected concurrent error: %v", e)
	}

	stats := q.Stats()
	if stats.Acked+stats.Expired != total {
		t.Fatalf("terminal count = %d (stats %+v), want %d", stats.Acked+stats.Expired, stats, total)
	}
	if stats.Leased != 0 || stats.Queued != 0 {
		t.Fatalf("non-terminal messages remain: %+v", stats)
	}

	// Every fencing token must be unique across the whole run.
	tokens := map[int64]int{}
	attemptsSeen := map[AttemptID]int{}
	for _, e := range q.Events() {
		if e.Type == EvDispatched {
			tokens[e.Fence]++
			attemptsSeen[e.AttemptID]++
		}
	}
	for fence, n := range tokens {
		if n != 1 {
			t.Fatalf("fencing token %d granted %d times", fence, n)
		}
	}
	// The same attempt identity may be granted multiple times only if a
	// reclaim/nack derived a NEW identity; therefore dispatch counts per
	// attempt id must be exactly one.
	for id, n := range attemptsSeen {
		if n != 1 {
			t.Fatalf("attempt %s dispatched %d times", id, n)
		}
	}

	// The complete event log must replay without structural anomalies.
	if _, err := Replay(q.Events()); err != nil {
		t.Fatalf("event log failed replay audit: %v", err)
	}
}

// leaseKeyOf extracts the idempotency key from an attempt id of shape
// "tenant:key#attempt" (keys in this test never contain ':' or '#').
func leaseKeyOf(id AttemptID) IdemKey {
	s := string(id)
	for i := len(s) - 1; i >= 0; i-- {
		if s[i] == '#' {
			s = s[:i]
			break
		}
	}
	for i := 0; i < len(s); i++ {
		if s[i] == ':' {
			return IdemKey(s[i+1:])
		}
	}
	return IdemKey(s)
}
