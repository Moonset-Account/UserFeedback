package predlock

import (
	"fmt"
	"sort"
)

// Request kinds used internally and exposed in reports.
const (
	kindQuery  = "query"
	kindInsert = "insert"
	kindDelete = "delete"
)

// Blocker describes one granted intention that currently blocks a waiter.
//
// When the blocker is a registered read predicate, QueryID is the query
// number (Event.ID of the query) that the task asks to be reported.
type Blocker struct {
	RequestID string `json:"requestID"`
	Kind      string `json:"kind"` // "query" | "insert" | "delete"
	TxnID     string `json:"txnID"`
	QueryID   string `json:"queryID,omitempty"`
	Key       *Key   `json:"key,omitempty"`
}

// WaitInfo is the current blocking state of one pending request.
type WaitInfo struct {
	TxnID     string    `json:"txnID"`
	RequestID string    `json:"requestID"`
	Kind      string    `json:"kind"`
	Key       *Key      `json:"key,omitempty"`
	Blockers  []Blocker `json:"blockers"`
}

// BlockingQueryIDs returns the query numbers whose registered predicates
// block this waiter, ordered by query registration sequence.
func (w WaitInfo) BlockingQueryIDs() []string {
	out := make([]string, 0, len(w.Blockers))
	for _, b := range w.Blockers {
		if b.Kind == kindQuery && b.QueryID != "" {
			out = append(out, b.QueryID)
		}
	}
	return out
}

// GrantInfo describes one request that became runnable at a step (either the
// step's own request granted immediately or a queued waiter woken by a
// release).
type GrantInfo struct {
	RequestID string `json:"requestID"`
	TxnID     string `json:"txnID"`
	Kind      string `json:"kind"`
	QueryID   string `json:"queryID,omitempty"`
	Key       *Key   `json:"key,omitempty"`
}

// StepResult is the replay outcome of applying one Event.
type StepResult struct {
	// Step is the 1-based position of the event in the script.
	Step int `json:"step"`
	// Event is the event that produced this result.
	Event Event `json:"event"`

	// Granted lists every request granted at this step, in grant order
	// (the triggering request first when it is granted immediately, then
	// waiters woken by a release).
	Granted []GrantInfo `json:"granted"`
	// Proceeding lists the distinct transaction IDs that can continue after
	// this step, in first-grant order. It answers "which transactions can
	// proceed at this step".
	Proceeding []string `json:"proceeding"`

	// Released lists request ids (queries/write intentions) dropped because
	// of commit/abort/rollback-to-savepoint at this step.
	Released []string `json:"released,omitempty"`
	// Withdrawn lists still-pending requests removed by a savepoint rollback.
	Withdrawn []string `json:"withdrawn,omitempty"`

	// Waiting is the snapshot of all still-pending requests after the step.
	// Each entry carries the exact query numbers (Blockers of kind query)
	// and write locks that cause the wait.
	Waiting []WaitInfo `json:"waiting"`

	// Layout is the physical layout after the step (unchanged for lock steps).
	Layout Layout `json:"layout"`
	// LayoutChange is set only for physical topology events.
	LayoutChange *LayoutChange `json:"layoutChange,omitempty"`
}

// WaitingQueryMap returns, for every waiting transaction, the ordered query
// numbers that block its request. Transactions with no query blocker (only
// write blockers) map to an empty slice.
func (r StepResult) WaitingQueryMap() map[string][]string {
	out := make(map[string][]string, len(r.Waiting))
	for _, w := range r.Waiting {
		out[w.TxnID] = w.BlockingQueryIDs()
	}
	return out
}

type request struct {
	id       string
	txn      string
	kind     string
	seq      int // manager step index at registration
	pred     Predicate
	key      Key
	hasKey   bool
	granted  bool
	alive    bool // false after release/withdrawal; skipped by later cleanup
	blockers []Blocker
}

type txnState struct {
	id         string
	active     bool
	savepoints map[string]int // savepoint name -> event step index
}

// Manager is a deterministic, event-sourced predicate lock manager.
//
// A Manager is not safe for concurrent use; drive a replay from a single
// goroutine. Run independent scripts with ReplayScript or NewManager.
type Manager struct {
	layout        Layout
	initialLayout Layout

	txns       map[string]*txnState
	txnOrder   []string
	reqs       map[string]*request
	reqOrder   []string // all registered request ids in registration order
	granted    map[string]*request
	grantOrder []string   // granted request ids in grant order
	waitQueue  []*request // pending requests in registration order

	log  []Event
	step int
}

