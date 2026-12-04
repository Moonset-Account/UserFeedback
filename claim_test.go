package identityclaim_test

import (
	"bytes"
	"crypto/sha256"
	"errors"
	"testing"

	ic "identityclaim"
)

// TestVerifyRichClaimHappyPath exercises the full pipeline on the nested
// synthetic claim with chunked frames, typed integers (signed/unsigned and
// several widths), text containing 2/3/4-byte UTF-8, arrays and nested maps.
func TestVerifyRichClaimHappyPath(t *testing.T) {
	root := richRoot()
	data := encodeRich(t, 5) // every chunked value is split into ~5-byte frames
	exp := expectationsFor(t, data, root)

	claim, err := ic.VerifyBytes(data, exp)
	if err != nil {
		t.Fatalf("VerifyBytes returned error: %v", err)
	}
	if claim == nil {
		t.Fatal("VerifyBytes returned nil claim")
	}
	if claim.Status != ic.StatusVerified {
		t.Fatalf("status = %q (%s), want verified; reasons=%v conflicts=%+v",
			claim.Status, claim.Reason, claim.Reasons, claim.Conflicts)
	}
	if !claim.Verified() {
		t.Fatal("Verified() reports false for verified claim")
	}
	if claim.ReceivedBytes != len(data) {
		t.Fatalf("ReceivedBytes = %d, want %d", claim.ReceivedBytes, len(data))
	}
	if len(claim.Original) != len(data) || !bytes.Equal(claim.Original, data) {
		t.Fatal("claim.Original must be the exact received bytes")
	}

	// Root segment covers magic(4)+version(1) through the final byte.
	if claim.Root.Span.Start != len(ic.Magic)+1 {
		t.Fatalf("root span start = %d, want %d", claim.Root.Span.Start, len(ic.Magic)+1)
	}
	if claim.Root.Span.End != len(data) {
		t.Fatalf("root span end = %d, want %d", claim.Root.Span.End, len(data))
	}

	const wantAttrs = 9
	if len(claim.Attributes) != wantAttrs {
		t.Fatalf("len(Attributes) = %d, want %d", len(claim.Attributes), wantAttrs)
	}

	// Login-layer attribute lookups and typed value access.
	if a, ok := claim.Attr("sub"); !ok {
		t.Fatal("Attr(sub) not found")
	} else if v, ok := a.StringValue(); !ok || v != "device-uid-48048" {
		t.Fatalf("sub = %q ok=%v", v, ok)
	}
	if a, _ := claim.Attr("deviceName"); a == nil {
		t.Fatal("Attr(deviceName) not found")
	} else if v, ok := a.StringValue(); !ok || v != "注册台设备-α" {
		t.Fatalf("deviceName = %q ok=%v", v, ok)
	}

	if a, ok := claim.Attr("age"); !ok {
		t.Fatal("Attr(age) not found")
	} else if v, ok := a.Int64Value(); !ok || v != 42 {
		t.Fatalf("age = %d ok=%v", v, ok)
	}
	if a, _ := claim.Attr("ageWide"); a == nil {
		t.Fatal("Attr(ageWide) not found")
	} else if v, ok := a.Int64Value(); !ok || v != 42 {
		t.Fatalf("ageWide = %d ok=%v", v, ok)
	}
	if a, _ := claim.Attr("balance"); a == nil {
		t.Fatal("Attr(balance) not found")
	} else if v, ok := a.Int64Value(); !ok || v != -12345 {
		t.Fatalf("balance = %d ok=%v", v, ok)
	}
	if a, _ := claim.Attr("bigId"); a == nil {
		t.Fatal("Attr(bigId) not found")
	} else if v, ok := a.Value.Int.Uint64(); !ok || v != 0x123456789abcdef0 {
		t.Fatalf("bigId = %d ok=%v", v, ok)
	}
	if a, _ := claim.Attr("pubkey"); a == nil {
		t.Fatal("Attr(pubkey) not found")
	} else if b, ok := a.BytesValue(); !ok || !bytes.Equal(b, richPubkey()) {
		t.Fatalf("pubkey mismatch ok=%v", ok)
	}

	tagsAttr, _ := claim.Attr("tags")
	tags, ok := tagsAttr.ArrayValue()
	if !ok || len(tags) != 3 {
		t.Fatalf("tags array ok=%v len=%d", ok, len(tags))
	}
	if v, ok := tags[0].AsText(); !ok || v != "registered" {
		t.Fatalf("tags[0] = %q ok=%v", v, ok)
	}
	if v, ok := tags[1].AsInt64(); !ok || v != 7 {
		t.Fatalf("tags[1] = %d ok=%v", v, ok)
	}
	if v, ok := tags[2].AsText(); !ok || v != "中文标签" {
		t.Fatalf("tags[2] = %q ok=%v", v, ok)
	}

	profileAttr, _ := claim.Attr("profile")
	profEntries, ok := profileAttr.MapValue()
	if !ok {
		t.Fatal("profile is not a map")
	}
	prof := map[string]*ic.Node{}
	for _, e := range profEntries {
		prof[e.Key.Text] = e.Value
	}
	if v, _ := prof["model"].AsText(); v != "ICL-9000" {
		t.Fatalf("profile.model = %q", v)
	}
	if v, _ := prof["city"].AsText(); v != "北京" {
		t.Fatalf("profile.city = %q", v)
	}
	coords, _ := prof["coords"].AsArray()
	if v, _ := coords[0].AsInt64(); v != 399091 {
		t.Fatalf("coords[0] = %d", v)
	}
	nested, _ := prof["nested"].AsMap()
	nestMap := map[string]*ic.Node{}
	for _, e := range nested {
		nestMap[e.Key.Text] = e.Value
	}
	if v, _ := nestMap["deep"].AsText(); v != "深-中-€" {
		t.Fatalf("nested.deep = %q", v)
	}

	// Segment positions must be consistent and point at the right bytes.
	for i := range claim.Attributes {
		a := &claim.Attributes[i]
		if a.Span.Start != a.KeySpan.Start || a.Span.End != a.ValueSpan.End {
			t.Fatalf("attr %q span %+v not equal key/value union %+v/%+v",
				a.Name, a.Span, a.KeySpan, a.ValueSpan)
		}
		if a.Span.Start < 0 || a.Span.End > len(claim.Original) || a.Span.Len() <= 0 {
			t.Fatalf("attr %q span out of range: %+v (doc %d)", a.Name, a.Span, len(claim.Original))
		}
		seg := claim.OriginalSegment(a.Span)
		if len(seg) != a.Span.Len() {
			t.Fatalf("OriginalSegment length mismatch for %q", a.Name)
		}
		// Key segment starts with the key tag. Keys are themselves chunked
		// when the encoder uses a small frame size, so merge the recorded
		// key chunk payload segments and compare with the wire key.
		if claim.Original[a.KeySpan.Start] != ic.TagText && claim.Original[a.KeySpan.Start] != ic.TagBytes {
			t.Fatalf("attr %q key segment does not start with a key tag", a.Name)
		}
		var keyMerged []byte
		for _, cs := range a.Key.Chunks {
			keyMerged = append(keyMerged, claim.Original[cs.Data.Start:cs.Data.End]...)
		}
		if a.KeyKind == ic.KindText {
			if string(keyMerged) != a.WireName {
				t.Fatalf("attr %q: key chunk segments merge to %q, want wire key %q", a.Name, keyMerged, a.WireName)
			}
		} else if !bytes.Equal(keyMerged, a.Key.Bytes) {
			t.Fatalf("attr %q: byte-key chunk segments do not merge to key bytes", a.Name)
		}
		// Value segment starts with its tag.
		if claim.Original[a.ValueSpan.Start] != wireTagOf(a.Value.Kind) {
			t.Fatalf("attr %q value tag byte = 0x%02x, want 0x%02x",
				a.Name, claim.Original[a.ValueSpan.Start], wireTagOf(a.Value.Kind))
		}
	}

	// Chunk positions for the 32-byte pubkey split at frame size 5: 7 frames,
	// and concatenating the recorded payload segments reproduces the key.
	pubAttr, _ := claim.Attr("pubkey")
	if len(pubAttr.Value.Chunks) != 7 {
		t.Fatalf("pubkey chunk frames = %d, want 7", len(pubAttr.Value.Chunks))
	}
	var merged []byte
	for _, cs := range pubAttr.Value.Chunks {
		if cs.Frame.Start < 0 || cs.Frame.End > len(data) || cs.Data.Start < cs.Frame.Start || cs.Data.End > cs.Frame.End {
			t.Fatalf("bad chunk span %+v", cs)
		}
		merged = append(merged, claim.Original[cs.Data.Start:cs.Data.End]...)
	}
	if !bytes.Equal(merged, richPubkey()) {
		t.Fatal("chunk data segments do not merge to the original pubkey")
	}

	// The computed digests must match the approved ones.
	origSum := sha256.Sum256(data)
	if claim.OriginalDigest != origSum {
		t.Fatal("OriginalDigest mismatch")
	}
	canonSum := sha256.Sum256(claim.Canonical)
	if claim.CanonicalDigest != canonSum {
		t.Fatal("CanonicalDigest mismatch")
	}

	// Lookup by canonical name works through the claim.
	if _, ok := claim.Attr("missing"); ok {
		t.Fatal("Attr(missing) unexpectedly found")
	}
}

