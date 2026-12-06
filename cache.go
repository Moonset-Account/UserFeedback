// Package printercache implements a local raster-page cache for a simulated
// confidential printer pipeline together with durable erasure receipts.
//
// The model covers:
//
//   - Several decrypted documents cached at once.
//   - One raster page shared (deduplicated physical buffer) by multiple copies
//     (tasks) of the same document, with per-task references.
//   - Strip-wise dispatch to a mechanical print head; one consumption
//     acknowledgement may settle several non-adjacent intervals.
//   - Immediate fetch blocking after task cancellation while already dispatched
//     pages keep waiting for consumption receipts.
//   - A reuse gate: a physical buffer generation may be reused only when every
//     reference attached to it is pending erasure; reuse first zeroes the old
//     generation and emits a receipt bound to its physical generation.
//   - Whole-page erasure proofs only after every dispatched strip is settled.
//   - Restart recovery from an append-only journal; strips whose consumption
//     cannot be proven are quarantined and block reuse and erasure.
//   - A public task-scoped status that only uses the task's own page numbers,
//     and a maintenance view whose receipts are verifiable by
//     (slot id, physical generation).
//
// The package uses only the Go standard library and synthetic in-memory data.
package printercache

import (
	"encoding/base64"
	"errors"
	"fmt"
	"sort"
	"sync"
	"time"
)

// ---------------------------------------------------------------------------
// States and public views
// ---------------------------------------------------------------------------

// TaskState is the lifecycle state of a print task (one copy of a document).
type TaskState string

const (
	// TaskRunning accepts page fetches and strip dispatches.
	TaskRunning TaskState = "running"
	// TaskCancelled blocks every further page fetch immediately.
	TaskCancelled TaskState = "cancelled"
	// TaskCompleted finished normally; no further fetches.
	TaskCompleted TaskState = "completed"
)

// RefState is the state of one task's reference to one task-local page.
type RefState string

const (
	// RefNotFetched: the task's page number has never been fetched.
	RefNotFetched RefState = "not_fetched"
	// RefCached: page bytes are in a physical buffer but no strip sent yet.
	RefCached RefState = "cached"
	// RefDispatched: strips were sent and at least one is not yet settled.
	RefDispatched RefState = "dispatched"
	// RefPendingErase: consumption is settled (or the page was released
	// without dispatch) and the reference only waits for physical wiping.
	// These are the "pending-erasure references" of the reuse gate.
	RefPendingErase RefState = "pending_erase"
	// RefErased: the bound physical generation was zeroed and receipted.
	RefErased RefState = "erased"
)

// SlotState is the maintenance-visible state of a physical buffer slot.
type SlotState string

const (
	SlotInUse       SlotState = "in_use"
	SlotErased      SlotState = "erased"
	SlotQuarantined SlotState = "quarantined"
)

// TaskStatusView is the PUBLIC status returned to a task caller. It contains
// only the task's own page numbers and never exposes slot ids or physical
// generations.
type TaskStatusView struct {
	TaskID string           `json:"task_id"`
	DocID  string           `json:"doc_id"`
	State  TaskState        `json:"state"`
	Pages  []PageStatusView `json:"pages"`
}

// PageStatusView is one page in the task's own numbering (0..N-1).
type PageStatusView struct {
	PageNo      int      `json:"page_no"`
	State       RefState `json:"state"`
	Settled     bool     `json:"settled"`
	Dispatched  []Range  `json:"dispatched,omitempty"`
	Outstanding []Range  `json:"outstanding,omitempty"`
}

// RefView is a maintenance view of one reference on a slot.
type RefView struct {
	TaskID string   `json:"task_id"`
	PageNo int      `json:"page_no"`
	State  RefState `json:"state"`
}

// SlotView is the maintenance view of one physical buffer slot.
type SlotView struct {
	SlotID      string          `json:"slot_id"`
	Generation  uint64          `json:"generation"`
	DocID       string          `json:"doc_id"`
	DocPageNo   int             `json:"doc_page_no"`
	Size        int             `json:"size"`
	State       SlotState       `json:"state"`
	RefCount    int             `json:"ref_count"`
	Refs        []RefView       `json:"refs"`
	Outstanding []Range         `json:"outstanding,omitempty"`
	Quarantine  []Range         `json:"quarantine_ranges,omitempty"`
	LastReceipt *ErasureReceipt `json:"last_receipt,omitempty"`
}

// QuarantineRecord describes strips whose consumption could not be proven
// after recovery and which are therefore kept isolated.
type QuarantineRecord struct {
	SlotID     string  `json:"slot_id"`
	Generation uint64  `json:"generation"`
	Reason     string  `json:"reason"`
	Ranges     []Range `json:"ranges"`
}

// MaintenanceView is the maintenance-side snapshot: physical slots, receipts
// and quarantine records. It intentionally contains physical identifiers.
type MaintenanceView struct {
	Dir        string             `json:"dir"`
	Slots      []SlotView         `json:"slots"`
	Receipts   []*ErasureReceipt  `json:"receipts"`
	Quarantine []QuarantineRecord `json:"quarantine"`
}

// PageHandle is returned by FetchPage. Data is an independent copy of the
// raster bytes so callers cannot mutate the cached buffer.
type PageHandle struct {
	TaskID  string
	PageNo  int
	DocID   string
	DocPage int
	Size    int
	Data    []byte
}

// DispatchResult identifies a strip dispatch request. The returned RequestID
// is used for consumption acknowledgements.
type DispatchResult struct {
	RequestID string
	TaskID    string
	PageNo    int
	Ranges    []Range
}

// ---------------------------------------------------------------------------
// Sentinel and typed errors
// ---------------------------------------------------------------------------