// NewManager creates an empty manager with an empty physical layout (one
// unbounded gap).
func NewManager() *Manager { return NewManagerWithLayout(NewLayout()) }

// NewManagerWithLayout creates a manager whose physical layout is initialized
// to l. Logical lock state starts empty. The initial layout is retained so
// Manager.Replay can rebuild an equivalent manager from the event log.
func NewManagerWithLayout(l Layout) *Manager {
	initial := cloneLayout(l)
	return &Manager{
		layout:        cloneLayout(l),
		initialLayout: initial,
		txns:          map[string]*txnState{},
		reqs:          map[string]*request{},
		granted:       map[string]*request{},
	}
}

// Events returns a copy of the recorded event log.
func (m *Manager) Events() []Event { return append([]Event(nil), m.log...) }

// Layout returns a deep copy of the current physical layout.
func (m *Manager) Layout() Layout { return cloneLayout(m.layout) }

// StepCount returns the number of applied events.
func (m *Manager) StepCount() int { return m.step }

// ActiveTransactions returns the ids of transactions that have begun and not
// committed/aborted, in begin order.
func (m *Manager) ActiveTransactions() []string {
	var out []string
	for _, id := range m.txnOrder {
		if m.txns[id].active {
			out = append(out, id)
		}
	}
	return out
}

// GrantedRequests returns snapshots of all currently granted requests in
// grant order.
func (m *Manager) GrantedRequests() []GrantInfo {
	out := make([]GrantInfo, 0, len(m.grantOrder))
	for _, id := range m.grantOrder {
		out = append(out, grantInfoOf(m.granted[id]))
	}
	return out
}

// Waiters returns the current pending requests with their recomputed blockers.
func (m *Manager) Waiters() []WaitInfo {
	m.refreshWaiters()
	return m.waitInfos()
}

// Replay re-runs the manager's recorded event log on a fresh manager (with
// the same initial physical layout) and returns the per-step results.
// Determinism is what makes the manager replayable: the same log always yields
// the same report.
func (m *Manager) Replay() ([]StepResult, error) {
	return ReplayScriptWithLayout(m.Events(), m.initialLayout)
}

// ReplayScript applies events to a fresh Manager with an empty initial layout
// and returns every step result. Processing stops at the first validation
// error; results for the successfully applied prefix are returned together
// with the error.
func ReplayScript(events []Event) ([]StepResult, error) {
	return ReplayScriptWithLayout(events, NewLayout())
}

// ReplayScriptWithLayout is ReplayScript with a caller-supplied initial
// physical layout (needed when the script contains split/merge/delete
// topology events targeting pre-existing pages and keys).
func ReplayScriptWithLayout(events []Event, layout Layout) ([]StepResult, error) {
	m := NewManagerWithLayout(layout)
	results := make([]StepResult, 0, len(events))
	for i, e := range events {
		r, err := m.Apply(e)
		if err != nil {
			return results, fmt.Errorf("step %d (%s): %w", i+1, e.Kind, err)
		}
		results = append(results, r)
	}
	return results, nil
}

