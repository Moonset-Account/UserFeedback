// Package playgate implements the receiver-side playback gate for a two-track
// encrypted call (a voice track and a sign-language video track).
//
// Both tracks must rotate to the new key generation at one jointly agreed media
// instant (the cut point). Frames cover half-open media-time intervals
// [Start, End); any frame whose interval straddles the cut point is discarded in
// its entirety. Before the rotation commitments of both tracks have arrived the
// gate only releases complete frames that lie strictly before the cut point.
// Once both commitments are present each track is drained independently by
// media time. The rotation can be cancelled until the first new-generation
// frame of either track has been released; after one track has gone audible (or
// visible) a late cancel cannot affect the other track, and retransmitted
// control messages can never make an already-rejected old frame reappear.
package playgate

import (
	"errors"
	"fmt"
	"sort"
	"sync"
	"time"
)

// TrackID identifies one of the two media tracks.
type TrackID string

const (
	// TrackVoice is the audio track.
	TrackVoice TrackID = "voice"
	// TrackSign is the sign-language video track.
	TrackSign TrackID = "sign"
)

// SwitchState is the global rotation state of the gate.
type SwitchState int

const (
	// StatePending: no complete set of commitments has been observed yet.
	StatePending SwitchState = iota
	// StateCommitted: commitments of both tracks are present; the rotation
	// proceeds at the cut point and may still be cancelled.
	StateCommitted
	// StateLocked: at least one track has released a new-generation frame;
	// the cancellation window is permanently closed.
	StateLocked
	// StateCanceled: the rotation was cancelled before any new-generation
	// frame was released.
	StateCanceled
)

// String renders the state for logs and diagnostics.
func (s SwitchState) String() string {
	switch s {
	case StatePending:
		return "pending"
	case StateCommitted:
		return "committed"
	case StateLocked:
		return "locked"
	case StateCanceled:
		return "canceled"
	default:
		return fmt.Sprintf("unknown-state-%d", int(s))
	}
}

// DropReason explains why a frame was refused or purged.
type DropReason int

const (
	// DropUnknownTrack: the frame belongs to a track the gate does not know.
	DropUnknownTrack DropReason = iota
	// DropInvalidInterval: End is not strictly greater than Start.
	DropInvalidInterval
	// DropStale: the frame starts before the track watermark (late/out of order).
	DropStale
	// DropDuplicate: an identical frame interval is already queued/played.
	DropDuplicate
	// DropSpansCut: the half-open interval straddles the cut point.
	DropSpansCut
	// DropWrongGeneration: frame generation does not match the gate decision
	// (new generation after cancel, or old generation at/after the cut once
	// the rotation is committed).
	DropWrongGeneration
)

// String renders the reason for logs and diagnostics.
func (r DropReason) String() string {
	switch r {
	case DropUnknownTrack:
		return "unknown-track"
	case DropInvalidInterval:
		return "invalid-interval"
	case DropStale:
		return "stale"
	case DropDuplicate:
		return "duplicate"
	case DropSpansCut:
		return "spans-cut"
	case DropWrongGeneration:
		return "wrong-generation"
	default:
		return fmt.Sprintf("unknown-reason-%d", int(r))
	}
}

// PushVerdict is the outcome of submitting a frame to the gate.
type PushVerdict int

const (
	// VerdictQueued: the frame was accepted and waits for its media time.
	VerdictQueued PushVerdict = iota
	// VerdictDropped: the frame was refused; see Reason.
	VerdictDropped
)

// String renders the verdict for logs and diagnostics.
func (v PushVerdict) String() string {
	switch v {
	case VerdictQueued:
		return "queued"
	case VerdictDropped:
		return "dropped"
	default:
		return fmt.Sprintf("unknown-verdict-%d", int(v))
	}
}

// ControlResult is the outcome of feeding an authenticated control message.
type ControlResult int

const (
	// ControlApplied: the message changed the gate state.
	ControlApplied ControlResult = iota
	// ControlRedundant: a repeated/superseded message that changed nothing.
	ControlRedundant
)

// String renders the control result for logs and diagnostics.
func (c ControlResult) String() string {
	switch c {
	case ControlApplied:
		return "applied"
	case ControlRedundant:
		return "redundant"
	default:
		return fmt.Sprintf("unknown-control-%d", int(c))
	}
}

