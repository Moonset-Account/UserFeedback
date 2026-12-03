package edgeimager

import (
	"errors"
	"strings"
	"testing"
)

// buildNestedStore builds:
//
//	root index
//	├── nested index "edge-nest"
//	│   ├── linux/arm64/v8  (nestedV8)
//	│   └── linux/arm64/v7  (nestedV7)
//	├── linux/arm64/v8      (rootV8)
//	├── linux/arm64/v7      (rootV7)
//	├── linux/amd64         (amd)
//	└── windows/amd64       (win)
func buildNestedStore(t *testing.T) *fixtureBuilder {
	t.Helper()
	b := newFixtureBuilder(t)

	nestedV8Desc, _, _ := b.image("nested-arm64-v8", "nv8-a", "shared-base")
	nestedV7Desc, _, _ := b.image("nested-arm64-v7", "nv7-a")
	rootV8Desc, _, _ := b.image("root-arm64-v8", "rv8-a", "shared-base")
	rootV7Desc, _, _ := b.image("root-arm64-v7", "rv7-a")
	amdDesc, _, _ := b.image("linux-amd64", "amd-a")
	winDesc, _, _ := b.image("win-amd64", "win-a")

	nestedDesc, _ := b.index(
		platformDesc(nestedV8Desc, "linux", "arm64", "v8"),
		platformDesc(nestedV7Desc, "linux", "arm64", "v7"),
	)
	nestedDesc.Annotations = map[string]string{"name": "edge-nest"}

	rootDesc, _ := b.index(
		nestedDesc,
		platformDesc(rootV8Desc, "linux", "arm64", "v8"),
		platformDesc(rootV7Desc, "linux", "arm64", "v7"),
		platformDesc(amdDesc, "linux", "amd64", ""),
		platformDesc(winDesc, "windows", "amd64", ""),
	)
	b.setRoot(rootDesc)
	return b
}

func TestSelectVariantPriorityFirstMatch(t *testing.T) {
	b := buildNestedStore(t)
	order := VariantOrder{OS: "linux", Architecture: "arm64", Variants: []string{"v8", "v7"}}

	sel, corruptions, err := Select(b.store, "edge-gw", order)
	if err != nil {
		t.Fatalf("Select: %v", err)
	}
	if len(corruptions) != 0 {
		t.Fatalf("unexpected corruptions: %v", corruptions)
	}
	// Nested index appears before the root-level v8 entry, so it wins.
	if !stringsContains(sel.IndexPath, "linux/arm64/v8") {
		t.Fatalf("selection path %v does not target v8", sel.IndexPath)
	}
	if sel.Variant != "v8" {
		t.Fatalf("variant = %q, want v8", sel.Variant)
	}
	if sel.Manifest == nil || len(sel.Manifest.Layers) == 0 {
		t.Fatal("selection has no manifest/layers")
	}
}

func TestSelectFallsBackWhenHighPriorityCorrupt(t *testing.T) {
	b := buildNestedStore(t)
	order := VariantOrder{OS: "linux", Architecture: "arm64", Variants: []string{"v8", "v7"}}

	// Damage both v8 candidates' manifests. The selector must record both
	// corruption paths and fall through to v7.
	sel0, _, err := Select(b.store, "edge-gw", order)
	if err != nil {
		t.Fatalf("baseline Select: %v", err)
	}
	v8Digest := sel0.Descriptor.Digest

	// Also find the root-level v8 digest via the root index.
	rootData, err := b.store.GetBlob(b.store.Root())
	if err != nil {
		t.Fatalf("root: %v", err)
	}
	rootIdx := mustDecodeIndex(t, rootData)
	var rootV8 Digest
	for _, d := range rootIdx.Manifests {
		if d.Platform != nil && d.Platform.Architecture == "arm64" && d.Platform.Variant == "v8" {
			rootV8 = d.Digest
		}
	}

	corruptBlob(b.store, v8Digest)
	corruptBlob(b.store, rootV8)

	sel, corruptions, err := Select(b.store, "edge-gw", order)
	if err != nil {
		t.Fatalf("expected fallback to v7, got error: %v", err)
	}
	if sel.Variant != "v7" {
		t.Fatalf("variant = %q, want v7 after v8 corruption", sel.Variant)
	}
	if len(corruptions) < 2 {
		t.Fatalf("corruptions = %v, want both v8 paths reported", corruptions)
	}
	for _, c := range corruptions {
		if c.Device != "edge-gw" {
			t.Fatalf("corruption device = %q", c.Device)
		}
		if !errors.Is(c.Reason, ErrDigestMismatch) {
			t.Fatalf("corruption reason = %v, want ErrDigestMismatch", c.Reason)
		}
		if !stringsContains(c.Path, "linux/arm64/v8") {
			t.Fatalf("corruption path %v should identify v8 candidate", c.Path)
		}
	}
}