// Apply validates and applies one event, returning the step result.
// A validation error leaves the manager state unchanged.
func (m *Manager) Apply(e Event) (StepResult, error) {
	if err := m.validate(e); err != nil {
		return StepResult{}, err
	}

	m.step++
	step := m.step
	m.log = append(m.log, e)

	res := StepResult{
		Step:   step,
		Event:  e,
		Layout: cloneLayout(m.layout),
	}

	switch e.Kind {
	case EventBegin:
		m.txns[e.Txn] = &txnState{id: e.Txn, active: true, savepoints: map[string]int{}}
		m.txnOrder = append(m.txnOrder, e.Txn)
		res.Proceeding = []string{e.Txn}

	case EventCommit, EventAbort:
		t := m.txns[e.Txn]
		released, withdrawn := m.removeRequestsAfter(e.Txn, 0)
		t.active = false
		t.savepoints = map[string]int{}
		res.Released = released
		res.Withdrawn = withdrawn
		m.finishRelease(&res)

	case EventSavepoint:
		m.txns[e.Txn].savepoints[e.Name] = step
		res.Proceeding = []string{e.Txn}

	case EventRollbackToSavepoint:
		cutoff := m.txns[e.Txn].savepoints[e.Name]
		released, withdrawn := m.removeRequestsAfter(e.Txn, cutoff)
		res.Released = released
		res.Withdrawn = withdrawn
		// The savepoint itself stays established (SQL ROLLBACK TO SAVEPOINT
		// semantics), so the same name can be rolled back to again.
		m.finishRelease(&res)

	case EventReleaseSavepoint:
		delete(m.txns[e.Txn].savepoints, e.Name)
		res.Proceeding = []string{e.Txn}

	case EventWithdrawIntention:
		r := m.reqs[e.ID]
		r.alive = false
		if r.granted {
			delete(m.granted, r.id)
			m.removeGrantOrder(r.id)
			res.Released = []string{r.id}
		} else {
			m.removeWaitQueue(r.id)
			res.Withdrawn = []string{r.id}
		}
		m.finishRelease(&res)

	case EventQuery, EventInsert, EventDelete:
		r := m.registerRequest(e, step)
		blockers := m.blockersFor(r)
		if len(blockers) == 0 {
			g := m.grant(r)
			res.Granted = []GrantInfo{g}
			res.Proceeding = []string{r.txn}
			// The new granted intention may add blockers to existing waiters.
			m.refreshWaiters()
		} else {
			r.blockers = blockers
			m.waitQueue = append(m.waitQueue, r)
		}
		res.Waiting = m.waitInfos()

	case EventPhysicalDeleteKey:
		ch, err := m.layout.physicalDelete(e.Key)
		if err != nil {
			return StepResult{}, err // cannot happen after validate
		}
		res.LayoutChange = ch
		res.Layout = cloneLayout(m.layout)
		res.Waiting = m.waitInfos()

	case EventSplitLeaf:
		ch, err := m.layout.split(e.Page, e.At, e.NewPage)
		if err != nil {
			return StepResult{}, err
		}
		res.LayoutChange = ch
		res.Layout = cloneLayout(m.layout)
		res.Waiting = m.waitInfos()

	case EventMergeLeaf:
		ch, err := m.layout.merge(e.PageA, e.PageB, e.NewPage)
		if err != nil {
			return StepResult{}, err
		}
		res.LayoutChange = ch
		res.Layout = cloneLayout(m.layout)
		res.Waiting = m.waitInfos()

	default:
		return StepResult{}, fmt.Errorf("unknown event kind %q", e.Kind)
	}

	return res, nil
}

// finishRelease runs the wakeup round after locks/intentions were removed and
// fills the granted/proceeding/waiting fields of the result.
func (m *Manager) finishRelease(res *StepResult) {
	granted := m.wakeWaiters()
	res.Granted = granted
	res.Proceeding = proceedingTxns(granted)
	res.Waiting = m.waitInfos()
}

