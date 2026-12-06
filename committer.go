// Package committer implements a deterministic, in-order instruction committer
// for a bus-side-effect replay simulator.
//
// The committer consumes a synthetic instruction stream together with
// out-of-order ordinary-memory completion events and reproduces the exact
// commit / side-effect ordering required by the platform:
//
//   - Instructions are committed strictly in program (sequence-number) order.
//   - An instruction may issue several ordinary memory reads in parallel;
//     completions may arrive in any order. An instruction becomes committable
//     only after every own read and every declared read dependency has settled.
//   - Peripheral reads clear architectural register state; peripheral writes
//     mutate the synthetic device. Both kinds of peripheral access execute
//     only when the instruction is the oldest live instruction and no earlier
//     instruction has produced a visible exception.
//   - A fault reported early by a younger instruction is held back until the
//     older instructions decide the path: a taken branch flushes the younger
//     stream (and discards its not-yet-visible fault); otherwise the oldest
//     fault in program order becomes the first visible exception.
//   - Queue slots have generations. After a branch/exception flush frees a slot
//     and the slot is reused by a newer instruction, a late completion carrying
//     the old request identity / slot generation is ignored and can never
//     update the new occupant.
//
// The engine is single-goroutine and deterministic: call Submit,
// DeliverCompletion and Drain in whatever interleaving the replay scenario
// requires.
package committer

import (
	"errors"
	"fmt"
)

// Op is the architectural operation class of an instruction.
type Op string

const (
	// OpALU is an ordinary instruction with no bus side effect.
	OpALU Op = "alu"
	// OpLoad is an ordinary instruction that issues ordinary memory reads.
	OpLoad Op = "load"
	// OpPeriphRead is a peripheral (MMIO) read. It returns device state and
	// clears the register state named by Inst.ClearRegs at commit time.
	OpPeriphRead Op = "periph_read"
	// OpPeriphWrite is a peripheral (MMIO) write. It mutates the device at
	// Inst.Addr with Inst.Data at commit time.
	OpPeriphWrite Op = "periph_write"
	// OpBranch is a branch. Inst.BranchTaken tells whether the branch
	// redirects control; a taken branch flushes all younger live instructions.
	OpBranch Op = "branch"
)

// PeriphKind identifies the direction of a peripheral access record.
type PeriphKind string

const (
	PeriphRead  PeriphKind = "read"
	PeriphWrite PeriphKind = "write"
)

// FaultCode classifies a memory completion fault.
type FaultCode string

const (
	FaultBusError   FaultCode = "bus_error"
	FaultTimeout    FaultCode = "timeout"
	FaultPermission FaultCode = "permission"
)

// FaultInfo describes a fault carried by a memory completion event.
type FaultInfo struct {
	Code    FaultCode `json:"code"`
	Message string    `json:"message,omitempty"`
}

// ReadReq is one ordinary memory read issued by an instruction.
//
// ID must be unique for every issued read across the whole replay. Completion
// events address reads by this ID; the engine additionally binds the read to
// a queue slot generation so stale late responses after slot reuse are
// rejected.
type ReadReq struct {
	ID   string `json:"id"`
	Addr uint64 `json:"addr"`
	Size uint32 `json:"size,omitempty"`
}

// Inst is one instruction in program order. Seq values must be strictly
// increasing across Submit calls.
type Inst struct {
	Seq uint64 `json:"seq"`
	Op  Op     `json:"op"`

	// Reads are the ordinary memory reads issued in parallel by this
	// instruction. Their completion events may arrive out of order.
	Reads []ReadReq `json:"reads,omitempty"`

	// ReadDeps lists read-request IDs (usually issued by older instructions)
	// whose completion must be observed before this instruction can commit.
	ReadDeps []string `json:"read_deps,omitempty"`

	// BranchTaken is the resolved branch direction for OpBranch.
	BranchTaken bool `json:"branch_taken,omitempty"`
	// Target is the optional branch target (sequence or address) for records.
	Target uint64 `json:"target,omitempty"`

	// Addr/Data carry the peripheral address and write data. For a peripheral
	// read, Addr selects the synthetic device register to read.
	Addr uint64 `json:"addr,omitempty"`
	Data uint64 `json:"data,omitempty"`

	// ClearRegs names architectural registers cleared by an OpPeriphRead when
	// its commit executes the peripheral read.
	ClearRegs []string `json:"clear_regs,omitempty"`
}

