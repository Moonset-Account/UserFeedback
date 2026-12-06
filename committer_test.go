package committer_test

import (
	"errors"
	"reflect"
	"testing"

	"buscommitter"
)

func mustSubmit(t *testing.T, e *committer.Engine, in committer.Inst) {
	t.Helper()
	if err := e.Submit(in); err != nil {
		t.Fatalf("Submit(seq=%d, op=%s): unexpected error: %v", in.Seq, in.Op, err)
	}
}

func deliver(t *testing.T, e *committer.Engine, c committer.Completion) committer.Delivery {
	t.Helper()
	d, err := e.DeliverCompletion(c)
	if err != nil {
		t.Fatalf("DeliverCompletion(request=%q): unexpected error: %v", c.RequestID, err)
	}
	return d
}

func commitSeqs(r committer.Result) []uint64 {
	out := make([]uint64, 0, len(r.CommitSequence))
	for _, c := range r.CommitSequence {
		out = append(out, c.Seq)
	}
	return out
}

func flushSeqs(r committer.Result) []uint64 {
	out := make([]uint64, 0, len(r.Flushed))
	for _, f := range r.Flushed {
		out = append(out, f.Seq)
	}
	return out
}

func equalU64(t *testing.T, got, want []uint64) {
	t.Helper()
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("sequence mismatch: got %v, want %v", got, want)
	}
}

func findIgnored(r committer.Result, id string, reason committer.IgnoreReason) *committer.IgnoredEvent {
	for i := range r.Ignored {
		ig := &r.Ignored[i]
		if ig.RequestID == id && ig.Reason == reason {
			return ig
		}
	}
	return nil
}

// Normal scenario: parallel reads within an instruction complete out of
// order, and commit still follows program order.
func TestCommitInProgramOrder_OutOfOrderParallelReads(t *testing.T) {
	e := committer.NewEngine(committer.Config{QueueCapacity: 8})

	mustSubmit(t, e, committer.Inst{Seq: 1, Op: committer.OpLoad, Reads: []committer.ReadReq{
		{ID: "R1a", Addr: 0x10},
	}})
	mustSubmit(t, e, committer.Inst{Seq: 2, Op: committer.OpLoad, Reads: []committer.ReadReq{
		{ID: "R2a", Addr: 0x20},
		{ID: "R2b", Addr: 0x28},
	}})
	mustSubmit(t, e, committer.Inst{Seq: 3, Op: committer.OpALU})

	if rep := e.Drain(); len(rep.Committed) != 0 {
		t.Fatalf("nothing is complete yet, but committed %v", rep.Committed)
	}

	// The second instruction's second read returns first.
	d := deliver(t, e, committer.Completion{RequestID: "R2b", OK: true, Data: 20})
	if !d.Applied {
		t.Fatal("R2b completion should apply")
	}
	if rep := e.Drain(); len(rep.Committed) != 0 {
		t.Fatalf("head seq1 still waits R1a; committed %v", rep.Committed)
	}

	// Oldest instruction's read returns: seq1 commits, seq2 still waits R2a.
	deliver(t, e, committer.Completion{RequestID: "R1a", OK: true, Data: 10})
	rep := e.Drain()
	equalU64(t, rep.Committed, []uint64{1})

	// Remaining read of seq2 returns; the whole tail commits in order.
	deliver(t, e, committer.Completion{RequestID: "R2a", OK: true, Data: 21})
	rep = e.Drain()
	equalU64(t, rep.Committed, []uint64{2, 3})

	res := e.Result()
	equalU64(t, commitSeqs(res), []uint64{1, 2, 3})
	if res.CommittedCount != 3 {
		t.Fatalf("CommittedCount = %d, want 3", res.CommittedCount)
	}
	var entry2 *committer.CommitEntry
	for i := range res.CommitSequence {
		if res.CommitSequence[i].Seq == 2 {
			entry2 = &res.CommitSequence[i]
		}
	}
	if entry2 == nil || entry2.TotalReads != 2 || entry2.CompletedReads != 2 {
		t.Fatalf("seq2 read accounting wrong: %+v", entry2)
	}
	if res.FirstException != nil {
		t.Fatalf("unexpected exception: %+v", res.FirstException)
	}
}

