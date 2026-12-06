package blockshrink

import (
	"bytes"
	"errors"
	"fmt"
	"sort"
)

// ErrInterrupt is the sentinel a Run hook returns to pause replay at the
// current phase. The InterruptError wrapping it carries the verification
// report taken at the pause point.
var ErrInterrupt = errors.New("blockshrink: replay interrupted by hook")

// ReplayPhase describes the replayer's position inside the step pipeline.
type ReplayPhase string

const (
	// ReplayIdle means the next step may be copied.
	ReplayIdle ReplayPhase = "idle"
	// ReplayCopied means the current step's copy finished and Commit is due.
	ReplayCopied ReplayPhase = "copy_done_before_switch"
)

// CopyRecord records one contiguous copy performed by the replayer.
type CopyRecord struct {
	StepIndex int
	RunID     RunID
	Src       BlockRange
	Dst       BlockRange
	Blocks    int64
}

// ReadFailure describes one mismatched logical read or invariant violation.
type ReadFailure struct {
	Kind    string
	View    string
	Logical int64
	RunID   RunID
	Block   BlockID
	Reason  string
}

func (f ReadFailure) String() string {
	return fmt.Sprintf("%s view=%q logical=%d run=%s block=%d: %s", f.Kind, f.View, f.Logical, f.RunID, f.Block, f.Reason)
}

// VerifyReport is the result of checking every logical read value and the
// mapping/reference invariants at the current replay point.
type VerifyReport struct {
	OK              bool
	BlockChecks     int
	ImageViewChecks int
	Failures        []ReadFailure
}

// Hooks are callbacks for Run. Returning ErrInterrupt from AfterCopy or
// AfterCommit pauses the run and Run returns an *InterruptError whose Report
// contains the verification at that point.
type Hooks struct {
	AfterCopy   func(r *Replayer, step *Step) error
	AfterCommit func(r *Replayer, step *Step) error
}

// Replayer executes a Plan against an in-memory synthetic block image and
// allows phase-level interruption and full logical verification.
//
// The replayer is single-goroutine by design; it models the storage
// semantics needed by the planner:
//
//   - Copy writes a contiguous run to a destination that is guaranteed not
//     to be referenced by any current mapping or fixed metadata; the source
//     stays mapped and untouched.
//   - Commit performs the atomic group mapping switch for the run (all
//     sharing references move together), after which the source range is
//     unreferenced and reclaimable.
type Replayer struct {
	req       Request
	plan      *Plan
	blockSize int

	// blocks holds the current physical byte image. Reclaimed blocks keep
	// stale bytes until overwritten, as real devices do.
	blocks map[BlockID][]byte
	// golden is the canonical payload of each run, captured at construction.
	golden map[RunID][]byte
	// loc is the current physical location of each canonical run.
	loc map[RunID]BlockRange
	// segRun maps Request.Segments index -> canonical run id.
	segRun []RunID

	nextStep    int
	phase       ReplayPhase
	pending     CopyRecord
	havePending bool

	copyCount int
	copies    []CopyRecord
	committed int
}

// NewReplayer builds a replay engine initialized from req and plan.
// Initial block contents are deterministic synthetic data derived from the
// initial physical addresses (unless explicit Segment.Data is supplied),
// and the same payloads are retained as verification golden images.
func NewReplayer(req Request, plan *Plan) (*Replayer, error) {
	if plan == nil {
		return nil, errors.New("blockshrink: nil plan")
	}
	bs := req.BlockSize
	if bs <= 0 {
		bs = 64
	}
	r := &Replayer{
		req:       req,
		plan:      plan,
		blockSize: bs,
		blocks:    map[BlockID][]byte{},
		golden:    map[RunID][]byte{},
		loc:       map[RunID]BlockRange{},
		segRun:    make([]RunID, len(req.Segments)),
		phase:     ReplayIdle,
	}
	for _, ri := range plan.Runs {
		g := make([]byte, ri.Length*int64(bs))
		var explicit []byte
		for _, ref := range ri.Refs {
			if d := req.Segments[ref.SegmentIndex].Data; len(d) > 0 {
				explicit = d
				break
			}
		}
		if explicit != nil {
			copy(g, explicit)
		} else {
			for j := int64(0); j < ri.Length; j++ {
				b := ri.Initial.Start + BlockID(j)
				synthBlock(g[j*int64(bs):(j+1)*int64(bs)], b, req.Seed)
			}
		}
		r.golden[ri.ID] = g
		r.loc[ri.ID] = ri.Initial
		for j := int64(0); j < ri.Length; j++ {
			b := ri.Initial.Start + BlockID(j)
			blk := make([]byte, bs)
			copy(blk, g[j*int64(bs):(j+1)*int64(bs)])
			r.blocks[b] = blk
		}
		for _, ref := range ri.Refs {
			if ref.SegmentIndex < 0 || ref.SegmentIndex >= len(r.segRun) {
				return nil, fmt.Errorf("plan reference segment index %d out of range", ref.SegmentIndex)
			}
			r.segRun[ref.SegmentIndex] = ri.ID
		}
	}
	return r, nil
}

