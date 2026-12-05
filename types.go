// Package pagemap implements a crash-safe, versioned page-mapping library for
// block storage that packs the tails of several small objects into one
// physical page.
//
// The library maps logical byte intervals of objects (Extent) onto byte
// intervals inside physical pages. Hole punching removes logical intervals
// from a mapping: the logical length of an object never changes, uncovered
// logical bytes read as zero, and the physical bytes of sibling objects that
// share a packed page are never touched.
//
// Every successful PunchHoles call publishes a new immutable root version.
// Readers can pin either the current or an older version through Reader; a
// physical page that disappeared from the new root is put on the reclaim list
// and is only returned to the Allocator after every pinned version that still
// references the page has been released.
//
// Metadata is persisted as a CRC-protected append-only journal plus an
// atomically renamed root pointer. Interrupting the commit at any of the three
// steps (writing the new mapping, publishing the root, reclaiming old pages)
// leaves the store recoverable to one complete version.
package pagemap

import (
	"errors"
)

// PageSize is the default physical page size in bytes. Synthetic tests often
// use a smaller page size to make packed-page scenarios easy to inspect.
const DefaultPageSize uint64 = 4096

// MaxJournalPayload bounds a single journal frame payload. It is a defensive
// limit used while replaying potentially torn or corrupted logs.
const MaxJournalPayload = 64 << 20 // 64 MiB

// Sentinel errors returned by the library. Callers can use errors.Is.
var (
	// ErrInvalidHole is returned when a hole interval is empty or reversed.
	ErrInvalidHole = errors.New("pagemap: invalid hole interval")
	// ErrHoleOutOfRange is returned when a hole crosses the object's logical end.
	ErrHoleOutOfRange = errors.New("pagemap: hole interval is outside object logical size")
	// ErrUnknownObject is returned when an object id has no logical size/mapping.
	ErrUnknownObject = errors.New("pagemap: unknown object id")
	// ErrUnknownVersion is returned when a reader requests a version that was
	// never committed or is not reachable from the published root.
	ErrUnknownVersion = errors.New("pagemap: unknown root version")
	// ErrVersionReclaimed is returned by acquisition paths when the version's
	// pages have already been returned to the allocator.
	ErrVersionReclaimed = errors.New("pagemap: version pages were reclaimed")
	// ErrPageReclaimed is returned by reads that touch a physical page which has
	// already been returned to the allocator after the reader's pin was absent.
	ErrPageReclaimed = errors.New("pagemap: physical page was returned to allocator")
	// ErrMappingCorrupt indicates that a persisted/initial mapping interval does
	// not fit inside its physical page or another internal invariant is broken.
	ErrMappingCorrupt = errors.New("pagemap: mapping interval is outside its physical page")
	// ErrPageNotLoaded is returned by PageSpace implementations when a mapped
	// physical page has no backing bytes.
	ErrPageNotLoaded = errors.New("pagemap: physical page has no loaded data")
	// ErrRootPointer is returned when the atomic root pointer file is unreadable
	// or contains an invalid version id.
	ErrRootPointer = errors.New("pagemap: corrupt root pointer")
	// ErrJournalCorrupt is returned when journal replay hits a frame that cannot
	// be parsed; replay stops at the last good frame instead.
	ErrJournalCorrupt = errors.New("pagemap: corrupt journal frame")
	// ErrInitialRequired is returned by Open on an empty metadata directory
	// without an Initial state describing the baseline mappings.
	ErrInitialRequired = errors.New("pagemap: initial mapping state is required for a new store")
	// ErrClosed is returned when an operation is used after Store.Close.
	ErrClosed = errors.New("pagemap: store is closed")
	// ErrReaderClosed is returned when a Reader is used after Close.
	ErrReaderClosed = errors.New("pagemap: reader is closed")
	// ErrFaultInjected is the error returned by a test/ops FaultHook to simulate
	// an interruption at a commit phase.
	ErrFaultInjected = errors.New("pagemap: fault injected at commit phase")
)

// ObjectID identifies a logical object.
type ObjectID uint64

// PageID identifies a physical page in the block allocator.
type PageID uint64

// VersionID identifies an immutable root version. Version 0 is reserved as the
// absent parent; the first baseline root is version 1.
type VersionID uint64

// Extent maps the logical byte interval [LogStart, LogStart+Len) of one object
// onto the physical byte interval [PhysOff, PhysOff+Len) inside Page.
//
// Multiple extents (including extents of different objects) may reference
// disjoint byte intervals of the same physical Page; that is the packed-tail
// case the library supports.
type Extent struct {
	Object   ObjectID `json:"object"`
	LogStart uint64   `json:"logStart"`
	Length   uint64   `json:"length"`
	Page     PageID   `json:"page"`
	PhysOff  uint64   `json:"physOff"`
}

