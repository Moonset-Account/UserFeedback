// Package subtitleaudit implements a defensive, offline review module for
// subtitle evidence bundles.
//
// The evidence bundle contains a master draft (总稿), two contemporaneous
// proof drafts (两份同期校样, ProofA and ProofB) and one final screening
// draft (最终放映稿, Final). The solver explains every cue of Final as a
// sequence of correspondences against the two proofs. A correspondence may
// be 1:1, one final cue against two adjacent proof cues (split), or two
// adjacent final cues against one proof cue (merge). A correspondence is
// admitted only when the concatenated texts are equal (after the configurable
// normalizer) and the union frame coverage agrees within FrameTolerance.
//
// Each correspondence carries a source label (ProofA or ProofB). Switching the
// source between consecutive correspondences costs the fixed SwitchCost. The
// solver returns a minimum-cost explanation, every distinct optimal
// backtrack retained up to MaxAlternatives, and the frame-by-frame source
// consensus across ALL optimal explanations (frames where optimal
// explanations disagree are reported as mixed). Cue numbers (编号) are
// metadata only and never participate in matching or costing, so renumbering
// is never counted as a rewrite.
package subtitleaudit

import (
	"errors"
)

// ErrNoAlignment is returned when no complete minimum-cost explanation can
// cover every final cue under the supplied gates and options.
var ErrNoAlignment = errors.New("subtitleaudit: no complete alignment exists under the given text/time tolerance")

// SourceID identifies one of the two contemporaneous proofs.
type SourceID string

const (
	// SourceA is the first proof (校样甲).
	SourceA SourceID = "proof-a"
	// SourceB is the second proof (校样乙).
	SourceB SourceID = "proof-b"
)

// Cue is one subtitle entry: number, text and half-open frame span
// [StartFrame, EndFrame). The number is editorial metadata and is ignored by
// the alignment algorithm (renumbering is not a rewrite).
type Cue struct {
	No         int    `json:"no"`
	Text       string `json:"text"`
	StartFrame int64  `json:"startFrame"`
	EndFrame   int64  `json:"endFrame"`
}

// Script is an ordered subtitle draft.
type Script struct {
	Name string `json:"name"`
	Cues []Cue  `json:"cues"`
}

// Options controls matching gates, costs and result retention.
type Options struct {
	// FrameTolerance is the maximum allowed absolute difference, in frames,
	// between each corresponding block boundary (start and end of the union
	// coverage). Zero means exact frame equality.
	FrameTolerance int64

	// SwitchCost is the fixed cost charged whenever two consecutive
	// correspondences use different proofs. Must be >= 0; use DefaultOptions
	// and override when in doubt.
	SwitchCost int64

	// MaxAlternatives is the maximum number of distinct optimal
	// backtracks retained in Result.Alternatives. The consensus track is
	// always computed exactly from forward/backward optimal-edge analysis and
	// does not depend on this cap. A value <= 0 is replaced by 16.
	MaxAlternatives int

	// MaxTrackFrames bounds the expanded per-frame track length
	// (LastFrame-FirstFrame). When the final timeline is longer, Track is
	// nil and TrackSkipped is true; interval runs and cue consensus are
	// still reported. A value <= 0 is replaced by 2,000,000.
	MaxTrackFrames int64

	// NormalizeText optionally normalizes cue/block text before comparison.
	// When nil, DefaultNormalize is used (trim + collapse Unicode
	// whitespace runs to one space; comparison happens after concatenation,
	// so line-break spaces inside a joined block are tolerated).
	NormalizeText func(string) string

	// AllowSourceSkips permits advancing a proof pointer past one unused
	// proof cue at a time. Skipped cues carry no frame attribution and cost
	// SourceSkipCost each. The default (false) requires used proof cues of a
	// source to form a contiguous consumed run in order.
	AllowSourceSkips bool
	SourceSkipCost   int64
}

// DefaultOptions returns the documented default options: exact frame
// boundaries unless tolerance is supplied, one unit per proof switch, and up
// to 16 retained optimal backtracks.
func DefaultOptions() Options {
	return Options{
		FrameTolerance:  0,
		SwitchCost:      1,
		MaxAlternatives: 16,
		MaxTrackFrames:  2_000_000,
	}
}

func (o Options) withDefaults() Options {
	if o.MaxAlternatives <= 0 {
		o.MaxAlternatives = 16
	}
	if o.MaxTrackFrames <= 0 {
		o.MaxTrackFrames = 2_000_000
	}
	if o.NormalizeText == nil {
		o.NormalizeText = DefaultNormalize
	}
	return o
}

// ReviewRequest is the complete evidence bundle for one review.
// Master is optional advisory corroboration input; the optimization itself
// explains Final using only ProofA and ProofB as the statement requires.
type ReviewRequest struct {
	Master  *Script
	ProofA  *Script
	ProofB  *Script
	Final   *Script
	Options Options
}

// FrameLabel is the consensus provenance of one frame.
type FrameLabel uint8

const (
	// FrameEmpty means no final cue covers the frame (a gap).
	FrameEmpty FrameLabel = 0
	// FrameProofA means every optimal explanation attributes the frame to A.
	FrameProofA FrameLabel = 1
	// FrameProofB means every optimal explanation attributes the frame to B.
	FrameProofB FrameLabel = 2
	// FrameMixed means optimal explanations disagree on the frame's source.
	FrameMixed FrameLabel = 3
)

