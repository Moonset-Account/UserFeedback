package readahead

import (
	"errors"
	"time"
)

// MaxTraceEvents is the hard size limit required by the problem.
const MaxTraceEvents = 12

// PageID identifies one touched page in the page table.
type PageID string

// Layer is the read-only image layer containing a page.
type Layer string

// PageLocation identifies a page by its layer and zero-based page ordinal.
//
// Offset is a page index, not a byte offset. If the supplied offsets are byte
// offsets, divide them by the image page size before constructing Input.
type PageLocation struct {
	Layer  Layer `json:"layer"`
	Offset int64 `json:"offset"`
}

// TouchEvent is one page-touch event in startup order. ComputationGap is the
// deterministic amount of computation performed after this touch and before
// the next trace event. The last event's gap is unused.
type TouchEvent struct {
	Page           PageID        `json:"page"`
	ComputationGap time.Duration `json:"computation_gap_ns"`
}

// Config contains storage and cache parameters.
type Config struct {
	// FixedLatency is charged once for every read segment.
	FixedLatency time.Duration `json:"fixed_latency_ns"`

	// PerPageLatency is charged for every page contained in a segment,
	// including untouched gap pages.
	PerPageLatency time.Duration `json:"per_page_latency_ns"`

	// MaxResidentPages is the maximum number of coordinate pages kept in the
	// resident cache after eviction.
	MaxResidentPages int `json:"max_resident_pages"`
}

// Input is the complete planner input.
type Input struct {
	// Pages maps every trace page ID to its read-only layer and page offset.
	Pages map[PageID]PageLocation `json:"pages"`

	// Trace is the ordered startup touch trajectory. At most 12 events.
	Trace []TouchEvent `json:"trace"`

	Config Config `json:"config"`

	// InitialCache is optional. Production container start has an empty cache;
	// it exists mainly for unit tests of warm-start behavior.
	InitialCache []PageID `json:"initial_cache,omitempty"`
}

// ScheduledRead is one non-overlapping read-channel operation.
type ScheduledRead struct {
	Sequence       int           `json:"sequence"`
	Layer          Layer         `json:"layer"`
	StartOffset    int64         `json:"start_offset"`
	EndOffset      int64         `json:"end_offset"`
	PageCount      int           `json:"page_count"`
	Start          time.Duration `json:"start_ns"`
	End            time.Duration `json:"end_ns"`
	Duration       time.Duration `json:"duration_ns"`
	FixedLatency   time.Duration `json:"fixed_latency_ns"`
	PerPageLatency time.Duration `json:"per_page_latency_ns"`
	Cost           time.Duration `json:"cost_ns"`
	// Kind is "on-demand" when the read is started to resolve a blocked touch,
	// or "read-ahead" when it is issued during a computation gap.
	Kind string `json:"kind"`
}

// WaitInterval is the actual blocked interval for one touch event.
type WaitInterval struct {
	EventIndex int           `json:"event_index"`
	Page       PageID        `json:"page"`
	Start      time.Duration `json:"start_ns"`
	End        time.Duration `json:"end_ns"`
	Duration   time.Duration `json:"duration_ns"`
	// Reason is "miss" for a page absent from cache, including waiting for an
	// in-flight segment that contains the requested page.
	Reason string `json:"reason"`
}

// Eviction records one instantaneous victim selection at a read completion.
type Eviction struct {
	At    time.Duration  `json:"at_ns"`
	Pages []PageLocation `json:"pages"`
	Count int            `json:"count"`
}

// Result is the optimal plan and its observed timeline.
type Result struct {
	Reads         []ScheduledRead `json:"reads"`
	Waits         []WaitInterval  `json:"waits"`
	Evictions     []Eviction      `json:"evictions"`
	TotalBlocking time.Duration   `json:"total_blocking_ns"`
	FinishTime    time.Duration   `json:"finish_time_ns"`
	EventCount    int             `json:"event_count"`
	ReadCount     int             `json:"read_count"`
}

var (
	// ErrInvalidInput is returned when the planner input violates the model.
	ErrInvalidInput = errors.New("readahead: invalid input")

	// ErrTooManyEvents is returned when the trace has more than 12 events.
	ErrTooManyEvents = errors.New("readahead: trace contains more than 12 touch events")

	// ErrNoPlan is an internal defensive error if search cannot reach completion.
	ErrNoPlan = errors.New("readahead: no feasible plan found")
)
