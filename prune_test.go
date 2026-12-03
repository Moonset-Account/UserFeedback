package edgeimager

import (
	"errors"
	"testing"
)

const (
	kindSignature = "application/example.signature"
	kindSBOM      = "application/example.sbom"
	kindAttest    = "application/example.attestation"
)

type pruneFixture struct {
	b *fixtureBuilder

	rootDigest   Digest
	nestedDigest Digest

	arm64V8 Descriptor
	arm64V7 Descriptor
	amd64   Descriptor
	winAmd  Descriptor

	sigV8    Descriptor
	sbomV8   Descriptor
	attestV8 Descriptor
	sigAmd   Descriptor
	sigWin   Descriptor

	sharedLayer Digest
}

// buildPruneFixture creates a multi-platform index with a nested child index,
// one shared layer, and attachments of three kinds.
func buildPruneFixture(t *testing.T) *pruneFixture {
	t.Helper()
	b := newFixtureBuilder(t)
	f := &pruneFixture{b: b}

	// Shared layer name "shared-base" resolves to one digest used by two arms.
	arm64V8Desc, arm64V8M, _ := b.image("arm64-v8", "shared-base", "arm64-v8-specific")
	arm64V7Desc, _, _ := b.image("arm64-v7", "arm64-v7-specific")
	amdDesc, _, _ := b.image("linux-amd64", "amd-specific")
	winDesc, _, _ := b.image("win-amd64", "win-specific")

	f.arm64V8 = arm64V8Desc
	f.arm64V7 = arm64V7Desc
	f.amd64 = amdDesc
	f.winAmd = winDesc
	f.sharedLayer = arm64V8M.Layers[0].Digest

	// Attachments targeting retained candidates.
	f.sigV8 = b.attachment(kindSignature, "sig-v8", arm64V8Desc)
	f.sbomV8 = b.attachment(kindSBOM, "sbom-v8", arm64V8Desc)
	f.attestV8 = b.attachment(kindAttest, "attest-v8", arm64V8Desc)
	f.sigAmd = b.attachment(kindSignature, "sig-amd", amdDesc)
	// Attachment on a platform that will never be selected: must not be
	// pulled in through any subject pointer.
	f.sigWin = b.attachment(kindSignature, "sig-win", winDesc)

	nestedDesc, _ := b.index(
		platformDesc(arm64V8Desc, "linux", "arm64", "v8"),
		platformDesc(arm64V7Desc, "linux", "arm64", "v7"),
	)
	f.nestedDigest = nestedDesc.Digest

	rootDesc, _ := b.index(
		nestedDesc,
		platformDesc(amdDesc, "linux", "amd64", ""),
		platformDesc(winDesc, "windows", "amd64", ""),
	)
	f.rootDigest = rootDesc.Digest
	b.setRoot(rootDesc)
	return f
}