// Programming / authentication-context errors. They describe malformed input
// rather than ordinary media-plane drops.
var (
	// ErrUnknownTrack is returned for control messages or frames of a track
	// the gate was not constructed with.
	ErrUnknownTrack = errors.New("playgate: unknown track")
	// ErrBadGeneration is returned when the plan does not name a positive
	// new key generation.
	ErrBadGeneration = errors.New("playgate: new generation must be greater than zero")
	// ErrBadCut is returned when the cut point is not strictly after the
	// playback start.
	ErrBadCut = errors.New("playgate: cut point must be strictly after playback start")
	// ErrNoTracks is returned when no tracks are configured.
	ErrNoTracks = errors.New("playgate: at least one track is required")
	// ErrBadInterval is returned when a frame has End <= Start.
	ErrBadInterval = errors.New("playgate: frame interval must have End > Start")
	// ErrUnknownSwitch is returned when a control message references a switch
	// instance the gate has never been told about.
	ErrUnknownSwitch = errors.New("playgate: control message references unknown switch")
	// ErrConflict is returned when a commitment contradicts the already
	// established plan (different cut point or new generation).
	ErrConflict = errors.New("playgate: commitment conflicts with established switch plan")
	// ErrWatermarkBackwards is returned when a caller attempts to move a
	// watermark to an earlier media time.
	ErrWatermarkBackwards = errors.New("playgate: watermark can only advance")
)

// Frame is one media frame carrying its key generation.
type Frame struct {
	Track TrackID
	// Seq is the source sequence number; used for duplicate diagnostics.
	Seq uint64
	// Gen is the key generation the frame was encrypted under.
	Gen uint64
	// Start is the inclusive media-time start of the frame interval.
	Start time.Duration
	// End is the exclusive media-time end of the frame interval.
	End time.Duration
}

// SwitchPlan is the jointly agreed rotation description carried by commitments.
type SwitchPlan struct {
	// SwitchID identifies this rotation instance; retransmissions reuse it.
	SwitchID string
	// Cut is the media instant at which the new generation takes effect.
	Cut time.Duration
	// NewGen is the key generation that must be used from Cut onwards.
	NewGen uint64
}

// Commitment is an already signature-verified per-track rotation commitment.
type Commitment struct {
	Track TrackID
	Plan  SwitchPlan
}

// Cancel is an already signature-verified rotation cancellation.
type Cancel struct {
	SwitchID string
}

// PushResult reports what happened to a submitted frame.
type PushResult struct {
	Verdict PushVerdict
	Reason  DropReason // valid only when Verdict == VerdictDropped
}

// TrackStats is a point-in-time snapshot of one track.
type TrackStats struct {
	Watermark time.Duration
	Queued    int
	Played    int
	Dropped   map[DropReason]int
}

// Stats is a point-in-time snapshot of the whole gate.
type Stats struct {
	State  SwitchState
	Tracks map[TrackID]TrackStats
}

type trackState struct {
	watermark time.Duration
	queue     []*Frame
	played    int
	dropped   map[DropReason]int
}

// Gate is the concurrency-safe playback gate.
type Gate struct {
	mu sync.Mutex

	tracks map[TrackID]*trackState
	order  []TrackID

	state  SwitchState
	plan   *SwitchPlan
	commit map[TrackID]bool
}

// NewGate constructs a gate for the given tracks (typically TrackVoice and
// TrackSign). playbackStart is the initial media watermark applied to every
// track; frames starting before it are stale.
func NewGate(tracks []TrackID, playbackStart time.Duration) (*Gate, error) {
	if len(tracks) == 0 {
		return nil, ErrNoTracks
	}
	g := &Gate{
		tracks: make(map[TrackID]*trackState, len(tracks)),
		state:  StatePending,
		commit: make(map[TrackID]bool, len(tracks)),
	}
	seen := make(map[TrackID]bool, len(tracks))
	for _, t := range tracks {
		if t == "" {
			return nil, ErrUnknownTrack
		}
		if seen[t] {
			continue
		}
		seen[t] = true
		g.order = append(g.order, t)
		g.tracks[t] = &trackState{
			watermark: playbackStart,
			dropped:   make(map[DropReason]int),
		}
	}
	return g, nil
}