// Peripheral reads clear registers and peripheral writes change the device;
// both side effects execute at commit time in program order and are recorded.
func TestPeripheralSideEffects_OrderedAtCommit(t *testing.T) {
	e := committer.NewEngine(committer.Config{
		QueueCapacity: 8,
		InitialRegs:   map[string]uint64{"r1": 0x1234, "r2": 0xFFFF},
		InitialDevice: map[uint64]uint64{0x20: 0x55},
	})

	mustSubmit(t, e, committer.Inst{Seq: 1, Op: committer.OpLoad, Reads: []committer.ReadReq{
		{ID: "R1", Addr: 0x10},
	}})
	mustSubmit(t, e, committer.Inst{Seq: 2, Op: committer.OpPeriphWrite, Addr: 0x100, Data: 0xAA})
	mustSubmit(t, e, committer.Inst{Seq: 3, Op: committer.OpPeriphRead, Addr: 0x20, ClearRegs: []string{"r1"}})
	mustSubmit(t, e, committer.Inst{Seq: 4, Op: committer.OpALU})

	// The oldest instruction's ordinary read is outstanding: no peripheral
	// access may execute even though seq2/seq3 have no reads of their own.
	if rep := e.Drain(); len(rep.Peripherals) != 0 || len(rep.Committed) != 0 {
		t.Fatalf("peripheral executed before oldest settled: %+v", rep)
	}
	if got := e.Device().Read(0x100); got != 0 {
		t.Fatalf("periph write happened early: device[0x100]=0x%x", got)
	}
	if got := e.Registers()["r1"]; got != 0x1234 {
		t.Fatalf("periph read cleared register early: r1=0x%x", got)
	}

	deliver(t, e, committer.Completion{RequestID: "R1", OK: true, Data: 0x01})
	rep := e.Drain()
	equalU64(t, rep.Committed, []uint64{1, 2, 3, 4})

	res := e.Result()
	equalU64(t, commitSeqs(res), []uint64{1, 2, 3, 4})
	if len(res.Peripherals) != 2 {
		t.Fatalf("want 2 peripheral records, got %d: %+v", len(res.Peripherals), res.Peripherals)
	}

	w := res.Peripherals[0]
	if w.Order != 1 || w.Seq != 2 || w.Kind != committer.PeriphWrite ||
		w.Addr != 0x100 || w.Value != 0xAA || w.DeviceAfter != 0xAA {
		t.Fatalf("bad write record: %+v", w)
	}
	r := res.Peripherals[1]
	if r.Order != 2 || r.Seq != 3 || r.Kind != committer.PeriphRead ||
		r.Addr != 0x20 || r.Value != 0x55 || r.DeviceAfter != 0x55 {
		t.Fatalf("bad read record: %+v", r)
	}
	if len(r.Cleared) != 1 || r.Cleared[0].Name != "r1" || r.Cleared[0].OldValue != 0x1234 {
		t.Fatalf("register clear record wrong: %+v", r.Cleared)
	}
	if got := e.Registers()["r1"]; got != 0 {
		t.Fatalf("r1 not cleared: 0x%x", got)
	}
	if got := e.Registers()["r2"]; got != 0xFFFF {
		t.Fatalf("untouched register r2 changed: 0x%x", got)
	}
	if got := e.Device().Read(0x100); got != 0xAA {
		t.Fatalf("device write not visible: 0x%x", got)
	}

	// The commit entry for the peripheral read carries the same record.
	var entry3 *committer.CommitEntry
	for i := range res.CommitSequence {
		if res.CommitSequence[i].Seq == 3 {
			entry3 = &res.CommitSequence[i]
		}
	}
	if entry3 == nil || entry3.Periph == nil || entry3.Periph.Seq != 3 {
		t.Fatalf("commit entry missing peripheral record: %+v", entry3)
	}
}

