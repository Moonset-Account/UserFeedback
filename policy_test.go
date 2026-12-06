package auditexport_test

import (
	"context"
	"testing"
	"time"

	"auditexport"
)

func nameRule() []auditexport.Rule {
	return []auditexport.Rule{{ID: "r-name", Patterns: []string{"actor.name"}}}
}

func TestWindowBoundariesAreInclusive(t *testing.T) {
	from := time.Date(2026, 12, 7, 0, 0, 0, 0, time.UTC)
	to := from.Add(24 * time.Hour)
	data := map[string]any{
		"actor": map[string]any{"name": "Alice", "badge": "B-1"},
	}

	cases := []struct {
		label   string
		at      time.Time
		allowed bool
	}{
		{"one nanosecond before start", from.Add(-time.Nanosecond), false},
		{"exact start", from, true},
		{"mid window", from.Add(12 * time.Hour), true},
		{"exact end", to, true},
		{"one nanosecond after end", to.Add(time.Nanosecond), false},
	}
	for _, tc := range cases {
		t.Run(tc.label, func(t *testing.T) {
			rc := windowReceipt("rcpt-1", "c1", []string{"r-name"}, nil)
			rc.ValidFrom = from
			rc.ValidTo = to
			req := auditexport.Request{
				CaseID:     "c1",
				EventID:    "e1",
				OccurredAt: tc.at,
				Rules:      nameRule(),
				Receipts:   []auditexport.Receipt{rc},
				Data:       data,
			}

			res := mustExport(t, req)
			if tc.allowed {
				assertJSONEqual(t, res.PublicJSON, `{"actor":{"name":"Alice"}}`)
				if len(res.SourceMap.Mappings) != 1 {
					t.Fatalf("expected 1 mapping, got %d: %+v", len(res.SourceMap.Mappings), res.SourceMap.Mappings)
				}
			} else {
				assertJSONEqual(t, res.PublicJSON, `{}`)
				if len(res.SourceMap.Mappings) != 0 {
					t.Fatalf("expected no mappings outside window, got %+v", res.SourceMap.Mappings)
				}
			}
		})
	}
}

func TestOpenEndedWindowBounds(t *testing.T) {
	data := map[string]any{"v": 42}
	rules := []auditexport.Rule{{ID: "r", Patterns: []string{"v"}}}

	// No bounds at all: any occurrence time is covered.
	req := auditexport.Request{
		CaseID: "c", OccurredAt: time.Date(1999, 1, 1, 0, 0, 0, 0, time.UTC),
		Rules: rules, Receipts: []auditexport.Receipt{{ID: "rc", CaseID: "c", RuleIDs: []string{"r"}}},
		Data: data,
	}
	res := mustExport(t, req)
	assertJSONEqual(t, res.PublicJSON, `{"v":42}`)

	// Only an upper bound: an event after it is denied.
	req.Receipts[0].ValidTo = time.Date(2020, 1, 1, 0, 0, 0, 0, time.UTC)
	req.OccurredAt = time.Date(2021, 1, 1, 0, 0, 0, 0, time.UTC)
	res = mustExport(t, req)
	assertJSONEqual(t, res.PublicJSON, `{}`)
}

func TestCaseAuthorizationCannotCrossCases(t *testing.T) {
	rules := []auditexport.Rule{{ID: "r-name", Patterns: []string{"name"}}}
	receipts := []auditexport.Receipt{
		windowReceipt("rc-A", "case-A", []string{"r-name"}, nil),
		windowReceipt("rc-B", "case-B", nil, []string{"secret"}),
	}
	data := map[string]any{"name": "CASE-A-NAME", "secret": "CASE-A-SECRET"}

	// Exporting case-A must only see rc-A; rc-B (case-B) must not authorize
	// the inline "secret" path here even though the receipt is in the policy.
	resA := mustExport(t, auditexport.Request{
		CaseID: "case-A", OccurredAt: testAt, Rules: rules, Receipts: receipts, Data: data,
	})
	assertJSONEqual(t, resA.PublicJSON, `{"name":"CASE-A-NAME"}`)
	if got := resA.SourceMap.Mappings; len(got) != 1 || got[0].ReceiptID != "rc-A" {
		t.Fatalf("case-A mappings wrong: %+v", got)
	}

	// Same policy, case-B: only the inline secret grant applies; the shared
	// rule's receipt belongs to case-A and is filtered out.
	dataB := map[string]any{"name": "CASE-B-NAME", "secret": "CASE-B-SECRET"}
	resB := mustExport(t, auditexport.Request{
		CaseID: "case-B", OccurredAt: testAt, Rules: rules, Receipts: receipts, Data: dataB,
	})
	assertJSONEqual(t, resB.PublicJSON, `{"secret":"CASE-B-SECRET"}`)
	if got := resB.SourceMap.Mappings; len(got) != 1 || got[0].ReceiptID != "rc-B" || got[0].SourcePath != "secret" {
		t.Fatalf("case-B mappings wrong: %+v", got)
	}
}

