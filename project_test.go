package auditexport_test

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"reflect"
	"strings"
	"testing"

	"auditexport"
)

func TestParentSealedDescendantIndividuallyUnsealed(t *testing.T) {
	data := map[string]any{
		"case": map[string]any{
			"user":   map[string]any{"name": "张三", "phone": "13800000000", "age": 40},
			"status": "open",
		},
		"meta": map[string]any{"trace": "tr-1"},
	}
	req := auditexport.Request{
		CaseID: "c", EventID: "e", OccurredAt: testAt,
		Rules:    []auditexport.Rule{{ID: "r-name", Patterns: []string{"case.user.name"}}},
		Receipts: []auditexport.Receipt{windowReceipt("rc", "c", []string{"r-name"}, nil)},
		Data:     data,
	}
	res := mustExport(t, req)

	// Only the containers on the path to the allowed leaf are rebuilt; the
	// sealed siblings phone/age/status/meta are absent.
	assertJSONEqual(t, res.PublicJSON, `{"case":{"user":{"name":"张三"}}}`)

	wantMaps := []auditexport.FieldMapping{{
		PublicPath: "case.user.name",
		SourcePath: "case.user.name",
		RuleID:     "r-name",
		ReceiptID:  "rc",
	}}
	if !reflect.DeepEqual(res.SourceMap.Mappings, wantMaps) {
		t.Fatalf("source map mismatch:\n got %+v\nwant %+v", res.SourceMap.Mappings, wantMaps)
	}
	if src, ok := res.SourceMap.SourceOf("case.user.name"); !ok || src != "case.user.name" {
		t.Fatalf("SourceOf lookup failed: %q,%v", src, ok)
	}
}

func TestArraySurvivorRenumberedAndOriginalIndexInSourceMap(t *testing.T) {
	data := map[string]any{"items": []any{
		map[string]any{"label": "L0"},
		map[string]any{"label": "L1"},
		map[string]any{"label": "L2"},
	}}
	req := auditexport.Request{
		CaseID: "c", OccurredAt: testAt,
		Rules:    []auditexport.Rule{{ID: "r", Patterns: []string{"items[2].label"}}},
		Receipts: []auditexport.Receipt{windowReceipt("rc", "c", []string{"r"}, nil)},
		Data:     data,
	}
	res := mustExport(t, req)

	assertJSONEqual(t, res.PublicJSON, `{"items":[{"label":"L2"}]}`)
	if strings.Contains(string(res.PublicJSON), "null") {
		t.Fatalf("dropped element left a null placeholder: %s", res.PublicJSON)
	}
	arr := decodeJSON(t, res.PublicJSON).(map[string]any)["items"].([]any)
	if len(arr) != 1 {
		t.Fatalf("public array length = %d, want 1 (compacted, no holes)", len(arr))
	}
	wantMaps := []auditexport.FieldMapping{{
		PublicPath: "items[0].label",
		SourcePath: "items[2].label",
		RuleID:     "r",
		ReceiptID:  "rc",
	}}
	if !reflect.DeepEqual(res.SourceMap.Mappings, wantMaps) {
		t.Fatalf("source map mismatch:\n got %+v\nwant %+v", res.SourceMap.Mappings, wantMaps)
	}
}

// TestRenumberedIndexNeverParticipatesInAuthorization is the core invariant
// from the spec: the rule is written against the ORIGINAL index 1, but the
// survivor is emitted at public index 0. A second authorization pass over
// renumbered public paths (matching items[1].label against items[0].label)
// would wrongly strip the field; the library must not do that.
func TestRenumberedIndexNeverParticipatesInAuthorization(t *testing.T) {
	data := map[string]any{"items": []any{
		map[string]any{"label": "L0"},
		map[string]any{"label": "L1"},
		map[string]any{"label": "L2"},
	}}
	req := auditexport.Request{
		CaseID: "c", OccurredAt: testAt,
		Rules:    []auditexport.Rule{{ID: "r-original-index", Patterns: []string{"items[1].label"}}},
		Receipts: []auditexport.Receipt{windowReceipt("rc", "c", []string{"r-original-index"}, nil)},
		Data:     data,
	}
	res := mustExport(t, req)

	assertJSONEqual(t, res.PublicJSON, `{"items":[{"label":"L1"}]}`)
	if len(res.SourceMap.Mappings) != 1 {
		t.Fatalf("expected exactly one mapping, got %+v", res.SourceMap.Mappings)
	}
	mp := res.SourceMap.Mappings[0]
	if mp.PublicPath != "items[0].label" || mp.SourcePath != "items[1].label" {
		t.Fatalf("renumbering/provenance wrong: %+v", mp)
	}
}