// A younger instruction faults first. The older taken branch redirects away
// from it, so the early fault must be discarded with the flush and must never
// become the visible exception.
func TestNewerFaultFirst_TakenBranchFlushesIt(t *testing.T) {
	e := committer.NewEngine(committer.Config{QueueCapacity: 4})

	mustSubmit(t, e, committer.Inst{Seq: 1, Op: committer.OpLoad, Reads: []committer.ReadReq{
		{ID: "R1", Addr: 0x10},
	}})
	mustSubmit(t, e, committer.Inst{Seq: 2, Op: committer.OpBranch, BranchTaken: true})
	mustSubmit(t, e, committer.Inst{Seq: 3, Op: committer.OpLoad, Reads: []committer.ReadReq{
		{ID: "R3", Addr: 0x30},
	}})

	// Youngest instruction reports a bus fault before anything else settles.
	d := deliver(t, e, committer.Completion{
		RequestID: "R3", OK: false,
		Fault: &committer.FaultInfo{Code: committer.FaultBusError, Message: "synthetic bus error"},
	})
	if d.Applied != true {
		t.Fatal("fault completion should be recorded on its owner")
	}
	if rep := e.Drain(); len(rep.Committed) != 0 {
		t.Fatalf("seq1 still pending; cannot commit: %v", rep.Committed)
	}
	if res := e.Result(); res.FirstException != nil || len(res.CommitSequence) != 0 {
		t.Fatalf("early younger fault leaked into output: %+v", res)
	}

	// Oldest read completes; the drain commits seq1, then the taken branch
	// commits and flushes the younger speculative stream (including seq3).
	deliver(t, e, committer.Completion{RequestID: "R1", OK: true, Data: 1})
	rep := e.Drain()
	equalU64(t, rep.Committed, []uint64{1, 2})
	if len(rep.Flushed) != 1 {
		t.Fatalf("want one flush report, got %+v", rep.Flushed)
	}

	res := e.Result()
	equalU64(t, commitSeqs(res), []uint64{1, 2})
	if res.FirstException != nil {
		t.Fatalf("redirected-away fault became visible: %+v", res.FirstException)
	}
	equalU64(t, flushSeqs(res), []uint64{3})
	f := res.Flushed[0]
	if f.Reason != committer.FlushBranchRedirect || f.BySeq != 2 {
		t.Fatalf("flush reason/by wrong: %+v", f)
	}
	if f.DiscardedFault == nil || f.DiscardedFault.Code != committer.FaultBusError {
		t.Fatalf("flushed seq3 should retain its discarded fault: %+v", f.DiscardedFault)
	}
	if res.Stopped {
		t.Fatal("branch flush is not a terminal exception")
	}
}

// Same early fault, but the older branch does NOT redirect: the faulting
// instruction stays on the valid path and becomes the first visible exception
// once all older instructions commit.
func TestNewerFaultFirst_NotTakenBranchBecomesVisible(t *testing.T) {
	e := committer.NewEngine(committer.Config{QueueCapacity: 4})

	mustSubmit(t, e, committer.Inst{Seq: 1, Op: committer.OpLoad, Reads: []committer.ReadReq{
		{ID: "R1", Addr: 0x10},
	}})
	mustSubmit(t, e, committer.Inst{Seq: 2, Op: committer.OpBranch, BranchTaken: false})
	mustSubmit(t, e, committer.Inst{Seq: 3, Op: committer.OpLoad, Reads: []committer.ReadReq{
		{ID: "R3", Addr: 0x30},
	}})

	deliver(t, e, committer.Completion{
		RequestID: "R3", OK: false,
		Fault: &committer.FaultInfo{Code: committer.FaultTimeout},
	})
	deliver(t, e, committer.Completion{RequestID: "R1", OK: true, Data: 1})
	e.Drain()

	res := e.Result()
	if len(res.CommitSequence) != 3 {
		t.Fatalf("want trace [ok1 ok2 fault3], got %+v", res.CommitSequence)
	}
	entries := res.CommitSequence
	if entries[0].Outcome != committer.CommitOK || entries[1].Outcome != committer.CommitOK ||
		entries[1].Redirect || entries[2].Outcome != committer.CommitFault {
		t.Fatalf("unexpected outcomes: %+v", entries)
	}
	if res.FirstException == nil || res.FirstException.Seq != 3 ||
		res.FirstException.RequestID != "R3" || res.FirstException.Fault.Code != committer.FaultTimeout {
		t.Fatalf("wrong first visible exception: %+v", res.FirstException)
	}
	if !res.Stopped {
		t.Fatal("engine should stop after first visible exception")
	}
	if err := e.Submit(committer.Inst{Seq: 4, Op: committer.OpALU}); !errors.Is(err, committer.ErrEngineStopped) {
		t.Fatalf("submit after stop: want ErrEngineStopped, got %v", err)
	}
}

