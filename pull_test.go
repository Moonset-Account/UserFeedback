package edgeimager

import (
	"errors"
	"testing"
)

func TestPullAndVerifyPullHappyPath(t *testing.T) {
	f := buildPruneFixture(t)
	devices := []DeviceRequest{
		{Name: "edge-gw", Order: VariantOrder{OS: "linux", Architecture: "arm64", Variants: []string{"v8", "v7"}}},
	}
	target := NewMemStore()
	report, err := Prune(f.b.store, target, Options{
		Devices:                devices,
		AllowedAttachmentKinds: []string{kindSignature},
	})
	if err != nil {
		t.Fatalf("Prune: %v", err)
	}

	sel, corruptions, err := Pull(target, "edge-gw", devices[0].Order)
	if err != nil {
		t.Fatalf("Pull: %v", err)
	}
	if len(corruptions) != 0 {
		t.Fatalf("pull corruptions = %v", corruptions)
	}
	if sel.Descriptor.Digest != f.arm64V8.Digest {
		t.Fatalf("pulled digest %s, want %s", sel.Descriptor.Digest, f.arm64V8.Digest)
	}

	results, err := VerifyPull(target, report.Selections, devices)
	if err != nil {
		t.Fatalf("VerifyPull: %v", err)
	}
	if len(results) != 1 || !results[0].BytesIdentical {
		t.Fatalf("VerifyPull results = %+v", results)
	}
}

func TestVerifyPullDetectsTamperedManifest(t *testing.T) {
	f := buildPruneFixture(t)
	devices := []DeviceRequest{
		{Name: "edge-gw", Order: VariantOrder{OS: "linux", Architecture: "arm64", Variants: []string{"v8"}}},
	}
	target := NewMemStore()
	report, err := Prune(f.b.store, target, Options{Devices: devices})
	if err != nil {
		t.Fatalf("Prune: %v", err)
	}

	// Tamper with the retained manifest inside the pruned store. The
	// content-addressable read must then refuse it and VerifyPull must fail.
	corruptBlob(target, f.arm64V8.Digest)
	results, err := VerifyPull(target, report.Selections, devices)
	if err == nil {
		t.Fatal("VerifyPull unexpectedly succeeded on tampered store")
	}
	if len(results) != 1 || results[0].BytesIdentical {
		t.Fatalf("expected one non-identical result, got %+v", results)
	}
}

func TestVerifyPullDetectsDamagedLayer(t *testing.T) {
	f := buildPruneFixture(t)
	devices := []DeviceRequest{
		{Name: "edge-gw", Order: VariantOrder{OS: "linux", Architecture: "arm64", Variants: []string{"v8"}}},
	}
	target := NewMemStore()
	report, err := Prune(f.b.store, target, Options{Devices: devices})
	if err != nil {
		t.Fatalf("Prune: %v", err)
	}

	// Damage a retained layer: re-pull selection rejects the candidate
	// because its referenced content fails verification, and the failure
	// surfaces as NoMatchError carrying an ErrDigestMismatch record.
	layerDigest := report.Selections[0].Manifest.Layers[0].Digest
	corruptBlob(target, layerDigest)
	_, err = VerifyPull(target, report.Selections, devices)
	var nme *NoMatchError
	if !errors.As(err, &nme) {
		t.Fatalf("err = %v, want *NoMatchError", err)
	}
	foundMismatch := false
	for _, c := range nme.Corruption {
		if errors.Is(c.Reason, ErrDigestMismatch) {
			foundMismatch = true
		}
	}
	if !foundMismatch {
		t.Fatalf("NoMatchError carries no ErrDigestMismatch record: %v", nme.Corruption)
	}

	// And verifyReferencedBlobs reports the damaged layer directly.
	if err := verifyReferencedBlobs(target, report.Selections[0].Manifest); !errors.Is(err, ErrDigestMismatch) {
		t.Fatalf("verifyReferencedBlobs err = %v, want ErrDigestMismatch", err)
	}
}

func TestPullUnknownDeviceReturnsNoMatch(t *testing.T) {
	f := buildPruneFixture(t)
	_, _, err := Pull(f.b.store, "ghost", VariantOrder{OS: "linux", Architecture: "riscv64"})
	var nme *NoMatchError
	if !errors.As(err, &nme) {
		t.Fatalf("err = %v, want *NoMatchError", err)
	}
	if nme.Device != "ghost" {
		t.Fatalf("device = %q", nme.Device)
	}
}