func TestPruneEndToEndAndRepullByteIdentical(t *testing.T) {
	f := buildPruneFixture(t)
	source := f.b.store

	devices := []DeviceRequest{
		{Name: "edge-gw", Order: VariantOrder{OS: "linux", Architecture: "arm64", Variants: []string{"v8", "v7"}}},
		{Name: "edge-x86", Order: VariantOrder{OS: "linux", Architecture: "amd64"}},
	}
	opts := Options{
		Devices:                devices,
		AllowedAttachmentKinds: []string{kindSignature, kindSBOM},
	}

	target := NewMemStore()
	report, err := Prune(source, target, opts)
	if err != nil {
		t.Fatalf("Prune: %v", err)
	}

	// --- selections -----------------------------------------------------
	if len(report.Selections) != 2 {
		t.Fatalf("selections = %d, want 2", len(report.Selections))
	}
	if report.Selected["edge-gw"] != f.arm64V8.Digest {
		t.Fatalf("edge-gw selected %s, want arm64 v8 %s", report.Selected["edge-gw"], f.arm64V8.Digest)
	}
	if report.Selected["edge-x86"] != f.amd64.Digest {
		t.Fatalf("edge-x86 selected %s, want amd64 %s", report.Selected["edge-x86"], f.amd64.Digest)
	}

	// --- retained blobs -------------------------------------------------
	if !containsDigest(report.RetainedManifests, f.arm64V8.Digest) ||
		!containsDigest(report.RetainedManifests, f.amd64.Digest) {
		t.Fatal("retained manifests missing selected digests")
	}
	if containsDigest(report.RetainedManifests, f.arm64V7.Digest) ||
		containsDigest(report.RetainedManifests, f.winAmd.Digest) {
		t.Fatal("unselected platform manifests were retained")
	}
	if len(report.RetainedAttachments) != 3 {
		t.Fatalf("retained attachments = %v, want 3 (sigV8, sbomV8, sigAmd)", report.RetainedAttachments)
	}
	for _, d := range []Digest{f.sigV8.Digest, f.sbomV8.Digest, f.sigAmd.Digest} {
		if !containsDigest(report.RetainedAttachments, d) {
			t.Fatalf("expected attachment %s retained", d)
		}
	}
	// attestation kind is not allowed; windows signature's subject was never
	// selected.
	if containsDigest(report.RetainedAttachments, f.attestV8.Digest) ||
		containsDigest(report.RetainedAttachments, f.sigWin.Digest) {
		t.Fatal("forbidden attachment was retained")
	}

	// Shared layer stored exactly once despite two candidate manifests in the
	// catalog (only one arm manifest selected here, so assert reference
	// accounting through the multi-device shared-layer test below too).
	if !containsDigest(report.RetainedLayers, f.sharedLayer) {
		t.Fatal("shared layer not retained")
	}

	// Every retained blob must read back intact from the pruned store.
	allRetained := concatDigests(
		report.RetainedManifests,
		report.RetainedConfigs,
		report.RetainedLayers,
		report.RetainedAttachments,
		report.RetainedIndexes,
	)
	for _, d := range allRetained {
		if _, err := target.GetBlob(d); err != nil {
			t.Fatalf("retained blob %s unreadable in target: %v", d, err)
		}
	}

	// --- index rebuild: child->parent digest update ---------------------
	if report.NewRoot == "" || report.NewRoot == report.OldRoot {
		t.Fatalf("new root %s should differ from old root %s after re-encoding", report.NewRoot, report.OldRoot)
	}
	if target.Has(f.rootDigest) {
		t.Fatal("old root blob must not exist in pruned store")
	}
	newRootData, err := target.GetBlob(report.NewRoot)
	if err != nil {
		t.Fatalf("new root: %v", err)
	}
	newRootIdx := mustDecodeIndex(t, newRootData)
	var newNested Digest
	platformCount := 0
	attachmentCount := 0
	for _, d := range newRootIdx.Manifests {
		switch {
		case d.Platform != nil:
			platformCount++
			if d.Platform.Architecture == "windows" {
				t.Fatal("windows platform survived pruning")
			}
		case IsIndexMediaType(d.MediaType):
			newNested = d.Digest
		default:
			attachmentCount++
		}
	}
	if platformCount != 1 {
		t.Fatalf("root platform entries = %d, want 1 (amd64; arm64 stays in nested index)", platformCount)
	}
	if attachmentCount != 3 {
		t.Fatalf("root attachment entries = %d, want 3", attachmentCount)
	}
	if newNested == "" {
		t.Fatal("nested index was dropped even though it retains arm64 entries")
	}
	if newNested == f.nestedDigest {
		t.Fatal("nested index digest was not recomputed after entry removal")
	}
	nestedData, err := target.GetBlob(newNested)
	if err != nil {
		t.Fatalf("nested index: %v", err)
	}
	nestedIdx := mustDecodeIndex(t, nestedData)
	if len(nestedIdx.Manifests) != 1 || nestedIdx.Manifests[0].Digest != f.arm64V8.Digest {
		t.Fatalf("nested index entries = %v, want only arm64 v8", nestedIdx.Manifests)
	}
	// The single root-level platform descriptor must be the retained amd64 one.
	var rootPlatforms []Digest
	for _, d := range newRootIdx.Manifests {
		if d.Platform != nil {
			rootPlatforms = append(rootPlatforms, d.Digest)
		}
	}
	if len(rootPlatforms) != 1 || rootPlatforms[0] != f.amd64.Digest {
		t.Fatalf("root platform digests = %v, want [%s]", rootPlatforms, f.amd64.Digest)
	}

	// Dropped entries must explain every index-entry removal. Attachments
	// rejected by kind or subject are disposition records instead (checked
	// below via report.Attachments).
	droppedDigests := make(map[Digest]string)
	for _, dr := range report.Dropped {
		droppedDigests[dr.Descriptor.Digest] = dr.Reason
	}
	for _, d := range []Digest{f.arm64V7.Digest, f.winAmd.Digest} {
		if _, ok := droppedDigests[d]; !ok {
			t.Fatalf("expected drop record for %s", d)
		}
	}
	// Only attachments of retained subjects are enumerated; attestV8 is
	// rejected on kind while sigWin's subject was never retained (isolation
	// asserted separately via target.Has).
	rejectedAttachment := make(map[Digest]string)
	for _, rec := range report.Attachments {
		if !rec.Retained {
			rejectedAttachment[rec.Attachment] = rec.Reason
		}
	}
	if reason, ok := rejectedAttachment[f.attestV8.Digest]; !ok || reason == "" {
		t.Fatalf("expected rejection reason for attestV8, got %v", report.Attachments)
	}

	// --- re-pull from pruned store: byte-identical manifests ------------
	results, verifyErr := VerifyPull(target, report.Selections, devices)
	if verifyErr != nil {
		t.Fatalf("VerifyPull: %v", verifyErr)
	}
	if len(results) != 2 {
		t.Fatalf("pull results = %d", len(results))
	}
	for _, res := range results {
		if !res.BytesIdentical {
			t.Fatalf("device %s pulled manifest differs from original selection", res.Device)
		}
	}
}