// When the older instruction itself faults (its completion arrives later than
// the younger fault), the oldest fault in program order wins; younger queued
// instructions — including a peripheral write — are aborted without executing.
func TestOlderFaultWinsOverEarlierNewerFault_AndBlocksPeriph(t *testing.T) {
	e := committer.NewEngine(committer.Config{
		QueueCapacity: 8,
		InitialDevice: map[uint64]uint64{},
	})

	mustSubmit(t, e, committer.Inst{Seq: 1, Op: committer.OpLoad, Reads: []committer.ReadReq{
		{ID: "R1", Addr: 0x10},
	}})
	// Seq2 is a peripheral write that must never run because seq1 faults first.
	mustSubmit(t, e, committer.Inst{Seq: 2, Op: committer.OpPeriphWrite, Addr: 0x100, Data: 0x99})
	mustSubmit(t, e, committer.Inst{Seq: 3, Op: committer.OpLoad, Reads: []committer.ReadReq{
		{ID: "R3", Addr: 0x30},
	}})

	// Younger fault arrives first.
	deliver(t, e, committer.Completion{
		RequestID: "R3", OK: false,
		Fault: &committer.FaultInfo{Code: committer.FaultBusError, Message: "young"},
	})
	if rep := e.Drain(); len(rep.Committed) != 0 {
		t.Fatalf("head seq1 pending: %v", rep.Committed)
	}

	// Older fault arrives afterwards.
	deliver(t, e, committer.Completion{
		RequestID: "R1", OK: false,
		Fault: &committer.FaultInfo{Code: committer.FaultPermission, Message: "old"},
	})
	rep := e.Drain()
	if rep.Faulted == nil || *rep.Faulted != 1 {
		t.Fatalf("Drain report faulted = %v, want 1", rep.Faulted)
	}

	res := e.Result()
	if res.FirstException == nil || res.FirstException.Seq != 1 {
		t.Fatalf("first visible exception must be oldest seq=1, got %+v", res.FirstException)
	}
	if res.FirstException.Fault.Code != committer.FaultPermission {
		t.Fatalf("wrong fault code: %+v", res.FirstException.Fault)
	}
	if len(res.CommitSequence) != 1 || res.CommitSequence[0].Outcome != committer.CommitFault {
		t.Fatalf("commit trace should contain only the seq1 fault: %+v", res.CommitSequence)
	}
	equalU64(t, flushSeqs(res), []uint64{2, 3})
	for _, f := range res.Flushed {
		if f.Reason != committer.FlushException || f.BySeq != 1 {
			t.Fatalf("wrong exception flush entry: %+v", f)
		}
	}
	if res.Flushed[1].DiscardedFault == nil || res.Flushed[1].DiscardedFault.Code != committer.FaultBusError {
		t.Fatalf("seq3 early fault should be retained as discarded: %+v", res.Flushed[1].DiscardedFault)
	}
	if len(res.Peripherals) != 0 {
		t.Fatalf("peripheral write must not execute after earlier exception: %+v", res.Peripherals)
	}
	if got := e.Device().Read(0x100); got != 0 {
		t.Fatalf("blocked peripheral write mutated device: 0x%x", got)
	}
}

