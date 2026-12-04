package predlock

// EventKind enumerates the replayable steps understood by the manager.
type EventKind string

const (
	// EventBegin starts a transaction.
	EventBegin EventKind = "begin"
	// EventCommit commits a transaction and releases all of its intentions.
	EventCommit EventKind = "commit"
	// EventAbort aborts a transaction and releases all of its intentions.
	EventAbort EventKind = "abort"
	// EventSavepoint establishes a named savepoint in a transaction.
	EventSavepoint EventKind = "savepoint"
	// EventRollbackToSavepoint withdraws every read/write intention of the
	// transaction registered after the named savepoint.
	EventRollbackToSavepoint EventKind = "rollback-to-savepoint"
	// EventReleaseSavepoint drops a savepoint marker without changing locks.
	EventReleaseSavepoint EventKind = "release-savepoint"
	// EventWithdrawIntention withdraws one of the transaction's own
	// registered requests (a query constraint or a read/write intention),
	// whether it is currently granted or still waiting.
	EventWithdrawIntention EventKind = "withdraw-intention"

	// EventQuery registers a read predicate (a named query, QueryID is the
	// "query number" reported as a blocker).
	EventQuery EventKind = "query"
	// EventInsert requests an insert intention on one concrete candidate key.
	EventInsert EventKind = "insert"
	// EventDelete requests a delete/write intention on one concrete key.
	EventDelete EventKind = "delete"

	// EventPhysicalDeleteKey simulates deleting a boundary/stored key in the
	// physical leaf layout. It changes physical gaps only.
	EventPhysicalDeleteKey EventKind = "physical-delete-key"
	// EventSplitLeaf simulates splitting a leaf page at a threshold.
	EventSplitLeaf EventKind = "split-leaf"
	// EventMergeLeaf simulates merging two adjacent leaf pages.
	EventMergeLeaf EventKind = "merge-leaf"
)

// Event is one immutable, JSON-serializable step in a replay script.
//
// Different event kinds use different fields:
//   - begin/commit/abort: Txn
//   - savepoint/rollback-to-savepoint/release-savepoint: Txn + Name
//   - query: Txn + ID (query number) + Predicate
//   - insert/delete: Txn + ID (intention/operation id) + Key
//   - physical-delete-key: Key
//   - split-leaf: Page + At + NewPage
//   - merge-leaf: PageA + PageB + NewPage
type Event struct {
	Kind EventKind `json:"kind"`

	Txn  string `json:"txn,omitempty"`
	Name string `json:"name,omitempty"`
	// ID is the query id for EventQuery and the intention id for
	// EventInsert/EventDelete. It is unique across all registered requests.
	ID string `json:"id,omitempty"`

	Key       Key       `json:"key,omitempty"`
	Predicate Predicate `json:"predicate"`

	// Physical layout fields.
	Page    PageID `json:"page,omitempty"`
	At      Key    `json:"at,omitempty"`
	NewPage PageID `json:"newPage,omitempty"`
	PageA   PageID `json:"pageA,omitempty"`
	PageB   PageID `json:"pageB,omitempty"`
}

// BeginEvent creates a transaction-begin event.
func BeginEvent(txn string) Event { return Event{Kind: EventBegin, Txn: txn} }

// CommitEvent creates a commit event for txn.
func CommitEvent(txn string) Event { return Event{Kind: EventCommit, Txn: txn} }

// AbortEvent creates an abort event for txn.
func AbortEvent(txn string) Event { return Event{Kind: EventAbort, Txn: txn} }

// SavepointEvent creates a savepoint event named name in txn.
func SavepointEvent(txn, name string) Event {
	return Event{Kind: EventSavepoint, Txn: txn, Name: name}
}

// RollbackToSavepointEvent creates a rollback-to-savepoint event.
func RollbackToSavepointEvent(txn, name string) Event {
	return Event{Kind: EventRollbackToSavepoint, Txn: txn, Name: name}
}

// ReleaseSavepointEvent creates a release-savepoint event.
func ReleaseSavepointEvent(txn, name string) Event {
	return Event{Kind: EventReleaseSavepoint, Txn: txn, Name: name}
}

// WithdrawIntentionEvent creates an event that withdraws the single request
// identified by requestID (a query id or insert/delete intention id) owned by
// txn. The request may be granted or pending.
func WithdrawIntentionEvent(txn, requestID string) Event {
	return Event{Kind: EventWithdrawIntention, Txn: txn, ID: requestID}
}

// QueryEvent registers query queryID owned by txn with predicate pred.
func QueryEvent(txn, queryID string, pred Predicate) Event {
	return Event{Kind: EventQuery, Txn: txn, ID: queryID, Predicate: pred}
}

// InsertEvent requests insert intention opID by txn on candidate key k.
func InsertEvent(txn, opID string, k Key) Event {
	return Event{Kind: EventInsert, Txn: txn, ID: opID, Key: k}
}

// DeleteEvent requests delete intention opID by txn on key k.
func DeleteEvent(txn, opID string, k Key) Event {
	return Event{Kind: EventDelete, Txn: txn, ID: opID, Key: k}
}

// PhysicalDeleteKeyEvent simulates physical deletion of stored key k.
func PhysicalDeleteKeyEvent(k Key) Event {
	return Event{Kind: EventPhysicalDeleteKey, Key: k}
}

// SplitLeafEvent splits page at threshold at: keys < at stay in page,
// keys >= at move to newPage. Both resulting sides must be non-empty.
func SplitLeafEvent(page PageID, at Key, newPage PageID) Event {
	return Event{Kind: EventSplitLeaf, Page: page, At: at, NewPage: newPage}
}

// MergeLeafEvent merges adjacent ordered pages pageA (left) and pageB
// (right) into newPage.
func MergeLeafEvent(pageA, pageB, newPage PageID) Event {
	return Event{Kind: EventMergeLeaf, PageA: pageA, PageB: pageB, NewPage: newPage}
}
