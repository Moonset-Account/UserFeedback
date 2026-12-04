// Package bpred implements a two-level global-history branch predictor
// replayer for CPU performance experiments.
//
// First level: a global history register (GHR) containing the most recent
// branch outcomes. Second level: a pattern-history table (PHT) of 2-bit
// saturating counters. A branch fetch combines its address with the GHR to
// select one counter. The prediction is shifted into the speculative GHR
// immediately; counters are updated only when a branch commits in program
// order, using the table index captured at fetch time.
package bpred

import (
	"fmt"
)

// Counter values are 2-bit saturating counters: 0 = strongly not taken,
// 1 = weakly not taken, 2 = weakly taken, 3 = strongly taken.
const (
	maxCounter  = 3
	initCounter = 2
)

// Config describes the predictor geometry.
type Config struct {
	// HistoryBits is the width of the global history register (1..63).
	HistoryBits uint
	// TableBits is log2 of the number of 2-bit counters (1..20).
	TableBits uint
}

func (c Config) validate() error {
	if c.HistoryBits == 0 || c.HistoryBits > 63 {
		return fmt.Errorf("bpred: HistoryBits must be in [1,63], got %d", c.HistoryBits)
	}
	if c.TableBits == 0 || c.TableBits > 20 {
		return fmt.Errorf("bpred: TableBits must be in [1,20], got %d", c.TableBits)
	}
	return nil
}

// Prediction records the full basis of one fetch-time prediction.
type Prediction struct {
	Seq           int    // program-order sequence number assigned at fetch
	Address       uint64 // branch address used for indexing
	Index         int    // PHT index selected at fetch time
	GHR           uint64 // global history observed at fetch
	CounterBefore uint8  // counter value before the prediction
	PredictedTaken bool
}

type branchState int

const (
	stateSpeculative branchState = iota
	stateCommitted
	stateSquashed
)

type branchRecord struct {
	pred     Prediction
	actual   bool
	resolved bool
	state    branchState
}

// ReceiptStatus describes how a resolution receipt was handled.
type ReceiptStatus int

const (
	// ReceiptAccepted means the outcome was retained for the later commit.
	ReceiptAccepted ReceiptStatus = iota
	// ReceiptLateInvalidated means the branch had been squashed; the receipt
	// is recognized and discarded without touching state.
	ReceiptLateInvalidated
	// ReceiptDuplicate means the branch had already been resolved.
	ReceiptDuplicate
	// ReceiptUnknown means the sequence number was never fetched.
	ReceiptUnknown
)

func (s ReceiptStatus) String() string {
	switch s {
	case ReceiptAccepted:
		return "accepted"
	case ReceiptLateInvalidated:
		return "late-invalidated"
	case ReceiptDuplicate:
		return "duplicate"
	case ReceiptUnknown:
		return "unknown"
	default:
		return fmt.Sprintf("receipt-status(%d)", int(s))
	}
}

// Receipt is the result of a resolution event.
type Receipt struct {
	Seq    int
	Status ReceiptStatus
}

// CommitStatus describes how a commit event was handled.
type CommitStatus int

const (
	// CommitCorrect means the branch committed and its prediction matched.
	CommitCorrect CommitStatus = iota
	// CommitMisprediction means the branch committed, its prediction was
	// wrong, its counter and the speculative history were repaired, and all
	// younger speculative branches were squashed.
	CommitMisprediction
	// CommitIgnoredInvalidated means the commit named a squashed branch.
	CommitIgnoredInvalidated
	// CommitDuplicate means the branch had already committed.
	CommitDuplicate
	// CommitOutOfOrder means a younger branch tried to commit before the
	// oldest uncommitted branch; the event was rejected.
	CommitOutOfOrder
	// CommitUnresolved means the branch had no resolution yet.
	CommitUnresolved
	// CommitUnknown means the sequence number was never fetched.
	CommitUnknown
)