// synthBlock fills one synthetic block with deterministic bytes that encode
// its origin physical block id and the request seed.
func synthBlock(buf []byte, phys BlockID, seed uint64) {
	p := uint64(phys)
	for k := range buf {
		shift := uint(k%8) * 8
		v := p>>shift ^ uint64(k)*0x9E3779B1 ^ seed>>shift
		buf[k] = byte(v)
	}
}

// Phase returns the current pipeline phase.
func (r *Replayer) Phase() ReplayPhase { return r.phase }

// NextStep returns the index of the next step expected by Copy.
func (r *Replayer) NextStep() int { return r.nextStep }

// CopyCount returns the number of contiguous copies performed so far.
func (r *Replayer) CopyCount() int { return r.copyCount }

// CopyRecords returns a copy of the copy event log.
func (r *Replayer) CopyRecords() []CopyRecord {
	out := make([]CopyRecord, len(r.copies))
	copy(out, r.copies)
	return out
}

// CommittedCount returns the number of mapping switches committed.
func (r *Replayer) CommittedCount() int { return r.committed }

// CurrentLocation returns the current physical range of a run.
func (r *Replayer) CurrentLocation(id RunID) (BlockRange, bool) {
	loc, ok := r.loc[id]
	return loc, ok
}

// referencedBlocks returns the set of physical blocks currently referenced
// by any mapping in any view plus all fixed metadata blocks.
func (r *Replayer) referencedBlocks() map[BlockID]struct{} {
	live := map[BlockID]struct{}{}
	for _, fr := range r.plan.FixedSorted {
		for b := fr.Start; b < fr.End(); b++ {
			live[b] = struct{}{}
		}
	}
	for _, loc := range r.loc {
		for b := loc.Start; b < loc.End(); b++ {
			live[b] = struct{}{}
		}
	}
	return live
}

// ReferenceCount returns the number of logical segment mappings referencing
// each current physical block. Shared runs yield counts > 1 at their new
// location; fully reclaimed ranges yield 0.
func (r *Replayer) ReferenceCount() map[BlockID]int {
	rc := map[BlockID]int{}
	for i, seg := range r.req.Segments {
		rid := r.segRun[i]
		loc := r.loc[rid]
		for j := int64(0); j < seg.Length; j++ {
			rc[loc.Start+BlockID(j)]++
		}
	}
	return rc
}

// IsReferenced reports whether a physical block is referenced by any logical
// view mapping or fixed metadata at the current replay point.
func (r *Replayer) IsReferenced(b BlockID) bool {
	_, ok := r.referencedBlocks()[b]
	return ok
}