var (
	// ErrClosed is returned after the cache has been closed.
	ErrClosed = errors.New("printercache: cache closed")
	// ErrTaskNotFound is returned for an unknown task id.
	ErrTaskNotFound = errors.New("printercache: task not found")
	// ErrTaskCancelled is returned when a cancelled task tries to fetch pages.
	ErrTaskCancelled = errors.New("printercache: task cancelled")
	// ErrTaskCompleted is returned when a completed task tries to fetch pages.
	ErrTaskCompleted = errors.New("printercache: task completed")
	// ErrDocumentNotFound is returned for an unknown document id.
	ErrDocumentNotFound = errors.New("printercache: document not found")
	// ErrPageOutOfRange is returned for a task-local page number outside the
	// document's page count.
	ErrPageOutOfRange = errors.New("printercache: page number out of range")
	// ErrRefNotFound is returned when a task has no fetched reference for a page.
	ErrRefNotFound = errors.New("printercache: page reference not found")
	// ErrRequestNotFound is returned for an unknown dispatch request id.
	ErrRequestNotFound = errors.New("printercache: dispatch request not found")
	// ErrAckNotDispatched is returned when an ack interval was never dispatched.
	ErrAckNotDispatched = errors.New("printercache: acknowledgement covers undispatch" +
		"ed interval")
	// ErrBufferNotFound is returned for an unknown slot id.
	ErrBufferNotFound = errors.New("printercache: buffer slot not found")
	// ErrBufferPoolExhausted is returned when MaxBuffers is set and every slot
	// is held by non-pending references.
	ErrBufferPoolExhausted = errors.New("printercache: buffer pool exhausted")
	// ErrQuarantined is returned when a quarantined generation blocks an
	// operation.
	ErrQuarantined = errors.New("printercache: buffer generation quarantined")
	// ErrStripsOutstanding is returned when an erasure proof is requested
	// before every dispatched strip is settled.
	ErrStripsOutstanding = errors.New("printercache: dispatched strips not settled")
	// ErrReferencesActive is returned when a buffer cannot be reused/erased
	// because references are not all pending erasure.
	ErrReferencesActive = errors.New("printercache: buffer still referenced by active pages")
	// ErrReceiptNotFound is returned when no durable receipt exists for a
	// physical generation.
	ErrReceiptNotFound = errors.New("printercache: erasure receipt not found")
	// ErrGenerationGone is returned when a reference's physical generation has
	// already been erased and reused.
	ErrGenerationGone = errors.New("printercache: physical generation erased or reused")
	// ErrInvalidArgument covers malformed registration/configuration input.
	ErrInvalidArgument = errors.New("printercache: invalid argument")
)

// OutstandingStripsError details the unacked intervals blocking a proof.
type OutstandingStripsError struct {
	SlotID     string
	Generation uint64
	Ranges     []Range
}

func (e *OutstandingStripsError) Error() string {
	return fmt.Sprintf("%s: slot %s generation %d has %d unsettled strip interval(s)",
		ErrStripsOutstanding, e.SlotID, e.Generation, len(e.Ranges))
}

// Is enables errors.Is(err, ErrStripsOutstanding).
func (e *OutstandingStripsError) Is(target error) bool { return target == ErrStripsOutstanding }

// ReferencesActiveError details references that block buffer reuse/erase.
type ReferencesActiveError struct {
	SlotID     string
	Generation uint64
	Refs       []RefView
}

func (e *ReferencesActiveError) Error() string {
	return fmt.Sprintf("%s: slot %s generation %d has %d non-pending reference(s)",
		ErrReferencesActive, e.SlotID, e.Generation, len(e.Refs))
}

// Is enables errors.Is(err, ErrReferencesActive).
func (e *ReferencesActiveError) Is(target error) bool { return target == ErrReferencesActive }

// QuarantineError details isolated, unproven strips.
type QuarantineError struct {
	Record QuarantineRecord
}

func (e *QuarantineError) Error() string {
	return fmt.Sprintf("%s: slot %s generation %d ranges %v",
		ErrQuarantined, e.Record.SlotID, e.Record.Generation, e.Record.Ranges)
}

// Is enables errors.Is(err, ErrQuarantined).
func (e *QuarantineError) Is(target error) bool { return target == ErrQuarantined }

// ---------------------------------------------------------------------------
// Internal state
// ---------------------------------------------------------------------------

type docState struct {
	ID    string
	Pages [][]byte
}

type taskState struct {
	ID    string
	DocID string
	State TaskState
	Refs  map[int]*refState
}

type refState struct {
	TaskID     string
	PageNo     int
	DocID      string
	DocPage    int
	Size       int
	SlotID     string
	Generation uint64
	State      RefState
	RequestIDs []string
}

type requestState struct {
	ID         string
	TaskID     string
	PageNo     int
	Size       int
	SlotID     string
	Generation uint64
	Dispatched []Range
	Acked      []Range
}

func (r *requestState) outstanding() []Range {
	return subtractRanges(r.Dispatched, r.Acked)
}

func (r *requestState) settled() bool {
	return covers(r.Dispatched, r.Acked)
}

type slotState struct {
	ID          string
	Generation  uint64
	Size        int
	Data        []byte
	KeyDoc      string
	KeyPage     int
	State       SlotState
	Refs        map[string]*refState // key taskID + "\x00" + pageNo
	Requests    map[string]*requestState
	Quarantine  []Range
	LastReceipt *ErasureReceipt
}

func refKey(taskID string, pageNo int) string {
	return taskID + "\x00" + fmt.Sprintf("%d", pageNo)
}

// Option configures a Cache.
type Option func(*Cache)

// WithMaxBuffers bounds the number of physical slots. When the pool is full a
// new page can only be placed in a slot whose references are all pending
// erasure (which triggers zeroing + receipt + generation bump); otherwise
// FetchPage returns ErrBufferPoolExhausted. Zero means unlimited.
func WithMaxBuffers(n int) Option {
	return func(c *Cache) {
		if n > 0 {
			c.maxBufs = n
		}
	}
}

// Cache is the local page cache and erasure-receipt authority. All methods are
// safe for concurrent use.
type Cache struct {
	mu      sync.RWMutex
	dir     string
	journal *Journal
	maxBufs int
	closed  bool

	docs  map[string]*docState
	tasks map[string]*taskState
	slots map[string]*slotState
	// slotOrder preserves first-allocation order for deterministic selection.
	slotOrder []string

	// reqs is the global request table (requests are unique across slots).
	reqs map[string]*requestState

	// receipts keyed by physical generation, including superseded generations
	// so historical receipts remain verifiable after reuse.
	receipts      map[SlotGeneration]*ErasureReceipt
	receiptOrder  []*ErasureReceipt
	releasedPages map[string]bool // taskID\x00pageNo with a durable release record

	slotSeq int
	reqSeq  int
}

// NewCache opens (or creates) the cache in dir and recovers all durable
// records. Calling NewCache on a directory with an existing journal is the
// restart path: state is replayed and unproven strips are quarantined.
func NewCache(dir string, opts ...Option) (*Cache, error) {
	j, err := OpenJournal(dir)
	if err != nil {
		return nil, err
	}
	c := &Cache{
		dir:           dir,
		journal:       j,
		docs:          map[string]*docState{},
		tasks:         map[string]*taskState{},
		slots:         map[string]*slotState{},
		reqs:          map[string]*requestState{},
		receipts:      map[SlotGeneration]*ErasureReceipt{},
		releasedPages: map[string]bool{},
	}
	for _, opt := range opts {
		opt(c)
	}
	events, err := j.ReadAll()
	if err != nil {
		_ = j.Close()
		return nil, err
	}
	if err := c.replay(events); err != nil {
		_ = j.Close()
		return nil, fmt.Errorf("printercache: recovery failed: %w", err)
	}
	return c, nil
}