func (s CommitStatus) String() string {
	switch s {
	case CommitCorrect:
		return "correct"
	case CommitMisprediction:
		return "misprediction"
	case CommitIgnoredInvalidated:
		return "ignored-invalidated"
	case CommitDuplicate:
		return "duplicate"
	case CommitOutOfOrder:
		return "out-of-order"
	case CommitUnresolved:
		return "unresolved"
	case CommitUnknown:
		return "unknown"
	default:
		return fmt.Sprintf("commit-status(%d)", int(s))
	}
}

// CommitResult is the result of a commit event.
type CommitResult struct {
	Seq            int
	Status         CommitStatus
	PredictedTaken bool
	ActualTaken    bool
	Index          int   // fetch-time index used for the counter update
	CounterAfter   uint8 // valid when the counter was updated
	Squashed       int   // number of younger branches squashed by this commit
}

// Stats accumulates observable counters.
type Stats struct {
	Fetches                 int
	Commits                 int
	CorrectCommits          int
	CommittedMispredictions int
	SquashedBranches        int
	LateReceipts            int
	IgnoredInvalidCommits   int
}

// Predictor is a single-core, single-threaded two-level predictor replayer.
// It is not safe for concurrent use.
type Predictor struct {
	cfg        Config
	table      []uint8
	ghr        uint64
	ghrMask    uint64
	tableMask  uint64
	records    []*branchRecord
	nextSeq    int
	head       int // oldest speculative, uncommitted branch; equals len(records) when none
	stats      Stats
	historyLog []uint64 // GHR after each fetch/commit repair, for diagnostics
}

// New creates a predictor. The table starts at weakly taken (2) everywhere.
func New(cfg Config) (*Predictor, error) {
	if err := cfg.validate(); err != nil {
		return nil, err
	}
	p := &Predictor{
		cfg:       cfg,
		table:     make([]uint8, 1<<cfg.TableBits),
		ghrMask:   (uint64(1) << cfg.HistoryBits) - 1,
		tableMask: (uint64(1) << cfg.TableBits) - 1,
	}
	for i := range p.table {
		p.table[i] = initCounter
	}
	return p, nil
}

// Config returns the predictor geometry.
func (p *Predictor) Config() Config { return p.cfg }

// Index computes the fetch-time PHT index for an address and a history value.
func (p *Predictor) Index(addr, ghr uint64) int {
	return int(((addr >> 2) ^ ghr) & p.tableMask)
}

// Fetch predicts a branch, shifts the predicted outcome into the speculative
// history, and returns the complete prediction basis.
func (p *Predictor) Fetch(addr uint64) Prediction {
	idx := p.Index(addr, p.ghr)
	counter := p.table[idx]
	pred := Prediction{
		Seq:            p.nextSeq,
		Address:        addr,
		Index:          idx,
		GHR:            p.ghr,
		CounterBefore:  counter,
		PredictedTaken: counter >= 2,
	}
	rec := &branchRecord{pred: pred, state: stateSpeculative}
	p.records = append(p.records, rec)
	p.nextSeq++
	p.ghr = ((p.ghr << 1) | boolBit(pred.PredictedTaken)) & p.ghrMask
	p.stats.Fetches++
	p.historyLog = append(p.historyLog, p.ghr)
	return pred
}

// Resolve records an actual outcome. Resolutions may arrive in any order.
// They never modify counters or history; the outcome is held until commit.
func (p *Predictor) Resolve(seq int, taken bool) Receipt {
	if seq < 0 || seq >= len(p.records) {
		return Receipt{Seq: seq, Status: ReceiptUnknown}
	}
	rec := p.records[seq]
	switch rec.state {
	case stateSquashed:
		p.stats.LateReceipts++
		return Receipt{Seq: seq, Status: ReceiptLateInvalidated}
	case stateCommitted:
		// A committed branch has a known outcome; a second receipt is a
		// duplicate, not a late receipt.
		return Receipt{Seq: seq, Status: ReceiptDuplicate}
	}
	if rec.resolved {
		return Receipt{Seq: seq, Status: ReceiptDuplicate}
	}
	rec.actual = taken
	rec.resolved = true
	return Receipt{Seq: seq, Status: ReceiptAccepted}
}