// Copy executes the copy phase of one step. It enforces the safety rule that
// no destination block may still be referenced by any logical view or fixed
// metadata, and that source/destination are disjoint equal-length runs.
func (r *Replayer) Copy(st *Step) error {
	if st == nil {
		return errors.New("nil step")
	}
	if r.phase == ReplayCopied {
		return fmt.Errorf("step %d already copied; call Commit before copying the next step", r.pending.StepIndex)
	}
	if st.Index != r.nextStep {
		return fmt.Errorf("expected step index %d, got %d", r.nextStep, st.Index)
	}
	if st.Index < 0 || st.Index >= len(r.plan.Steps) {
		return fmt.Errorf("step index %d outside plan (len=%d)", st.Index, len(r.plan.Steps))
	}
	ri, ok := r.runInfo(st.RunID)
	if !ok {
		return fmt.Errorf("step %d references unknown run %q", st.Index, st.RunID)
	}
	if st.Length != ri.Length || st.Src.Length != ri.Length || st.Dst.Length != ri.Length {
		return fmt.Errorf("step %d length mismatch: run=%d step=%d src=%s dst=%s", st.Index, ri.Length, st.Length, st.Src, st.Dst)
	}
	cur, ok := r.loc[st.RunID]
	if !ok {
		return fmt.Errorf("run %q has no current location", st.RunID)
	}
	if cur != st.Src {
		return fmt.Errorf("step %d source %s does not match current location %s of run %s", st.Index, st.Src, cur, st.RunID)
	}
	if st.Src.Overlaps(st.Dst) {
		return fmt.Errorf("step %d source %s overlaps destination %s", st.Index, st.Src, st.Dst)
	}
	if st.Dst.Start < 0 || st.Dst.End() > BlockID(r.req.TotalBlocks)+BlockID(r.req.TransitBlocks) {
		return fmt.Errorf("step %d destination %s outside physical universe", st.Index, st.Dst)
	}

	live := r.referencedBlocks()
	for j := int64(0); j < st.Length; j++ {
		db := st.Dst.Start + BlockID(j)
		if _, busy := live[db]; busy {
			return fmt.Errorf("step %d destination block %d is still referenced by a logical view or fixed metadata; overwriting it is forbidden before the switch", st.Index, db)
		}
		sb := st.Src.Start + BlockID(j)
		src, ok := r.blocks[sb]
		if !ok || len(src) != r.blockSize {
			return fmt.Errorf("step %d source block %d has no readable synthetic image", st.Index, sb)
		}
		dst := make([]byte, r.blockSize)
		copy(dst, src)
		r.blocks[db] = dst
	}

	r.copyCount++
	rec := CopyRecord{StepIndex: st.Index, RunID: st.RunID, Src: st.Src, Dst: st.Dst, Blocks: st.Length}
	r.copies = append(r.copies, rec)
	r.pending = rec
	r.havePending = true
	r.phase = ReplayCopied
	return nil
}

// Commit performs the atomic mapping switch of the copied step: the run's
// single location pointer is replaced, which simultaneously repoints every
// segment in Step.Switch (including all sharing snapshots) to the new range.
func (r *Replayer) Commit(st *Step) error {
	if st == nil {
		return errors.New("nil step")
	}
	if r.phase != ReplayCopied || !r.havePending {
		return fmt.Errorf("commit called for step %d without a completed copy", st.Index)
	}
	if st.Index != r.pending.StepIndex || st.Index != r.nextStep {
		return fmt.Errorf("commit/step ordering mismatch: pending=%d next=%d got=%d", r.pending.StepIndex, r.nextStep, st.Index)
	}
	if st.RunID != r.pending.RunID || st.Src != r.pending.Src || st.Dst != r.pending.Dst {
		return fmt.Errorf("step %d was modified between Copy and Commit", st.Index)
	}
	// Verify the copied image is present and byte-identical to the source
	// before publishing the switch.
	for j := int64(0); j < st.Length; j++ {
		sb := st.Src.Start + BlockID(j)
		db := st.Dst.Start + BlockID(j)
		if !bytes.Equal(r.blocks[sb], r.blocks[db]) {
			return fmt.Errorf("step %d copy verification failed at block offset %d", st.Index, j)
		}
	}

	// Atomic group switch: one state transition for the whole shared run.
	r.loc[st.RunID] = st.Dst
	r.phase = ReplayIdle
	r.havePending = false
	r.pending = CopyRecord{}
	r.nextStep++
	r.committed++
	return nil
}

func (r *Replayer) runInfo(id RunID) (*RunInfo, bool) {
	for i := range r.plan.Runs {
		if r.plan.Runs[i].ID == id {
			return &r.plan.Runs[i], true
		}
	}
	return nil, false
}