func TestPruneSharedLayerStoredOnceAcrossDevices(t *testing.T) {
	b := newFixtureBuilder(t)

	// Two different runnable manifests sharing both a layer and using unique
	// layers; selected by two different devices.
	sharedDesc := b.layer("shared-base")
	imgA, _, _ := b.image("img-a", "shared-base", "only-a")
	imgB, _, _ := b.image("img-b", "shared-base", "only-b")

	// Force imgB to reference the same shared-layer descriptor.
	imgBData, err := b.store.GetBlob(imgB.Digest)
	if err != nil {
		t.Fatalf("get imgB: %v", err)
	}
	imgBManifest, err := DecodeImageManifest(imgBData)
	if err != nil {
		t.Fatalf("decode imgB: %v", err)
	}
	imgBManifest.Layers[0] = sharedDesc
	reencoded, err := MarshalImageManifest(imgBManifest)
	if err != nil {
		t.Fatalf("re-encode: %v", err)
	}
	imgBNewDigest, err := b.store.PutBlob(reencoded)
	if err != nil {
		t.Fatalf("put: %v", err)
	}
	imgB.Digest = imgBNewDigest
	imgB.Size = int64(len(reencoded))

	rootDesc, _ := b.index(
		platformDesc(imgA, "linux", "arm64", "v8"),
		platformDesc(imgB, "linux", "arm64", "v7"),
	)
	b.setRoot(rootDesc)

	devices := []DeviceRequest{
		{Name: "dev-a", Order: VariantOrder{OS: "linux", Architecture: "arm64", Variants: []string{"v8"}}},
		{Name: "dev-b", Order: VariantOrder{OS: "linux", Architecture: "arm64", Variants: []string{"v7"}}},
	}
	target := NewMemStore()
	report, err := Prune(b.store, target, Options{Devices: devices})
	if err != nil {
		t.Fatalf("Prune: %v", err)
	}
	if len(report.SharedLayers) != 1 || report.SharedLayers[0] != sharedDesc.Digest {
		t.Fatalf("shared layers = %v, want %s", report.SharedLayers, sharedDesc.Digest)
	}
	// Exactly one physical copy in the target blob map.
	target.mu.RLock()
	_, present := target.blobs[sharedDesc.Digest]
	count := 0
	for range target.blobs {
		count++
	}
	target.mu.RUnlock()
	if !present {
		t.Fatal("shared layer missing in target")
	}
	// Manifests: 2, configs: 2, layers: 3 (shared + only-a + only-b),
	// indexes: root only => 8 blobs total.
	if count != 8 {
		t.Fatalf("target blob count = %d, want 8 (single shared copy)", count)
	}
}

