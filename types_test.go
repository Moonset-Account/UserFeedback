package edgeimager

import (
	"testing"
)

func TestDecodeIndexRejectsImageManifest(t *testing.T) {
	b := newFixtureBuilder(t)
	desc, _, data := b.image("m", "l")
	_ = desc

	if _, err := DecodeIndex(data); err == nil {
		t.Fatal("image manifest decoded as index")
	}
	m, err := DecodeImageManifest(data)
	if err != nil {
		t.Fatalf("DecodeImageManifest: %v", err)
	}
	if m.MediaType != MediaTypeImageManifest {
		t.Fatalf("mediaType = %q", m.MediaType)
	}
}

func TestDecodeImageManifestRejectsIndex(t *testing.T) {
	b := newFixtureBuilder(t)
	imgDesc, _, _ := b.image("m", "l")
	indexDesc, _ := b.index(platformDesc(imgDesc, "linux", "arm64", "v8"))
	data, err := b.store.GetBlob(indexDesc.Digest)
	if err != nil {
		t.Fatalf("get index: %v", err)
	}
	if _, err := DecodeImageManifest(data); err == nil {
		t.Fatal("index decoded as image manifest")
	}
	if _, err := DecodeIndex(data); err != nil {
		t.Fatalf("DecodeIndex: %v", err)
	}
}

func TestMarshalRecomputeDigestAfterEntryRemoval(t *testing.T) {
	b := newFixtureBuilder(t)
	a, _, _ := b.image("a", "la")
	c, _, _ := b.image("c", "lc")

	idx := &Index{
		SchemaVersion: 2,
		MediaType:     MediaTypeImageIndex,
		Manifests: []Descriptor{
			platformDesc(a, "linux", "arm64", "v8"),
			platformDesc(c, "linux", "arm64", "v7"),
		},
	}
	full, err := MarshalIndex(idx)
	if err != nil {
		t.Fatalf("marshal: %v", err)
	}
	fullDigest := SHA256Digest(full)

	idx.Manifests = idx.Manifests[:1]
	pruned, err := MarshalIndex(idx)
	if err != nil {
		t.Fatalf("marshal pruned: %v", err)
	}
	prunedDigest := SHA256Digest(pruned)
	if fullDigest == prunedDigest {
		t.Fatal("index digest unchanged after entry removal and re-encoding")
	}
	if !fullDigest.Verify(full) || !prunedDigest.Verify(pruned) {
		t.Fatal("re-encoded index fails self-verification")
	}
}

func TestDescriptorJSONShape(t *testing.T) {
	d := Descriptor{
		MediaType: MediaTypeImageManifest,
		Digest:    SHA256Digest([]byte("x")),
		Size:      42,
		Platform:  &Platform{OS: "linux", Architecture: "arm64", Variant: "v8"},
	}
	assertJSONRoundTrip(t, &d)
	if d.Platform == nil || d.Platform.Variant != "v8" {
		t.Fatal("platform lost in JSON round trip")
	}

	attachment := Descriptor{
		MediaType:    MediaTypeImageManifest,
		Digest:       SHA256Digest([]byte("y")),
		Size:         7,
		ArtifactType: kindSignature,
		Subject: &Descriptor{
			MediaType: MediaTypeImageManifest,
			Digest:    d.Digest,
			Size:      42,
		},
	}
	assertJSONRoundTrip(t, &attachment)
	if attachment.Subject == nil || attachment.Subject.Digest != d.Digest {
		t.Fatal("subject pointer lost in JSON round trip")
	}
}
