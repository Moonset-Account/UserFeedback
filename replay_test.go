package bpred

import "testing"

func TestReplayOutOfOrderEvents(t *testing.T) {
	cfg := Config{HistoryBits: 2, TableBits: 2}
	events := []Event{
		FetchEvent(0x1000), // seq 0
		FetchEvent(0x1010), // seq 1
		ResolveEvent(1, true),
		FetchEvent(0x1000), // seq 2
		ResolveEvent(0, false),
		ResolveEvent(2, false),
		CommitEvent(1), // out of order: rejected
		CommitEvent(0), // misprediction: predicted taken, actual not
		CommitEvent(2), // was squashed by commit 0
		ResolveEvent(2, true), // late receipt for squashed branch
	}
	out, err := Replay(cfg, events)
	if err != nil {
		t.Fatalf("Replay: %v", err)
	}
	if len(out.Predictions) != 3 {
		t.Fatalf("predictions = %d, want 3", len(out.Predictions))
	}
	if out.Predictions[0].CounterBefore != 2 || !out.Predictions[0].PredictedTaken {
		t.Fatalf("pred0 basis = %+v", out.Predictions[0].Prediction)
	}
	if out.Predictions[1].GHR != 1 {
		t.Fatalf("pred1 ghr = %d, want 1", out.Predictions[1].GHR)
	}
	if out.Predictions[2].GHR != 3 {
		t.Fatalf("pred2 ghr = %d, want 1 (history not yet repaired at fetch)", out.Predictions[2].GHR)
	}

	if out.Commits[0].Status != CommitOutOfOrder {
		t.Fatalf("first commit = %v, want out-of-order", out.Commits[0].Status)
	}
	if out.Commits[1].Status != CommitMisprediction {
		t.Fatalf("second commit = %v, want misprediction", out.Commits[1].Status)
	}
	if out.Commits[2].Status != CommitIgnoredInvalidated {
		t.Fatalf("third commit = %v, want ignored-invalidated", out.Commits[2].Status)
	}
	if out.Receipts[3].Status != ReceiptLateInvalidated {
		t.Fatalf("late receipt = %v, want late-invalidated", out.Receipts[3].Status)
	}
	if out.CommittedMispredictions != 1 {
		t.Fatalf("committed mispredictions = %d, want 1", out.CommittedMispredictions)
	}
}

func TestReplayUnknownKindRejected(t *testing.T) {
	_, err := Replay(Config{HistoryBits: 2, TableBits: 2}, []Event{{Kind: EventKind(99)}})
	if err == nil {
		t.Fatalf("expected error for unknown event kind")
	}
}

func TestReplayInvalidConfigRejected(t *testing.T) {
	if _, err := Replay(Config{}, nil); err == nil {
		t.Fatalf("expected error for invalid config")
	}
}
