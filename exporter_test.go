package auditexport_test

import (
	"context"
	"errors"
	"fmt"
	"reflect"
	"strings"
	"sync"
	"testing"
	"time"

	"auditexport"
)

// buildLifecycleExporter wires the full synthetic scenario from the spec:
// two cases, shared rule catalog, case-scoped ranged receipts, and a nested
// audit event whose array uses original indices that must be renumbered.
func buildLifecycleExporter(t *testing.T) *auditexport.Exporter {
	t.Helper()
	e := auditexport.NewExporter()
	mustNoErr(t, e.AddRules(
		auditexport.Rule{ID: "actor-name", Patterns: []string{"actor.name"}},
		auditexport.Rule{ID: "item-1-secret", Patterns: []string{"items[1].secret"}},
		auditexport.Rule{ID: "item-2-title", Patterns: []string{"items[2].title"}},
	))
	mustNoErr(t, e.AddReceipt(windowReceipt("rcpt-alpha", "case-alpha",
		[]string{"actor-name", "item-1-secret", "item-2-title"}, nil)))
	mustNoErr(t, e.AddReceipt(windowReceipt("rcpt-beta", "case-beta",
		[]string{"actor-name"}, nil)))

	alphaEvent := auditexport.Event{
		ID:         "evt-alpha-1",
		OccurredAt: testAt,
		Data: map[string]any{
			"eventId": "evt-alpha-1",
			"actor": map[string]any{
				"name":  "张三",
				"badge": "B-7",
				"phone": "13800000000",
			},
			"action": "export",
			"items": []any{
				map[string]any{"id": "i0", "title": "公开报告", "secret": "S0"},
				map[string]any{"id": "i1", "title": "机密台账", "secret": "S1"},
				map[string]any{"id": "i2", "title": "证据附件", "secret": "S2"},
			},
			"meta": map[string]any{"trace": "tr-1", "internal": "do-not-export"},
		},
	}
	betaEvent := auditexport.Event{
		ID:         "evt-beta-1",
		OccurredAt: testAt,
		Data: map[string]any{
			"actor": map[string]any{"name": "李四", "badge": "B-9"},
			"items": []any{
				map[string]any{"id": "b0", "secret": "B-SECRET"},
			},
		},
	}
	mustNoErr(t, e.Ingest("case-alpha", alphaEvent))
	mustNoErr(t, e.Ingest("case-beta", betaEvent))
	return e
}

func TestExporterExportCaseProjectsAndMaps(t *testing.T) {
	e := buildLifecycleExporter(t)
	bundle, err := e.ExportCase(context.Background(), "case-alpha")
	mustNoErr(t, err)

	ev, ok := bundle.Event("evt-alpha-1")
	if !ok {
		t.Fatalf("evt-alpha-1 missing from bundle: %+v", bundle.Exports)
	}
	assertJSONEqual(t, ev.PublicJSON,
		`{"actor":{"name":"张三"},"items":[{"secret":"S1"},{"title":"证据附件"}]}`)

	wantMaps := []auditexport.FieldMapping{
		{PublicPath: "actor.name", SourcePath: "actor.name", RuleID: "actor-name", ReceiptID: "rcpt-alpha"},
		{PublicPath: "items[0].secret", SourcePath: "items[1].secret", RuleID: "item-1-secret", ReceiptID: "rcpt-alpha"},
		{PublicPath: "items[1].title", SourcePath: "items[2].title", RuleID: "item-2-title", ReceiptID: "rcpt-alpha"},
	}
	if !reflect.DeepEqual(ev.SourceMap.Mappings, wantMaps) {
		t.Fatalf("source map mismatch:\n got %+v\nwant %+v", ev.SourceMap.Mappings, wantMaps)
	}

	// The public payload must not contain the original indices/length signals or
	// any sealed value.
	raw := string(ev.PublicJSON)
	for _, leaked := range []string{"S0", "S2", "B-7", "13800000000", "do-not-export", "公开报告", "机密台账", "i0", "i1", "i2"} {
		if strings.Contains(raw, leaked) {
			t.Errorf("public payload leaks sealed value %q: %s", leaked, raw)
		}
	}
}