func TestRevocationInRequestRemovesGrant(t *testing.T) {
	rules := nameRule()
	receipts := []auditexport.Receipt{windowReceipt("rcpt-1", "c1", []string{"r-name"}, nil)}
	data := map[string]any{"actor": map[string]any{"name": "Alice"}}

	without := mustExport(t, auditexport.Request{
		CaseID: "c1", OccurredAt: testAt, Rules: rules, Receipts: receipts, Data: data,
	})
	assertJSONEqual(t, without.PublicJSON, `{"actor":{"name":"Alice"}}`)

	revoked := mustExport(t, auditexport.Request{
		CaseID: "c1", OccurredAt: testAt, Rules: rules, Receipts: receipts, Data: data,
		Revocations: []auditexport.Revocation{{
			ID: "rev-1", CaseID: "c1", ReceiptID: "rcpt-1", RevokedAt: testAt,
		}},
	})
	assertJSONEqual(t, revoked.PublicJSON, `{}`)
	if len(revoked.SourceMap.Mappings) != 0 {
		t.Fatalf("revoked export must have empty source map, got %+v", revoked.SourceMap.Mappings)
	}
}

func TestRevocationCaseMismatchRejected(t *testing.T) {
	rules := nameRule()
	receipts := []auditexport.Receipt{windowReceipt("rcpt-1", "case-A", []string{"r-name"}, nil)}
	req := auditexport.Request{
		CaseID: "case-A", OccurredAt: testAt, Rules: rules, Receipts: receipts,
		Revocations: []auditexport.Revocation{{ID: "rev-x", CaseID: "case-B", ReceiptID: "rcpt-1"}},
		Data:        map[string]any{},
	}
	_, err := auditexport.Export(context.Background(), req)
	mustWrap(t, err, auditexport.ErrCaseMismatch)
}

func TestPolicyValidationErrors(t *testing.T) {
	ctx := context.Background()

	t.Run("bad pattern", func(t *testing.T) {
		req := auditexport.Request{
			CaseID: "c", OccurredAt: testAt,
			Rules:    []auditexport.Rule{{ID: "r", Patterns: []string{"items["}}},
			Receipts: []auditexport.Receipt{windowReceipt("rc", "c", []string{"r"}, nil)},
			Data:     map[string]any{},
		}
		_, err := auditexport.Export(ctx, req)
		mustWrap(t, err, auditexport.ErrInvalidRule)
	})

	t.Run("unknown rule reference", func(t *testing.T) {
		req := auditexport.Request{
			CaseID: "c", OccurredAt: testAt,
			Receipts: []auditexport.Receipt{windowReceipt("rc", "c", []string{"missing"}, nil)},
			Data:     map[string]any{},
		}
		_, err := auditexport.Export(ctx, req)
		mustWrap(t, err, auditexport.ErrUnknownRule)
	})

	t.Run("reversed window", func(t *testing.T) {
		rc := windowReceipt("rc", "c", nil, []string{"v"})
		rc.ValidFrom = testTo
		rc.ValidTo = testFrom
		req := auditexport.Request{CaseID: "c", OccurredAt: testAt, Receipts: []auditexport.Receipt{rc}, Data: map[string]any{}}
		_, err := auditexport.Export(ctx, req)
		mustWrap(t, err, auditexport.ErrInvalidReceipt)
	})

	t.Run("duplicate receipt", func(t *testing.T) {
		rc := windowReceipt("rc", "c", nil, []string{"v"})
		req := auditexport.Request{CaseID: "c", OccurredAt: testAt, Receipts: []auditexport.Receipt{rc, rc}, Data: map[string]any{}}
		_, err := auditexport.Export(ctx, req)
		mustWrap(t, err, auditexport.ErrDuplicateReceipt)
	})

	t.Run("revocation unknown receipt", func(t *testing.T) {
		req := auditexport.Request{
			CaseID: "c", OccurredAt: testAt,
			Receipts:    []auditexport.Receipt{windowReceipt("rc", "c", nil, []string{"v"})},
			Revocations: []auditexport.Revocation{{ID: "rv", CaseID: "c", ReceiptID: "nope"}},
			Data:        map[string]any{},
		}
		_, err := auditexport.Export(ctx, req)
		mustWrap(t, err, auditexport.ErrUnknownReceipt)
	})

	t.Run("empty case id", func(t *testing.T) {
		_, err := auditexport.Export(ctx, auditexport.Request{Data: map[string]any{}})
		mustWrap(t, err, auditexport.ErrEmptyCaseID)
	})
}

func TestMultipleReceiptsUnionGrants(t *testing.T) {
	rules := []auditexport.Rule{
		{ID: "r-name", Patterns: []string{"name"}},
		{ID: "r-age", Patterns: []string{"age"}},
	}
	receipts := []auditexport.Receipt{
		windowReceipt("rc-1", "c", []string{"r-name"}, nil),
		windowReceipt("rc-2", "c", []string{"r-age"}, nil),
	}
	data := map[string]any{"name": "Ada", "age": 36, "note": "secret"}
	res := mustExport(t, auditexport.Request{
		CaseID: "c", OccurredAt: testAt, Rules: rules, Receipts: receipts, Data: data,
	})
	assertJSONEqual(t, res.PublicJSON, `{"age":36,"name":"Ada"}`)
	receiptsUsed := map[string]bool{}
	for _, mp := range res.SourceMap.Mappings {
		receiptsUsed[mp.ReceiptID] = true
	}
	if !receiptsUsed["rc-1"] || !receiptsUsed["rc-2"] {
		t.Fatalf("expected both receipts to contribute, got %+v", res.SourceMap.Mappings)
	}
}