// The central slot-reuse safety property: after a flush reuses a queue slot,
// a late response for the old request — even carrying the old slot generation
// tag — is rejected and cannot complete the new instruction occupying it.
func TestSlotReuse_LateStaleResponseCannotUpdateNewInstruction(t *testing.T) {
	e := committer.NewEngine(committer.Config{QueueCapacity: 3})

	mustSubmit(t, e, committer.Inst{Seq: 1, Op: committer.OpLoad, Reads: []committer.ReadReq{{ID: "R1", Addr: 0x10}}})
	mustSubmit(t, e, committer.Inst{Seq: 2, Op: committer.OpBranch, BranchTaken: true})
	mustSubmit(t, e, committer.Inst{Seq: 3, Op: committer.OpLoad, Reads: []committer.ReadReq{{ID: "R3", Addr: 0x30}}})

	slot3, gen3, ok := e.Binding(3)
	if !ok || slot3 != 2 || gen3 != 1 {
		t.Fatalf("initial binding of seq3 = slot=%d gen=%d ok=%v, want slot=2 gen=1", slot3, gen3, ok)
	}

	// Drain the first wave: seq1 commits, seq2 redirects and flushes seq3.
	deliver(t, e, committer.Completion{RequestID: "R1", OK: true, Data: 1})
	if rep := e.Drain(); !reflect.DeepEqual(rep.Committed, []uint64{1, 2}) {
		t.Fatalf("first drain committed %v", rep.Committed)
	}
	if got := flushSeqs(e.Result()); !reflect.DeepEqual(got, []uint64{3}) {
		t.Fatalf("flush list = %v, want [3]", got)
	}

	// New instructions refill all three slots in allocation order; seq6 reuses
	// slot 2 — the exact slot formerly bound to the flushed R3.
	mustSubmit(t, e, committer.Inst{Seq: 4, Op: committer.OpLoad, Reads: []committer.ReadReq{{ID: "R4", Addr: 0x40}}})
	mustSubmit(t, e, committer.Inst{Seq: 5, Op: committer.OpLoad, Reads: []committer.ReadReq{{ID: "R5", Addr: 0x50}}})
	mustSubmit(t, e, committer.Inst{Seq: 6, Op: committer.OpLoad, Reads: []committer.ReadReq{{ID: "R6", Addr: 0x60}}})

	s4, g4, _ := e.Binding(4)
	s5, g5, _ := e.Binding(5)
	s6, g6, _ := e.Binding(6)
	if !(s4 == 0 && g4 == 2 && s5 == 1 && g5 == 2 && s6 == 2 && g6 == 2) {
		t.Fatalf("reuse bindings wrong: seq4=(%d,%d) seq5=(%d,%d) seq6=(%d,%d)", s4, g4, s5, g5, s6, g6)
	}

	// 1) Late old response with the OLD generation tag echoed by the bus.
	d1 := deliver(t, e, committer.Completion{RequestID: "R3", Generation: gen3, OK: true, Data: 0xDEADBEEF})
	if d1.Applied || d1.Ignored == nil || d1.Ignored.Reason != committer.IgnoreStaleGeneration {
		t.Fatalf("tagged stale R3 must be ignored as stale_generation, delivery=%+v", d1)
	}
	if ig := findIgnored(e.Result(), "R3", committer.IgnoreStaleGeneration); ig == nil {
		t.Fatal("stale generation event missing from audit log")
	}

	// 2) Untagged late response for the same dead request identity.
	d2 := deliver(t, e, committer.Completion{RequestID: "R3", OK: true, Data: 0xBEEF})
	if d2.Applied || d2.Ignored == nil || d2.Ignored.Reason != committer.IgnoreStaleFlush {
		t.Fatalf("untagged stale R3 must be ignored as stale_after_flush, delivery=%+v", d2)
	}

	// 3) Even a late event carrying the slot's CURRENT generation is rejected
	// because the request owner was flushed (identity tombstone).
	d3 := deliver(t, e, committer.Completion{RequestID: "R3", Generation: g6, OK: true, Data: 0xCAFE})
	if d3.Applied || d3.Ignored == nil || d3.Ignored.Reason != committer.IgnoreStaleFlush {
		t.Fatalf("current-tag old identity must still be rejected, delivery=%+v", d3)
	}

	// None of the new instructions may have been completed by the stale traffic.
	if rep := e.Drain(); len(rep.Committed) != 0 {
		t.Fatalf("stale events completed new instructions; committed %v", rep.Committed)
	}
	if depth := e.QueueDepth(); depth != 3 {
		t.Fatalf("queue depth = %d, want 3 live new instructions", depth)
	}

	// Genuine completions arrive out of order among the new wave.
	deliver(t, e, committer.Completion{RequestID: "R5", OK: true, Data: 5})
	if rep := e.Drain(); len(rep.Committed) != 0 {
		t.Fatalf("head seq4 still waits R4; committed %v", rep.Committed)
	}
	deliver(t, e, committer.Completion{RequestID: "R4", OK: true, Data: 4})
	rep := e.Drain()
	equalU64(t, rep.Committed, []uint64{4, 5}) // seq6 still waits R6

	deliver(t, e, committer.Completion{RequestID: "R6", OK: true, Data: 6})
	rep = e.Drain()
	equalU64(t, rep.Committed, []uint64{6})

	res := e.Result()
	equalU64(t, commitSeqs(res), []uint64{1, 2, 4, 5, 6})
	if len(res.Ignored) != 3 {
		t.Fatalf("want exactly 3 ignored stale events, got %d: %+v", len(res.Ignored), res.Ignored)
	}
}