// Dir returns the cache directory.
func (c *Cache) Dir() string { return c.dir }

// Close flushes and closes the journal. The cache must not be used afterwards.
func (c *Cache) Close() error {
	c.mu.Lock()
	defer c.mu.Unlock()
	if c.closed {
		return nil
	}
	c.closed = true
	return c.journal.Close()
}

func (c *Cache) checkOpenLocked() error {
	if c.closed {
		return ErrClosed
	}
	return nil
}

func (c *Cache) nextSlotIDLocked() string {
	c.slotSeq++
	return fmt.Sprintf("slot-%d", c.slotSeq)
}

func (c *Cache) nextRequestIDLocked() string {
	c.reqSeq++
	return fmt.Sprintf("req-%d", c.reqSeq)
}

// ---------------------------------------------------------------------------
// Document and task setup
// ---------------------------------------------------------------------------

// RegisterDocument stores a decrypted confidential document's raster pages.
// Pages are synthetic byte slices in the local verification model; each page is
// copied so later buffer zeroing cannot alias the source document. The
// registration is persisted for restart recovery.
func (c *Cache) RegisterDocument(docID string, pages [][]byte) error {
	if docID == "" {
		return fmt.Errorf("%w: doc id required", ErrInvalidArgument)
	}
	if len(pages) == 0 {
		return fmt.Errorf("%w: document %q has no pages", ErrInvalidArgument, docID)
	}
	rec := docRegisteredData{DocID: docID, Pages: make([]docPageRecord, 0, len(pages))}
	copied := make([][]byte, len(pages))
	for i, p := range pages {
		if len(p) == 0 {
			return fmt.Errorf("%w: document %q page %d is empty", ErrInvalidArgument, docID, i)
		}
		cp := append([]byte(nil), p...)
		copied[i] = cp
		rec.Pages = append(rec.Pages, docPageRecord{
			Index:   i,
			DataB64: base64.StdEncoding.EncodeToString(cp),
		})
	}
	c.mu.Lock()
	defer c.mu.Unlock()
	if err := c.checkOpenLocked(); err != nil {
		return err
	}
	if _, exists := c.docs[docID]; exists {
		return fmt.Errorf("%w: document %q already registered", ErrInvalidArgument, docID)
	}
	ev, err := c.journal.Append(evDocRegistered, rec)
	if err != nil {
		return err
	}
	_ = ev
	c.docs[docID] = &docState{ID: docID, Pages: copied}
	return nil
}

// StartTask creates a print task, i.e. one copy of a registered document.
// Multiple tasks over the same doc share the same physical page buffers.
func (c *Cache) StartTask(taskID, docID string) error {
	if taskID == "" {
		return fmt.Errorf("%w: task id required", ErrInvalidArgument)
	}
	c.mu.Lock()
	defer c.mu.Unlock()
	if err := c.checkOpenLocked(); err != nil {
		return err
	}
	if _, ok := c.docs[docID]; !ok {
		return fmt.Errorf("%w: %q", ErrDocumentNotFound, docID)
	}
	if _, exists := c.tasks[taskID]; exists {
		return fmt.Errorf("%w: task %q already exists", ErrInvalidArgument, taskID)
	}
	if _, err := c.journal.Append(evTaskStarted, taskStartedData{TaskID: taskID, DocID: docID}); err != nil {
		return err
	}
	c.tasks[taskID] = &taskState{ID: taskID, DocID: docID, State: TaskRunning, Refs: map[int]*refState{}}
	return nil
}

// ---------------------------------------------------------------------------
// Page fetch and physical allocation
// ---------------------------------------------------------------------------

// FetchPage returns the task-local page pageNo (0-based in the task's own
// numbering). Cancelled tasks are rejected immediately; no further page is
// ever handed out after cancellation.
func (c *Cache) FetchPage(taskID string, pageNo int) (*PageHandle, error) {
	c.mu.Lock()
	defer c.mu.Unlock()
	if err := c.checkOpenLocked(); err != nil {
		return nil, err
	}
	task, err := c.taskLocked(taskID)
	if err != nil {
		return nil, err
	}
	switch task.State {
	case TaskCancelled:
		return nil, fmt.Errorf("%w: task %q", ErrTaskCancelled, taskID)
	case TaskCompleted:
		return nil, fmt.Errorf("%w: task %q", ErrTaskCompleted, taskID)
	}
	doc := c.docs[task.DocID]
	if pageNo < 0 || pageNo >= len(doc.Pages) {
		return nil, fmt.Errorf("%w: task %q page %d (document has %d pages)",
			ErrPageOutOfRange, taskID, pageNo, len(doc.Pages))
	}
	pageData := doc.Pages[pageNo]
	fetchEvent := func(slot *slotState) error {
		_, err := c.journal.Append(evPageFetched, pageFetchedData{
			TaskID: taskID, PageNo: pageNo, DocID: task.DocID, DocPageNo: pageNo,
			SlotID: slot.ID, Generation: slot.Generation, Size: len(pageData),
		})
		return err
	}

	// Dedup: an existing live generation holding this logical page is shared
	// by every copy of the same document page.
	if slot := c.findLiveSlotForKeyLocked(task.DocID, pageNo); slot != nil {
		c.attachRefLocked(task, pageNo, pageNo, task.DocID, slot, len(pageData))
		if err := fetchEvent(slot); err != nil {
			return nil, err
		}
		return pageHandle(taskID, pageNo, pageNo, task.DocID, pageData), nil
	}

	slot, _, err := c.allocateSlotLocked(task.DocID, pageNo, pageData)
	if err != nil {
		return nil, err
	}
	c.attachRefLocked(task, pageNo, pageNo, task.DocID, slot, len(pageData))
	if err := fetchEvent(slot); err != nil {
		return nil, err
	}
	return pageHandle(taskID, pageNo, pageNo, task.DocID, pageData), nil
}

func pageHandle(taskID string, pageNo, docPage int, docID string, data []byte) *PageHandle {
	return &PageHandle{
		TaskID:  taskID,
		PageNo:  pageNo,
		DocID:   docID,
		DocPage: docPage,
		Size:    len(data),
		Data:    append([]byte(nil), data...),
	}
}

func (c *Cache) taskLocked(taskID string) (*taskState, error) {
	t := c.tasks[taskID]
	if t == nil {
		return nil, fmt.Errorf("%w: %q", ErrTaskNotFound, taskID)
	}
	return t, nil
}