func TestMixedArrayScatteringPreservesOrderAndRenumbers(t *testing.T) {
	data := map[string]any{"items": []any{
		map[string]any{"name": "n0", "secret": "s0"},
		map[string]any{"name": "n1", "secret": "s1"},
		map[string]any{"name": "n2", "secret": "s2"},
		map[string]any{"name": "n3", "secret": "s3"},
	}}
	req := auditexport.Request{
		CaseID: "c", OccurredAt: testAt,
		Rules: []auditexport.Rule{{ID: "allow", Patterns: []string{
			"items[1].name",
			"items[3].secret",
		}}},
		Receipts: []auditexport.Receipt{windowReceipt("rc", "c", []string{"allow"}, nil)},
		Data:     data,
	}
	res := mustExport(t, req)

	// Original element 1 survives first (its name), original element 3 second
	// (its secret); both are renumbered to public indices 0 and 1.
	assertJSONEqual(t, res.PublicJSON, `{"items":[{"name":"n1"},{"secret":"s3"}]}`)
	wantMaps := []auditexport.FieldMapping{
		{PublicPath: "items[0].name", SourcePath: "items[1].name", RuleID: "allow", ReceiptID: "rc"},
		{PublicPath: "items[1].secret", SourcePath: "items[3].secret", RuleID: "allow", ReceiptID: "rc"},
	}
	if !reflect.DeepEqual(res.SourceMap.Mappings, wantMaps) {
		t.Fatalf("mapping order/content mismatch:\n got %+v\nwant %+v", res.SourceMap.Mappings, wantMaps)
	}

	publicItems := decodeJSON(t, res.PublicJSON).(map[string]any)["items"].([]any)
	if len(publicItems) != 2 {
		t.Fatalf("public length = %d, want 2", len(publicItems))
	}
}

func TestWildcardPatternsMatchOriginalShape(t *testing.T) {
	data := map[string]any{
		"items": []any{
			map[string]any{"name": "a", "secret": "x"},
			map[string]any{"name": "b", "secret": "y"},
		},
		"profile": map[string]any{"city": "BJ", "age": 3, "note": "ok"},
	}
	req := auditexport.Request{
		CaseID: "c", OccurredAt: testAt,
		Rules: []auditexport.Rule{
			{ID: "names", Patterns: []string{"items[*].name"}},
			{ID: "profile-fields", Patterns: []string{"profile.*"}},
		},
		Receipts: []auditexport.Receipt{windowReceipt("rc", "c", []string{"names", "profile-fields"}, nil)},
		Data:     data,
	}
	res := mustExport(t, req)
	assertJSONEqual(t, res.PublicJSON,
		`{"items":[{"name":"a"},{"name":"b"}],"profile":{"age":3,"city":"BJ","note":"ok"}}`)
	if len(res.SourceMap.Mappings) != 5 {
		t.Fatalf("expected 5 leaf mappings, got %d: %+v", len(res.SourceMap.Mappings), res.SourceMap.Mappings)
	}
	sources := map[string]bool{}
	for _, mp := range res.SourceMap.Mappings {
		sources[mp.SourcePath] = true
	}
	for _, want := range []string{
		"items[0].name", "items[1].name",
		"profile.age", "profile.city", "profile.note",
	} {
		if !sources[want] {
			t.Errorf("source map missing %s; got %+v", want, res.SourceMap.Mappings)
		}
	}
}

func TestGrantedContainerIsEmittedWholeWithProvenance(t *testing.T) {
	data := map[string]any{"profile": map[string]any{
		"name": "A",
		"tags": []any{"x", "y"},
		"addr": map[string]any{"city": "BJ"},
	}}
	req := auditexport.Request{
		CaseID: "c", OccurredAt: testAt,
		Rules:    []auditexport.Rule{{ID: "grant-container", Patterns: []string{"profile"}}},
		Receipts: []auditexport.Receipt{windowReceipt("rc", "c", []string{"grant-container"}, nil)},
		Data:     data,
	}
	res := mustExport(t, req)
	assertJSONEqual(t, res.PublicJSON, `{"profile":{"name":"A","tags":["x","y"],"addr":{"city":"BJ"}}}`)

	sources := map[string]auditexport.FieldMapping{}
	for _, mp := range res.SourceMap.Mappings {
		sources[mp.SourcePath] = mp
	}
	for _, wantPath := range []string{"profile.name", "profile.tags[0]", "profile.tags[1]", "profile.addr.city"} {
		mp, ok := sources[wantPath]
		if !ok {
			t.Errorf("expected provenance for %s, got %+v", wantPath, res.SourceMap.Mappings)
			continue
		}
		if mp.ReceiptID != "rc" || mp.RuleID != "grant-container" {
			t.Errorf("mapping for %s not attributed to granting receipt/rule: %+v", wantPath, mp)
		}
	}
	if got := res.SourceMap.MappingsForReceipt("rc"); len(got) != 4 {
		t.Fatalf("MappingsForReceipt returned %d, want 4", len(got))
	}
}