func TestPruneRejectsUnknownPlatformAndSubjectIsolation(t *testing.T) {
	f := buildPruneFixture(t)
	devices := []DeviceRequest{
		{Name: "edge-gw", Order: VariantOrder{OS: "linux", Architecture: "arm64", Variants: []string{"v8"}}},
	}
	target := NewMemStore()
	report, err := Prune(f.b.store, target, Options{
		Devices:                devices,
		AllowedAttachmentKinds: []string{kindSignature},
	})
	if err != nil {
		t.Fatalf("Prune: %v", err)
	}

	// The windows signature must never enter the target even though it is a
	// perfectly valid attachment in the source.
	if target.Has(f.sigWin.Digest) {
		t.Fatal("attachment on unselected platform leaked into pruned store")
	}
	if target.Has(f.winAmd.Digest) {
		t.Fatal("unselected windows manifest leaked into pruned store")
	}
	if target.Has(f.attestV8.Digest) {
		t.Fatal("disallowed attachment kind was retained")
	}
	if !target.Has(f.sigV8.Digest) {
		t.Fatal("allowed signature on retained subject was dropped")
	}

	// Attachment disposition records explain each decision.
	retainedKinds := map[Digest]bool{}
	rejected := map[Digest]string{}
	for _, rec := range report.Attachments {
		if rec.Retained {
			retainedKinds[rec.Attachment] = true
		} else {
			rejected[rec.Attachment] = rec.Reason
		}
	}
	if !retainedKinds[f.sigV8.Digest] {
		t.Fatal("sigV8 not marked retained")
	}
	if reason, ok := rejected[f.attestV8.Digest]; !ok || reason == "" {
		t.Fatal("attestV8 rejection not explained")
	}
}

func TestPruneNoMatchPropagatesErrorAndCorruption(t *testing.T) {
	f := buildPruneFixture(t)
	// Corrupt the only arm64 v8 manifest's config; v7 exists in the nested
	// index but the request forbids v7.
	v8Data, err := f.b.store.GetBlob(f.arm64V8.Digest)
	if err != nil {
		t.Fatalf("get v8: %v", err)
	}
	v8Manifest, err := DecodeImageManifest(v8Data)
	if err != nil {
		t.Fatalf("decode: %v", err)
	}
	corruptBlob(f.b.store, v8Manifest.Config.Digest)

	target := NewMemStore()
	_, err = Prune(f.b.store, target, Options{
		Devices:                []DeviceRequest{{Name: "edge-gw", Order: VariantOrder{OS: "linux", Architecture: "arm64", Variants: []string{"v8"}}}},
		AllowedAttachmentKinds: []string{kindSignature},
	})
	var nme *NoMatchError
	if !errors.As(err, &nme) {
		t.Fatalf("err = %v, want *NoMatchError", err)
	}
	found := false
	for _, c := range nme.Corruption {
		if errors.Is(c.Reason, ErrDigestMismatch) {
			found = true
		}
	}
	if !found {
		t.Fatalf("NoMatchError carries no digest-mismatch corruption: %v", nme.Corruption)
	}
	if len(target.blobs) != 0 {
		t.Fatal("target must stay empty when pruning fails")
	}
}

func TestPruneCorruptAttachmentReportedAndSkipped(t *testing.T) {
	f := buildPruneFixture(t)
	corruptBlob(f.b.store, f.sigV8.Digest)

	target := NewMemStore()
	report, err := Prune(f.b.store, target, Options{
		Devices:                []DeviceRequest{{Name: "edge-gw", Order: VariantOrder{OS: "linux", Architecture: "arm64", Variants: []string{"v8"}}}},
		AllowedAttachmentKinds: []string{kindSignature, kindSBOM},
	})
	if err != nil {
		t.Fatalf("Prune should skip corrupt attachment, got %v", err)
	}
	if target.Has(f.sigV8.Digest) {
		t.Fatal("corrupt attachment was copied")
	}
	if !target.Has(f.sbomV8.Digest) {
		t.Fatal("healthy attachment should still be retained")
	}
	if len(report.AttachmentCorruption) == 0 {
		t.Fatal("attachment corruption not reported")
	}
	found := false
	for _, c := range report.AttachmentCorruption {
		if c.Descriptor.Digest == f.sigV8.Digest && errors.Is(c.Reason, ErrDigestMismatch) {
			found = true
		}
	}
	if !found {
		t.Fatalf("signature corruption missing from report: %v", report.AttachmentCorruption)
	}
}

