package prefixbeam

import (
	"errors"
	"fmt"
)

// RestoreHandoff creates a session in a new batch from a migration payload.
// The restored session's current beam is the handoff Checkpoint (the frontier
// before the last confirmed frame); the handoff's LastFrame is armed for a
// single ReplayLast call. The returned session behaves as if it had processed
// exactly LastFrameIndex frames.
func RestoreHandoff(h Handoff) (*Session, error) {
	if err := h.Validate(); err != nil {
		return nil, err
	}
	frame := h.LastFrame.Clone()
	s := &Session{
		id:          h.SessionID,
		cfg:         h.Config,
		beam:        h.Checkpoint,
		prev:        Beam{}, // after replay, prev becomes the checkpoint
		count:       h.LastFrameIndex,
		trace:       make([]FrameResult, 0, h.ConfirmedCount),
		replayFrame: &frame,
		replayIndex: h.LastFrameIndex,
	}
	return s, nil
}

// ReplayLast replays the migrated last confirmed frame exactly once from the
// restored checkpoint. It returns the same FrameResult (index and beam) that
// the departing batch produced for that frame; afterwards the session is at
// the migrated frontier and ProcessFrame accepts subsequent frames.
//
// Calling ReplayLast twice, or calling it on a session not restored from a
// Handoff, returns an error.
func (s *Session) ReplayLast() (FrameResult, error) {
	if s.replayFrame == nil {
		return FrameResult{}, errors.New("prefixbeam: session has no pending migrated frame to replay")
	}
	frame := *s.replayFrame
	idx := s.replayIndex

	next, err := Step(s.cfg, s.beam, frame)
	if err != nil {
		return FrameResult{}, fmt.Errorf("prefixbeam: replay frame %d: %w", idx, err)
	}
	// The checkpoint is the beam before this frame; preserve it as prev so a
	// subsequent Handoff of the restored session carries the same convention.
	s.prev = s.beam
	s.beam = next
	s.count = idx + 1
	last := frame.Clone()
	s.lastFrame = &last
	s.replayFrame = nil
	s.replayIndex = 0

	res := FrameResult{FrameIndex: idx, Beam: next}
	s.trace = append(s.trace, res)
	return res, nil
}

// ReplayHandoff is a convenience one-shot helper: restore h in a fresh
// session, replay its last frame and return the session (now at the migrated
// frontier) together with the replay result.
func ReplayHandoff(h Handoff) (*Session, FrameResult, error) {
	s, err := RestoreHandoff(h)
	if err != nil {
		return nil, FrameResult{}, err
	}
	res, err := s.ReplayLast()
	if err != nil {
		return nil, FrameResult{}, err
	}
	return s, res, nil
}