func TestExporterRevocationReexportsCaseAndIsolatesOtherCases(t *testing.T) {
	e := buildLifecycleExporter(t)
	ctx := context.Background()

	alphaBefore, err := e.ExportCase(ctx, "case-alpha")
	mustNoErr(t, err)
	alphaEv, _ := alphaBefore.Event("evt-alpha-1")
	if got := alphaEv.SourceMap.MappingsForReceipt("rcpt-alpha"); len(got) != 3 {
		t.Fatalf("before revocation: expected 3 rcpt-alpha mappings, got %+v", got)
	}

	betaBefore, err := e.ExportCase(ctx, "case-beta")
	mustNoErr(t, err)
	betaEv, _ := betaBefore.Event("evt-beta-1")
	assertJSONEqual(t, betaEv.PublicJSON, `{"actor":{"name":"李四"}}`)

	// A revocation that claims case-beta but targets case-alpha's receipt is
	// rejected and must not change any state.
	cross := auditexport.Revocation{ID: "rev-cross", CaseID: "case-beta", ReceiptID: "rcpt-alpha"}
	if err := e.Revoke(cross); !errors.Is(err, auditexport.ErrCaseMismatch) {
		t.Fatalf("cross-case revocation error = %v, want ErrCaseMismatch", err)
	}
	if err := e.Revoke(auditexport.Revocation{ID: "rev-unknown", CaseID: "case-alpha", ReceiptID: "rcpt-missing"}); err == nil {
		t.Fatal("expected error revoking unknown receipt")
	}
	if err := e.Revoke(auditexport.Revocation{ID: "", CaseID: "case-alpha", ReceiptID: "rcpt-alpha"}); err == nil {
		t.Fatal("expected error for empty revocation id")
	}

	// Failed revocations must leave the alpha export untouched.
	alphaStill, err := e.ExportCase(ctx, "case-alpha")
	mustNoErr(t, err)
	alphaStillEv, _ := alphaStill.Event("evt-alpha-1")
	assertJSONEqual(t, alphaStillEv.PublicJSON,
		`{"actor":{"name":"张三"},"items":[{"secret":"S1"},{"title":"证据附件"}]}`)

	// One valid revocation receipt re-exports the whole alpha case.
	rev := auditexport.Revocation{
		ID:        "rev-alpha-1",
		CaseID:    "case-alpha",
		ReceiptID: "rcpt-alpha",
		RevokedAt: time.Date(2026, 12, 7, 12, 0, 0, 0, time.UTC),
	}
	after, err := e.RevokeAndReexport(ctx, rev)
	mustNoErr(t, err)
	afterEv, ok := after.Event("evt-alpha-1")
	if !ok {
		t.Fatal("re-exported bundle missing evt-alpha-1")
	}
	assertJSONEqual(t, afterEv.PublicJSON, `{}`)
	if len(afterEv.SourceMap.Mappings) != 0 {
		t.Fatalf("re-export source map should be empty, got %+v", afterEv.SourceMap.Mappings)
	}

	// Revocation persists: a plain re-export stays empty.
	again, err := e.ExportCase(ctx, "case-alpha")
	mustNoErr(t, err)
	againEv, _ := again.Event("evt-alpha-1")
	assertJSONEqual(t, againEv.PublicJSON, `{}`)

	// Case-beta authorization must not be affected by alpha's revocation.
	betaAfter, err := e.ExportCase(ctx, "case-beta")
	mustNoErr(t, err)
	betaAfterEv, _ := betaAfter.Event("evt-beta-1")
	assertJSONEqual(t, betaAfterEv.PublicJSON, `{"actor":{"name":"李四"}}`)
	if maps := betaAfterEv.SourceMap.MappingsForReceipt("rcpt-beta"); len(maps) != 1 {
		t.Fatalf("beta receipt mappings should survive, got %+v", betaAfterEv.SourceMap.Mappings)
	}

	// Case ids are discoverable for ops tooling.
	if ids := e.CaseIDs(); !reflect.DeepEqual(ids, []string{"case-alpha", "case-beta"}) {
		t.Fatalf("CaseIDs = %v", ids)
	}
}

