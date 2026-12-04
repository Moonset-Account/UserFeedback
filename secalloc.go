// Package secalloc implements a replayable, byte-granular memory allocator
// shared by mutually distrusting tenants ("secret tenants").
//
// All buffers live in one arena made of fixed-size pages.  Every byte of the
// arena carries the tag of the tenant that last wrote it.  Virgin (never
// written) bytes carry tag 0.  Freeing or shrinking a buffer never clears
// those tags, so a released interval keeps its byte-by-byte previous-tenant
// markers (residue).  A tenant that is re-allocated over its own residue may
// read it back; a different tenant must have the readable residue wiped
// before the buffer is handed over.
//
// Zeroing may only touch whole segments aligned to Config.Align.  A wipe
// issued while handing a buffer to a new tenant therefore covers the aligned
// outer hull of the foreign residue inside the buffer.  If that hull would
// cross a live buffer the placement is infeasible and the allocator tries a
// different start offset.  Background zero requests are validated with the
// same alignment and liveness rules.
//
// Solve finds, for a short request trace, an arrangement that lexicographically
// maximizes the number of successful requests and then minimizes the total
// number of bytes written to zero (wipe bytes plus successful background
// zero requests).
package secalloc

import (
	"errors"
	"fmt"
)

// Tenant identifies the owner of a byte.  Zero is reserved for virgin
// (never written) memory and is never a valid tenant.
type Tenant int

// Virgin is the tag of memory that has never been written by a tenant.
const Virgin Tenant = 0

// OpKind enumerates the request types accepted in a trace.
type OpKind uint8

const (
	// OpAlloc allocates a variable-length buffer for Request.Tenant.
	OpAlloc OpKind = iota + 1
	// OpShrink shrinks a live buffer in place.
	OpShrink
	// OpFree releases a live buffer, leaving its tenant markers behind.
	OpFree
	// OpZero is a background zero request over an aligned range.
	OpZero
)

func (k OpKind) String() string {
	switch k {
	case OpAlloc:
		return "alloc"
	case OpShrink:
		return "shrink"
	case OpFree:
		return "free"
	case OpZero:
		return "zero"
	default:
		return fmt.Sprintf("OpKind(%d)", uint8(k))
	}
}

// Config describes the arena and zeroing granularity.
type Config struct {
	// ArenaSize is the total number of bytes managed by one allocator instance.
	ArenaSize int
	// PageSize is the page granularity of the arena.  ArenaSize must be a
	// multiple of PageSize.  Buffers may span page boundaries.
	PageSize int
	// Align is the width of the segments that a zero operation may touch,
	// in bytes.  Both ends of a zero range must be multiples of Align.
	Align int
	// MaxSearchNodes bounds Solve's backtracking search.  Zero selects a
	// default.  A trace whose exact optimum needs more nodes makes Solve
	// return ErrSearchBudget instead of a non-optimal plan.
	MaxSearchNodes int
}

const defaultMaxSearchNodes = 2_000_000

// Sentinel errors returned (wrapped) by the public API.
var (
	ErrInvalidConfig  = errors.New("secalloc: invalid config")
	ErrInvalidRequest = errors.New("secalloc: invalid request")
	ErrPlanShape      = errors.New("secalloc: plan shape does not match trace")
	ErrSearchBudget   = errors.New("secalloc: exact search budget exhausted")
)

func (c Config) normalized() (Config, error) {
	if c.ArenaSize <= 0 {
		return Config{}, fmt.Errorf("%w: ArenaSize must be positive", ErrInvalidConfig)
	}
	if c.PageSize <= 0 {
		return Config{}, fmt.Errorf("%w: PageSize must be positive", ErrInvalidConfig)
	}
	if c.ArenaSize%c.PageSize != 0 {
		return Config{}, fmt.Errorf("%w: ArenaSize %d is not a multiple of PageSize %d",
			ErrInvalidConfig, c.ArenaSize, c.PageSize)
	}
	if c.Align <= 0 {
		return Config{}, fmt.Errorf("%w: Align must be positive", ErrInvalidConfig)
	}
	if c.MaxSearchNodes < 0 {
		return Config{}, fmt.Errorf("%w: MaxSearchNodes must not be negative", ErrInvalidConfig)
	}
	if c.MaxSearchNodes == 0 {
		c.MaxSearchNodes = defaultMaxSearchNodes
	}
	return c, nil
}