// Verify reads every mapped logical byte through the current mappings and
// compares it with the run's canonical golden image. It also compares whole
// per-view logical images (including unmapped holes as zero) and checks
// mapping/reference invariants.
func (r *Replayer) Verify() (*VerifyReport, error) {
	rep := &VerifyReport{OK: true}
	bs := int64(r.blockSize)

	add := func(f ReadFailure) {
		rep.Failures = append(rep.Failures, f)
		rep.OK = false
	}

	// 1) Every mapped segment, block by block through current mappings.
	for i, seg := range r.req.Segments {
		rid := r.segRun[i]
		loc := r.loc[rid]
		golden := r.golden[rid]
		if len(golden) != int(seg.Length*bs) {
			add(ReadFailure{Kind: "golden", View: seg.View, Logical: seg.Logical, RunID: rid, Reason: "golden length mismatch"})
			continue
		}
		for j := int64(0); j < seg.Length; j++ {
			phys := loc.Start + BlockID(j)
			got := r.blocks[phys]
			want := golden[j*bs : (j+1)*bs]
			rep.BlockChecks++
			if len(got) != r.blockSize || !bytes.Equal(got, want) {
				add(ReadFailure{
					Kind: "logical-read", View: seg.View, Logical: seg.Logical + j,
					RunID: rid, Block: phys,
					Reason: fmt.Sprintf("read at logical block %d (physical %s) does not match canonical payload", seg.Logical+j, BlockRange{Start: phys, Length: 1}),
				})
			}
		}
	}

	// 2) Whole logical view images against the assembled golden image.
	views := map[string]struct{}{}
	for _, s := range r.req.Segments {
		views[s.View] = struct{}{}
	}
	for v := range r.req.ViewSizes {
		views[v] = struct{}{}
	}
	viewNames := make([]string, 0, len(views))
	for v := range views {
		viewNames = append(viewNames, v)
	}
	sort.Strings(viewNames)
	for _, v := range viewNames {
		size := r.viewSizeBlocks(v)
		if size <= 0 {
			continue
		}
		wantImg := make([]byte, size*bs)
		for i, seg := range r.req.Segments {
			if seg.View != v {
				continue
			}
			rid := r.segRun[i]
			g := r.golden[rid]
			off := seg.Logical * bs
			copy(wantImg[off:off+seg.Length*bs], g)
		}
		gotImg, err := r.readViewImage(v, size)
		rep.ImageViewChecks++
		if err != nil {
			add(ReadFailure{Kind: "view-image", View: v, Reason: err.Error()})
			continue
		}
		if !bytes.Equal(gotImg, wantImg) {
			add(ReadFailure{Kind: "view-image", View: v, Reason: "assembled logical image differs from canonical image"})
		}
	}

	// 3) Structural invariants over current run locations.
	locs := make([]BlockRange, 0, len(r.loc))
	for _, loc := range r.loc {
		locs = append(locs, loc)
	}
	sort.Slice(locs, func(i, j int) bool { return locs[i].Start < locs[j].Start })
	for i := 1; i < len(locs); i++ {
		if locs[i-1].Overlaps(locs[i]) {
			add(ReadFailure{Kind: "invariant", Reason: fmt.Sprintf("current run locations overlap: %s and %s", locs[i-1], locs[i])})
		}
	}
	for rid, loc := range r.loc {
		if loc.Start < 0 || loc.End() > BlockID(r.req.TotalBlocks)+BlockID(r.req.TransitBlocks) {
			add(ReadFailure{Kind: "invariant", RunID: rid, Reason: fmt.Sprintf("location %s outside universe", loc)})
		}
		for _, fr := range r.plan.FixedSorted {
			if loc.Overlaps(fr) {
				add(ReadFailure{Kind: "invariant", RunID: rid, Reason: fmt.Sprintf("run location %s overlaps fixed metadata %s", loc, fr)})
			}
		}
	}
	return rep, nil
}

func (r *Replayer) viewSizeBlocks(v string) int64 {
	if sz, ok := r.req.ViewSizes[v]; ok && sz > 0 {
		return sz
	}
	var maxEnd int64
	for _, s := range r.req.Segments {
		if s.View == v {
			if end := s.Logical + s.Length; end > maxEnd {
				maxEnd = end
			}
		}
	}
	return maxEnd
}