// A late response that returns after flush but BEFORE the slot is reused is
// caught by the flushed-owner tombstone even when its generation tag still
// matches the untouched slot generation.
func TestLateResponseAfterFlushBeforeSlotReuse(t *testing.T) {
	e := committer.NewEngine(committer.Config{QueueCapacity: 2})

	mustSubmit(t, e, committer.Inst{Seq: 1, Op: committer.OpBranch, BranchTaken: true})
	mustSubmit(t, e, committer.Inst{Seq: 2, Op: committer.OpLoad, Reads: []committer.ReadReq{{ID: "R2", Addr: 0x20}}})

	slot2, gen2, ok := e.Binding(2)
	if !ok || slot2 != 1 || gen2 != 1 {
		t.Fatalf("seq2 binding = (slot=%d gen=%d ok=%v), want slot=1 gen=1", slot2, gen2, ok)
	}

	e.Drain() // commit branch seq1; flush seq2
	if got := flushSeqs(e.Result()); !reflect.DeepEqual(got, []uint64{2}) {
		t.Fatalf("flushed = %v", got)
	}

	d := deliver(t, e, committer.Completion{RequestID: "R2", Generation: gen2, OK: true})
	if d.Applied || d.Ignored == nil || d.Ignored.Reason != committer.IgnoreStaleFlush {
		t.Fatalf("late pre-reuse response should be stale_after_flush: %+v", d)
	}

	// Reuse the queue with a fresh instruction and ensure normal flow works.
	mustSubmit(t, e, committer.Inst{Seq: 3, Op: committer.OpLoad, Reads: []committer.ReadReq{{ID: "R3", Addr: 0x30}}})
	deliver(t, e, committer.Completion{RequestID: "R3", OK: true})
	rep := e.Drain()
	equalU64(t, rep.Committed, []uint64{3})
	equalU64(t, commitSeqs(e.Result()), []uint64{1, 3})
}

// Read dependencies gate commit until every referenced request completes,
// even when the dependent instruction's own reads are already done.
func TestReadDependenciesGateCommit(t *testing.T) {
	e := committer.NewEngine(committer.Config{QueueCapacity: 8})

	mustSubmit(t, e, committer.Inst{Seq: 1, Op: committer.OpLoad, Reads: []committer.ReadReq{{ID: "R1", Addr: 0x10}}})
	mustSubmit(t, e, committer.Inst{Seq: 2, Op: committer.OpLoad,
		Reads:    []committer.ReadReq{{ID: "R2", Addr: 0x20}},
		ReadDeps: []string{"R1"},
	})
	mustSubmit(t, e, committer.Inst{Seq: 3, Op: committer.OpPeriphWrite, Addr: 0x70, Data: 0x01,
		ReadDeps: []string{"R2"},
	})

	// R2 (a dependency of seq3 and own read of seq2) completes early.
	deliver(t, e, committer.Completion{RequestID: "R2", OK: true, Data: 2})
	if rep := e.Drain(); len(rep.Committed) != 0 {
		t.Fatalf("seq1 head waits R1; committed %v", rep.Committed)
	}

	// R1 completes: seq1 commits; seq2 now has own read + dependency done;
	// seq3's dependency R2 is already done so its peripheral write fires.
	deliver(t, e, committer.Completion{RequestID: "R1", OK: true, Data: 0x42})
	rep := e.Drain()
	equalU64(t, rep.Committed, []uint64{1, 2, 3})

	res := e.Result()
	if len(res.Peripherals) != 1 || res.Peripherals[0].Seq != 3 {
		t.Fatalf("dependency-gated peripheral record wrong: %+v", res.Peripherals)
	}
	if got := e.Device().Read(0x70); got != 1 {
		t.Fatalf("dependency-gated write did not happen: 0x%x", got)
	}
}

