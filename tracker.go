package cabinet

import (
	"io"
	"sync"
)

// ReadKind classifies a recorded physical read.
type ReadKind string

const (
	// ReadKindHeader is the fixed container header at offset zero.
	ReadKindHeader ReadKind = "header"
	// ReadKindTrailer is the fixed end-of-file version pointer.
	ReadKindTrailer ReadKind = "trailer"
	// ReadKindDirectory is a key-authenticated directory record.
	ReadKindDirectory ReadKind = "directory"
	// ReadKindSegment is one complete encrypted segment frame.
	ReadKindSegment ReadKind = "segment"
	// ReadKindRaw is a raw ReadAt call recorded by TrackedReaderAt/TrackedStore.
	ReadKindRaw ReadKind = "raw"
)

// ReadEvent describes one physical read range issued by the library. Offset
// and Size are absolute bytes in the backing store. For segment reads,
// Version and SegmentSeq identify the committed segment that was read.
type ReadEvent struct {
	Kind       ReadKind
	Offset     int64
	Size       int64
	Version    uint64
	SegmentSeq uint64
	// OK reports whether the underlying read returned no error.
	OK bool
}

// ReadTracker is the interface for recording physical read ranges. The
// library calls Observe once per underlying ReadAt call it issues.
// Implementations must be safe for concurrent use.
type ReadTracker interface {
	Observe(ReadEvent)
}

// ReadLog is a mutex-protected in-memory ReadTracker that retains every
// event. It is the default recorder used by tests and callers that want to
// audit which byte ranges a request touched.
type ReadLog struct {
	mu     sync.Mutex
	events []ReadEvent
}

// NewReadLog returns an empty ReadLog.
func NewReadLog() *ReadLog { return &ReadLog{} }

// Observe implements ReadTracker.
func (l *ReadLog) Observe(e ReadEvent) {
	l.mu.Lock()
	defer l.mu.Unlock()
	l.events = append(l.events, e)
}

// Events returns a copy of all recorded events in issue order.
func (l *ReadLog) Events() []ReadEvent {
	l.mu.Lock()
	defer l.mu.Unlock()
	return append([]ReadEvent(nil), l.events...)
}

// Reset removes all recorded events.
func (l *ReadLog) Reset() {
	l.mu.Lock()
	defer l.mu.Unlock()
	l.events = l.events[:0]
}

// SegmentEvents returns only segment-frame read events.
func (l *ReadLog) SegmentEvents() []ReadEvent {
	all := l.Events()
	out := make([]ReadEvent, 0, len(all))
	for _, e := range all {
		if e.Kind == ReadKindSegment {
			out = append(out, e)
		}
	}
	return out
}

// SegmentBytesRead sums the sizes of recorded segment-frame reads.
func (l *ReadLog) SegmentBytesRead() int64 {
	var total int64
	for _, e := range l.SegmentEvents() {
		total += e.Size
	}
	return total
}

// Range is a half-open physical interval [Offset, Offset+Size).
type Range struct {
	Offset int64
	End    int64
}

// Ranges returns the raw physical intervals of all recorded events.
func (l *ReadLog) Ranges() []Range {
	all := l.Events()
	out := make([]Range, 0, len(all))
	for _, e := range all {
		out = append(out, Range{Offset: e.Offset, End: e.Offset + e.Size})
	}
	return out
}

// BytesRead returns the sum of recorded read sizes.
func (l *ReadLog) BytesRead() int64 {
	var total int64
	for _, e := range l.Events() {
		total += e.Size
	}
	return total
}

// TrackedReaderAt wraps an io.ReaderAt and records every ReadAt call as a
// ReadKindRaw event. It lets callers audit storage accesses even when they do
// not use the Cabinet's structured tracker option.
type TrackedReaderAt struct {
	Inner   io.ReaderAt
	Tracker ReadTracker
}

// ReadAt implements io.ReaderAt and records the actual byte count read.
func (t *TrackedReaderAt) ReadAt(p []byte, off int64) (int, error) {
	n, err := t.Inner.ReadAt(p, off)
	if t.Tracker != nil {
		t.Tracker.Observe(ReadEvent{
			Kind:   ReadKindRaw,
			Offset: off,
			Size:   int64(n),
			OK:     err == nil,
		})
	}
	return n, err
}

// TrackedStore wraps a Store and records raw ReadAt ranges while preserving
// WriteAt and Size behavior.
type TrackedStore struct {
	Store
	Tracker ReadTracker
}

// ReadAt implements Store and records each underlying read.
func (t *TrackedStore) ReadAt(p []byte, off int64) (int, error) {
	n, err := t.Store.ReadAt(p, off)
	if t.Tracker != nil {
		t.Tracker.Observe(ReadEvent{
			Kind:   ReadKindRaw,
			Offset: off,
			Size:   int64(n),
			OK:     err == nil,
		})
	}
	return n, err
}

// nopTracker discards events.
type nopTracker struct{}

func (nopTracker) Observe(ReadEvent) {}