// LogEnd returns the exclusive logical end offset.
func (e Extent) LogEnd() uint64 { return e.LogStart + e.Length }

// PhysEnd returns the exclusive physical end offset inside the page.
func (e Extent) PhysEnd() uint64 { return e.PhysOff + e.Length }

// Hole is the logical interval [Start, End) of Object that must become a zero
// hole while the object's logical length stays unchanged.
type Hole struct {
	Object ObjectID
	Start  uint64
	End    uint64
}

// ReclaimState describes where a reclaim entry stands in the return pipeline.
type ReclaimState int

const (
	// ReclaimPending means the page dropped out of the new root and the reclaim
	// list is durable, but the return to the allocator has not happened yet.
	ReclaimPending ReclaimState = iota
	// ReclaimBlocked means the page cannot be returned because at least one
	// pinned old version still references it.
	ReclaimBlocked
	// ReclaimReleased means the page has been handed to the Allocator.
	ReclaimReleased
)

// String returns a stable human-readable state name.
func (s ReclaimState) String() string {
	switch s {
	case ReclaimPending:
		return "pending"
	case ReclaimBlocked:
		return "blocked"
	case ReclaimReleased:
		return "released"
	default:
		return "unknown"
	}
}

// PhysicalRange is a byte interval occupied inside a physical page.
type PhysicalRange struct {
	Object  ObjectID `json:"object"`
	PhysOff uint64   `json:"physOff"`
	Length  uint64   `json:"length"`
}

// ReclaimEntry is one item of the reclamation list: a whole physical page that
// is no longer referenced by the published root.
type ReclaimEntry struct {
	// Page is the physical page to return.
	Page PageID `json:"page"`
	// DroppedAt is the new root version in which the page got zero references.
	DroppedAt VersionID `json:"droppedAt"`
	// FromVersion is the parent root that last referenced the page.
	FromVersion VersionID `json:"fromVersion"`
	// State is the current pipeline state.
	State ReclaimState `json:"state"`
	// BlockingVersions are pinned root versions whose snapshots still reference
	// the page while State == ReclaimBlocked.
	BlockingVersions []VersionID `json:"blockingVersions,omitempty"`
	// Users are the object ids whose extents occupied the page in FromVersion.
	Users []ObjectID `json:"users,omitempty"`
	// OccupiedRanges are the disjoint in-page intervals occupied in FromVersion.
	OccupiedRanges []PhysicalRange `json:"occupiedRanges,omitempty"`
}

// CommitResult is returned by Store.PunchHoles.
type CommitResult struct {
	// Version is the newly published root id.
	Version VersionID
	// Reclaim is the reclaim list produced by this transition (pages that
	// disappeared from the new root). The entry states reflect the immediate
	// reclaim scan: pages without blocking pins are already Released.
	Reclaim []ReclaimEntry
}

// FaultPoint names a step of the commit pipeline where a FaultHook may inject
// an interruption.
type FaultPoint int

const (
	// FaultAfterMappingWrite fires after the new root record has been appended
	// and fsynced to the journal but before the root pointer is published.
	FaultAfterMappingWrite FaultPoint = iota + 1
	// FaultAfterRootPublish fires after the root pointer has been atomically
	// replaced and fsynced, before the reclaim list is persisted.
	FaultAfterRootPublish
	// FaultAfterReclaimPlan fires after the reclaim list record has been
	// appended and fsynced, before pages are returned to the allocator.
	FaultAfterReclaimPlan
	// FaultAfterPageReleased fires after one page has been returned to the
	// allocator and its durable freed marker written. It carries the page id.
	FaultAfterPageReleased
)

// FaultInfo carries context to a FaultHook.
type FaultInfo struct {
	Version VersionID
	Page    PageID
	Reclaim []ReclaimEntry
}

// FaultHook, when set on Options, is invoked at each commit phase. Returning an
// error aborts the commit at that point (all durable effects up to the phase
// remain on disk). Tests use this to simulate interruptions and then reopen or
// recover the store.
type FaultHook func(point FaultPoint, info FaultInfo) error

// RecoveryReport summarizes journal replay during Open/Recover.
type RecoveryReport struct {
	// Head is the published root version recovered from the root pointer.
	Head VersionID
	// RootRecords is the number of root frames found in the journal, including
	// unpublished candidate roots.
	RootRecords int
	// PlanRecords is the number of reclaim-plan frames replayed.
	PlanRecords int
	// FreedRecords is the number of page-freed marker frames replayed.
	FreedRecords int
	// TornTail is true when replay stopped at a partial/corrupt trailing frame.
	TornTail bool
}