// Completion anomalies are audited and never corrupt state.
func TestCompletionAnomalies_DuplicateAndUnknown(t *testing.T) {
	e := committer.NewEngine(committer.Config{QueueCapacity: 4})

	// Unknown request ID.
	d := deliver(t, e, committer.Completion{RequestID: "GHOST", OK: true})
	if d.Applied || d.Ignored == nil || d.Ignored.Reason != committer.IgnoreUnknownRequest {
		t.Fatalf("unknown event handling wrong: %+v", d)
	}

	mustSubmit(t, e, committer.Inst{Seq: 1, Op: committer.OpLoad, Reads: []committer.ReadReq{{ID: "R1", Addr: 0x10}}})
	d = deliver(t, e, committer.Completion{RequestID: "R1", OK: true, Data: 7})
	if !d.Applied {
		t.Fatal("first R1 completion should apply")
	}
	// Duplicate bus completion for the same request.
	d = deliver(t, e, committer.Completion{RequestID: "R1", OK: true, Data: 999})
	if d.Applied || d.Ignored == nil || d.Ignored.Reason != committer.IgnoreDuplicate {
		t.Fatalf("duplicate completion should be ignored: %+v", d)
	}

	rep := e.Drain()
	equalU64(t, rep.Committed, []uint64{1})
	res := e.Result()
	if res.CommittedCount != 1 {
		t.Fatalf("duplicate completion caused double commit: count=%d", res.CommittedCount)
	}
	if len(res.Ignored) != 2 {
		t.Fatalf("ignored audit want [unknown, duplicate], got %+v", res.Ignored)
	}

	if _, err := e.DeliverCompletion(committer.Completion{RequestID: ""}); !errors.Is(err, committer.ErrEmptyRequestID) {
		t.Fatalf("empty request id error = %v, want ErrEmptyRequestID", err)
	}
}

// API validation and queue-slot capacity behavior.
func TestSubmitValidationAndQueueCapacity(t *testing.T) {
	// Capacity one: the slot is occupied until Drain commits the instruction.
	e := committer.NewEngine(committer.Config{QueueCapacity: 1})
	mustSubmit(t, e, committer.Inst{Seq: 1, Op: committer.OpALU})
	if err := e.Submit(committer.Inst{Seq: 2, Op: committer.OpALU}); !errors.Is(err, committer.ErrQueueFull) {
		t.Fatalf("second submit on full queue: want ErrQueueFull, got %v", err)
	}
	e.Drain()
	mustSubmit(t, e, committer.Inst{Seq: 2, Op: committer.OpALU}) // slot freed by commit
	e.Drain()
	equalU64(t, commitSeqs(e.Result()), []uint64{1, 2})

	cases := []struct {
		name   string
		submit func(e *committer.Engine) error
		want   error
	}{
		{"out of order seq", func(e *committer.Engine) error {
			if err := e.Submit(committer.Inst{Seq: 2, Op: committer.OpALU}); err != nil {
				return err
			}
			return e.Submit(committer.Inst{Seq: 1, Op: committer.OpALU})
		}, committer.ErrSeqOutOfOrder},
		{"duplicate seq", func(e *committer.Engine) error {
			if err := e.Submit(committer.Inst{Seq: 1, Op: committer.OpALU}); err != nil {
				return err
			}
			return e.Submit(committer.Inst{Seq: 1, Op: committer.OpALU})
		}, committer.ErrDuplicateSeq},
		{"duplicate request id", func(e *committer.Engine) error {
			if err := e.Submit(committer.Inst{Seq: 1, Op: committer.OpLoad, Reads: []committer.ReadReq{{ID: "X"}}}); err != nil {
				return err
			}
			return e.Submit(committer.Inst{Seq: 2, Op: committer.OpLoad, Reads: []committer.ReadReq{{ID: "X"}}})
		}, committer.ErrDuplicateRequest},
		{"empty read id", func(e *committer.Engine) error {
			return e.Submit(committer.Inst{Seq: 1, Op: committer.OpLoad, Reads: []committer.ReadReq{{ID: ""}}})
		}, committer.ErrEmptyRequestID},
		{"unknown dependency", func(e *committer.Engine) error {
			return e.Submit(committer.Inst{Seq: 1, Op: committer.OpALU, ReadDeps: []string{"missing"}})
		}, committer.ErrUnknownDependency},
		{"unknown op", func(e *committer.Engine) error {
			return e.Submit(committer.Inst{Seq: 1, Op: committer.Op("nop-but-weird")})
		}, committer.ErrUnknownOp},
		{"dependency on flushed request", func(e *committer.Engine) error {
			// seq1 taken branch flushes seq2 which owns request R2.
			if err := e.Submit(committer.Inst{Seq: 1, Op: committer.OpBranch, BranchTaken: true}); err != nil {
				return err
			}
			if err := e.Submit(committer.Inst{Seq: 2, Op: committer.OpLoad, Reads: []committer.ReadReq{{ID: "R2"}}}); err != nil {
				return err
			}
			e.Drain()
			return e.Submit(committer.Inst{Seq: 3, Op: committer.OpALU, ReadDeps: []string{"R2"}})
		}, committer.ErrStaleDependency},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			x := committer.NewEngine(committer.Config{QueueCapacity: 8})
			err := tc.submit(x)
			if !errors.Is(err, tc.want) {
				t.Fatalf("submit error = %v, want errors.Is %v", err, tc.want)
			}
		})
	}
}

