package prefixbeam

import (
	"errors"
	"fmt"
)

// Handoff is the immutable migration payload for one session moving from one
// batch to another. It carries everything the new batch needs to reconstruct
// the exact decoding frontier:
//
//   - Config: the shared symbol table and beam width;
//   - Checkpoint: the ranked beam immediately BEFORE LastFrame was applied
//     (the state after the first LastFrameIndex frames);
//   - LastFrame: the last confirmed frame (frame index LastFrameIndex), whose
//     probabilities are replayed exactly once by the new batch;
//   - LastFrameIndex / ConfirmedCount: the frame's position and the number
//     of confirmed frames in the departing batch.
//
// The checkpoint-before-last convention is what makes replay idempotent in
// effect: replaying LastFrame with Step reproduces the departing session's
// post-frame beam exactly, with no double application.
type Handoff struct {
	SessionID      string
	Config         Config
	Checkpoint     Beam
	LastFrame      Frame
	LastFrameIndex int
	ConfirmedCount int
}

// Validate checks the handoff internal consistency.
func (h Handoff) Validate() error {
	if err := h.Config.Validate(); err != nil {
		return fmt.Errorf("prefixbeam: handoff config: %w", err)
	}
	if h.LastFrameIndex < 0 {
		return errors.New("prefixbeam: handoff LastFrameIndex is negative")
	}
	if h.ConfirmedCount != h.LastFrameIndex+1 {
		return fmt.Errorf("prefixbeam: handoff ConfirmedCount=%d does not match LastFrameIndex=%d",
			h.ConfirmedCount, h.LastFrameIndex)
	}
	if err := h.LastFrame.Validate(h.Config); err != nil {
		return fmt.Errorf("prefixbeam: handoff LastFrame: %w", err)
	}
	for _, e := range h.Checkpoint.Entries {
		if e.Weight.Blank == nil || e.Weight.NonBlank == nil {
			return errors.New("prefixbeam: handoff checkpoint has nil weight")
		}
		if e.Weight.Blank.Sign() < 0 || e.Weight.NonBlank.Sign() < 0 {
			return errors.New("prefixbeam: handoff checkpoint has negative weight")
		}
		for _, id := range e.Prefix.IDs {
			if id < 0 || id >= len(h.Config.Table.Symbols) || id == h.Config.Table.BlankID {
				return fmt.Errorf("prefixbeam: handoff checkpoint prefix contains invalid label id %d", id)
			}
		}
	}
	return nil
}

// Session is a stateful, incremental decoder for a single voice session.
// A Session is not safe for concurrent use; Batch serializes access.
type Session struct {
	id    string
	cfg   Config
	beam  Beam // beam after count processed frames
	prev  Beam // beam before the most recent processed frame (handoff checkpoint)
	count int  // number of frames already applied to beam
	trace []FrameResult

	// lastFrame is a deep copy of the most recently processed frame, used by
	// Handoff to replay the last confirmed frame in a new batch.
	lastFrame *Frame

	// pending replay carried by a restored handoff.
	replayFrame *Frame
	replayIndex int
}

// NewSession creates an empty session with no processed frames.
func NewSession(cfg Config) (*Session, error) {
	return NewSessionWithID("", cfg)
}

// NewSessionWithID creates an empty session tagged with id (used by Batch).
func NewSessionWithID(id string, cfg Config) (*Session, error) {
	if err := cfg.Validate(); err != nil {
		return nil, err
	}
	return &Session{
		id:    id,
		cfg:   cfg,
		beam:  InitialBeam(),
		prev:  Beam{},
		trace: make([]FrameResult, 0),
	}, nil
}

// ID returns the session identifier.
func (s *Session) ID() string { return s.id }

// Config returns the session configuration.
func (s *Session) Config() Config { return s.cfg }

// Beam returns the current ranked beam (after all processed frames).
func (s *Session) Beam() Beam { return s.beam }

// FrameCount returns the number of frames applied to the current beam.
func (s *Session) FrameCount() int { return s.count }

// Trace returns a copy of the per-frame results produced so far, in order.
func (s *Session) Trace() []FrameResult {
	out := make([]FrameResult, len(s.trace))
	copy(out, s.trace)
	return out
}

// ReplayPending reports whether a restored handoff's last frame still has to
// be replayed before further frames are accepted.
func (s *Session) ReplayPending() bool { return s.replayFrame != nil }

// ProcessFrame advances the session by one frame and appends its result to
// the trace. The frame index is the session's current frame count.
//
// If the session was restored from a Handoff whose last confirmed frame has
// not yet been replayed, ProcessFrame returns an error; call ReplayLast
// first to reconstruct the migration frontier.
func (s *Session) ProcessFrame(f Frame) (FrameResult, error) {
	if s.replayFrame != nil {
		return FrameResult{}, errors.New("prefixbeam: replay the migrated last confirmed frame with ReplayLast before processing new frames")
	}
	if err := f.Validate(s.cfg); err != nil {
		return FrameResult{}, err
	}
	next, err := Step(s.cfg, s.beam, f)
	if err != nil {
		return FrameResult{}, err
	}
	s.prev = s.beam
	s.beam = next
	idx := s.count
	s.count++
	last := f.Clone()
	s.lastFrame = &last
	res := FrameResult{FrameIndex: idx, Beam: next}
	s.trace = append(s.trace, res)
	return res, nil
}

// Handoff builds the migration payload for the session's last confirmed
// frame. The session must have processed at least one frame.
func (s *Session) Handoff() (Handoff, error) {
	if s.count == 0 {
		return Handoff{}, errors.New("prefixbeam: cannot migrate a session with no confirmed frames")
	}
	if s.replayFrame != nil {
		return Handoff{}, errors.New("prefixbeam: session has an unreplayed handoff; replay it first")
	}
	// s.prev is the beam immediately before the most recently applied frame;
	// s.lastFrame is a deep copy of that frame. Together they define the
	// checkpoint-and-replay payload consumed by the next batch.
	last := s.lastFrame
	if last == nil {
		return Handoff{}, errors.New("prefixbeam: internal error: missing last frame")
	}
	h := Handoff{
		SessionID:      s.id,
		Config:         s.cfg,
		Checkpoint:     s.prev,
		LastFrame:      last.Clone(),
		LastFrameIndex: s.count - 1,
		ConfirmedCount: s.count,
	}
	if err := h.Validate(); err != nil {
		return Handoff{}, err
	}
	return h, nil
}