func TestNestedArraysRenumberAtEveryLevel(t *testing.T) {
	data := map[string]any{"grid": []any{
		[]any{1, 2},
		[]any{3, 4},
	}}
	req := auditexport.Request{
		CaseID: "c", OccurredAt: testAt,
		Rules:    []auditexport.Rule{{ID: "r", Patterns: []string{"grid[1][0]"}}},
		Receipts: []auditexport.Receipt{windowReceipt("rc", "c", []string{"r"}, nil)},
		Data:     data,
	}
	res := mustExport(t, req)
	assertJSONEqual(t, res.PublicJSON, `{"grid":[[3]]}`)
	want := []auditexport.FieldMapping{{
		PublicPath: "grid[0][0]",
		SourcePath: "grid[1][0]",
		RuleID:     "r",
		ReceiptID:  "rc",
	}}
	if !reflect.DeepEqual(res.SourceMap.Mappings, want) {
		t.Fatalf("nested renumber mapping mismatch: %+v", res.SourceMap.Mappings)
	}
}

func TestNoAuthorizedFieldsEmitsEmptyContainerMatchingRootKind(t *testing.T) {
	ctx := context.Background()
	pol, err := auditexport.NewPolicy(nil, nil, nil)
	if err != nil {
		t.Fatal(err)
	}
	cases := []struct {
		name string
		data any
		want string
	}{
		{"object root", map[string]any{"a": 1}, "{}"},
		{"array root", []any{1, 2}, "[]"},
		{"scalar root", "secret", "null"},
		{"ordered object root", auditexport.Object{Fields: []auditexport.ObjectField{{Name: "a", Value: 1}}}, "{}"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			var buf bytes.Buffer
			sm, err := auditexport.Project(ctx, &buf, auditexport.ProjectInput{
				CaseID: "c", Data: tc.data, At: testAt, Policy: pol,
			})
			if err != nil {
				t.Fatalf("Project error: %v", err)
			}
			if buf.String() != tc.want {
				t.Fatalf("output = %q, want %q", buf.String(), tc.want)
			}
			if sm == nil || len(sm.Mappings) != 0 {
				t.Fatalf("expected empty source map, got %+v", sm)
			}
		})
	}
}

func TestOrderedObjectPreservesFieldOrderInRawJSON(t *testing.T) {
	data := auditexport.Object{Fields: []auditexport.ObjectField{
		{Name: "b", Value: 1},
		{Name: "a", Value: 2},
		{Name: "nested", Value: auditexport.Object{Fields: []auditexport.ObjectField{
			{Name: "z", Value: 3},
			{Name: "y", Value: 4},
		}}},
	}}
	req := auditexport.Request{
		CaseID: "c", OccurredAt: testAt,
		Rules:    []auditexport.Rule{{ID: "r", Patterns: []string{"b", "a", "nested.z", "nested.y"}}},
		Receipts: []auditexport.Receipt{windowReceipt("rc", "c", []string{"r"}, nil)},
		Data:     data,
	}
	res := mustExport(t, req)
	wantRaw := `{"b":1,"a":2,"nested":{"z":3,"y":4}}`
	if string(res.PublicJSON) != wantRaw {
		t.Fatalf("ordered raw JSON = %s, want %s", res.PublicJSON, wantRaw)
	}
}

func TestDecodeJSONPreservesNumberLiterals(t *testing.T) {
	v, err := auditexport.DecodeJSON(strings.NewReader(`{"n":1.20,"big":9007199254740993}`))
	if err != nil {
		t.Fatal(err)
	}
	req := auditexport.Request{
		CaseID: "c", OccurredAt: testAt,
		Rules:    []auditexport.Rule{{ID: "r", Patterns: []string{"n"}}},
		Receipts: []auditexport.Receipt{windowReceipt("rc", "c", []string{"r"}, nil)},
		Data:     v,
	}
	res := mustExport(t, req)
	if !strings.Contains(string(res.PublicJSON), `"n":1.20`) {
		t.Fatalf("number literal not preserved: %s", res.PublicJSON)
	}
}

