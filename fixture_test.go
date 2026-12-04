package identityclaim_test

import (
	"bytes"
	"crypto/sha256"
	"testing"

	ic "identityclaim"
)

// richRoot builds a nested claim exercising every format kind and several
// multibyte characters (Chinese 3-byte UTF-8 and Greek 2-byte UTF-8).
func richRoot() *ic.Node {
	pubkey := make([]byte, 32)
	for i := range pubkey {
		pubkey[i] = byte(i*7 + 1)
	}
	return ic.NewMap(
		ic.Entry(ic.TextKey("sub"), ic.NewText("device-uid-48048")),
		ic.Entry(ic.TextKey("deviceName"), ic.NewText("注册台设备-α")),
		ic.Entry(ic.TextKey("age"), ic.NewUint(ic.Uint8, 42)),
		ic.Entry(ic.TextKey("ageWide"), ic.NewInt(ic.Int64, 42)),
		ic.Entry(ic.TextKey("balance"), ic.NewInt(ic.Int32, -12345)),
		ic.Entry(ic.TextKey("bigId"), ic.NewUint(ic.Uint64, 0x123456789abcdef0)),
		ic.Entry(ic.TextKey("pubkey"), ic.NewBytes(pubkey)),
		ic.Entry(ic.TextKey("tags"), ic.NewArray(
			ic.NewText("registered"),
			ic.NewUint(ic.Uint16, 7),
			ic.NewText("中文标签"),
		)),
		ic.Entry(ic.TextKey("profile"), ic.NewMap(
			ic.Entry(ic.TextKey("model"), ic.NewText("ICL-9000")),
			ic.Entry(ic.TextKey("city"), ic.NewText("北京")),
			ic.Entry(ic.TextKey("coords"), ic.NewArray(
				ic.NewInt(ic.Int32, 399091),
				ic.NewInt(ic.Int32, 116407),
			)),
			ic.Entry(ic.TextKey("nested"), ic.NewMap(
				ic.Entry(ic.TextKey("deep"), ic.NewText("深-中-€")),
				ic.Entry(ic.TextKey("ok"), ic.NewText("yes")),
			)),
		)),
	)
}

func richPubkey() []byte {
	pubkey := make([]byte, 32)
	for i := range pubkey {
		pubkey[i] = byte(i*7 + 1)
	}
	return pubkey
}

// encodeRich encodes the fixture with the given chunk frame size.
func encodeRich(t *testing.T, chunkSize int) []byte {
	t.Helper()
	return ic.Encode(richRoot(), ic.WithChunkSize(chunkSize))
}

// expectationsFor computes the issuer-approved digests exactly as the
// registration desk would receive them from the issuer side.
func expectationsFor(t *testing.T, original []byte, root *ic.Node) ic.Expectations {
	t.Helper()
	origSum := sha256.Sum256(original)
	canon, conflicts := ic.CanonicalBytes(root)
	if len(conflicts) != 0 {
		t.Fatalf("synthetic fixture must be canonical-clean, got %d conflicts: %+v", len(conflicts), conflicts)
	}
	canonSum := sha256.Sum256(canon)
	return ic.Expectations{
		OriginalSHA256:  origSum[:],
		CanonicalSHA256: canonSum[:],
	}
}

// runStreaming feeds data through a fresh Decoder using the supplied chunk
// sizes (each entry is one Feed call, clamped at end) and finishes.
func runStreaming(t *testing.T, data []byte, chunkSizes []int, exp ic.Expectations) *ic.Claim {
	t.Helper()
	d := ic.NewDecoder(exp)
	off := 0
	for _, size := range chunkSizes {
		if off >= len(data) {
			break
		}
		end := off + size
		if end > len(data) {
			end = len(data)
		}
		if err := d.Feed(data[off:end]); err != nil {
			t.Fatalf("Feed [%d:%d] failed: %v", off, end, err)
		}
		off = end
	}
	if off != len(data) {
		t.Fatalf("chunk sizes covered %d of %d bytes", off, len(data))
	}
	claim, err := d.Finish()
	if err != nil {
		t.Fatalf("Finish failed: %v", err)
	}
	return claim
}

func fixedSizes(total, size int) []int {
	var sizes []int
	for off := 0; off < total; off += size {
		sizes = append(sizes, size)
	}
	return sizes
}

// assertClaimsEquivalent checks that a streaming result matches the one-shot
// reference for the SAME encoded bytes (canonical form, attributes and spans).
func assertClaimsEquivalent(t *testing.T, got, want *ic.Claim) {
	t.Helper()
	if got == nil {
		t.Fatal("streamed claim is nil")
	}
	if !got.Verified() {
		t.Fatalf("streamed claim not verified: status=%q reasons=%v", got.Status, got.Reasons)
	}
	if !bytes.Equal(got.Canonical, want.Canonical) {
		t.Fatal("streamed canonical bytes differ from reference")
	}
	if len(got.Attributes) != len(want.Attributes) {
		t.Fatalf("attribute count %d != %d", len(got.Attributes), len(want.Attributes))
	}
	for i := range want.Attributes {
		g := got.Attributes[i]
		w := want.Attributes[i]
		if g.Name != w.Name || g.Span != w.Span {
			t.Fatalf("attr %d mismatch: got Name=%q Span=%+v want Name=%q Span=%+v",
				i, g.Name, g.Span, w.Name, w.Span)
		}
	}
}
