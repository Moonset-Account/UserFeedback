package auditexport_test

import (
	"context"
	"fmt"
	"log"
	"time"

	"auditexport"
)

// ExampleExport demonstrates the self-contained one-shot export API: a rule
// catalog, a case-bound receipt with an inclusive time window, and a nested
// event. The public payload contains only the authorized descendant; the
// source map records the original path.
func ExampleExport() {
	from := time.Date(2026, 12, 7, 0, 0, 0, 0, time.UTC)
	to := from.Add(24 * time.Hour)

	res, err := auditexport.Export(context.Background(), auditexport.Request{
		CaseID:     "case-demo",
		EventID:    "evt-1",
		OccurredAt: time.Date(2026, 12, 7, 10, 0, 0, 0, time.UTC),
		Rules: []auditexport.Rule{{
			ID:       "actor-name",
			Patterns: []string{"actor.name"},
		}},
		Receipts: []auditexport.Receipt{{
			ID:        "rcpt-demo",
			CaseID:    "case-demo",
			RuleIDs:   []string{"actor-name"},
			ValidFrom: from,
			ValidTo:   to,
		}},
		Data: map[string]any{
			"actor": map[string]any{"name": "Alice", "badge": "B-1"},
			"items": []any{map[string]any{"id": "i-1"}},
		},
	})
	if err != nil {
		log.Fatal(err)
	}

	fmt.Println(string(res.PublicJSON))
	for _, m := range res.SourceMap.Mappings {
		fmt.Printf("%s <- %s\n", m.PublicPath, m.SourcePath)
	}
	// Output:
	// {"actor":{"name":"Alice"}}
	// actor.name <- actor.name
}