func TestPruneCorruptAttachmentPayloadLeavesNoOrphans(t *testing.T) {
	f := buildPruneFixture(t)

	// Damage the payload layer of the allowed signature. The attachment must
	// be rejected as a whole: neither its manifest nor any constituent may
	// remain as an unreferenced blob in the target.
	sigData, err := f.b.store.GetBlob(f.sigV8.Digest)
	if err != nil {
		t.Fatalf("get sig: %v", err)
	}
	sigManifest, err := DecodeImageManifest(sigData)
	if err != nil {
		t.Fatalf("decode sig: %v", err)
	}
	if len(sigManifest.Layers) != 1 {
		t.Fatalf("test attachment layers = %d, want 1", len(sigManifest.Layers))
	}
	payloadDigest := sigManifest.Layers[0].Digest
	corruptBlob(f.b.store, payloadDigest)

	target := NewMemStore()
	report, err := Prune(f.b.store, target, Options{
		Devices:                []DeviceRequest{{Name: "edge-gw", Order: VariantOrder{OS: "linux", Architecture: "arm64", Variants: []string{"v8"}}}},
		AllowedAttachmentKinds: []string{kindSignature, kindSBOM},
	})
	if err != nil {
		t.Fatalf("Prune should skip the damaged attachment, got %v", err)
	}
	if target.Has(f.sigV8.Digest) {
		t.Fatal("damaged attachment manifest left as orphan blob")
	}
	if target.Has(payloadDigest) {
		t.Fatal("damaged attachment payload left in target")
	}
	// The healthy sbom attachment of the same retained subject still lands.
	if !target.Has(f.sbomV8.Digest) {
		t.Fatal("healthy sbom attachment was not retained")
	}
	foundPayloadCorruption := false
	for _, c := range report.AttachmentCorruption {
		if c.Descriptor.Digest == payloadDigest && errors.Is(c.Reason, ErrDigestMismatch) {
			foundPayloadCorruption = true
		}
	}
	if !foundPayloadCorruption {
		t.Fatalf("payload corruption not reported: %v", report.AttachmentCorruption)
	}
}

func TestPruneEmptyNestedIndexDropped(t *testing.T) {
	b := newFixtureBuilder(t)
	keptDesc, _, _ := b.image("kept", "kept-layer")
	droppedDesc, _, _ := b.image("dropped", "dropped-layer")
	nestedDesc, _ := b.index(platformDesc(droppedDesc, "linux", "arm64", "v7"))
	rootDesc, _ := b.index(
		nestedDesc,
		platformDesc(keptDesc, "linux", "arm64", "v8"),
	)
	b.setRoot(rootDesc)

	target := NewMemStore()
	report, err := Prune(b.store, target, Options{
		Devices: []DeviceRequest{{Name: "dev", Order: VariantOrder{OS: "linux", Architecture: "arm64", Variants: []string{"v8"}}}},
	})
	if err != nil {
		t.Fatalf("Prune: %v", err)
	}
	rootData, gerr := target.GetBlob(report.NewRoot)
	if gerr != nil {
		t.Fatalf("new root: %v", gerr)
	}
	rootIdx := mustDecodeIndex(t, rootData)
	if len(rootIdx.Manifests) != 1 || rootIdx.Manifests[0].Digest != keptDesc.Digest {
		t.Fatalf("root entries = %v, want only kept manifest", rootIdx.Manifests)
	}
	foundEmptyReason := false
	for _, dr := range report.Dropped {
		if dr.Descriptor.Digest == nestedDesc.Digest && dr.Reason == "nested index became empty after pruning" {
			foundEmptyReason = true
		}
	}
	if !foundEmptyReason {
		t.Fatalf("empty nested index drop not recorded: %v", report.Dropped)
	}
}

func TestPruneValidationErrors(t *testing.T) {
	store := NewMemStore()
	if _, err := Prune(nil, store, Options{}); err == nil {
		t.Fatal("nil source accepted")
	}
	f := buildPruneFixture(t)
	if _, err := Prune(f.b.store, NewMemStore(), Options{}); err == nil {
		t.Fatal("empty device list accepted")
	}
	if _, err := Prune(f.b.store, NewMemStore(), Options{
		Devices:                []DeviceRequest{{Name: "d", Order: VariantOrder{OS: "linux", Architecture: "arm64"}}},
		AllowedAttachmentKinds: []string{""},
	}); err == nil {
		t.Fatal("empty attachment kind accepted")
	}
}

func containsDigest(set []Digest, d Digest) bool {
	for _, x := range set {
		if x == d {
			return true
		}
	}
	return false
}

func concatDigests(sets ...[]Digest) []Digest {
	var out []Digest
	for _, s := range sets {
		out = append(out, s...)
	}
	return out
}
