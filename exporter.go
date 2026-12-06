package auditexport

import (
	"bytes"
	"context"
	"fmt"
	"io"
	"sort"
	"sync"
	"time"
)

// Event is one audited occurrence belonging to a case. OccurredAt is the
// event occurrence moment used for the receipt time-window decision.
type Event struct {
	ID         string
	OccurredAt time.Time
	Data       any
}

// EventExport is the public projection of one event together with its internal
// source map.
type EventExport struct {
	EventID    string
	OccurredAt time.Time
	PublicJSON []byte
	SourceMap  *SourceMap
}

// WritePublic streams the event's compact public JSON to w.
func (e *EventExport) WritePublic(w io.Writer) error {
	if e == nil {
		return ErrNilWriter
	}
	_, err := w.Write(e.PublicJSON)
	return err
}

// CaseBundle is the ordered export of all ingested events of one case.
type CaseBundle struct {
	CaseID  string
	Exports []EventExport
}

// Event returns the export for an event id.
func (b *CaseBundle) Event(eventID string) (*EventExport, bool) {
	if b == nil {
		return nil, false
	}
	for i := range b.Exports {
		if b.Exports[i].EventID == eventID {
			return &b.Exports[i], true
		}
	}
	return nil, false
}

// Exporter is an optional in-memory, concurrency-safe case export orchestrator.
// It keeps the synthetic source events, the rule catalog, the case-scoped
// receipts and the revocations, and can re-export a whole case after a
// revocation. The stateless Export function covers one-shot use; Exporter is
// the reference implementation of the "revoke one receipt, re-export the case"
// workflow.
type Exporter struct {
	mu sync.RWMutex

	rules         []Rule
	ruleIDs       map[string]struct{}
	receipts      []Receipt
	receiptIDs    map[string]struct{}
	revocations   map[string]Revocation
	revocationIDs map[string]struct{}
	events        map[string][]Event
	eventIDs      map[string]map[string]struct{}
}

// NewExporter creates an empty Exporter.
func NewExporter() *Exporter {
	return &Exporter{
		ruleIDs:       make(map[string]struct{}),
		receiptIDs:    make(map[string]struct{}),
		revocations:   make(map[string]Revocation),
		revocationIDs: make(map[string]struct{}),
		events:        make(map[string][]Event),
		eventIDs:      make(map[string]map[string]struct{}),
	}
}

// AddRules registers field-path rules. Duplicate ids and malformed patterns
// are rejected.
func (e *Exporter) AddRules(rules ...Rule) error {
	e.mu.Lock()
	defer e.mu.Unlock()
	for _, r := range rules {
		if err := ValidateRule(r); err != nil {
			return err
		}
		if _, exists := e.ruleIDs[r.ID]; exists {
			return fmt.Errorf("%w: %q", ErrDuplicateRule, r.ID)
		}
		e.ruleIDs[r.ID] = struct{}{}
		e.rules = append(e.rules, r)
	}
	return nil
}

// AddReceipt registers a ranged unsealing receipt. Rule references are
// resolved when the case is exported, so rules may be registered afterwards as
// long as they exist by export time.
func (e *Exporter) AddReceipt(rc Receipt) error {
	if _, err := prepareReceipt(rc); err != nil {
		return err
	}
	e.mu.Lock()
	defer e.mu.Unlock()
	if _, exists := e.receiptIDs[rc.ID]; exists {
		return fmt.Errorf("%w: %q", ErrDuplicateReceipt, rc.ID)
	}
	e.receiptIDs[rc.ID] = struct{}{}
	e.receipts = append(e.receipts, rc)
	return nil
}

// Ingest stores synthetic source events for a case in ingestion order. Event
// ids must be non-empty and unique within the case.
func (e *Exporter) Ingest(caseID string, events ...Event) error {
	if caseID == "" {
		return ErrEmptyCaseID
	}
	e.mu.Lock()
	defer e.mu.Unlock()
	if e.eventIDs[caseID] == nil {
		e.eventIDs[caseID] = make(map[string]struct{})
	}
	for _, ev := range events {
		if ev.ID == "" {
			return fmt.Errorf("auditexport: event in case %q has empty id", caseID)
		}
		if _, dup := e.eventIDs[caseID][ev.ID]; dup {
			return fmt.Errorf("auditexport: duplicate event id %q in case %q", ev.ID, caseID)
		}
		e.eventIDs[caseID][ev.ID] = struct{}{}
		e.events[caseID] = append(e.events[caseID], ev)
	}
	return nil
}