// Completion is a memory completion event from the (synthetic) bus.
type Completion struct {
	// RequestID matches ReadReq.ID.
	RequestID string `json:"request_id"`
	// Generation is the queue-slot generation tag echoed by the bus. A zero
	// value means the event is untagged; identity/tombstone validation still
	// applies. When non-zero it must equal the current generation of the
	// bound slot, otherwise the event is classified as stale.
	Generation uint64 `json:"generation,omitempty"`

	OK    bool       `json:"ok"`
	Data  uint64     `json:"data,omitempty"`
	Fault *FaultInfo `json:"fault,omitempty"`
}

// CommitOutcome is the decision recorded for an instruction in the commit
// sequence.
type CommitOutcome string

const (
	CommitOK    CommitOutcome = "committed"
	CommitFault CommitOutcome = "fault"
)

// RegisterClear records one register cleared by a peripheral read.
type RegisterClear struct {
	Name     string `json:"name"`
	OldValue uint64 `json:"old_value"`
}

// PeriphRecord is the auditable record of one peripheral bus side effect,
// emitted exactly at the program-order commit that performs the access.
type PeriphRecord struct {
	Order       int             `json:"order"`
	Seq         uint64          `json:"seq"`
	Kind        PeriphKind      `json:"kind"`
	Addr        uint64          `json:"addr"`
	Value       uint64          `json:"value"`
	DeviceAfter uint64          `json:"device_after"`
	Cleared     []RegisterClear `json:"cleared,omitempty"`
	ClearedRegs []string        `json:"cleared_regs,omitempty"`
}

// CommitEntry is one entry of the output commit sequence. The faulting
// instruction that produces the first visible exception is recorded with
// Outcome=CommitFault and terminates the sequence.
type CommitEntry struct {
	Seq            uint64        `json:"seq"`
	Op             Op            `json:"op"`
	Outcome        CommitOutcome `json:"outcome"`
	Redirect       bool          `json:"redirect,omitempty"`
	Addr           uint64        `json:"addr,omitempty"`
	Data           uint64        `json:"data,omitempty"`
	TotalReads     int           `json:"total_reads"`
	CompletedReads int           `json:"completed_reads"`
	Periph         *PeriphRecord `json:"periph,omitempty"`
	FaultRequestID string        `json:"fault_request_id,omitempty"`
	Fault          *FaultInfo    `json:"fault,omitempty"`
}

// FlushReason explains why a live instruction left the queue without committing.
type FlushReason string

const (
	// FlushBranchRedirect: a taken older branch abandoned the younger stream.
	FlushBranchRedirect FlushReason = "branch_redirect"
	// FlushException: the first visible exception aborted the younger stream.
	FlushException FlushReason = "exception"
)

// FlushEntry records one flushed (never committed) instruction.
type FlushEntry struct {
	Seq            uint64      `json:"seq"`
	Reason         FlushReason `json:"reason"`
	BySeq          uint64      `json:"by_seq"`
	Slot           int         `json:"slot"`
	Generation     uint64      `json:"generation"`
	DiscardedFault *FaultInfo  `json:"discarded_fault,omitempty"`
}

// IgnoreReason classifies a completion event that did not update any
// instruction state.
type IgnoreReason string

const (
	IgnoreUnknownRequest  IgnoreReason = "unknown_request"
	IgnoreDuplicate       IgnoreReason = "duplicate_completion"
	IgnoreStaleFlush      IgnoreReason = "stale_after_flush"
	IgnoreStaleGeneration IgnoreReason = "stale_generation"
)

// IgnoredEvent records a rejected completion for audit.
type IgnoredEvent struct {
	Order      int          `json:"order"`
	RequestID  string       `json:"request_id"`
	Generation uint64       `json:"generation,omitempty"`
	Reason     IgnoreReason `json:"reason"`
	Detail     string       `json:"detail,omitempty"`
}

// VisibleException is the first exception visible in program order.
type VisibleException struct {
	Seq         uint64    `json:"seq"`
	Op          Op        `json:"op"`
	RequestID   string    `json:"request_id,omitempty"`
	Fault       FaultInfo `json:"fault"`
	CommitIndex int       `json:"commit_index"`
}