func (m *Manager) validate(e Event) error {
	switch e.Kind {
	case EventBegin:
		if e.Txn == "" {
			return fmt.Errorf("begin: txn id is required")
		}
		if _, exists := m.txns[e.Txn]; exists {
			return fmt.Errorf("begin: transaction %q already exists", e.Txn)
		}

	case EventCommit, EventAbort:
		if e.Txn == "" {
			return fmt.Errorf("%s: txn id is required", e.Kind)
		}
		t, ok := m.txns[e.Txn]
		if !ok {
			return fmt.Errorf("%s: transaction %q is unknown (send begin first)", e.Kind, e.Txn)
		}
		if !t.active {
			return fmt.Errorf("%s: transaction %q is already finished", e.Kind, e.Txn)
		}

	case EventSavepoint:
		if err := m.requireActiveTxn(e); err != nil {
			return err
		}
		if e.Name == "" {
			return fmt.Errorf("savepoint: name is required")
		}

	case EventRollbackToSavepoint:
		if err := m.requireActiveTxn(e); err != nil {
			return err
		}
		if e.Name == "" {
			return fmt.Errorf("rollback-to-savepoint: name is required")
		}
		if _, ok := m.txns[e.Txn].savepoints[e.Name]; !ok {
			return fmt.Errorf("rollback-to-savepoint: savepoint %q does not exist in transaction %q", e.Name, e.Txn)
		}

	case EventReleaseSavepoint:
		if err := m.requireActiveTxn(e); err != nil {
			return err
		}
		if e.Name == "" {
			return fmt.Errorf("release-savepoint: name is required")
		}
		if _, ok := m.txns[e.Txn].savepoints[e.Name]; !ok {
			return fmt.Errorf("release-savepoint: savepoint %q does not exist in transaction %q", e.Name, e.Txn)
		}

	case EventWithdrawIntention:
		if err := m.requireActiveTxn(e); err != nil {
			return err
		}
		if e.ID == "" {
			return fmt.Errorf("withdraw-intention: request id is required")
		}
		r, ok := m.reqs[e.ID]
		if !ok {
			return fmt.Errorf("withdraw-intention: request %q is unknown", e.ID)
		}
		if r.txn != e.Txn {
			return fmt.Errorf("withdraw-intention: request %q belongs to transaction %q, not %q", e.ID, r.txn, e.Txn)
		}
		if !r.alive {
			return fmt.Errorf("withdraw-intention: request %q was already released or withdrawn", e.ID)
		}

	case EventQuery:
		if err := m.requireActiveTxn(e); err != nil {
			return err
		}
		if e.ID == "" {
			return fmt.Errorf("query: query id is required")
		}
		if _, exists := m.reqs[e.ID]; exists {
			return fmt.Errorf("query: request id %q already registered", e.ID)
		}

	case EventInsert, EventDelete:
		if err := m.requireActiveTxn(e); err != nil {
			return err
		}
		if e.ID == "" {
			return fmt.Errorf("%s: intention id is required", e.Kind)
		}
		if _, exists := m.reqs[e.ID]; exists {
			return fmt.Errorf("%s: request id %q already registered", e.Kind, e.ID)
		}

	case EventPhysicalDeleteKey:
		found := false
		for _, p := range m.layout.Pages {
			for _, k := range p.Keys {
				if k == e.Key {
					found = true
				}
			}
		}
		if !found {
			return fmt.Errorf("physical-delete-key: key %d not present in layout", int64(e.Key))
		}

	case EventSplitLeaf:
		return m.layout.checkSplit(e.Page, e.At, e.NewPage)

	case EventMergeLeaf:
		return m.layout.checkMerge(e.PageA, e.PageB, e.NewPage)

	default:
		return fmt.Errorf("unknown event kind %q", e.Kind)
	}
	return nil
}

func (m *Manager) requireActiveTxn(e Event) error {
	if e.Txn == "" {
		return fmt.Errorf("%s: txn id is required", e.Kind)
	}
	t, ok := m.txns[e.Txn]
	if !ok {
		return fmt.Errorf("%s: transaction %q is unknown (send begin first)", e.Kind, e.Txn)
	}
	if !t.active {
		return fmt.Errorf("%s: transaction %q is already finished", e.Kind, e.Txn)
	}
	return nil
}

func (m *Manager) registerRequest(e Event, step int) *request {
	r := &request{id: e.ID, txn: e.Txn, seq: step, alive: true}
	switch e.Kind {
	case EventQuery:
		r.kind = kindQuery
		r.pred = e.Predicate
	case EventInsert:
		r.kind = kindInsert
		r.key = e.Key
		r.hasKey = true
	case EventDelete:
		r.kind = kindDelete
		r.key = e.Key
		r.hasKey = true
	}
	m.reqs[r.id] = r
	m.reqOrder = append(m.reqOrder, r.id)
	return r
}

// blockersFor evaluates candidate r against all currently granted intentions
// owned by other transactions. Own intentions are skipped, so a transaction's
// own read/write intentions never block it.
func (m *Manager) blockersFor(r *request) []Blocker {
	var bs []Blocker
	for _, gid := range m.grantOrder {
		g := m.granted[gid]
		if g.txn == r.txn {
			continue
		}
		if !conflicts(r, g) {
			continue
		}
		b := Blocker{RequestID: g.id, TxnID: g.txn, Kind: g.kind}
		if g.kind == kindQuery {
			b.QueryID = g.id
		}
		if g.hasKey {
			k := g.key
			b.Key = &k
		}
		bs = append(bs, b)
	}
	// Deterministic report order: by registration sequence of the blocker.
	sort.SliceStable(bs, func(i, j int) bool {
		return m.reqs[bs[i].RequestID].seq < m.reqs[bs[j].RequestID].seq
	})
	return bs
}

