package edgeimager

import (
	"bytes"
	"errors"
	"strings"
	"testing"
)

func TestDigestVerifyAndValidate(t *testing.T) {
	data := []byte("content-addressable blob")
	d := SHA256Digest(data)

	if d.Algorithm() != "sha256" {
		t.Fatalf("algorithm = %q, want sha256", d.Algorithm())
	}
	if err := d.Validate(); err != nil {
		t.Fatalf("valid digest rejected: %v", err)
	}
	if !d.Verify(data) {
		t.Fatal("identical content failed verification")
	}
	if d.Verify(append(bytes.Clone(data), '!')) {
		t.Fatal("different content passed verification")
	}

	bad := []Digest{
		"sha256:short",
		Digest("md5:" + strings.Repeat("a", 32)),
		Digest("sha256:" + strings.Repeat("Z", 64)),
		"no-separator",
		Digest("sha256:" + strings.Repeat("z", 63)),
	}
	for _, bd := range bad {
		if err := bd.Validate(); err == nil {
			t.Fatalf("invalid digest %q accepted", bd)
		}
	}
}

func TestDigestVerifyReaderMismatch(t *testing.T) {
	d := SHA256Digest([]byte("original"))
	err := d.VerifyReader(strings.NewReader("tampered"))
	if !errors.Is(err, ErrDigestMismatch) {
		t.Fatalf("err = %v, want ErrDigestMismatch", err)
	}
	if err := d.VerifyReader(strings.NewReader("original")); err != nil {
		t.Fatalf("matching reader failed: %v", err)
	}
}

func TestMemStoreGetBlobSentinelErrors(t *testing.T) {
	store := NewMemStore()
	d, err := store.PutBlob([]byte("hello"))
	if err != nil {
		t.Fatalf("PutBlob: %v", err)
	}

	if _, err := store.GetBlob(d); err != nil {
		t.Fatalf("intact blob: %v", err)
	}
	missing := SHA256Digest([]byte("never stored"))
	if _, err := store.GetBlob(missing); !errors.Is(err, ErrNotFound) {
		t.Fatalf("missing blob err = %v, want ErrNotFound", err)
	}

	corruptBlob(store, d)
	if _, err := store.GetBlob(d); !errors.Is(err, ErrDigestMismatch) {
		t.Fatalf("corrupt blob err = %v, want ErrDigestMismatch", err)
	}
}

func TestMemStoreReferrersOnlyViaSubject(t *testing.T) {
	b := newFixtureBuilder(t)
	targetDesc, _, _ := b.image("target", "l1")
	otherDesc, _, _ := b.image("other", "l2")

	sig := b.attachment("application/example.sig", "sig", targetDesc)
	sbom := b.attachment("application/example.sbom", "sbom", targetDesc)
	stray := b.attachment("application/example.sig", "stray", otherDesc)

	refs, err := b.store.Referrers(targetDesc.Digest)
	if err != nil {
		t.Fatalf("Referrers: %v", err)
	}
	got := digestSet(refs)
	if !got[sig.Digest] || !got[sbom.Digest] || got[stray.Digest] {
		t.Fatalf("referrers = %v, want sig+sbom only", digestsOf(refs))
	}

	otherRefs, err := b.store.Referrers(otherDesc.Digest)
	if err != nil {
		t.Fatalf("Referrers: %v", err)
	}
	if len(otherRefs) != 1 || otherRefs[0].Digest != stray.Digest {
		t.Fatalf("other referrers = %v, want only stray", digestsOf(otherRefs))
	}
}

func TestPlatformMatching(t *testing.T) {
	cases := []struct {
		name    string
		p       Platform
		os      string
		arch    string
		variant string
		want    bool
	}{
		{"exact", Platform{OS: "linux", Architecture: "arm64", Variant: "v8"}, "linux", "arm64", "v8", true},
		{"variant mismatch", Platform{OS: "linux", Architecture: "arm64", Variant: "v7"}, "linux", "arm64", "v8", false},
		{"required variant empty accepts any", Platform{OS: "linux", Architecture: "arm64", Variant: "v8"}, "linux", "arm64", "", true},
		{"required variant set, manifest empty", Platform{OS: "linux", Architecture: "arm64"}, "linux", "arm64", "v8", false},
		{"arch mismatch", Platform{OS: "linux", Architecture: "amd64"}, "linux", "arm64", "", false},
		{"os mismatch", Platform{OS: "windows", Architecture: "arm64"}, "linux", "arm64", "", false},
		{"os features disqualify", Platform{OS: "linux", Architecture: "arm64", OSFeatures: []string{"usb"}}, "linux", "arm64", "", false},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			p := tc.p
			if got := platformMatches(&p, tc.os, tc.arch, tc.variant); got != tc.want {
				t.Fatalf("platformMatches = %v, want %v", got, tc.want)
			}
		})
	}
}

func TestDistinctVariantsDefault(t *testing.T) {
	order := VariantOrder{OS: "linux", Architecture: "arm64"}
	got := order.distinctVariants()
	if len(got) != 1 || got[0] != "" {
		t.Fatalf("default variants = %v, want [\"\"]", got)
	}
	dupes := VariantOrder{OS: "linux", Architecture: "arm64", Variants: []string{"v8", "v7", "v8"}}
	if got := dupes.distinctVariants(); len(got) != 2 || got[0] != "v8" || got[1] != "v7" {
		t.Fatalf("dedup variants = %v", got)
	}
}

func digestSet(descs []Descriptor) map[Digest]bool {
	out := make(map[Digest]bool, len(descs))
	for _, d := range descs {
		out[d.Digest] = true
	}
	return out
}

func digestsOf(descs []Descriptor) []Digest {
	out := make([]Digest, 0, len(descs))
	for _, d := range descs {
		out = append(out, d.Digest)
	}
	return out
}