// Commit commits a branch in program order. Only the oldest uncommitted
// branch may commit. On a misprediction the branch's counter is updated with
// its fetch-time index, the GHR is rewound to the fetch-time snapshot and the
// actual outcome is shifted in, and every younger speculative branch is
// squashed.
func (p *Predictor) Commit(seq int) CommitResult {
	if seq < 0 || seq >= len(p.records) {
		return CommitResult{Seq: seq, Status: CommitUnknown}
	}
	rec := p.records[seq]
	res := CommitResult{Seq: seq}
	switch rec.state {
	case stateSquashed:
		p.stats.IgnoredInvalidCommits++
		res.Status = CommitIgnoredInvalidated
		return res
	case stateCommitted:
		res.Status = CommitDuplicate
		return res
	}
	if seq != p.head {
		res.Status = CommitOutOfOrder
		return res
	}
	if !rec.resolved {
		res.Status = CommitUnresolved
		return res
	}

	pred := rec.pred
	res.PredictedTaken = pred.PredictedTaken
	res.ActualTaken = rec.actual
	res.Index = pred.Index

	// Counter update: program-order commit, fetch-time index.
	p.table[pred.Index] = bump(p.table[pred.Index], rec.actual)
	res.CounterAfter = p.table[pred.Index]

	rec.state = stateCommitted
	p.stats.Commits++
	if pred.PredictedTaken == rec.actual {
		p.stats.CorrectCommits++
		res.Status = CommitCorrect
	} else {
		p.stats.CommittedMispredictions++
		// Keep this branch's true outcome as the last history bit and
		// discard the entire younger speculative history.
		p.ghr = ((pred.GHR << 1) | boolBit(rec.actual)) & p.ghrMask
		for i := seq + 1; i < len(p.records); i++ {
			if p.records[i].state == stateSpeculative {
				p.records[i].state = stateSquashed
				res.Squashed++
				p.stats.SquashedBranches++
			}
		}
		p.historyLog = append(p.historyLog, p.ghr)
		res.Status = CommitMisprediction
	}

	p.advanceHead()
	return res
}

func (p *Predictor) advanceHead() {
	for p.head < len(p.records) && p.records[p.head].state != stateSpeculative {
		p.head++
	}
}

// GHR returns the current (possibly speculative) global history.
func (p *Predictor) GHR() uint64 { return p.ghr }

// CounterAt returns a copy of one PHT counter.
func (p *Predictor) CounterAt(index int) (uint8, bool) {
	if index < 0 || index >= len(p.table) {
		return 0, false
	}
	return p.table[index], true
}

// Table returns a copy of the whole PHT.
func (p *Predictor) Table() []uint8 {
	out := make([]uint8, len(p.table))
	copy(out, p.table)
	return out
}

// PredictionAt returns the prediction basis recorded for a sequence number.
func (p *Predictor) PredictionAt(seq int) (Prediction, bool) {
	if seq < 0 || seq >= len(p.records) {
		return Prediction{}, false
	}
	return p.records[seq].pred, true
}

// Stats returns a snapshot of the accumulated counters.
func (p *Predictor) Stats() Stats { return p.stats }

// HistoryLog returns the GHR value recorded after every fetch and after every
// misprediction repair.
func (p *Predictor) HistoryLog() []uint64 {
	out := make([]uint64, len(p.historyLog))
	copy(out, p.historyLog)
	return out
}

func bump(counter uint8, taken bool) uint8 {
	if taken {
		if counter < maxCounter {
			return counter + 1
		}
		return maxCounter
	}
	if counter > 0 {
		return counter - 1
	}
	return 0
}

func boolBit(b bool) uint64 {
	if b {
		return 1
	}
	return 0
}