// conflicts reports whether candidate request r is blocked by granted g.
// The call always treats r as the incoming/waiting request and g as the
// currently held intention.
func conflicts(r, g *request) bool {
	switch r.kind {
	case kindQuery:
		// Two read predicates are compatible.
		if g.kind == kindQuery {
			return false
		}
		// An existing uncommitted write on a key covered by the new predicate
		// must be visible/protected: the range read waits.
		return r.pred.Matches(g.key)

	case kindInsert, kindDelete:
		if g.kind == kindQuery {
			// Headline rule: an insert/delete intention is tested against the
			// actual candidate key of every registered logical predicate.
			return g.pred.Matches(r.key)
		}
		// Write-write conflicts are exact-key only. Different candidate keys
		// (even inside the same physical gap) never block each other.
		return g.key == r.key
	}
	return false
}

func (m *Manager) grant(r *request) GrantInfo {
	r.granted = true
	r.blockers = nil
	m.granted[r.id] = r
	m.grantOrder = append(m.grantOrder, r.id)
	return grantInfoOf(r)
}

func grantInfoOf(r *request) GrantInfo {
	g := GrantInfo{RequestID: r.id, TxnID: r.txn, Kind: r.kind}
	if r.kind == kindQuery {
		g.QueryID = r.id
	}
	if r.hasKey {
		k := r.key
		g.Key = &k
	}
	return g
}

// refreshWaiters recomputes blocker snapshots without granting anyone.
// It is used after a new intention is granted, which can only add conflicts.
func (m *Manager) refreshWaiters() {
	for _, r := range m.waitQueue {
		r.blockers = m.blockersFor(r)
	}
}

// wakeWaiters re-evaluates the pending queue in registration order against the
// remaining granted set. Every request with zero remaining blockers is granted
// immediately; grants made during this pass are visible to later waiters, so
// mutual write conflicts resolve in FIFO order.
func (m *Manager) wakeWaiters() []GrantInfo {
	granted := make([]GrantInfo, 0)
	remaining := make([]*request, 0, len(m.waitQueue))
	for _, r := range m.waitQueue {
		bs := m.blockersFor(r)
		if len(bs) == 0 {
			granted = append(granted, m.grant(r))
			continue
		}
		r.blockers = bs
		remaining = append(remaining, r)
	}
	m.waitQueue = remaining
	return granted
}

func (m *Manager) waitInfos() []WaitInfo {
	out := make([]WaitInfo, 0, len(m.waitQueue))
	for _, r := range m.waitQueue {
		bs := r.blockers
		if bs == nil {
			bs = m.blockersFor(r)
			r.blockers = bs
		}
		cp := make([]Blocker, len(bs))
		copy(cp, bs)
		out = append(out, WaitInfo{
			TxnID:     r.txn,
			RequestID: r.id,
			Kind:      r.kind,
			Key:       keyPtr(r),
			Blockers:  cp,
		})
	}
	return out
}

func keyPtr(r *request) *Key {
	if !r.hasKey {
		return nil
	}
	k := r.key
	return &k
}

// removeRequestsAfter drops requests of txn with registration step > cutoff.
// Granted requests are removed from the granted set (and report as released);
// pending requests are removed from the wait queue (and report as withdrawn).
// cutoff == 0 removes every request of the transaction.
func (m *Manager) removeRequestsAfter(txn string, cutoff int) (released []string, withdrawn []string) {
	for _, id := range m.reqOrder {
		r := m.reqs[id]
		if r.txn != txn || r.seq <= cutoff || !r.alive {
			continue
		}
		r.alive = false
		if r.granted {
			delete(m.granted, id)
			m.removeGrantOrder(id)
			released = append(released, id)
		} else {
			m.removeWaitQueue(id)
			withdrawn = append(withdrawn, id)
		}
	}
	return released, withdrawn
}

func (m *Manager) removeGrantOrder(id string) {
	out := m.grantOrder[:0]
	for _, gid := range m.grantOrder {
		if gid != id {
			out = append(out, gid)
		}
	}
	m.grantOrder = out
}

func (m *Manager) removeWaitQueue(id string) {
	out := m.waitQueue[:0]
	for _, r := range m.waitQueue {
		if r.id != id {
			out = append(out, r)
		}
	}
	m.waitQueue = out
}

func proceedingTxns(granted []GrantInfo) []string {
	seen := map[string]bool{}
	out := make([]string, 0, len(granted))
	for _, g := range granted {
		if !seen[g.TxnID] {
			seen[g.TxnID] = true
			out = append(out, g.TxnID)
		}
	}
	return out
}