// readViewImage reads size logical blocks of one view through current
// mappings; unmapped blocks read as zero.
func (r *Replayer) readViewImage(v string, size int64) ([]byte, error) {
	bs := int64(r.blockSize)
	img := make([]byte, size*bs)
	for i, seg := range r.req.Segments {
		if seg.View != v {
			continue
		}
		if seg.Logical+seg.Length > size {
			return nil, fmt.Errorf("segment logical range [%d,%d) exceeds view size %d", seg.Logical, seg.Logical+seg.Length, size)
		}
		rid := r.segRun[i]
		loc := r.loc[rid]
		for j := int64(0); j < seg.Length; j++ {
			phys := loc.Start + BlockID(j)
			blk, ok := r.blocks[phys]
			if !ok || len(blk) != r.blockSize {
				return nil, fmt.Errorf("missing physical block %d while reading view %q", phys, v)
			}
			off := (seg.Logical + j) * bs
			copy(img[off:off+bs], blk)
		}
	}
	return img, nil
}

// RunUntil executes steps 0..stepIndex and stops at the requested phase of
// step stepIndex, returning a full verification at that interruption point.
//
// Use PhaseAfterCopy to inspect the state immediately after the contiguous
// copy and before the atomic mapping switch; use PhaseAfterCommit to inspect
// the state immediately after the switch.
func (r *Replayer) RunUntil(stepIndex int, phase Phase) (*VerifyReport, error) {
	if stepIndex < 0 || stepIndex >= len(r.plan.Steps) {
		return nil, fmt.Errorf("RunUntil: step index %d out of range [0,%d)", stepIndex, len(r.plan.Steps))
	}
	if phase != PhaseAfterCopy && phase != PhaseAfterCommit {
		return nil, fmt.Errorf("RunUntil: unknown phase %q", phase)
	}
	for i := 0; i <= stepIndex; i++ {
		st := &r.plan.Steps[i]
		if err := r.Copy(st); err != nil {
			return nil, err
		}
		if i == stepIndex && phase == PhaseAfterCopy {
			return r.Verify()
		}
		if err := r.Commit(st); err != nil {
			return nil, err
		}
		if i == stepIndex && phase == PhaseAfterCommit {
			return r.Verify()
		}
	}
	return r.Verify()
}

// RunAll executes every step through copy+commit and returns the final
// verification report.
func (r *Replayer) RunAll() (*VerifyReport, error) {
	for i := range r.plan.Steps {
		st := &r.plan.Steps[i]
		if err := r.Copy(st); err != nil {
			return nil, err
		}
		if err := r.Commit(st); err != nil {
			return nil, err
		}
	}
	return r.Verify()
}

// Run executes the plan with optional hooks. A hook returning ErrInterrupt
// pauses execution; Run then verifies and returns an *InterruptError
// carrying the report. Any other hook error aborts and is returned directly.
func (r *Replayer) Run(h Hooks) (*VerifyReport, error) {
	for i := range r.plan.Steps {
		st := &r.plan.Steps[i]
		if err := r.Copy(st); err != nil {
			return nil, err
		}
		if h.AfterCopy != nil {
			if err := h.AfterCopy(r, st); err != nil {
				if errors.Is(err, ErrInterrupt) {
					rep, verr := r.Verify()
					if verr != nil {
						return rep, verr
					}
					return rep, &InterruptError{StepIndex: i, Phase: PhaseAfterCopy, Err: err, Report: rep}
				}
				return nil, err
			}
		}
		if err := r.Commit(st); err != nil {
			return nil, err
		}
		if h.AfterCommit != nil {
			if err := h.AfterCommit(r, st); err != nil {
				if errors.Is(err, ErrInterrupt) {
					rep, verr := r.Verify()
					if verr != nil {
						return rep, verr
					}
					return rep, &InterruptError{StepIndex: i, Phase: PhaseAfterCommit, Err: err, Report: rep}
				}
				return nil, err
			}
		}
	}
	return r.Verify()
}

// PlanAndReplay is the one-shot convenience: plan the request, build a
// replayer and execute the whole plan with verification.
func PlanAndReplay(req Request) (*Plan, *VerifyReport, error) {
	p, err := NewPlan(req)
	if err != nil {
		return nil, nil, err
	}
	rp, err := NewReplayer(req, p)
	if err != nil {
		return p, nil, err
	}
	rep, err := rp.RunAll()
	if err != nil {
		return p, rep, err
	}
	return p, rep, nil
}
