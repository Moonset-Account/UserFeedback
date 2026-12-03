package edgeimager

import (
	"testing"
)

// TestSelectPlatformDescriptorPointingAtIndex covers the interleave where a
// platform-tagged descriptor points at a nested index instead of directly at
// an image manifest. The selector must recurse and still honor variant
// priority.
func TestSelectPlatformDescriptorPointingAtIndex(t *testing.T) {
	b := newFixtureBuilder(t)

	v8Desc, _, _ := b.image("deep-v8", "deep-v8-layer")
	v7Desc, _, _ := b.image("deep-v7", "deep-v7-layer")
	innerDesc, _ := b.index(
		platformDesc(v8Desc, "linux", "arm64", "v8"),
		platformDesc(v7Desc, "linux", "arm64", "v7"),
	)
	// Root platform descriptor claims linux/arm64 but points at the inner
	// index (no variant on the outer claim).
	outer := innerDesc
	outer.Platform = &Platform{OS: "linux", Architecture: "arm64"}
	rootDesc, _ := b.index(outer)
	b.setRoot(rootDesc)

	order := VariantOrder{OS: "linux", Architecture: "arm64", Variants: []string{"v8", "v7"}}
	sel, corruptions, err := Select(b.store, "edge-deep", order)
	if err != nil {
		t.Fatalf("Select: %v, corruptions=%v", err, corruptions)
	}
	if sel.Descriptor.Digest != v8Desc.Digest {
		t.Fatalf("selected %s, want deep v8 %s", sel.Descriptor.Digest, v8Desc.Digest)
	}

	// Now damage the v8 manifest; fallback must reach v7 through both index
	// levels.
	corruptBlob(b.store, v8Desc.Digest)
	sel2, corruptions, err := Select(b.store, "edge-deep", order)
	if err != nil {
		t.Fatalf("fallback Select: %v, corruptions=%v", err, corruptions)
	}
	if sel2.Descriptor.Digest != v7Desc.Digest {
		t.Fatalf("fallback selected %s, want deep v7 %s", sel2.Descriptor.Digest, v7Desc.Digest)
	}
	if len(corruptions) == 0 {
		t.Fatal("v8 corruption was not reported")
	}
}

// TestPrunePreservesMultiLevelNesting verifies child->parent digest updates
// across three index levels after the deepest entry is removed.
func TestPrunePreservesMultiLevelNesting(t *testing.T) {
	b := newFixtureBuilder(t)

	leafV8, _, _ := b.image("leaf-v8", "leaf-v8-layer")
	leafV7, _, _ := b.image("leaf-v7", "leaf-v7-layer")
	level2Desc, _ := b.index(
		platformDesc(leafV8, "linux", "arm64", "v8"),
		platformDesc(leafV7, "linux", "arm64", "v7"),
	)
	level1Desc, _ := b.index(level2Desc)
	rootDesc, _ := b.index(level1Desc)
	b.setRoot(rootDesc)

	target := NewMemStore()
	devices := []DeviceRequest{{
		Name:  "dev",
		Order: VariantOrder{OS: "linux", Architecture: "arm64", Variants: []string{"v8"}},
	}}
	report, err := Prune(b.store, target, Options{Devices: devices})
	if err != nil {
		t.Fatalf("Prune: %v", err)
	}

	// Walk the rebuilt three-level tree; every level must have a fresh
	// digest and the deepest index keeps only v8.
	rootData, err := target.GetBlob(report.NewRoot)
	if err != nil {
		t.Fatalf("new root: %v", err)
	}
	rootIdx := mustDecodeIndex(t, rootData)
	if len(rootIdx.Manifests) != 1 || rootIdx.Manifests[0].Digest == level1Desc.Digest {
		t.Fatalf("level1 descriptor not updated: %v", rootIdx.Manifests)
	}

	l1Data, err := target.GetBlob(rootIdx.Manifests[0].Digest)
	if err != nil {
		t.Fatalf("level1: %v", err)
	}
	l1Idx := mustDecodeIndex(t, l1Data)
	if len(l1Idx.Manifests) != 1 || l1Idx.Manifests[0].Digest == level2Desc.Digest {
		t.Fatalf("level2 descriptor not updated: %v", l1Idx.Manifests)
	}

	l2Data, err := target.GetBlob(l1Idx.Manifests[0].Digest)
	if err != nil {
		t.Fatalf("level2: %v", err)
	}
	l2Idx := mustDecodeIndex(t, l2Data)
	if len(l2Idx.Manifests) != 1 || l2Idx.Manifests[0].Digest != leafV8.Digest {
		t.Fatalf("deepest index = %v, want only leaf v8", l2Idx.Manifests)
	}
	if target.Has(leafV7.Digest) {
		t.Fatal("unselected leaf v7 survived in pruned store")
	}

	// Re-pull through the rebuilt nested tree and compare bytes.
	results, err := VerifyPull(target, report.Selections, devices)
	if err != nil {
		t.Fatalf("VerifyPull: %v", err)
	}
	for _, res := range results {
		if !res.BytesIdentical {
			t.Fatalf("device %s manifest not byte-identical", res.Device)
		}
	}
}