// findLiveSlotForKeyLocked returns the in-use (non-erased, non-quarantined?
// quarantined still holds the key but must not be shared for new fetches)
// slot currently backing a logical document page.
func (c *Cache) findLiveSlotForKeyLocked(docID string, pageNo int) *slotState {
	for _, id := range c.slotOrder {
		s := c.slots[id]
		if s == nil || s.KeyDoc != docID || s.KeyPage != pageNo {
			continue
		}
		if s.State == SlotInUse {
			return s
		}
	}
	return nil
}

func (c *Cache) attachRefLocked(task *taskState, pageNo, docPage int, docID string, slot *slotState, size int) *refState {
	key := refKey(task.ID, pageNo)
	if ref, ok := task.Refs[pageNo]; ok && ref != nil {
		// Re-fetch of an existing task page. If the physical incarnation moved
		// (erase + reuse), start a fresh reference lifecycle on the new gen.
		if ref.SlotID != slot.ID || ref.Generation != slot.Generation {
			ref.RequestIDs = nil
			ref.State = RefCached
		}
		ref.SlotID = slot.ID
		ref.Generation = slot.Generation
		ref.Size = size
		slot.Refs[key] = ref
		return ref
	}
	ref := &refState{
		TaskID: task.ID, PageNo: pageNo, DocID: docID, DocPage: docPage,
		Size: size, SlotID: slot.ID, Generation: slot.Generation,
		State: RefCached,
	}
	task.Refs[pageNo] = ref
	slot.Refs[key] = ref
	return ref
}

// allocateSlotLocked implements the buffer selection/reuse policy:
//  1. a previously erased slot is reused with a new generation (no new wipe);
//  2. an in-use slot whose references are all pending-erasure is wiped
//     (receipt for the old generation) and reused with a new generation;
//  3. otherwise a fresh slot is created, subject to WithMaxBuffers.
func (c *Cache) allocateSlotLocked(docID string, pageNo int, data []byte) (*slotState, *ErasureReceipt, error) {
	// 1. Erased/free slots first.
	for _, id := range c.slotOrder {
		s := c.slots[id]
		if s != nil && s.State == SlotErased {
			c.beginGenerationLocked(s, docID, pageNo, data)
			ev, err := c.journal.Append(evSlotReused, slotReusedData{
				SlotID: s.ID, Generation: s.Generation, PriorGeneration: s.Generation - 1,
				DocID: docID, DocPageNo: pageNo, Size: len(data),
			})
			if err != nil {
				return nil, nil, err
			}
			_ = ev
			return s, nil, nil
		}
	}
	// 2. Pending-only in-use slots can be reused: wipe first.
	for _, id := range c.slotOrder {
		s := c.slots[id]
		if s == nil || s.State != SlotInUse {
			continue
		}
		if err := c.checkReuseGateLocked(s); err == nil {
			receipt, werr := c.wipeSlotLocked(s)
			if werr != nil {
				return nil, nil, werr
			}
			prior := s.Generation
			c.beginGenerationLocked(s, docID, pageNo, data)
			if _, err := c.journal.Append(evSlotReused, slotReusedData{
				SlotID: s.ID, Generation: s.Generation, PriorGeneration: prior,
				DocID: docID, DocPageNo: pageNo, Size: len(data),
			}); err != nil {
				return nil, nil, err
			}
			return s, receipt, nil
		}
	}
	// 3. Fresh slot.
	if c.maxBufs > 0 && len(c.slotOrder) >= c.maxBufs {
		return nil, nil, fmt.Errorf("%w: limit %d reached", ErrBufferPoolExhausted, c.maxBufs)
	}
	id := c.nextSlotIDLocked()
	s := &slotState{
		ID: id, Generation: 1, Size: len(data),
		Data:   append([]byte(nil), data...),
		KeyDoc: docID, KeyPage: pageNo,
		State:    SlotInUse,
		Refs:     map[string]*refState{},
		Requests: map[string]*requestState{},
	}
	c.slots[id] = s
	c.slotOrder = append(c.slotOrder, id)
	return s, nil, nil
}

// beginGenerationLocked resets a slot for a new physical generation.
func (c *Cache) beginGenerationLocked(s *slotState, docID string, pageNo int, data []byte) {
	s.Generation++
	s.Size = len(data)
	s.Data = append([]byte(nil), data...)
	s.KeyDoc = docID
	s.KeyPage = pageNo
	s.State = SlotInUse
	s.Refs = map[string]*refState{}
	s.Requests = map[string]*requestState{}
	s.Quarantine = nil
	s.LastReceipt = nil
}

// checkReuseGateLocked enforces: only pending-erasure references may remain
// on a buffer that is about to be reused.
func (c *Cache) checkReuseGateLocked(s *slotState) error {
	if s.State == SlotQuarantined || len(s.Quarantine) > 0 {
		return &QuarantineError{Record: c.quarantineRecordLocked(s)}
	}
	var active []RefView
	for _, ref := range s.Refs {
		if ref.State != RefPendingErase && ref.State != RefErased {
			active = append(active, RefView{TaskID: ref.TaskID, PageNo: ref.PageNo, State: ref.State})
		}
	}
	if len(active) > 0 {
		sort.Slice(active, func(i, j int) bool {
			if active[i].TaskID != active[j].TaskID {
				return active[i].TaskID < active[j].TaskID
			}
			return active[i].PageNo < active[j].PageNo
		})
		return &ReferencesActiveError{SlotID: s.ID, Generation: s.Generation, Refs: active}
	}
	return nil
}

// ---------------------------------------------------------------------------
// Strip dispatch and consumption acknowledgements
// ---------------------------------------------------------------------------