// Result is the complete replay output.
type Result struct {
	// CommitSequence is the program-order decision stream: successful commits
	// followed, when applicable, by the single fault entry of the first
	// visible exception.
	CommitSequence []CommitEntry `json:"commit_sequence"`
	// Flushed lists instructions discarded by branch redirects or exceptions.
	Flushed []FlushEntry `json:"flushed"`
	// Peripherals lists peripheral access records in execution (= commit) order.
	Peripherals []PeriphRecord `json:"peripherals"`
	// Ignored lists completion events that never updated instruction state.
	Ignored []IgnoredEvent `json:"ignored"`
	// FirstException is the oldest surviving fault in program order, or nil.
	FirstException *VisibleException `json:"first_exception"`

	Registers map[string]uint64 `json:"registers"`
	Device    map[uint64]uint64 `json:"device"`

	Submitted      int  `json:"submitted"`
	CommittedCount int  `json:"committed_count"`
	FlushedCount   int  `json:"flushed_count"`
	Stopped        bool `json:"stopped"`
}

// Config configures an Engine.
type Config struct {
	// QueueCapacity is the number of reusable queue slots. Zero or negative
	// defaults to 16.
	QueueCapacity int `json:"queue_capacity,omitempty"`
	// InitialRegs seeds the architectural register file (cleared by peripheral
	// reads). The map is retained and mutated by the engine.
	InitialRegs map[string]uint64 `json:"initial_regs,omitempty"`
	// InitialDevice seeds the synthetic peripheral device register map. The map
	// is retained and mutated by peripheral writes.
	InitialDevice map[uint64]uint64 `json:"initial_device,omitempty"`
}

// Delivery describes how one completion event was handled.
type Delivery struct {
	Applied bool
	Ignored *IgnoredEvent
}

// DrainReport summarizes one Drain call.
type DrainReport struct {
	Committed   []uint64       `json:"committed"`
	Faulted     *uint64        `json:"faulted,omitempty"`
	Flushed     []FlushEntry   `json:"flushed"`
	Peripherals []PeriphRecord `json:"peripherals"`
}

// Sentinel errors returned by the public API. Malformed replay scripts are
// reported as wrapped errors; anomalous bus events are recorded in Result
// rather than returned as errors.
var (
	ErrSeqOutOfOrder     = errors.New("committer: instruction sequence numbers must be strictly increasing")
	ErrDuplicateSeq      = errors.New("committer: duplicate instruction sequence number")
	ErrQueueFull         = errors.New("committer: instruction queue is full; drain commits/flushes to free slots")
	ErrDuplicateRequest  = errors.New("committer: duplicate read request ID")
	ErrEmptyRequestID    = errors.New("committer: read request ID must not be empty")
	ErrUnknownDependency = errors.New("committer: read dependency references an unknown request ID")
	ErrStaleDependency   = errors.New("committer: read dependency references a request whose instruction was flushed")
	ErrUnknownOp         = errors.New("committer: unknown instruction operation")
	ErrEngineStopped     = errors.New("committer: engine stopped after the first visible exception")
)

type instStatus int

const (
	statusQueued instStatus = iota
	statusCommitted
	statusFlushed
	statusFaulted
)

type slotState struct {
	occupant uint64 // sequence number of the instruction occupying the slot; 0 = free
	gen      uint64 // bumped on every allocation; the bus tag generation
}

type requestState struct {
	id        string
	ownerSeq  uint64
	slot      int
	gen       uint64 // generation bound at issue
	completed bool   // an applicable completion was applied
	ok        bool
	data      uint64
	fault     *FaultInfo
}

type instState struct {
	inst     Inst
	slot     int
	slotGen  uint64
	status   instStatus
	fault    *FaultInfo
	faultReq string
}

// Device is the synthetic peripheral device register map.
type Device struct {
	mem map[uint64]uint64
}

// Read returns the device register value at addr (zero if absent).
func (d *Device) Read(addr uint64) uint64 { return d.mem[addr] }

// Write sets the device register at addr.
func (d *Device) Write(addr, value uint64) { d.mem[addr] = value }

// Engine is the deterministic committer/replayer. It is not safe for
// concurrent use; drive it from one goroutine in the exact interleaving the
// replay scenario requires.
type Engine struct {
	capacity int
	slots    []*slotState

	// queue holds live instructions in program (submit) order. The head is
	// always the oldest live instruction.
	queue  []*instState
	states map[uint64]*instState
	// requests maps every issued read ID (including tombstones of flushed
	// requests) to its binding/result state.
	requests map[string]*requestState

	device *Device
	regs   map[string]uint64

	result      Result
	lastSeq     uint64
	hasLast     bool
	eventOrder  int
	periphOrder int
	stopped     bool
}