// State returns the current rotation state.
func (g *Gate) State() SwitchState {
	g.mu.Lock()
	defer g.mu.Unlock()
	return g.state
}

// Plan returns a copy of the established plan, or nil while pending.
func (g *Gate) Plan() *SwitchPlan {
	g.mu.Lock()
	defer g.mu.Unlock()
	if g.plan == nil {
		return nil
	}
	p := *g.plan
	return &p
}

// Watermark returns the current playback cursor of a track.
func (g *Gate) Watermark(t TrackID) (time.Duration, error) {
	g.mu.Lock()
	defer g.mu.Unlock()
	ts, ok := g.tracks[t]
	if !ok {
		return 0, ErrUnknownTrack
	}
	return ts.watermark, nil
}

// Queued returns how many frames of a track are waiting to be drained.
func (g *Gate) Queued(t TrackID) (int, error) {
	g.mu.Lock()
	defer g.mu.Unlock()
	ts, ok := g.tracks[t]
	if !ok {
		return 0, ErrUnknownTrack
	}
	return len(ts.queue), nil
}

// SetWatermark advances the playback cursor of a track externally (for example
// when the renderer reports consumption). It never moves backwards and purges
// frames that become stale as a result.
func (g *Gate) SetWatermark(t TrackID, wm time.Duration) error {
	g.mu.Lock()
	defer g.mu.Unlock()
	ts, ok := g.tracks[t]
	if !ok {
		return ErrUnknownTrack
	}
	if wm < ts.watermark {
		return ErrWatermarkBackwards
	}
	if wm == ts.watermark {
		return nil
	}
	ts.watermark = wm
	g.purgeStaleLocked(t)
	return nil
}

// OnCommitment feeds one verified per-track commitment. The first commitment
// pins the plan (cut point and new generation); later commitments must match.
// The gate enters StateCommitted once every configured track has committed.
func (g *Gate) OnCommitment(c Commitment) (ControlResult, error) {
	g.mu.Lock()
	defer g.mu.Unlock()

	if _, ok := g.tracks[c.Track]; !ok {
		return 0, ErrUnknownTrack
	}
	if c.Plan.NewGen == 0 {
		return 0, ErrBadGeneration
	}
	if g.plan == nil {
		// The cut must lie in the future of every existing watermark at the
		// moment the plan is first established.
		for _, t := range g.order {
			if c.Plan.Cut <= g.tracks[t].watermark {
				return 0, ErrBadCut
			}
		}
		g.plan = &SwitchPlan{
			SwitchID: c.Plan.SwitchID,
			Cut:      c.Plan.Cut,
			NewGen:   c.Plan.NewGen,
		}
	} else if c.Plan.SwitchID != g.plan.SwitchID ||
		c.Plan.Cut != g.plan.Cut ||
		c.Plan.NewGen != g.plan.NewGen {
		// Later commitments must match the already pinned plan; watermarks may
		// legitimately have advanced past the cut by the time they arrive.
		return 0, ErrConflict
	}

	switch g.state {
	case StateCommitted, StateLocked:
		// Retransmitted or late commitment of an established rotation.
		if g.commit[c.Track] {
			return ControlRedundant, nil
		}
		g.commit[c.Track] = true
		return ControlApplied, nil
	case StateCanceled:
		// Cancellation is final; commitments of the dead rotation are noise.
		return ControlRedundant, nil
	default: // StatePending
		g.commit[c.Track] = true
		if len(g.commit) == len(g.tracks) {
			g.state = StateCommitted
		}
		return ControlApplied, nil
	}
}

// OnCancel feeds a verified cancellation. It only succeeds while no
// new-generation frame has been released on any track. Once the gate is locked
// the cancellation is ignored (ControlRedundant) and the other track still has
// to follow the original commitment.
func (g *Gate) OnCancel(c Cancel) (ControlResult, error) {
	g.mu.Lock()
	defer g.mu.Unlock()

	if g.plan == nil {
		return 0, ErrUnknownSwitch
	}
	if c.SwitchID != g.plan.SwitchID {
		return 0, ErrUnknownSwitch
	}
	switch g.state {
	case StateLocked, StateCanceled:
		return ControlRedundant, nil
	case StatePending, StateCommitted:
		g.state = StateCanceled
		// Queued new-generation frames can never play; purge them now.
		// Post-cut old-generation frames stay queued and become playable.
		for _, t := range g.order {
			g.purgeCanceledLocked(t)
		}
		return ControlApplied, nil
	default:
		return ControlRedundant, nil
	}
}