// Request is one entry of a request trace.  Which fields are meaningful depends
// on Kind:
//
//	OpAlloc:  Tenant, ID, Size
//	OpShrink: ID, Size (Size may be smaller than the current size)
//	OpFree:   ID
//	OpZero:   Start, Length (both must be Align-aligned)
type Request struct {
	Kind   OpKind
	Tenant Tenant
	ID     int
	Size   int
	Start  int
	Length int
}

func validateTrace(reqs []Request) error {
	for i, r := range reqs {
		switch r.Kind {
		case OpAlloc, OpShrink, OpFree, OpZero:
		default:
			return fmt.Errorf("%w: request %d has unknown kind %d", ErrInvalidRequest, i, uint8(r.Kind))
		}
	}
	return nil
}

// Segment is a run of contiguous bytes carrying the same tenant tag.
type Segment struct {
	Tenant Tenant
	Start  int
	Length int
}

// BufferView describes a live buffer.
type BufferView struct {
	ID     int
	Tenant Tenant
	Start  int
	Size   int
}

// Action is the executed outcome of one request.
//
// For a successful allocation:
//   - Visible lists the tags the new tenant could read in the allocated
//     range before any wipe (including Virgin runs).  It is the "visible
//     initial state" used for verification.
//   - Recovered lists the runs of the tenant's own residue.  Those are
//     handed back without wiping.
//   - EraseStart/EraseLen is the aligned interval actually zeroed before
//     hand-over.  EraseStart is -1 and EraseLen 0 when nothing was erased.
//
// For a successful background zero request, ZeroStart/ZeroLen hold the
// executed range.  Failure cases carry Reason.
type Action struct {
	Index   int
	Request Request
	Success bool
	Reason  string

	// Allocation outcomes.
	Start      int
	Size       int
	Visible    []Segment
	Recovered  []Segment
	EraseStart int
	EraseLen   int

	// Zero request outcome.
	ZeroStart int
	ZeroLen   int
}

// Run is the full replayed execution of a trace.
type Run struct {
	Config   Config
	Requests []Request
	Starts   []int
	Actions  []Action
	// Owners is the byte-by-byte tag map after the last request.
	Owners []Tenant
	// Live lists buffers that remain allocated.
	Live []BufferView
	// Successes is the number of requests that were honored.
	Successes int
	// ZeroBytes is the total number of bytes written to zero: aligned
	// wipes performed during allocations plus ranges of successful
	// background zero requests.
	ZeroBytes int
}

// Plan is a replayable schedule: one placement start per request.  For non-allocation
// requests Starts[i] is -1.  For a failed allocation it is also -1.
type Plan struct {
	config   Config
	requests []Request
	starts   []int
}

// NewPlan builds a plan from explicit starts so that replays can be constructed
// (and deliberately tampered with) by callers.  len(starts) must equal
// len(reqs).
func NewPlan(cfg Config, reqs []Request, starts []int) (*Plan, error) {
	c, err := cfg.normalized()
	if err != nil {
		return nil, err
	}
	if err := validateTrace(reqs); err != nil {
		return nil, err
	}
	if len(starts) != len(reqs) {
		return nil, fmt.Errorf("%w: %d starts for %d requests", ErrPlanShape, len(starts), len(reqs))
	}
	rs := append([]Request(nil), reqs...)
	st := append([]int(nil), starts...)
	return &Plan{config: c, requests: rs, starts: st}, nil
}

// Config returns the normalized configuration of the plan.
func (p *Plan) Config() Config { return p.config }

// Requests returns a copy of the plan's trace.
func (p *Plan) Requests() []Request { return append([]Request(nil), p.requests...) }

// Starts returns a copy of the plan's start offsets.
func (p *Plan) Starts() []int { return append([]int(nil), p.starts...) }

// Execute replays the plan from an all-virgin arena and returns the resulting
// actions and final state.  Placements that are infeasible at replay time
// (for example a start that crosses a live buffer) are recorded as failed
// actions rather than silently accepted.
func (p *Plan) Execute() (*Run, error) {
	return execute(p.config, p.requests, p.starts)
}