// DispatchStrips sends the given strip intervals of the task's page to the
// mechanical print head and returns the request id used for acknowledgements.
// The intervals may be multiple and non-adjacent; each is a half-open byte
// range within the raster buffer.
func (c *Cache) DispatchStrips(taskID string, pageNo int, ranges []Range) (*DispatchResult, error) {
	c.mu.Lock()
	defer c.mu.Unlock()
	if err := c.checkOpenLocked(); err != nil {
		return nil, err
	}
	task, err := c.taskLocked(taskID)
	if err != nil {
		return nil, err
	}
	if task.State == TaskCancelled {
		return nil, fmt.Errorf("%w: task %q", ErrTaskCancelled, taskID)
	}
	if task.State == TaskCompleted {
		return nil, fmt.Errorf("%w: task %q", ErrTaskCompleted, taskID)
	}
	ref := task.Refs[pageNo]
	if ref == nil {
		return nil, fmt.Errorf("%w: task %q page %d (fetch first)", ErrRefNotFound, taskID, pageNo)
	}
	slot := c.slots[ref.SlotID]
	if slot == nil || slot.Generation != ref.Generation {
		return nil, fmt.Errorf("%w: task %q page %d", ErrGenerationGone, taskID, pageNo)
	}
	if ref.State == RefPendingErase || ref.State == RefErased {
		return nil, fmt.Errorf("%w: task %q page %d reference is %s",
			ErrReferencesActive, taskID, pageNo, ref.State)
	}
	rs := normalizeRanges(ranges)
	if len(rs) == 0 {
		return nil, fmt.Errorf("%w: at least one strip range required", ErrInvalidRange)
	}
	for _, r := range rs {
		if !r.Valid(ref.Size) {
			return nil, fmt.Errorf("%w: %v outside page size %d", ErrInvalidRange, r, ref.Size)
		}
	}
	reqID := c.nextRequestIDLocked()
	payload := stripDispatchedData{
		RequestID: reqID, TaskID: taskID, PageNo: pageNo,
		SlotID: slot.ID, Generation: slot.Generation, Ranges: rs,
	}
	if _, err := c.journal.Append(evStripDispatched, payload); err != nil {
		return nil, err
	}
	req := &requestState{
		ID: reqID, TaskID: taskID, PageNo: pageNo, Size: ref.Size,
		SlotID: slot.ID, Generation: slot.Generation,
		Dispatched: rs,
	}
	c.reqs[reqID] = req
	slot.Requests[reqID] = req
	ref.RequestIDs = append(ref.RequestIDs, reqID)
	ref.State = RefDispatched
	return &DispatchResult{RequestID: reqID, TaskID: taskID, PageNo: pageNo, Ranges: cloneRanges(rs)}, nil
}

// AckConsumption records a consumption acknowledgement for a dispatch request.
// One acknowledgement may cover several (possibly non-adjacent) intervals;
// repeated or partial acknowledgements are merged with the known coverage.
// When every dispatched strip of the request is settled the page reference
// becomes pending erasure.
func (c *Cache) AckConsumption(requestID string, ranges []Range) error {
	c.mu.Lock()
	defer c.mu.Unlock()
	if err := c.checkOpenLocked(); err != nil {
		return err
	}
	req := c.reqs[requestID]
	if req == nil {
		return fmt.Errorf("%w: %q", ErrRequestNotFound, requestID)
	}
	acked := normalizeRanges(ranges)
	if len(acked) == 0 {
		return fmt.Errorf("%w: at least one ack range required", ErrInvalidRange)
	}
	for _, r := range acked {
		if !r.Valid(req.Size) {
			return fmt.Errorf("%w: %v outside page size %d", ErrInvalidRange, r, req.Size)
		}
	}
	// Every acknowledged interval must lie within what this request dispatched.
	if !covers(normalizeRanges(ranges), req.Dispatched) {
		return fmt.Errorf("%w: request %s dispatched %v, acked %v",
			ErrAckNotDispatched, requestID, req.Dispatched, acked)
	}
	if _, err := c.journal.Append(evConsumptionAck, consumptionAckData{
		RequestID: requestID, Ranges: acked,
	}); err != nil {
		return err
	}
	req.Acked = unionRanges(req.Acked, acked)

	slot := c.slots[req.SlotID]
	if slot != nil && slot.Generation == req.Generation {
		// Recovery may have quarantined this generation; full settlement lifts it.
		if slot.State == SlotQuarantined && len(slotOutstandingLocked(slot)) == 0 {
			slot.State = SlotInUse
			slot.Quarantine = nil
		}
	}
	c.reconcileRefLocked(req.TaskID, req.PageNo)
	return nil
}

// reconcileRefLocked derives a reference's state from its requests and, when
// consumption is fully proven, moves it to pending erasure and records the
// release durably.
func (c *Cache) reconcileRefLocked(taskID string, pageNo int) {
	task := c.tasks[taskID]
	if task == nil {
		return
	}
	ref := task.Refs[pageNo]
	if ref == nil || ref.State == RefErased {
		return
	}
	var outstanding []Range
	allHaveRequests := len(ref.RequestIDs) > 0
	for _, rid := range ref.RequestIDs {
		req := c.reqs[rid]
		if req == nil {
			allHaveRequests = false
			continue
		}
		outstanding = append(outstanding, req.outstanding()...)
	}
	outstanding = normalizeRanges(outstanding)
	if len(outstanding) > 0 {
		ref.State = RefDispatched
		return
	}
	if !allHaveRequests {
		return
	}
	// All dispatched strips settled: the reference is now a pending-erasure
	// reference. Record the transition once (durable release marker).
	if ref.State != RefPendingErase {
		key := refKey(taskID, pageNo)
		if !c.releasedPages[key] {
			if _, err := c.journal.Append(evPageReleased, pageReleasedData{TaskID: taskID, PageNo: pageNo}); err != nil {
				// Journal failure is surfaced by the caller's next mutation;
				// keep in-memory state consistent for this process.
				_ = err
			}
			c.releasedPages[key] = true
		}
		ref.State = RefPendingErase
	}
}

// ReadStrip simulates the mechanical head reading one strip interval from the
// physical buffer bound to the task's page reference. It returns the bytes
// currently in that generation's buffer. After the generation is erased and
// reused the old binding fails with ErrGenerationGone.
func (c *Cache) ReadStrip(taskID string, pageNo int, r Range) ([]byte, error) {
	c.mu.RLock()
	defer c.mu.RUnlock()
	if err := c.checkOpenLocked(); err != nil {
		return nil, err
	}
	task, err := c.taskLocked(taskID)
	if err != nil {
		return nil, err
	}
	ref := task.Refs[pageNo]
	if ref == nil {
		return nil, fmt.Errorf("%w: task %q page %d", ErrRefNotFound, taskID, pageNo)
	}
	if !r.Valid(ref.Size) {
		return nil, fmt.Errorf("%w: %v outside page size %d", ErrInvalidRange, r, ref.Size)
	}
	slot := c.slots[ref.SlotID]
	if slot == nil || slot.Generation != ref.Generation || ref.State == RefErased {
		return nil, fmt.Errorf("%w: task %q page %d bound to %s",
			ErrGenerationGone, taskID, pageNo, SlotGeneration{SlotID: ref.SlotID, Generation: ref.Generation})
	}
	return append([]byte(nil), slot.Data[r.Lo:r.Hi]...), nil
}

// ---------------------------------------------------------------------------
// Task cancellation / completion and per-page release
// ---------------------------------------------------------------------------

// CancelTask immediately cancels the task. Further FetchPage calls fail with
// ErrTaskCancelled. References whose pages were never dispatched are released
// to pending erasure at once; pages already sent to the head remain
// dispatched until their consumption receipts settle them.
func (c *Cache) CancelTask(taskID string) error {
	c.mu.Lock()
	defer c.mu.Unlock()
	if err := c.checkOpenLocked(); err != nil {
		return err
	}
	task, err := c.taskLocked(taskID)
	if err != nil {
		return err
	}
	if task.State == TaskCancelled {
		return nil
	}
	if task.State == TaskCompleted {
		return fmt.Errorf("%w: task %q", ErrTaskCompleted, taskID)
	}
	if _, err := c.journal.Append(evTaskCancelled, taskStateData{TaskID: taskID}); err != nil {
		return err
	}
	task.State = TaskCancelled
	c.releaseTaskReferencesLocked(task)
	return nil
}