// Push submits a frame. Ordinary refusals are reported via the returned
// PushResult with VerdictDropped; a non-nil error indicates malformed use.
func (g *Gate) Push(f Frame) (PushResult, error) {
	g.mu.Lock()
	defer g.mu.Unlock()

	ts, ok := g.tracks[f.Track]
	if !ok {
		return PushResult{}, ErrUnknownTrack
	}
	if f.End <= f.Start {
		return PushResult{}, ErrBadInterval
	}

	// Stale frames (including late retransmissions of played media) never
	// re-enter the pipeline.
	if f.Start < ts.watermark {
		return g.dropLocked(f.Track, DropStale), nil
	}

	planKnown := g.plan != nil

	// The half-open interval [Start, End) straddles the cut when
	// Start < Cut < End. Such frames are always discarded whole.
	if planKnown && f.Start < g.plan.Cut && g.plan.Cut < f.End {
		return g.dropLocked(f.Track, DropSpansCut), nil
	}

	if planKnown {
		beforeCut := f.End <= g.plan.Cut
		isNew := f.Gen == g.plan.NewGen
		// The new generation may never appear before the cut, in any state.
		if beforeCut && isNew {
			return g.dropLocked(f.Track, DropWrongGeneration), nil
		}
		if !beforeCut {
			switch g.state {
			case StateCommitted, StateLocked:
				if !isNew {
					// Rotation is on: an old-generation frame at/after the
					// cut is refused.
					return g.dropLocked(f.Track, DropWrongGeneration), nil
				}
			case StateCanceled:
				if isNew {
					// Rotation is dead: new-generation frames are refused.
					return g.dropLocked(f.Track, DropWrongGeneration), nil
				}
			case StatePending:
				// Decision outstanding: post-cut frames of either generation
				// are retained until commit completes or cancel arrives.
			}
		}
	}

	// Duplicate detection: a retransmitted frame has the same source sequence
	// number and interval. A different sequence on the same interval is a
	// distinct frame and stays eligible.
	for _, q := range ts.queue {
		if q.Seq == f.Seq && q.Start == f.Start && q.End == f.End {
			return g.dropLocked(f.Track, DropDuplicate), nil
		}
	}

	// Insert in media-time order.
	ins := sort.Search(len(ts.queue), func(i int) bool {
		return ts.queue[i].Start >= f.Start
	})
	frame := f
	ts.queue = append(ts.queue, nil)
	copy(ts.queue[ins+1:], ts.queue[ins:])
	ts.queue[ins] = &frame
	return PushResult{Verdict: VerdictQueued}, nil
}

// Drain releases every frame of one track that is currently playable: the
// frame must start exactly at the track watermark and satisfy the gate's
// generation decision. Releasing the first new-generation frame locks the
// rotation permanently.
func (g *Gate) Drain(t TrackID) ([]*Frame, error) {
	g.mu.Lock()
	defer g.mu.Unlock()
	return g.drainUnlocked(t)
}

// DrainAll drains every track once and returns the released frames keyed by
// track. Tracks are processed in configuration order; each track is
// independently gated by its own watermark.
func (g *Gate) DrainAll() (map[TrackID][]*Frame, error) {
	g.mu.Lock()
	defer g.mu.Unlock()

	out := make(map[TrackID][]*Frame, len(g.order))
	for _, t := range g.order {
		frames, err := g.drainUnlocked(t)
		if err != nil {
			return nil, err
		}
		if len(frames) > 0 {
			out[t] = frames
		}
	}
	return out, nil
}