func TestSelectCorruptLayerStillReportsAndFallsBack(t *testing.T) {
	b := buildNestedStore(t)
	order := VariantOrder{OS: "linux", Architecture: "arm64", Variants: []string{"v8", "v7"}}

	// Two descriptors claim v8 (one in the nested index, one at root level).
	// Damage a layer of every v8 candidate so the selector must report each
	// damaged path and only then fall through to v7.
	rootData, err := b.store.GetBlob(b.store.Root())
	if err != nil {
		t.Fatalf("root: %v", err)
	}
	rootIdx := mustDecodeIndex(t, rootData)
	var v8Descs []Descriptor
	for _, d := range rootIdx.Manifests {
		if d.Platform != nil && d.Platform.Architecture == "arm64" && d.Platform.Variant == "v8" {
			v8Descs = append(v8Descs, d)
		}
		if d.Platform == nil && IsIndexMediaType(d.MediaType) {
			nestedData, gerr := b.store.GetBlob(d.Digest)
			if gerr != nil {
				t.Fatalf("nested: %v", gerr)
			}
			for _, nd := range mustDecodeIndex(t, nestedData).Manifests {
				if nd.Platform != nil && nd.Platform.Variant == "v8" {
					v8Descs = append(v8Descs, nd)
				}
			}
		}
	}
	if len(v8Descs) != 2 {
		t.Fatalf("expected two v8 candidates, got %d", len(v8Descs))
	}
	var damagedLayers []Digest
	for _, d := range v8Descs {
		data, gerr := b.store.GetBlob(d.Digest)
		if gerr != nil {
			t.Fatalf("manifest %s: %v", d.Digest, gerr)
		}
		m, derr := DecodeImageManifest(data)
		if derr != nil {
			t.Fatalf("decode: %v", derr)
		}
		corruptBlob(b.store, m.Layers[0].Digest)
		damagedLayers = append(damagedLayers, m.Layers[0].Digest)
	}

	next, corruptions, err := Select(b.store, "edge-gw", order)
	if err != nil {
		t.Fatalf("fallback failed: %v", err)
	}
	if next.Variant != "v7" {
		t.Fatalf("expected v7 fallback, got %q", next.Variant)
	}
	for _, layerDigest := range damagedLayers {
		foundLayerPath := false
		for _, c := range corruptions {
			if stringsContains(c.Path, "layer:"+layerDigest.String()) && errors.Is(c.Reason, ErrDigestMismatch) {
				foundLayerPath = true
			}
		}
		if !foundLayerPath {
			t.Fatalf("layer corruption path for %s not reported: %v", layerDigest, corruptions)
		}
	}
}