// CompleteTask marks a task finished normally and releases all of its page
// references that no longer have outstanding strips.
func (c *Cache) CompleteTask(taskID string) error {
	c.mu.Lock()
	defer c.mu.Unlock()
	if err := c.checkOpenLocked(); err != nil {
		return err
	}
	task, err := c.taskLocked(taskID)
	if err != nil {
		return err
	}
	if task.State == TaskCompleted {
		return nil
	}
	if task.State == TaskCancelled {
		return fmt.Errorf("%w: task %q is cancelled", ErrTaskCancelled, taskID)
	}
	if _, err := c.journal.Append(evTaskCompleted, taskStateData{TaskID: taskID}); err != nil {
		return err
	}
	task.State = TaskCompleted
	c.releaseTaskReferencesLocked(task)
	return nil
}

func (c *Cache) releaseTaskReferencesLocked(task *taskState) {
	pageNos := make([]int, 0, len(task.Refs))
	for p := range task.Refs {
		pageNos = append(pageNos, p)
	}
	sort.Ints(pageNos)
	for _, p := range pageNos {
		ref := task.Refs[p]
		if ref == nil || ref.State == RefErased || ref.State == RefPendingErase {
			continue
		}
		// Reconcile first so fully-acked refs move to pending.
		c.reconcileRefLocked(task.ID, p)
		ref = task.Refs[p]
		if ref.State == RefPendingErase {
			continue
		}
		// Still has outstanding strips (or was only cached): a fetched but
		// never dispatched page has nothing the head can consume, so release
		// it immediately. A dispatched page with outstanding strips waits.
		out := refOutstandingLocked(c, ref)
		if len(out) == 0 {
			key := refKey(task.ID, p)
			if !c.releasedPages[key] {
				if _, err := c.journal.Append(evPageReleased, pageReleasedData{TaskID: task.ID, PageNo: p}); err != nil {
					_ = err
				}
				c.releasedPages[key] = true
			}
			ref.State = RefPendingErase
		}
	}
}

func refOutstandingLocked(c *Cache, ref *refState) []Range {
	var out []Range
	for _, rid := range ref.RequestIDs {
		if req := c.reqs[rid]; req != nil {
			out = append(out, req.outstanding()...)
		}
	}
	return normalizeRanges(out)
}

// ReleasePage explicitly releases one task-local page reference. It is valid
// for a cached page (never dispatched) or a page whose strips are all settled.
// A page with outstanding strips returns ErrStripsOutstanding and must wait
// for consumption acknowledgements.
func (c *Cache) ReleasePage(taskID string, pageNo int) error {
	c.mu.Lock()
	defer c.mu.Unlock()
	if err := c.checkOpenLocked(); err != nil {
		return err
	}
	task, err := c.taskLocked(taskID)
	if err != nil {
		return err
	}
	ref := task.Refs[pageNo]
	if ref == nil {
		return fmt.Errorf("%w: task %q page %d", ErrRefNotFound, taskID, pageNo)
	}
	if ref.State == RefErased {
		return nil
	}
	c.reconcileRefLocked(taskID, pageNo)
	ref = task.Refs[pageNo]
	if ref.State == RefPendingErase {
		return nil
	}
	if out := refOutstandingLocked(c, ref); len(out) > 0 {
		return &OutstandingStripsError{
			SlotID: ref.SlotID, Generation: ref.Generation, Ranges: out,
		}
	}
	key := refKey(taskID, pageNo)
	if !c.releasedPages[key] {
		if _, err := c.journal.Append(evPageReleased, pageReleasedData{TaskID: taskID, PageNo: pageNo}); err != nil {
			return err
		}
		c.releasedPages[key] = true
	}
	ref.State = RefPendingErase
	return nil
}

// ---------------------------------------------------------------------------
// Erasure and receipts
// ---------------------------------------------------------------------------

func slotOutstandingLocked(s *slotState) []Range {
	var out []Range
	for _, req := range s.Requests {
		if req.Generation != s.Generation {
			continue
		}
		out = append(out, req.outstanding()...)
	}
	return normalizeRanges(out)
}

func (c *Cache) quarantineRecordLocked(s *slotState) QuarantineRecord {
	ranges := s.Quarantine
	if len(ranges) == 0 {
		ranges = slotOutstandingLocked(s)
	}
	return QuarantineRecord{
		SlotID: s.ID, Generation: s.Generation,
		Reason: "recovery found dispatched strips without durable consumption proof",
		Ranges: cloneRanges(ranges),
	}
}

// checkWipeGateLocked enforces the proof prerequisites: no quarantine and all
// dispatched strips settled, plus the reuse-coordination condition that every
// reference is pending erasure (so no copy still needs the buffer).
func (c *Cache) checkWipeGateLocked(s *slotState) error {
	if s.State == SlotQuarantined || len(s.Quarantine) > 0 {
		return &QuarantineError{Record: c.quarantineRecordLocked(s)}
	}
	if s.State == SlotErased {
		return nil
	}
	if out := slotOutstandingLocked(s); len(out) > 0 {
		return &OutstandingStripsError{SlotID: s.ID, Generation: s.Generation, Ranges: out}
	}
	var active []RefView
	for _, ref := range s.Refs {
		if ref.State != RefPendingErase && ref.State != RefErased {
			active = append(active, RefView{TaskID: ref.TaskID, PageNo: ref.PageNo, State: ref.State})
		}
	}
	if len(active) > 0 {
		sort.Slice(active, func(i, j int) bool {
			if active[i].TaskID != active[j].TaskID {
				return active[i].TaskID < active[j].TaskID
			}
			return active[i].PageNo < active[j].PageNo
		})
		return &ReferencesActiveError{SlotID: s.ID, Generation: s.Generation, Refs: active}
	}
	return nil
}