// Stats returns a snapshot of counters and watermarks.
func (g *Gate) Stats() Stats {
	g.mu.Lock()
	defer g.mu.Unlock()

	s := Stats{
		State:  g.state,
		Tracks: make(map[TrackID]TrackStats, len(g.order)),
	}
	for _, t := range g.order {
		ts := g.tracks[t]
		drops := make(map[DropReason]int, len(ts.dropped))
		for r, n := range ts.dropped {
			drops[r] = n
		}
		s.Tracks[t] = TrackStats{
			Watermark: ts.watermark,
			Queued:    len(ts.queue),
			Played:    ts.played,
			Dropped:   drops,
		}
	}
	return s
}

// ---- internals (all callers hold g.mu) ----

// drainUnlocked contains the pump logic shared by Drain and DrainAll.
func (g *Gate) drainUnlocked(t TrackID) ([]*Frame, error) {
	ts, ok := g.tracks[t]
	if !ok {
		return nil, ErrUnknownTrack
	}

	var out []*Frame
	for len(ts.queue) > 0 {
		head := ts.queue[0]

		if head.Start < ts.watermark {
			ts.queue = ts.queue[1:]
			g.countDrop(t, DropStale)
			continue
		}
		if head.Start > ts.watermark {
			break
		}

		play := false
		switch g.state {
		case StatePending:
			if g.plan == nil {
				play = true
			} else {
				play = head.End <= g.plan.Cut
			}
		case StateCommitted, StateLocked:
			if g.plan != nil && head.Start >= g.plan.Cut && head.Gen == g.plan.NewGen {
				play = true
			} else if head.End <= g.plan.Cut {
				play = true
			}
		case StateCanceled:
			if g.plan == nil || head.Gen != g.plan.NewGen {
				play = true
			}
		}

		if !play {
			reason := g.headPurgeReasonLocked(t, head)
			if reason == -1 {
				break
			}
			ts.queue = ts.queue[1:]
			g.countDrop(t, DropReason(reason))
			continue
		}

		ts.queue = ts.queue[1:]
		ts.watermark = head.End
		ts.played++
		out = append(out, head)

		if g.state == StateCommitted && g.plan != nil &&
			head.Start >= g.plan.Cut && head.Gen == g.plan.NewGen {
			g.state = StateLocked
		}
	}
	return out, nil
}

// headPurgeReasonLocked decides whether a non-playable head is permanently
// invalid (purged) or merely waiting for a state change / missing frame.
// It returns -1 when the head must be retained.
func (g *Gate) headPurgeReasonLocked(t TrackID, head *Frame) int {
	if g.plan == nil {
		return -1
	}
	switch g.state {
	case StatePending:
		// Post-cut frames wait for the commitment decision (commit or cancel).
		if head.Start >= g.plan.Cut || head.End > g.plan.Cut {
			return -1
		}
		// A pre-cut frame that is not playable is generation-invalid.
		return int(DropWrongGeneration)
	case StateCommitted, StateLocked:
		if head.Start >= g.plan.Cut && head.Gen != g.plan.NewGen {
			return int(DropWrongGeneration)
		}
		if head.End <= g.plan.Cut && head.Gen == g.plan.NewGen {
			return int(DropWrongGeneration)
		}
		return -1
	case StateCanceled:
		if head.Gen == g.plan.NewGen {
			return int(DropWrongGeneration)
		}
		return -1
	default:
		return -1
	}
}

func (g *Gate) purgeStaleLocked(t TrackID) {
	ts := g.tracks[t]
	kept := ts.queue[:0]
	for _, f := range ts.queue {
		if f.Start < ts.watermark {
			g.countDrop(t, DropStale)
			continue
		}
		kept = append(kept, f)
	}
	ts.queue = kept
}

func (g *Gate) purgeCanceledLocked(t TrackID) {
	ts := g.tracks[t]
	kept := ts.queue[:0]
	for _, f := range ts.queue {
		if g.plan != nil && f.Gen == g.plan.NewGen && f.Start >= g.plan.Cut {
			g.countDrop(t, DropWrongGeneration)
			continue
		}
		kept = append(kept, f)
	}
	ts.queue = kept
}

func (g *Gate) dropLocked(t TrackID, reason DropReason) PushResult {
	g.countDrop(t, reason)
	return PushResult{Verdict: VerdictDropped, Reason: reason}
}

func (g *Gate) countDrop(t TrackID, reason DropReason) {
	g.tracks[t].dropped[reason]++
}
