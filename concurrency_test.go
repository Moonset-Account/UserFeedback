package prefixbeam_test

import (
	"fmt"
	"strconv"
	"sync"
	"testing"

	pb "prefixbeam"
)

// TestBatchConcurrentIndependentSessions drives many independent sessions
// through one shared Batch from separate goroutines. Each session's collected
// trace must still equal its own single-pass Decode; with -race this also
// exercises the Batch mutex and the independence of session state.
func TestBatchConcurrentIndependentSessions(t *testing.T) {
	cfg := testConfig(0, 3, "-", "a", "b")
	const nSessions = 16
	const nFrames = 8

	batch := pb.NewBatch(cfg)
	allFrames := make([][]pb.Frame, nSessions)
	allRef := make([][]pb.FrameResult, nSessions)
	for g := 0; g < nSessions; g++ {
		id := "sess-" + strconv.Itoa(g)
		if _, err := batch.Add(id); err != nil {
			t.Fatalf("Add %s: %v", id, err)
		}
		frames := make([]pb.Frame, nFrames)
		for i := range frames {
			w0 := int64(1 + (g+i)%3)
			w1 := int64(1 + (g*7+i)%5)
			w2 := int64(1 + (g*3+i)%4)
			frames[i] = weightsFrame(w0, w1, w2)
		}
		ref, err := pb.Decode(cfg, frames)
		if err != nil {
			t.Fatalf("Decode session %d: %v", g, err)
		}
		allFrames[g] = frames
		allRef[g] = ref
	}

	traces := make([][]pb.FrameResult, nSessions)
	var wg sync.WaitGroup
	errCh := make(chan error, nSessions)
	for g := 0; g < nSessions; g++ {
		wg.Add(1)
		go func(g int) {
			defer wg.Done()
			id := "sess-" + strconv.Itoa(g)
			out := make([]pb.FrameResult, 0, nFrames)
			for i, f := range allFrames[g] {
				res, err := batch.Process(id, f)
				if err != nil {
					errCh <- err
					return
				}
				if res.FrameIndex != i {
					errCh <- fmt.Errorf("session %d frame %d reported index %d", g, i, res.FrameIndex)
					return
				}
				out = append(out, res)
			}
			traces[g] = out
		}(g)
	}
	wg.Wait()
	close(errCh)
	for err := range errCh {
		t.Error(err)
	}

	for g := 0; g < nSessions; g++ {
		if !pb.TraceEqual(traces[g], allRef[g]) {
			t.Errorf("concurrent session %d trace diverged from one-shot", g)
		}
	}
	if batch.Len() != nSessions {
		t.Errorf("batch len = %d want %d", batch.Len(), nSessions)
	}
}