// NewEngine creates an engine with the given configuration.
func NewEngine(cfg Config) *Engine {
	capacity := cfg.QueueCapacity
	if capacity <= 0 {
		capacity = 16
	}
	regs := cfg.InitialRegs
	if regs == nil {
		regs = make(map[string]uint64)
	}
	devMem := cfg.InitialDevice
	if devMem == nil {
		devMem = make(map[uint64]uint64)
	}
	e := &Engine{
		capacity: capacity,
		slots:    make([]*slotState, capacity),
		states:   make(map[uint64]*instState),
		requests: make(map[string]*requestState),
		device:   &Device{mem: devMem},
		regs:     regs,
	}
	for i := range e.slots {
		e.slots[i] = &slotState{}
	}
	e.result = Result{
		Registers: regs,
		Device:    devMem,
	}
	return e
}

// Device exposes the synthetic peripheral device for scenario setup and
// assertions.
func (e *Engine) Device() *Device { return e.device }

// Registers exposes the architectural register file for assertions.
func (e *Engine) Registers() map[string]uint64 { return e.regs }

// Result returns the accumulated replay output. The returned maps are the
// live state maps; slices are replaced on each append but the struct is a
// value snapshot of headers.
func (e *Engine) Result() Result { return e.result }

// Stopped reports whether the engine terminated at the first visible
// exception.
func (e *Engine) Stopped() bool { return e.stopped }

// Binding returns the queue slot and issued generation bound to an
// instruction. Used by replay scripts to craft correctly tagged events and by
// tests to inspect slot reuse.
func (e *Engine) Binding(seq uint64) (slot int, generation uint64, ok bool) {
	st, ok := e.states[seq]
	if !ok {
		return 0, 0, false
	}
	return st.slot, st.slotGen, true
}

// QueueDepth returns the number of live (not yet committed/flushed)
// instructions.
func (e *Engine) QueueDepth() int { return len(e.queue) }

// Submit adds one instruction to the program-order queue and issues all of
// its ordinary memory reads (their completions may arrive later, out of
// order).
func (e *Engine) Submit(in Inst) error {
	if e.stopped {
		return ErrEngineStopped
	}
	if _, exists := e.states[in.Seq]; exists {
		return fmt.Errorf("%w: seq=%d", ErrDuplicateSeq, in.Seq)
	}
	if e.hasLast && in.Seq <= e.lastSeq {
		return fmt.Errorf("%w: seq=%d arrives after seq=%d", ErrSeqOutOfOrder, in.Seq, e.lastSeq)
	}
	if !validOp(in.Op) {
		return fmt.Errorf("%w: %q", ErrUnknownOp, in.Op)
	}

	seen := make(map[string]struct{}, len(in.Reads))
	for _, r := range in.Reads {
		if r.ID == "" {
			return ErrEmptyRequestID
		}
		if _, dup := seen[r.ID]; dup {
			return fmt.Errorf("committer: duplicate read id %q within instruction seq=%d", r.ID, in.Seq)
		}
		seen[r.ID] = struct{}{}
		if _, exists := e.requests[r.ID]; exists {
			return fmt.Errorf("%w: read id=%q already issued", ErrDuplicateRequest, r.ID)
		}
	}
	for _, dep := range in.ReadDeps {
		req, ok := e.requests[dep]
		if !ok {
			return fmt.Errorf("%w: read id=%q (submit the producer instruction first)", ErrUnknownDependency, dep)
		}
		if owner := e.states[req.ownerSeq]; owner != nil && owner.status == statusFlushed {
			return fmt.Errorf("%w: dependency %q belongs to flushed seq=%d", ErrStaleDependency, dep, req.ownerSeq)
		}
	}

	slotIdx := -1
	for i, s := range e.slots {
		if s.occupant == 0 {
			slotIdx = i
			break
		}
	}
	if slotIdx < 0 {
		return fmt.Errorf("%w: capacity=%d, all slots occupied by uncommitted instructions", ErrQueueFull, e.capacity)
	}

	slot := e.slots[slotIdx]
	slot.occupant = in.Seq
	slot.gen++

	st := &instState{
		inst:    in,
		slot:    slotIdx,
		slotGen: slot.gen,
		status:  statusQueued,
	}
	e.states[in.Seq] = st
	e.queue = append(e.queue, st)
	e.lastSeq = in.Seq
	e.hasLast = true
	e.result.Submitted++

	for _, r := range in.Reads {
		e.requests[r.ID] = &requestState{
			id:       r.ID,
			ownerSeq: in.Seq,
			slot:     slotIdx,
			gen:      slot.gen,
		}
	}
	return nil
}