func TestProjectStreamsToWriterAndPropagatesWriterError(t *testing.T) {
	rules := []auditexport.Rule{{ID: "r", Patterns: []string{"a"}}}
	receipts := []auditexport.Receipt{windowReceipt("rc", "c", []string{"r"}, nil)}
	pol, err := auditexport.NewPolicy(rules, receipts, nil)
	mustNoErr(t, err)

	var buf bytes.Buffer
	sm, err := auditexport.Project(context.Background(), &buf, auditexport.ProjectInput{
		CaseID: "c", EventID: "e", Data: map[string]any{"a": 1}, At: testAt, Policy: pol,
	})
	mustNoErr(t, err)
	assertJSONEqual(t, buf.Bytes(), `{"a":1}`)
	if len(sm.Mappings) != 1 || sm.Mappings[0].PublicPath != "a" {
		t.Fatalf("unexpected source map: %+v", sm)
	}

	// Result.WritePublic streams the same bytes.
	res := mustExport(t, auditexport.Request{
		CaseID: "c", OccurredAt: testAt, Rules: rules, Receipts: receipts,
		Data: map[string]any{"a": 1},
	})
	var viaResult bytes.Buffer
	mustNoErr(t, res.WritePublic(&viaResult))
	if !bytes.Equal(viaResult.Bytes(), res.PublicJSON) {
		t.Fatalf("WritePublic bytes differ: %s vs %s", viaResult.Bytes(), res.PublicJSON)
	}

	// A failing sink must surface an error instead of silently truncating.
	fw := &failWriter{limit: 4}
	if _, err := auditexport.Project(context.Background(), fw, auditexport.ProjectInput{
		CaseID: "c", Data: map[string]any{"a": 1, "b": 2}, At: testAt, Policy: pol,
	}); err == nil {
		t.Fatal("expected writer failure to propagate")
	}
}

func TestSourceMapJSONRoundTrip(t *testing.T) {
	res := mustExport(t, auditexport.Request{
		CaseID: "c", EventID: "e", OccurredAt: testAt,
		Rules:    []auditexport.Rule{{ID: "r", Patterns: []string{"a"}}},
		Receipts: []auditexport.Receipt{windowReceipt("rc", "c", []string{"r"}, nil)},
		Data:     map[string]any{"a": 1},
	})
	raw, err := res.SourceMap.JSON()
	mustNoErr(t, err)
	var parsed auditexport.SourceMap
	if err := json.Unmarshal(raw, &parsed); err != nil {
		t.Fatalf("source map JSON invalid: %v\n%s", err, raw)
	}
	if parsed.CaseID != "c" || len(parsed.Mappings) != 1 {
		t.Fatalf("source map JSON round trip wrong: %+v", parsed)
	}
}

func TestDecodeJSONRejectsMalformedInput(t *testing.T) {
	if _, err := auditexport.DecodeJSON(strings.NewReader("{not json")); err == nil {
		t.Fatal("expected error decoding malformed JSON")
	}
}

func TestProjectDefensiveInputsAndCancellation(t *testing.T) {
	pol, err := auditexport.NewPolicy(
		[]auditexport.Rule{{ID: "r", Patterns: []string{"a"}}},
		[]auditexport.Receipt{windowReceipt("rc", "c", []string{"r"}, nil)},
		nil,
	)
	mustNoErr(t, err)

	if _, err := auditexport.Project(context.Background(), nil, auditexport.ProjectInput{
		CaseID: "c", Policy: pol,
	}); !errors.Is(err, auditexport.ErrNilWriter) {
		t.Fatalf("nil writer error = %v, want ErrNilWriter", err)
	}
	if _, err := auditexport.Project(context.Background(), &bytes.Buffer{}, auditexport.ProjectInput{
		CaseID: "c",
	}); !errors.Is(err, auditexport.ErrNilPolicy) {
		t.Fatalf("nil policy error = %v, want ErrNilPolicy", err)
	}
	if _, err := auditexport.Project(context.Background(), &bytes.Buffer{}, auditexport.ProjectInput{
		Policy: pol,
	}); !errors.Is(err, auditexport.ErrEmptyCaseID) {
		t.Fatalf("empty case error = %v, want ErrEmptyCaseID", err)
	}

	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	_, err = auditexport.Export(ctx, auditexport.Request{
		CaseID: "c", OccurredAt: testAt,
		Rules:    []auditexport.Rule{{ID: "r", Patterns: []string{"a"}}},
		Receipts: []auditexport.Receipt{windowReceipt("rc", "c", []string{"r"}, nil)},
		Data:     map[string]any{"a": 1},
	})
	if !errors.Is(err, context.Canceled) {
		t.Fatalf("canceled context error = %v, want context.Canceled", err)
	}
}