// Revoke records one revocation receipt. The revocation must reference an
// existing receipt and name the same case; otherwise no state changes.
func (e *Exporter) Revoke(rev Revocation) error {
	if rev.ID == "" {
		return fmt.Errorf("%w: revocation id is empty", ErrInvalidRevocation)
	}
	if rev.CaseID == "" || rev.ReceiptID == "" {
		return fmt.Errorf("%w: revocation %q must set CaseID and ReceiptID", ErrInvalidRevocation, rev.ID)
	}

	e.mu.Lock()
	defer e.mu.Unlock()

	if _, dup := e.revocationIDs[rev.ID]; dup {
		return fmt.Errorf("%w: %q", ErrDuplicateRevocation, rev.ID)
	}
	rc, ok := e.receiptByIDLocked(rev.ReceiptID)
	if !ok {
		return fmt.Errorf("%w: revocation %q targets %q", ErrUnknownReceipt, rev.ID, rev.ReceiptID)
	}
	if rc.CaseID != rev.CaseID {
		return fmt.Errorf("%w: revocation %q names case %q but receipt %q belongs to case %q",
			ErrCaseMismatch, rev.ID, rev.CaseID, rev.ReceiptID, rc.CaseID)
	}

	e.revocationIDs[rev.ID] = struct{}{}
	e.revocations[rev.ReceiptID] = rev
	return nil
}

// RevokeAndReexport applies one revocation receipt and immediately re-exports
// the named case. It is the library's primary "one revocation, re-export the
// case" entry point. A validation failure leaves all state unchanged.
func (e *Exporter) RevokeAndReexport(ctx context.Context, rev Revocation) (*CaseBundle, error) {
	if err := e.Revoke(rev); err != nil {
		return nil, err
	}
	return e.ExportCase(ctx, rev.CaseID)
}

// CaseIDs returns the sorted ids of cases that have ingested events.
func (e *Exporter) CaseIDs() []string {
	e.mu.RLock()
	defer e.mu.RUnlock()
	ids := make([]string, 0, len(e.events))
	for id := range e.events {
		ids = append(ids, id)
	}
	sort.Strings(ids)
	return ids
}

// ExportCase projects every ingested event of caseID with the current rule,
// receipt and revocation state. Each event is evaluated with its own
// OccurredAt against the receipt windows.
func (e *Exporter) ExportCase(ctx context.Context, caseID string) (*CaseBundle, error) {
	if caseID == "" {
		return nil, ErrEmptyCaseID
	}
	if ctx == nil {
		ctx = context.Background()
	}

	e.mu.RLock()
	rules := append([]Rule(nil), e.rules...)
	receipts := append([]Receipt(nil), e.receipts...)
	revocations := make([]Revocation, 0, len(e.revocations))
	for _, rv := range e.revocations {
		revocations = append(revocations, rv)
	}
	events := append([]Event(nil), e.events[caseID]...)
	_, known := e.events[caseID]
	e.mu.RUnlock()

	if !known {
		return nil, fmt.Errorf("%w: %q", ErrUnknownCase, caseID)
	}

	policy, err := NewPolicy(rules, receipts, revocations)
	if err != nil {
		return nil, err
	}

	bundle := &CaseBundle{CaseID: caseID, Exports: make([]EventExport, 0, len(events))}
	for _, ev := range events {
		var buf bytes.Buffer
		sm, err := Project(ctx, &buf, ProjectInput{
			CaseID:  caseID,
			EventID: ev.ID,
			Data:    ev.Data,
			At:      ev.OccurredAt,
			Policy:  policy,
		})
		if err != nil {
			return nil, fmt.Errorf("export case %q event %q: %w", caseID, ev.ID, err)
		}
		bundle.Exports = append(bundle.Exports, EventExport{
			EventID:    ev.ID,
			OccurredAt: ev.OccurredAt,
			PublicJSON: buf.Bytes(),
			SourceMap:  sm,
		})
	}
	return bundle, nil
}

// receiptByIDLocked must be called with e.mu held (read or write).
func (e *Exporter) receiptByIDLocked(id string) (Receipt, bool) {
	for _, rc := range e.receipts {
		if rc.ID == id {
			return rc, true
		}
	}
	return Receipt{}, false
}