func TestExporterPerEventTimeWindowInterleaving(t *testing.T) {
	e := auditexport.NewExporter()
	mustNoErr(t, e.AddRules(auditexport.Rule{ID: "v", Patterns: []string{"v"}}))
	window := auditexport.Receipt{
		ID: "rc", CaseID: "c", RuleIDs: []string{"v"},
		ValidFrom: time.Date(2026, 12, 7, 9, 0, 0, 0, time.UTC),
		ValidTo:   time.Date(2026, 12, 7, 11, 0, 0, 0, time.UTC),
	}
	mustNoErr(t, e.AddReceipt(window))
	mustNoErr(t, e.Ingest("c",
		auditexport.Event{ID: "in", OccurredAt: time.Date(2026, 12, 7, 10, 0, 0, 0, time.UTC), Data: map[string]any{"v": "visible"}},
		auditexport.Event{ID: "before", OccurredAt: time.Date(2026, 12, 7, 8, 0, 0, 0, time.UTC), Data: map[string]any{"v": "before-window"}},
		auditexport.Event{ID: "after", OccurredAt: time.Date(2026, 12, 7, 12, 0, 0, 0, time.UTC), Data: map[string]any{"v": "after-window"}},
	))

	bundle, err := e.ExportCase(context.Background(), "c")
	mustNoErr(t, err)
	if len(bundle.Exports) != 3 {
		t.Fatalf("expected 3 ordered exports, got %d", len(bundle.Exports))
	}
	want := []string{`{"v":"visible"}`, `{}`, `{}`}
	for i, w := range want {
		assertJSONEqual(t, bundle.Exports[i].PublicJSON, w)
	}
}

func TestExporterValidationAndUnknownCase(t *testing.T) {
	e := auditexport.NewExporter()
	if err := e.AddRules(auditexport.Rule{ID: "r", Patterns: []string{"a"}}); err != nil {
		t.Fatal(err)
	}
	mustWrap(t, e.AddRules(auditexport.Rule{ID: "r", Patterns: []string{"b"}}), auditexport.ErrDuplicateRule)
	mustWrap(t, e.AddRules(auditexport.Rule{ID: "bad", Patterns: []string{"items["}}), auditexport.ErrInvalidRule)

	badWindow := windowReceipt("rc-bad", "c", nil, []string{"v"})
	badWindow.ValidFrom = testTo
	badWindow.ValidTo = testFrom
	mustWrap(t, e.AddReceipt(badWindow), auditexport.ErrInvalidReceipt)
	// Rule references are resolved at export time (rules may be registered
	// after receipts), so an unknown rule surfaces from ExportCase.
	mustNoErr(t, e.AddReceipt(windowReceipt("rc", "c", []string{"missing-rule"}, nil)))

	mustWrap(t, e.Ingest(""), auditexport.ErrEmptyCaseID)
	if err := e.Ingest("c", auditexport.Event{ID: "", Data: map[string]any{}}); err == nil {
		t.Fatal("expected error for event with empty id")
	}
	if err := e.Ingest("c", auditexport.Event{ID: "dup", Data: map[string]any{}}); err != nil {
		t.Fatal(err)
	}
	if err := e.Ingest("c", auditexport.Event{ID: "dup", Data: map[string]any{}}); err == nil {
		t.Fatal("expected duplicate event id rejection")
	}
	_, err := e.ExportCase(context.Background(), "c")
	mustWrap(t, err, auditexport.ErrUnknownRule)
}

func TestExporterUnknownCase(t *testing.T) {
	e := auditexport.NewExporter()
	_, err := e.ExportCase(context.Background(), "ghost")
	mustWrap(t, err, auditexport.ErrUnknownCase)
}

func TestExporterConcurrentExports(t *testing.T) {
	e := auditexport.NewExporter()
	mustNoErr(t, e.AddRules(auditexport.Rule{ID: "r", Patterns: []string{"v"}}))
	mustNoErr(t, e.AddReceipt(windowReceipt("rc", "c", []string{"r"}, nil)))
	for i := 0; i < 5; i++ {
		mustNoErr(t, e.Ingest("c", auditexport.Event{
			ID:         fmt.Sprintf("e%d", i),
			OccurredAt: testAt,
			Data:       map[string]any{"v": fmt.Sprintf("v%d", i)},
		}))
	}

	var wg sync.WaitGroup
	errCh := make(chan error, 32)
	for g := 0; g < 20; g++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			bundle, err := e.ExportCase(context.Background(), "c")
			if err != nil {
				errCh <- err
				return
			}
			if len(bundle.Exports) != 5 {
				errCh <- fmt.Errorf("expected 5 exports, got %d", len(bundle.Exports))
				return
			}
			for i, ev := range bundle.Exports {
				want := fmt.Sprintf(`{"v":"v%d"}`, i)
				if string(ev.PublicJSON) != want {
					errCh <- fmt.Errorf("event %d raw = %s, want %s", i, ev.PublicJSON, want)
					return
				}
			}
		}()
	}
	wg.Wait()
	close(errCh)
	for err := range errCh {
		t.Error(err)
	}
}