// The declarative script runner reproduces the fault-suppression + stale
// rejection interleaving end to end.
func TestRunScript_FlushAndStaleReplay(t *testing.T) {
	script := committer.Script{
		Name: "flush-stale-reuse",
		Config: committer.Config{
			QueueCapacity: 4,
			InitialDevice: map[uint64]uint64{0x20: 0x77},
		},
		Actions: []committer.Action{
			{Type: committer.ActionSubmit, Inst: &committer.Inst{Seq: 1, Op: committer.OpLoad,
				Reads: []committer.ReadReq{{ID: "R1", Addr: 0x10}}}},
			{Type: committer.ActionSubmit, Inst: &committer.Inst{Seq: 2, Op: committer.OpBranch, BranchTaken: true}},
			{Type: committer.ActionSubmit, Inst: &committer.Inst{Seq: 3, Op: committer.OpLoad,
				Reads: []committer.ReadReq{{ID: "R3", Addr: 0x30}}}},
			{Type: committer.ActionComplete, Completion: &committer.Completion{
				RequestID: "R3", OK: false, Fault: &committer.FaultInfo{Code: committer.FaultBusError}}},
			{Type: committer.ActionDrain},
			{Type: committer.ActionComplete, Completion: &committer.Completion{RequestID: "R1", OK: true}},
			{Type: committer.ActionDrain}, // commits 1,2 and flushes 3
			{Type: committer.ActionSubmit, Inst: &committer.Inst{Seq: 4, Op: committer.OpPeriphRead,
				Addr: 0x20, ClearRegs: []string{"r9"}}},
			{Type: committer.ActionComplete, Completion: &committer.Completion{RequestID: "R3", OK: true}}, // late stale
			{Type: committer.ActionDrain}, // seq4 has no reads -> commits + peripheral read
		},
	}
	rep, err := committer.RunScript(script)
	if err != nil {
		t.Fatalf("RunScript: %v", err)
	}
	res := rep.Result
	equalU64(t, commitSeqs(res), []uint64{1, 2, 4})
	equalU64(t, flushSeqs(res), []uint64{3})
	if res.FirstException != nil {
		t.Fatalf("suppressed fault leaked: %+v", res.FirstException)
	}
	if ig := findIgnored(res, "R3", committer.IgnoreStaleFlush); ig == nil {
		t.Fatalf("script should record late R3 as stale: %+v", res.Ignored)
	}
	if len(res.Peripherals) != 1 || res.Peripherals[0].Seq != 4 || res.Peripherals[0].Value != 0x77 {
		t.Fatalf("script peripheral replay wrong: %+v", res.Peripherals)
	}
	if got := rep.Engine.Registers()["r9"]; got != 0 {
		t.Fatalf("periph read should clear r9: %d", got)
	}
	if len(rep.Drains) != 3 {
		t.Fatalf("want 3 drain reports, got %d", len(rep.Drains))
	}
}

// A script-level malformed action is reported with its index.
func TestRunScript_BadAction(t *testing.T) {
	_, err := committer.RunScript(committer.Script{Actions: []committer.Action{
		{Type: committer.ActionSubmit},
	}})
	if err == nil {
		t.Fatal("expected error for submit without inst")
	}
}
