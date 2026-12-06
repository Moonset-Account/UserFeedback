// Package blockshrink implements a shrink-planning and replay module for a
// block volume whose high-address tail must be decommissioned while live
// logical extents are scattered among fragmented free holes in the retained
// physical prefix.
//
// The module is fully offline and operates on synthetic block images. It
// does not touch any real device, account or external service.
//
// Model
//
//   - Physical blocks are numbered [0, TotalBlocks). The retained prefix is
//     [0, PrefixLength); blocks at or above PrefixLength are the tail that
//     must be taken offline.
//   - A Segment is one contiguous logical extent of one logical view (the
//     primary volume or a snapshot) backed by one contiguous physical run.
//   - Segments with the identical physical (start, length) form one Run:
//     they are the same underlying blocks jointly referenced by multiple
//     views (snapshot sharing). A run is copied once and all of its
//     references are switched atomically together, so sharing survives
//     relocation.
//   - Fixed metadata blocks are pinned and can never be copied to another
//     location or used as a destination. Every fixed block must lie inside
//     the retained prefix.
//   - TransitBlocks is the size K of an additional contiguous spare pool at
//     [TotalBlocks, TotalBlocks+TransitBlocks). It is scratch space for
//     intermediate hops when the prefix holes are too fragmented to place a
//     run directly.
//
// A Plan is an ordered list of Steps. Each Step copies one contiguous run to
// a free destination and then atomically replaces every logical mapping of
// that run. The blocks of the previous location are reported as reclaimable
// by that step. A Replayer can be paused (and fully verified) immediately
// after the copy and immediately after the mapping switch of any step.
package blockshrink

import (
	"fmt"
	"sort"
	"strings"
)

// BlockID is a physical block address.
type BlockID int64

// BlockRange is a half-open contiguous physical range [Start, Start+Length).
type BlockRange struct {
	Start  BlockID
	Length int64
}

// End returns the exclusive end block.
func (r BlockRange) End() BlockID { return r.Start + BlockID(r.Length) }

// Contains reports whether b belongs to the range.
func (r BlockRange) Contains(b BlockID) bool {
	return b >= r.Start && b < r.End()
}

// Overlaps reports whether two half-open ranges intersect.
func (r BlockRange) Overlaps(o BlockRange) bool {
	return r.Start < o.End() && o.Start < r.End()
}

// Blocks returns all block ids in the range.
func (r BlockRange) Blocks() []BlockID {
	out := make([]BlockID, 0, r.Length)
	for b := r.Start; b < r.End(); b++ {
		out = append(out, b)
	}
	return out
}

func (r BlockRange) String() string {
	return fmt.Sprintf("[%d,%d)", r.Start, r.End())
}

// ReasonCode is a stable machine-readable feasibility/planning reason.
type ReasonCode string

const (
	// ReasonInvalidInput means the request is internally inconsistent.
	ReasonInvalidInput ReasonCode = "invalid_input"
	// ReasonFixedInTail means pinned metadata blocks live at/after the
	// prefix boundary, so decommissioning the tail would destroy metadata.
	ReasonFixedInTail ReasonCode = "fixed_block_in_tail"
	// ReasonInsufficientSpace means the prefix (after fixed blocks) cannot
	// hold all live runs by total block count.
	ReasonInsufficientSpace ReasonCode = "insufficient_prefix_space"
	// ReasonRunTooLargeForPrefixSegment means one run is longer than every
	// fixed-free contiguous segment inside the prefix.
	ReasonRunTooLargeForPrefixSegment ReasonCode = "run_too_large_for_prefix_segment"
	// ReasonNoContiguousPlacement means runs cannot be packed into the
	// fixed-delimited prefix segments without crossing a fixed block.
	ReasonNoContiguousPlacement ReasonCode = "no_contiguous_placement"
	// ReasonNoMoveSpace means no legal contiguous copy destination exists for
	// the runs that still have to move (typically the transit pool is too
	// small relative to the largest run / smallest free gap).
	ReasonNoMoveSpace ReasonCode = "no_contiguous_move_space"
)

// PlanError describes why a shrink plan cannot be produced. The Code is
// stable for callers; Message is a human-readable explanation (English).
type PlanError struct {
	Code    ReasonCode
	Message string
	// FixedTail lists fixed block ids located outside the retained prefix.
	FixedTail []BlockID
	// NeedBlocks / HaveBlocks carry capacity numbers for space failures.
	NeedBlocks int64
	HaveBlocks int64
	// Details carries optional structured diagnostics.
	Details map[string]string
}

func (e *PlanError) Error() string {
	var b strings.Builder
	b.WriteString(string(e.Code))
	if e.Message != "" {
		b.WriteString(": ")
		b.WriteString(e.Message)
	}
	if len(e.FixedTail) > 0 {
		ids := make([]string, len(e.FixedTail))
		for i, id := range e.FixedTail {
			ids[i] = fmt.Sprintf("%d", id)
		}
		b.WriteString(" (fixed tail blocks: ")
		b.WriteString(strings.Join(ids, ","))
		b.WriteString(")")
	}
	return b.String()
}

// Segment is one physical-backing-to-logical-extent mapping.
//
// Logical is the start block inside View; Length is the extent length in
// blocks; Phys is the start of the contiguous physical run. When several
// segments in different views share the exact same (Phys, Length), the
// planner treats them as one shared run and migrates them together.
//
// Data is optional synthetic payload for the segment (Length*BlockSize
// bytes). It is mainly useful for tests; when empty the replayer generates
// deterministic content derived from the initial physical addresses.
type Segment struct {
	View    string
	Logical int64
	Length  int64
	Phys    BlockID
	Data    []byte
}