// FrameRun is a maximal half-open frame interval [Start, End) carrying one
// consensus conclusion.
type FrameRun struct {
	Start  int64    `json:"startFrame"`
	End    int64    `json:"endFrame"`
	Source SourceID `json:"source,omitempty"`
}

// CueConsensus reports, for one final cue, the source labels reachable in any
// globally optimal explanation.
type CueConsensus struct {
	CueIndex   int        `json:"cueIndex"`
	StartFrame int64      `json:"startFrame"`
	EndFrame   int64      `json:"endFrame"`
	Unanimous  bool       `json:"unanimous"`
	Source     SourceID   `json:"source,omitempty"`
	Candidates []SourceID `json:"candidates"`
}

// FrameTrack is the expanded frame-by-frame consensus over
// [FirstFrame, LastFrame). Labels index frame FirstFrame+k.
type FrameTrack struct {
	FirstFrame int64        `json:"firstFrame"`
	LastFrame  int64        `json:"lastFrame"`
	Labels     []FrameLabel `json:"labels"`
}

// At returns the consensus label of frame f; frames outside the track are
// reported as FrameEmpty.
func (t *FrameTrack) At(f int64) FrameLabel {
	if t == nil || f < t.FirstFrame || f >= t.LastFrame {
		return FrameEmpty
	}
	return t.Labels[f-t.FirstFrame]
}

// Block is one aligned correspondence in an explanation. The index ranges
// are half-open into the respective Script.Cues slices.
type Block struct {
	FinalStart  int      `json:"finalStart"`
	FinalEnd    int      `json:"finalEnd"`
	Source      SourceID `json:"source"`
	SourceStart int      `json:"sourceStart"`
	SourceEnd   int      `json:"sourceEnd"`
	// Shape is "1:1", "1:2" (one final cue : two proof cues) or
	// "2:1" (two final cues : one proof cue).
	Shape string `json:"shape"`
	// IncurredSwitch reports whether this block starts a new proof source
	// relative to the preceding block.
	IncurredSwitch bool  `json:"incurredSwitch"`
	SwitchCost     int64 `json:"switchCost"`
	// Cost is the transition cost of this block (match cost is always zero
	// for a gate-passing correspondence; only switches cost).
	Cost int64 `json:"cost"`
}

// SkipEvent records a proof cue skipped while advancing a source pointer.
type SkipEvent struct {
	Source SourceID `json:"source"`
	Index  int      `json:"index"`
	Cost   int64    `json:"cost"`
}

// Explanation is one complete minimum-cost source interpretation.
type Explanation struct {
	Blocks      []Block     `json:"blocks"`
	Skips       []SkipEvent `json:"skips,omitempty"`
	Cost        int64       `json:"cost"`
	SwitchCount int         `json:"switchCount"`
}

// Result is the solver output.
type Result struct {
	// OptimalCost is the minimum total cost over all complete explanations.
	OptimalCost int64 `json:"optimalCost"`
	// SwitchCost is the configured fixed cost per switch (echoed).
	SwitchCost int64 `json:"switchCost"`
	// Best is a deterministic canonical optimal explanation; it is also the
	// first entry of Alternatives.
	Best *Explanation `json:"best"`
	// Alternatives holds distinct optimal backtracks retained for review
	// (at least two whenever a repeated-line tie produces them and the cap
	// allows).
	Alternatives []*Explanation `json:"alternatives"`
	// AlternativeLimit is the configured retention cap.
	AlternativeLimit int `json:"alternativeLimit"`
	// AlternativesTruncated is true when more optimal paths exist than the cap.
	AlternativesTruncated bool `json:"alternativesTruncated"`
	// OptimalPathCountCapped is the exact number of optimal paths up to
	// AlternativeLimit+1 (so values > cap mean "at least cap+1").
	OptimalPathCountCapped int `json:"optimalPathCountCapped"`
	// ConsensusRuns are maximal frame intervals whose source is identical in
	// EVERY optimal explanation.
	ConsensusRuns []FrameRun `json:"consensusRuns"`
	// AmbiguousRuns are maximal intervals where optimal explanations differ.
	AmbiguousRuns []FrameRun `json:"ambiguousRuns"`
	// CueConsensus is the per-final-cue candidate-source analysis.
	CueConsensus []CueConsensus `json:"cueConsensus"`
	// Track is the expanded per-frame consensus, or nil when the timeline is
	// beyond MaxTrackFrames.
	Track *FrameTrack `json:"track,omitempty"`
	// TrackSkipped reports that Track was omitted due to the size guard.
	TrackSkipped bool `json:"trackSkipped"`
}

// MasterBlockCheck is the advisory 总稿 corroboration of one Best block.
type MasterBlockCheck struct {
	BlockIndex   int    `json:"blockIndex"`
	Corroborated bool   `json:"corroborated"`
	Shape        string `json:"shape,omitempty"`
	MasterStart  int    `json:"masterStart,omitempty"`
	MasterEnd    int    `json:"masterEnd,omitempty"`
	Reason       string `json:"reason,omitempty"`
}

// MasterAudit reports whether the canonical best explanation's segments are
// independently present in the master draft under the same gates.
type MasterAudit struct {
	Available       bool               `json:"available"`
	Checks          []MasterBlockCheck `json:"checks"`
	Corroborated    int                `json:"corroborated"`
	AllCorroborated bool               `json:"allCorroborated"`
}

// Report bundles the solver result and the optional master audit.
type Report struct {
	Request Options      `json:"-"`
	Result  *Result      `json:"result"`
	Master  *MasterAudit `json:"master,omitempty"`
}