// wipeSlotLocked zeroes the buffer and issues the receipt for its current
// physical generation. The caller must hold c.mu.
func (c *Cache) wipeSlotLocked(s *slotState) (*ErasureReceipt, error) {
	if err := c.checkWipeGateLocked(s); err != nil {
		return nil, err
	}
	if s.State == SlotErased && s.LastReceipt != nil && s.LastReceipt.Generation == s.Generation {
		return cloneReceipt(s.LastReceipt), nil
	}
	if len(s.Data) == 0 {
		return nil, fmt.Errorf("%w: slot %s generation %d has no buffer bytes",
			ErrInvalidArgument, s.ID, s.Generation)
	}
	preDigest := DigestBytes(s.Data)
	// Actual clearing: overwrite every byte with zero and read the result back
	// into the receipt digest so the proof binds to executed zeroing.
	for i := range s.Data {
		s.Data[i] = 0
	}
	zeroDigest := DigestBytes(s.Data)
	seq := c.journal.NextSeq()
	receipt := &ErasureReceipt{
		ReceiptID:  fmt.Sprintf("rcpt-%d", seq),
		SlotID:     s.ID,
		Generation: s.Generation,
		Length:     len(s.Data),
		ZeroDigest: zeroDigest,
		DataDigest: preDigest,
		LogSeq:     seq,
		IssuedAt:   time.Now().UTC(),
	}
	if err := receipt.SelfCheck(); err != nil {
		return nil, err
	}
	ev, err := c.journal.Append(evBufferErased, receipt)
	if err != nil {
		return nil, err
	}
	if ev.Seq != receipt.LogSeq {
		// Defensive: sequence prediction must match the appended record.
		receipt.LogSeq = ev.Seq
		receipt.ReceiptID = fmt.Sprintf("rcpt-%d", ev.Seq)
	}
	c.receipts[receipt.Key()] = receipt
	c.receiptOrder = append(c.receiptOrder, receipt)
	s.LastReceipt = receipt
	s.State = SlotErased
	s.Quarantine = nil
	for _, ref := range s.Refs {
		ref.State = RefErased
	}
	return cloneReceipt(receipt), nil
}

// EraseBuffer performs the whole-page erasure proof for a physical slot. It is
// the maintenance entry point. It returns the receipt bound to the wiped
// physical generation. Erasing an already erased generation returns its
// existing receipt.
func (c *Cache) EraseBuffer(slotID string) (*ErasureReceipt, error) {
	c.mu.Lock()
	defer c.mu.Unlock()
	if err := c.checkOpenLocked(); err != nil {
		return nil, err
	}
	s := c.slots[slotID]
	if s == nil {
		return nil, fmt.Errorf("%w: %q", ErrBufferNotFound, slotID)
	}
	return c.wipeSlotLocked(s)
}

// ErasePage is the task-scoped erasure entry: it resolves the task's page
// reference to its shared physical slot and issues the whole-page proof.
// Because the slot is shared, the gate requires every copy's reference to be
// pending erasure and every strip settled.
func (c *Cache) ErasePage(taskID string, pageNo int) (*ErasureReceipt, error) {
	c.mu.Lock()
	defer c.mu.Unlock()
	if err := c.checkOpenLocked(); err != nil {
		return nil, err
	}
	task, err := c.taskLocked(taskID)
	if err != nil {
		return nil, err
	}
	ref := task.Refs[pageNo]
	if ref == nil {
		return nil, fmt.Errorf("%w: task %q page %d", ErrRefNotFound, taskID, pageNo)
	}
	s := c.slots[ref.SlotID]
	if s == nil {
		return nil, fmt.Errorf("%w: %q", ErrBufferNotFound, ref.SlotID)
	}
	return c.wipeSlotLocked(s)
}

// ReuseBuffer applies the reuse gate to a specific slot and rebinds it to a
// new registered document page. If the current generation still has active
// (non-pending) references it returns ErrReferencesActive without touching
// the buffer. When the gate passes and the generation is still in use, the
// old generation is zeroed and its receipt is returned; the slot then gets a
// new physical generation. An already erased slot is simply rebumped.
func (c *Cache) ReuseBuffer(slotID, docID string, pageNo int) (priorReceipt *ErasureReceipt, err error) {
	c.mu.Lock()
	defer c.mu.Unlock()
	if err := c.checkOpenLocked(); err != nil {
		return nil, err
	}
	s := c.slots[slotID]
	if s == nil {
		return nil, fmt.Errorf("%w: %q", ErrBufferNotFound, slotID)
	}
	doc := c.docs[docID]
	if doc == nil {
		return nil, fmt.Errorf("%w: %q", ErrDocumentNotFound, docID)
	}
	if pageNo < 0 || pageNo >= len(doc.Pages) {
		return nil, fmt.Errorf("%w: doc %q page %d", ErrPageOutOfRange, docID, pageNo)
	}
	data := doc.Pages[pageNo]

	if s.State == SlotQuarantined || len(s.Quarantine) > 0 {
		return nil, &QuarantineError{Record: c.quarantineRecordLocked(s)}
	}
	if s.State == SlotInUse {
		if gerr := c.checkReuseGateLocked(s); gerr != nil {
			return nil, gerr
		}
		receipt, werr := c.wipeSlotLocked(s)
		if werr != nil {
			return nil, werr
		}
		priorReceipt = receipt
	}
	prior := s.Generation
	c.beginGenerationLocked(s, docID, pageNo, data)
	if _, err := c.journal.Append(evSlotReused, slotReusedData{
		SlotID: s.ID, Generation: s.Generation, PriorGeneration: prior,
		DocID: docID, DocPageNo: pageNo, Size: len(data),
	}); err != nil {
		return nil, err
	}
	return priorReceipt, nil
}

// ---------------------------------------------------------------------------
// Public status (task-local page numbers only)
// ---------------------------------------------------------------------------

// TaskStatus returns the public status of one task. Page numbers are the
// task's own 0-based numbering; no physical slot or generation is included.
func (c *Cache) TaskStatus(taskID string) (*TaskStatusView, error) {
	c.mu.RLock()
	defer c.mu.RUnlock()
	if _, err := c.taskLocked(taskID); err != nil {
		return nil, err
	}
	v := c.taskStatusLocked(taskID)
	return &v, nil
}

// ListTaskStatuses returns public status for every task, ordered by task id.
func (c *Cache) ListTaskStatuses() []TaskStatusView {
	c.mu.RLock()
	defer c.mu.RUnlock()
	ids := make([]string, 0, len(c.tasks))
	for id := range c.tasks {
		ids = append(ids, id)
	}
	sort.Strings(ids)
	out := make([]TaskStatusView, 0, len(ids))
	for _, id := range ids {
		// TaskStatus takes the RLock again; build inline via a small helper
		// to avoid re-entrant locking (sync.RWMutex is not reentrant).
		out = append(out, c.taskStatusLocked(id))
	}
	return out
}