func TestSelectMissingBlobReportsNotFound(t *testing.T) {
	b := buildNestedStore(t)
	order := VariantOrder{OS: "linux", Architecture: "arm64", Variants: []string{"v8", "v7"}}

	sel, _, err := Select(b.store, "edge-gw", order)
	if err != nil {
		t.Fatalf("Select: %v", err)
	}
	removeBlob(b.store, sel.Manifest.Config.Digest)

	// The damaged candidate may be bypassed by a healthy sibling; either way
	// its missing config must appear as an ErrNotFound corruption record.
	_, corruptions, _ := Select(b.store, "edge-gw", order)
	found := false
	for _, c := range corruptions {
		if errors.Is(c.Reason, ErrNotFound) && stringsContains(c.Path, "config:") {
			found = true
		}
	}
	if !found {
		t.Fatalf("missing config not reported as ErrNotFound: %v", corruptions)
	}
}

func TestSelectNoMatchErrorCarriesCorruptions(t *testing.T) {
	b := buildNestedStore(t)
	order := VariantOrder{OS: "linux", Architecture: "arm64", Variants: []string{"v8", "v7"}}

	// Destroy every arm64 manifest's config so nothing can run.
	rootData, err := b.store.GetBlob(b.store.Root())
	if err != nil {
		t.Fatalf("root: %v", err)
	}
	rootIdx := mustDecodeIndex(t, rootData)

	nestedData, err := b.store.GetBlob(rootIdx.Manifests[0].Digest)
	if err != nil {
		t.Fatalf("nested index: %v", err)
	}
	nestedIdx := mustDecodeIndex(t, nestedData)

	allArmDescs := append([]Descriptor{}, nestedIdx.Manifests...)
	for _, d := range rootIdx.Manifests {
		if d.Platform != nil && d.Platform.Architecture == "arm64" {
			allArmDescs = append(allArmDescs, d)
		}
	}
	for _, d := range allArmDescs {
		data, gerr := b.store.GetBlob(d.Digest)
		if gerr != nil {
			t.Fatalf("manifest %s: %v", d.Digest, gerr)
		}
		m, derr := DecodeImageManifest(data)
		if derr != nil {
			t.Fatalf("decode: %v", derr)
		}
		corruptBlob(b.store, m.Config.Digest)
	}

	sel, corruptions, err := Select(b.store, "edge-gw", order)
	if sel != nil {
		t.Fatal("expected no selection")
	}
	var nme *NoMatchError
	if !errors.As(err, &nme) {
		t.Fatalf("err = %v, want *NoMatchError", err)
	}
	if !errors.Is(err, ErrNoMatch) {
		t.Fatalf("errors.Is(ErrNoMatch) failed for %v", err)
	}
	if nme.Device != "edge-gw" {
		t.Fatalf("NoMatch device = %q", nme.Device)
	}
	if len(corruptions) != len(nme.Corruption) || len(corruptions) == 0 {
		t.Fatalf("corruptions = %v, NoMatch = %v", corruptions, nme.Corruption)
	}
}

func TestSelectCorruptNestedIndexReported(t *testing.T) {
	b := buildNestedStore(t)
	order := VariantOrder{OS: "linux", Architecture: "arm64", Variants: []string{"v8"}}

	rootData, err := b.store.GetBlob(b.store.Root())
	if err != nil {
		t.Fatalf("root: %v", err)
	}
	rootIdx := mustDecodeIndex(t, rootData)
	nestedDigest := rootIdx.Manifests[0].Digest
	corruptBlob(b.store, nestedDigest)

	// Root-level v8 still exists, so selection succeeds while the damaged
	// nested index is reported.
	sel, corruptions, err := Select(b.store, "edge-gw", order)
	if err != nil {
		t.Fatalf("Select: %v", err)
	}
	if sel.Variant != "v8" {
		t.Fatalf("variant = %q", sel.Variant)
	}
	found := false
	for _, c := range corruptions {
		if c.Descriptor.Digest == nestedDigest && errors.Is(c.Reason, ErrDigestMismatch) {
			found = true
		}
	}
	if !found {
		t.Fatalf("nested index corruption not reported: %v", corruptions)
	}
}

func stringsContains(haystack []string, needle string) bool {
	for _, h := range haystack {
		if strings.Contains(h, needle) {
			return true
		}
	}
	return false
}