func validOp(op Op) bool {
	switch op {
	case OpALU, OpLoad, OpPeriphRead, OpPeriphWrite, OpBranch:
		return true
	default:
		return false
	}
}

// DeliverCompletion feeds one memory completion event to the engine.
//
// Unknown, duplicate and stale events are recorded in Result.Ignored and
// returned as Delivery{Applied:false}; they never mutate instruction state.
// A malformed event (empty request ID) returns an error.
func (e *Engine) DeliverCompletion(c Completion) (Delivery, error) {
	if c.RequestID == "" {
		return Delivery{}, ErrEmptyRequestID
	}
	e.eventOrder++
	ign := IgnoredEvent{
		Order:      e.eventOrder,
		RequestID:  c.RequestID,
		Generation: c.Generation,
	}

	req, exists := e.requests[c.RequestID]
	if !exists {
		ign.Reason = IgnoreUnknownRequest
		ign.Detail = "no read request with this ID was ever issued"
		e.result.Ignored = append(e.result.Ignored, ign)
		return Delivery{Applied: false, Ignored: &ign}, nil
	}

	slot := e.slots[req.slot]

	// Explicit generation tag must match the slot's CURRENT generation. After
	// a flush frees a slot and a newer instruction reuses it, the current
	// generation has advanced while the old request still carries its issued
	// generation.
	if c.Generation != 0 && c.Generation != slot.gen {
		ign.Reason = IgnoreStaleGeneration
		ign.Detail = fmt.Sprintf(
			"event generation %d does not match slot %d current generation %d (request issued at generation %d, owner seq=%d)",
			c.Generation, req.slot, slot.gen, req.gen, req.ownerSeq)
		e.result.Ignored = append(e.result.Ignored, ign)
		return Delivery{Applied: false, Ignored: &ign}, nil
	}

	owner := e.states[req.ownerSeq]
	if owner == nil || owner.status == statusFlushed ||
		slot.occupant != req.ownerSeq || req.gen != slot.gen {
		ign.Reason = IgnoreStaleFlush
		ign.Detail = fmt.Sprintf(
			"request %q belongs to seq=%d which was flushed or whose slot %d was reused",
			req.id, req.ownerSeq, req.slot)
		e.result.Ignored = append(e.result.Ignored, ign)
		return Delivery{Applied: false, Ignored: &ign}, nil
	}

	if req.completed {
		ign.Reason = IgnoreDuplicate
		ign.Detail = fmt.Sprintf("request %q already received an applicable completion", req.id)
		e.result.Ignored = append(e.result.Ignored, ign)
		return Delivery{Applied: false, Ignored: &ign}, nil
	}

	// Apply the completion exactly once to the bound owner instruction.
	req.completed = true
	req.ok = c.OK
	req.data = c.Data
	if c.Fault != nil {
		f := *c.Fault
		req.fault = &f
	}
	if !c.OK {
		f := c.Fault
		if f == nil {
			f = &FaultInfo{Code: FaultBusError, Message: "completion reported failure without fault details"}
		}
		cp := *f
		if owner.fault == nil {
			owner.fault = &cp
			owner.faultReq = c.RequestID
		}
	}
	return Delivery{Applied: true}, nil
}

// Drain advances the commit process as far as possible: it commits the oldest
// settled instruction, performs its peripheral side effects, handles branch
// redirect flushes, and stops at the first visible exception or at an
// instruction still waiting for completions/dependencies.
func (e *Engine) Drain() DrainReport {
	rep := DrainReport{}
	for !e.stopped && len(e.queue) > 0 {
		head := e.queue[0]
		if !e.settled(head) {
			break
		}
		if head.fault != nil {
			e.handleHeadFault(head, &rep)
			break
		}
		e.commitHead(head, &rep)
	}
	return rep
}

func (e *Engine) settled(st *instState) bool {
	for _, r := range st.inst.Reads {
		req := e.requests[r.ID]
		if req == nil || !req.completed {
			return false
		}
	}
	for _, dep := range st.inst.ReadDeps {
		req := e.requests[dep]
		if req == nil || !req.completed {
			return false
		}
	}
	return true
}