func (c *Cache) taskStatusLocked(taskID string) TaskStatusView {
	task := c.tasks[taskID]
	doc := c.docs[task.DocID]
	n := 0
	if doc != nil {
		n = len(doc.Pages)
	}
	view := TaskStatusView{TaskID: task.ID, DocID: task.DocID, State: task.State, Pages: make([]PageStatusView, 0, n)}
	for p := 0; p < n; p++ {
		pv := PageStatusView{PageNo: p, State: RefNotFetched}
		if ref := task.Refs[p]; ref != nil {
			pv.State = ref.State
			if ref.State == RefErased {
				pv.Settled = true
			} else {
				var disp, out []Range
				for _, rid := range ref.RequestIDs {
					req := c.reqs[rid]
					if req == nil {
						continue
					}
					disp = append(disp, req.Dispatched...)
					out = append(out, req.outstanding()...)
				}
				pv.Dispatched = normalizeRanges(disp)
				pv.Outstanding = normalizeRanges(out)
				pv.Settled = len(pv.Outstanding) == 0 && len(ref.RequestIDs) > 0
				if ref.State == RefPendingErase {
					pv.Settled = true
				}
			}
		}
		view.Pages = append(view.Pages, pv)
	}
	return view
}

// ---------------------------------------------------------------------------
// Maintenance views and receipt verification
// ---------------------------------------------------------------------------

// MaintenanceSnapshot returns the maintenance-side physical view.
func (c *Cache) MaintenanceSnapshot() MaintenanceView {
	c.mu.RLock()
	defer c.mu.RUnlock()
	mv := MaintenanceView{Dir: c.dir, Slots: []SlotView{}, Receipts: []*ErasureReceipt{}, Quarantine: []QuarantineRecord{}}
	for _, id := range c.slotOrder {
		s := c.slots[id]
		if s == nil {
			continue
		}
		sv := SlotView{
			SlotID: s.ID, Generation: s.Generation, DocID: s.KeyDoc, DocPageNo: s.KeyPage,
			Size: s.Size, State: s.State, RefCount: len(s.Refs),
			Refs:        []RefView{},
			Outstanding: slotOutstandingLocked(s),
			Quarantine:  cloneRanges(s.Quarantine),
		}
		keys := make([]string, 0, len(s.Refs))
		for k := range s.Refs {
			keys = append(keys, k)
		}
		sort.Strings(keys)
		for _, k := range keys {
			ref := s.Refs[k]
			sv.Refs = append(sv.Refs, RefView{TaskID: ref.TaskID, PageNo: ref.PageNo, State: ref.State})
		}
		if s.LastReceipt != nil {
			sv.LastReceipt = cloneReceipt(s.LastReceipt)
		}
		mv.Slots = append(mv.Slots, sv)
		if s.State == SlotQuarantined || len(s.Quarantine) > 0 {
			mv.Quarantine = append(mv.Quarantine, c.quarantineRecordLocked(s))
		}
	}
	for _, r := range c.receiptOrder {
		mv.Receipts = append(mv.Receipts, cloneReceipt(r))
	}
	return mv
}

// RequestView is a maintenance view of one strip dispatch request.
type RequestView struct {
	RequestID   string  `json:"request_id"`
	TaskID      string  `json:"task_id"`
	PageNo      int     `json:"page_no"`
	SlotID      string  `json:"slot_id"`
	Generation  uint64  `json:"generation"`
	Dispatched  []Range `json:"dispatched"`
	Acked       []Range `json:"acked"`
	Outstanding []Range `json:"outstanding"`
	Settled     bool    `json:"settled"`
}

// Requests returns all dispatch requests with their coverage, oldest first.
func (c *Cache) Requests() []RequestView {
	c.mu.RLock()
	defer c.mu.RUnlock()
	ids := make([]string, 0, len(c.reqs))
	for id := range c.reqs {
		ids = append(ids, id)
	}
	sort.Strings(ids)
	out := make([]RequestView, 0, len(ids))
	for _, id := range ids {
		req := c.reqs[id]
		out = append(out, RequestView{
			RequestID: req.ID, TaskID: req.TaskID, PageNo: req.PageNo,
			SlotID: req.SlotID, Generation: req.Generation,
			Dispatched: cloneRanges(req.Dispatched), Acked: cloneRanges(req.Acked),
			Outstanding: req.outstanding(), Settled: req.settled(),
		})
	}
	return out
}

// Quarantined returns all isolation records for strips lacking consumption
// proof after recovery (or still blocked by an unresolved recovered ledger).
func (c *Cache) Quarantined() []QuarantineRecord {
	return c.MaintenanceSnapshot().Quarantine
}

// Receipts returns all durable erasure receipts, oldest first.
func (c *Cache) Receipts() []*ErasureReceipt {
	c.mu.RLock()
	defer c.mu.RUnlock()
	out := make([]*ErasureReceipt, 0, len(c.receiptOrder))
	for _, r := range c.receiptOrder {
		out = append(out, cloneReceipt(r))
	}
	return out
}

// FindReceipt returns the canonical receipt for a physical generation.
func (c *Cache) FindReceipt(slotID string, generation uint64) (*ErasureReceipt, bool) {
	c.mu.RLock()
	defer c.mu.RUnlock()
	r := c.receipts[SlotGeneration{SlotID: slotID, Generation: generation}]
	if r == nil {
		return nil, false
	}
	return cloneReceipt(r), true
}

// VerifyReceipt checks a receipt both cryptographically and against the
// durable journal recovered in this cache, keyed by physical generation.
func (c *Cache) VerifyReceipt(r *ErasureReceipt) error {
	if err := r.SelfCheck(); err != nil {
		return err
	}
	c.mu.RLock()
	defer c.mu.RUnlock()
	stored := c.receipts[r.Key()]
	if stored == nil {
		return fmt.Errorf("%w: no durable record for %s", ErrReceiptNotFound, r.Key())
	}
	if stored.ReceiptID != r.ReceiptID || stored.LogSeq != r.LogSeq {
		return fmt.Errorf("%w: receipt %s does not match durable record for %s",
			ErrReceiptInvalid, r.ReceiptID, r.Key())
	}
	if stored.ZeroDigest != r.ZeroDigest || stored.Length != r.Length {
		return fmt.Errorf("%w: zeroing evidence mismatch for %s", ErrReceiptInvalid, r.Key())
	}
	return nil
}

// VerifyGeneration is the maintenance entry point: look up the receipt for a
// physical (slot, generation) pair and verify that zeroing was executed and
// durably recorded.
func (c *Cache) VerifyGeneration(slotID string, generation uint64) (*ErasureReceipt, error) {
	r, ok := c.FindReceipt(slotID, generation)
	if !ok {
		return nil, fmt.Errorf("%w: %s", ErrReceiptNotFound, SlotGeneration{SlotID: slotID, Generation: generation})
	}
	if err := c.VerifyReceipt(r); err != nil {
		return nil, err
	}
	return r, nil
}

func cloneReceipt(r *ErasureReceipt) *ErasureReceipt {
	if r == nil {
		return nil
	}
	cp := *r
	return &cp
}
