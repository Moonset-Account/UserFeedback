package auditexport_test

import (
	"context"
	"encoding/json"
	"errors"
	"reflect"
	"testing"
	"time"

	"auditexport"
)

// Fixed synthetic time window used across tests (all data is local and
// synthetic; no real accounts or external services are involved).
var (
	testFrom = time.Date(2026, 12, 7, 0, 0, 0, 0, time.UTC)
	testTo   = testFrom.Add(24 * time.Hour)
	testAt   = time.Date(2026, 12, 7, 10, 0, 0, 0, time.UTC)
)

func windowReceipt(id, caseID string, ruleIDs []string, paths []string) auditexport.Receipt {
	return auditexport.Receipt{
		ID:        id,
		CaseID:    caseID,
		RuleIDs:   ruleIDs,
		Paths:     paths,
		ValidFrom: testFrom,
		ValidTo:   testTo,
	}
}

func mustExport(t *testing.T, req auditexport.Request) *auditexport.Result {
	t.Helper()
	res, err := auditexport.Export(context.Background(), req)
	if err != nil {
		t.Fatalf("Export(case=%q) returned unexpected error: %v", req.CaseID, err)
	}
	return res
}

func mustNoErr(t *testing.T, err error) {
	t.Helper()
	if err != nil {
		t.Fatalf("unexpected error: %v", err)
	}
}

func mustWrap(t *testing.T, err error, target error) {
	t.Helper()
	if err == nil {
		t.Fatalf("expected error wrapping %v, got nil", target)
	}
	if !errors.Is(err, target) {
		t.Fatalf("error %v does not wrap %v", err, target)
	}
}

func decodeJSON(t *testing.T, b []byte) any {
	t.Helper()
	var v any
	if err := json.Unmarshal(b, &v); err != nil {
		t.Fatalf("output is not valid JSON: %v\nraw: %s", err, string(b))
	}
	return v
}

// assertJSONEqual compares the semantic JSON value of got against want (the
// want string is parsed), so object key ordering is irrelevant here; raw
// ordering is asserted separately where it matters.
func assertJSONEqual(t *testing.T, got []byte, want string) {
	t.Helper()
	g := decodeJSON(t, got)
	w := decodeJSON(t, []byte(want))
	if !reflect.DeepEqual(g, w) {
		t.Fatalf("JSON mismatch:\n got: %s\nwant: %s", string(got), want)
	}
}

type failWriter struct {
	limit   int
	written int
}

func (w *failWriter) Write(p []byte) (int, error) {
	w.written += len(p)
	if w.written > w.limit {
		return 0, errors.New("synthetic writer failure")
	}
	return len(p), nil
}