// Request is the planner input.
type Request struct {
	// TotalBlocks is N, the number of physical blocks of the volume.
	TotalBlocks int64
	// PrefixLength is P: blocks [0,P) are the physical prefix to keep.
	// The tail [P,N) is the region to take offline.
	PrefixLength int64
	// TransitBlocks is K: size of the extra contiguous spare pool at
	// [N,N+K) used as intermediate copy space.
	TransitBlocks int64
	// BlockSize is the synthetic byte size of one block for replay and
	// verification. Zero defaults to 64. Real callers may set 4096.
	BlockSize int
	// Fixed lists pinned metadata block ids.
	Fixed []BlockID
	// FixedRanges lists pinned metadata ranges (merged with Fixed).
	FixedRanges []BlockRange
	// Segments are all logical-view mappings, including snapshots.
	Segments []Segment
	// ViewSizes optionally gives each view's logical address space size in
	// blocks for whole-image verification. Missing views default to the
	// highest mapped end.
	ViewSizes map[string]int64
	// Seed drives deterministic synthetic content generation.
	Seed uint64
}

// RunID identifies a canonical shared physical run.
type RunID string

// MappingRef is a reference to one logical segment that backs a run.
type MappingRef struct {
	// SegmentIndex is the index of the segment in Request.Segments.
	SegmentIndex int
	View         string
	Logical      int64
	Length       int64
}

// RunInfo describes one canonical physical run in the plan.
type RunInfo struct {
	ID      RunID
	Length  int64
	Initial BlockRange
	// Final is the assigned final location inside the retained prefix.
	Final BlockRange
	// Refs are all logical segments jointly referencing this run.
	Refs []MappingRef
	// Shared is true when more than one view/segment references the run.
	Shared bool
}

// Step is one executable relocation operation.
//
// Execution order on a Replayer: Copy (copy Src->Dst while all mappings
// still point at Src), then Commit (atomically switch every mapping in
// Switch to Dst). After Commit the ranges in Reclaim are no longer
// referenced by any logical view and may be recycled.
type Step struct {
	Index   int
	RunID   RunID
	Length  int64
	Src     BlockRange
	Dst     BlockRange
	Switch  []MappingRef
	Reclaim []BlockRange
	// Kind describes why the move exists: "final" places the run at its
	// assigned prefix slot; "park" is an intermediate transit/hole hop used
	// to break a fragmentation dependency.
	Kind string
	Note string
}

// ReclaimBlockIDs expands all Reclaim ranges into explicit block ids.
func (s Step) ReclaimBlockIDs() []BlockID {
	var out []BlockID
	for _, r := range s.Reclaim {
		out = append(out, r.Blocks()...)
	}
	return out
}

// Plan is the result of Plan: executable steps plus run metadata and the
// feasibility accounting used to explain reclaim.
type Plan struct {
	Request Request
	// Runs are the canonical runs sorted by initial physical start.
	Runs []RunInfo
	// Steps are ordered and already simulate the exact state transitions.
	Steps []Step
	// Prefix is [0, Request.PrefixLength).
	Prefix BlockRange
	// Tail is [PrefixLength, TotalBlocks): the region to decommission.
	Tail BlockRange
	// Transit is [TotalBlocks, TotalBlocks+TransitBlocks).
	Transit BlockRange
	// FixedSorted is the merged list of fixed ranges inside the volume.
	FixedSorted []BlockRange
	// FixedInTail are fixed block ids at or beyond PrefixLength.
	FixedInTail []BlockID
	// PlannerPath reports which scheduler produced the steps:
	// "constructive" or "bfs-fallback".
	PlannerPath string
}

// StepCount returns the number of executable steps.
func (p *Plan) StepCount() int { return len(p.Steps) }

// ReclaimableBlocksAfterStep returns the block ids reclaimed by step i.
func (p *Plan) ReclaimableBlocksAfterStep(i int) []BlockID {
	if i < 0 || i >= len(p.Steps) {
		return nil
	}
	return p.Steps[i].ReclaimBlockIDs()
}

// AllReclaimable returns the union of blocks reported reclaimable across
// all steps (a block can appear more than once when a run hops multiple
// times; callers that need the final free set should use a Replayer).
func (p *Plan) AllReclaimable() []BlockID {
	seen := map[BlockID]struct{}{}
	var out []BlockID
	for _, st := range p.Steps {
		for _, b := range st.ReclaimBlockIDs() {
			if _, ok := seen[b]; !ok {
				seen[b] = struct{}{}
				out = append(out, b)
			}
		}
	}
	sort.Slice(out, func(i, j int) bool { return out[i] < out[j] })
	return out
}

// Phase identifies an interruption point inside a step.
type Phase string

const (
	// PhaseAfterCopy is the point after the contiguous copy completed but
	// before the mapping switch (source still mapped).
	PhaseAfterCopy Phase = "after_copy_before_switch"
	// PhaseAfterCommit is the point after the atomic mapping switch.
	PhaseAfterCommit Phase = "after_switch"
)

// InterruptError is returned by Run hooks when execution is paused by the
// caller. It carries the verification report taken at the interruption point.
type InterruptError struct {
	StepIndex int
	Phase     Phase
	Err       error
	Report    *VerifyReport
}

func (e *InterruptError) Error() string {
	return fmt.Sprintf("interrupted at step %d (%s): %v", e.StepIndex, e.Phase, e.Err)
}

func (e *InterruptError) Unwrap() error { return e.Err }