func wireTagOf(k ic.Kind) byte {
	switch k {
	case ic.KindInt:
		return ic.TagInt
	case ic.KindBytes:
		return ic.TagBytes
	case ic.KindText:
		return ic.TagText
	case ic.KindArray:
		return ic.TagArray
	case ic.KindMap:
		return ic.TagMap
	default:
		return 0
	}
}

// TestDigestFailures verifies that wrong or missing approved digests reject
// the claim and never publish attributes.
func TestDigestFailures(t *testing.T) {
	root := richRoot()
	data := encodeRich(t, 3)
	good := expectationsFor(t, data, root)

	t.Run("tampered original rejects", func(t *testing.T) {
		tampered := append([]byte(nil), data...)
		tampered[len(tampered)-1] ^= 0x01 // flip last payload byte ('s' -> 'r')
		claim, err := ic.VerifyBytes(tampered, good)
		if err != nil {
			t.Fatalf("parse of tampered payload should succeed: %v", err)
		}
		if claim.Status != ic.StatusRejected {
			t.Fatalf("status = %q, want rejected", claim.Status)
		}
		if claim.Reason != ic.ReasonOriginalDigest {
			t.Fatalf("reason = %q, want %q", claim.Reason, ic.ReasonOriginalDigest)
		}
		if claim.Attributes != nil {
			t.Fatal("rejected claim must not publish attributes")
		}
		if _, ok := claim.Attr("sub"); ok {
			t.Fatal("Attr must be empty on rejected claim")
		}
	})

	t.Run("wrong canonical digest rejects", func(t *testing.T) {
		bad := good
		bad.CanonicalSHA256 = make([]byte, 32) // all-zero approved digest
		claim, err := ic.VerifyBytes(data, bad)
		if err != nil {
			t.Fatal(err)
		}
		if claim.Status != ic.StatusRejected || claim.Reason != ic.ReasonCanonicalDigest {
			t.Fatalf("status=%q reason=%q reasons=%v", claim.Status, claim.Reason, claim.Reasons)
		}
		if claim.Attributes != nil {
			t.Fatal("rejected claim must not publish attributes")
		}
	})

	t.Run("missing expectations reject", func(t *testing.T) {
		claim, err := ic.VerifyBytes(data, ic.Expectations{})
		if err != nil {
			t.Fatal(err)
		}
		if claim.Status != ic.StatusRejected {
			t.Fatalf("status = %q, want rejected", claim.Status)
		}
		if claim.Attributes != nil {
			t.Fatal("claim without digests must not publish")
		}
	})

	t.Run("digest length must be 32", func(t *testing.T) {
		bad := good
		bad.OriginalSHA256 = good.OriginalSHA256[:16]
		claim, err := ic.VerifyBytes(data, bad)
		if err != nil {
			t.Fatal(err)
		}
		if claim.Status != ic.StatusRejected {
			t.Fatalf("status = %q, want rejected", claim.Status)
		}
	})
}

// TestVerifyBytesMalformedAndTrailing checks hard format errors surface as
// Go errors rather than claims.
func TestVerifyBytesMalformedAndTrailing(t *testing.T) {
	data := encodeRich(t, 2)
	exp := expectationsFor(t, data, richRoot())

	if _, err := ic.VerifyBytes(append([]byte{}, data...), exp); err != nil {
		t.Fatalf("valid document should not error: %v", err)
	}

	badMagic := append([]byte(nil), data...)
	copy(badMagic[:4], "XXXX")
	if _, err := ic.VerifyBytes(badMagic, exp); !errors.Is(err, ic.ErrMalformed) {
		t.Fatalf("bad magic error = %v, want ErrMalformed", err)
	}

	trailing := append(append([]byte(nil), data...), 0x00)
	d := ic.NewDecoder(exp)
	if err := d.Feed(trailing); !errors.Is(err, ic.ErrTrailingData) {
		t.Fatalf("trailing feed error = %v, want ErrTrailingData", err)
	}
}