func (e *Engine) countCompletedOwnReads(st *instState) int {
	n := 0
	for _, r := range st.inst.Reads {
		if req := e.requests[r.ID]; req != nil && req.completed {
			n++
		}
	}
	return n
}

func (e *Engine) commitHead(st *instState, rep *DrainReport) CommitEntry {
	in := st.inst
	entry := CommitEntry{
		Seq:            in.Seq,
		Op:             in.Op,
		Outcome:        CommitOK,
		Redirect:       in.BranchTaken,
		Addr:           in.Addr,
		Data:           in.Data,
		TotalReads:     len(in.Reads),
		CompletedReads: e.countCompletedOwnReads(st),
	}

	if in.Op == OpPeriphRead || in.Op == OpPeriphWrite {
		pr := e.executePeriph(in)
		e.result.Peripherals = append(e.result.Peripherals, pr)
		entry.Periph = &pr
		rep.Peripherals = append(rep.Peripherals, pr)
	}

	e.result.CommitSequence = append(e.result.CommitSequence, entry)
	e.result.CommittedCount++
	st.status = statusCommitted

	// The head leaves the queue and its slot becomes free (generation is kept
	// until the next allocation, which bumps it).
	e.queue = e.queue[1:]
	e.releaseSlot(st.slot)
	rep.Committed = append(rep.Committed, in.Seq)

	if in.Op == OpBranch && in.BranchTaken {
		e.flushYounger(in.Seq, FlushBranchRedirect, rep)
	}
	return entry
}

func (e *Engine) executePeriph(in Inst) PeriphRecord {
	e.periphOrder++
	pr := PeriphRecord{
		Order: e.periphOrder,
		Seq:   in.Seq,
		Addr:  in.Addr,
	}
	switch in.Op {
	case OpPeriphRead:
		pr.Kind = PeriphRead
		value := e.device.Read(in.Addr)
		pr.Value = value
		pr.DeviceAfter = value
		for _, name := range in.ClearRegs {
			old := e.regs[name]
			e.regs[name] = 0
			pr.Cleared = append(pr.Cleared, RegisterClear{Name: name, OldValue: old})
			pr.ClearedRegs = append(pr.ClearedRegs, name)
		}
	case OpPeriphWrite:
		pr.Kind = PeriphWrite
		e.device.Write(in.Addr, in.Data)
		pr.Value = in.Data
		pr.DeviceAfter = e.device.Read(in.Addr)
	}
	return pr
}

func (e *Engine) handleHeadFault(st *instState, rep *DrainReport) {
	in := st.inst
	entry := CommitEntry{
		Seq:            in.Seq,
		Op:             in.Op,
		Outcome:        CommitFault,
		Addr:           in.Addr,
		Data:           in.Data,
		TotalReads:     len(in.Reads),
		CompletedReads: e.countCompletedOwnReads(st),
		FaultRequestID: st.faultReq,
		Fault:          st.fault,
	}
	e.result.CommitSequence = append(e.result.CommitSequence, entry)

	ex := VisibleException{
		Seq:         in.Seq,
		Op:          in.Op,
		RequestID:   st.faultReq,
		Fault:       *st.fault,
		CommitIndex: len(e.result.CommitSequence) - 1,
	}
	e.result.FirstException = &ex
	e.stopped = true
	e.result.Stopped = true
	st.status = statusFaulted
	rep.Faulted = &in.Seq

	// The exception redirects execution to the handler: every younger live
	// instruction is abandoned before any of its peripheral accesses run.
	e.queue = e.queue[1:]
	e.releaseSlot(st.slot)
	e.flushYounger(in.Seq, FlushException, rep)
}

func (e *Engine) flushYounger(bySeq uint64, reason FlushReason, rep *DrainReport) {
	for _, younger := range e.queue {
		fe := FlushEntry{
			Seq:        younger.inst.Seq,
			Reason:     reason,
			BySeq:      bySeq,
			Slot:       younger.slot,
			Generation: younger.slotGen,
		}
		if younger.fault != nil {
			cp := *younger.fault
			fe.DiscardedFault = &cp
		}
		younger.status = statusFlushed
		e.result.Flushed = append(e.result.Flushed, fe)
		e.result.FlushedCount++
		rep.Flushed = append(rep.Flushed, fe)
		e.releaseSlot(younger.slot)
	}
	e.queue = nil
}

func (e *Engine) releaseSlot(idx int) {
	if idx >= 0 && idx < len(e.slots) {
		e.slots[idx].occupant = 0
	}
}
