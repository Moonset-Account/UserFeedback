package identityclaim_test

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"testing"

	ic "identityclaim"
)

func digestBytes(b []byte) []byte {
	sum := sha256.Sum256(b)
	return sum[:]
}

func TestCanonicalGoldenBytes(t *testing.T) {
	// {"a": Int8(1)}
	root := ic.NewMap(ic.Entry(ic.TextKey("a"), ic.NewInt(ic.Int8, 1)))
	canon, conflicts := ic.CanonicalBytes(root)
	if len(conflicts) != 0 {
		t.Fatalf("unexpected conflicts: %+v", conflicts)
	}
	want := "14011201611001"
	if got := hex.EncodeToString(canon); got != want {
		t.Fatalf("canonical hex = %s, want %s", got, want)
	}
}

// TestCanonicalIntegerShortestForm proves wire width/type is erased and every
// typed width encoding of the same value yields the same shortest canonical
// signed-LEB128 bytes.
func TestCanonicalIntegerShortestForm(t *testing.T) {
	want := []byte{0x14, 0x01, 0x12, 0x01, 'k', 0x10, 0x2A} // {"k":42}
	for _, kind := range []ic.IntKind{ic.Int8, ic.Int16, ic.Int32, ic.Int64} {
		root := ic.NewMap(ic.Entry(ic.TextKey("k"), ic.NewInt(kind, 42)))
		canon, _ := ic.CanonicalBytes(root)
		if !bytes.Equal(canon, want) {
			t.Fatalf("kind %s canonical = %x, want %x", kind, canon, want)
		}
	}

	// Unsigned small values normalize identically.
	for _, kind := range []ic.IntKind{ic.Uint8, ic.Uint16, ic.Uint32, ic.Uint64} {
		root := ic.NewMap(ic.Entry(ic.TextKey("k"), ic.NewUint(kind, 42)))
		canon, _ := ic.CanonicalBytes(root)
		if !bytes.Equal(canon, want) {
			t.Fatalf("unsigned kind %s canonical = %x, want %x", kind, canon, want)
		}
	}

	// Negative one is the shortest signed LEB128 byte 0x7f.
	neg := ic.NewMap(ic.Entry(ic.TextKey("k"), ic.NewInt(ic.Int64, -1)))
	canon, _ := ic.CanonicalBytes(neg)
	if wantHex := "140112016b107f"; hex.EncodeToString(canon) != wantHex {
		t.Fatalf("-1 canonical = %s, want %s", hex.EncodeToString(canon), wantHex)
	}
}

// TestCanonicalMergesChunks verifies that wire chunk frames disappear in the
// canonical form: a byte string delivered as one byte per frame canonicalizes
// to a single length-prefixed merged payload.
func TestCanonicalMergesChunks(t *testing.T) {
	root := ic.NewMap(ic.Entry(ic.TextKey("k"), ic.NewBytes([]byte{0x01, 0x02})))
	data := ic.Encode(root, ic.WithChunkSize(1)) // two frames for the bytes value
	exp := expectationsFor(t, data, root)

	claim, err := ic.VerifyBytes(data, exp)
	if err != nil {
		t.Fatal(err)
	}
	if claim.Status != ic.StatusVerified {
		t.Fatalf("status=%q reasons=%v", claim.Status, claim.Reasons)
	}
	wantHex := "140112016b11020102" // map, key "k", cBytes len2 01 02
	if got := hex.EncodeToString(claim.Canonical); got != wantHex {
		t.Fatalf("decoded+canonical hex = %s, want %s", got, wantHex)
	}

	// The parsed node itself carries the merged payload and both frame spans.
	attr, ok := claim.Attr("k")
	if !ok {
		t.Fatal("attr k missing")
	}
	if b, _ := attr.BytesValue(); !bytes.Equal(b, []byte{1, 2}) {
		t.Fatalf("merged bytes = %v", b)
	}
	if len(attr.Value.Chunks) != 2 {
		t.Fatalf("chunk spans = %d, want 2", len(attr.Value.Chunks))
	}
}

// TestCanonicalKeySorting checks stable ordering by canonical key bytes,
// including byte-wise ordering where a multibyte key sorts after ASCII.
func TestCanonicalKeySorting(t *testing.T) {
	root := ic.NewMap(
		ic.Entry(ic.TextKey("b"), ic.NewInt(ic.Int8, 2)),
		ic.Entry(ic.TextKey("a"), ic.NewInt(ic.Int8, 1)),
		ic.Entry(ic.TextKey("c"), ic.NewInt(ic.Int8, 3)),
	)
	canon, conflicts := ic.CanonicalBytes(root)
	if len(conflicts) != 0 {
		t.Fatalf("conflicts: %+v", conflicts)
	}
	s := string(canon)
	posA := bytes.Index(canon, []byte{0x12, 0x01, 'a'})
	posB := bytes.Index(canon, []byte{0x12, 0x01, 'b'})
	posC := bytes.Index(canon, []byte{0x12, 0x01, 'c'})
	if !(posA >= 0 && posA < posB && posB < posC) {
		t.Fatalf("key order wrong: positions a=%d b=%d c=%d canon=%x", posA, posB, posC, canon)
	}
	_ = s

	// ASCII "a" (0x61) sorts before composed é (UTF-8 C3 A9).
	root2 := ic.NewMap(
		ic.Entry(ic.TextKey("é"), ic.NewInt(ic.Int8, 1)),
		ic.Entry(ic.TextKey("a"), ic.NewInt(ic.Int8, 2)),
	)
	canon2, _ := ic.CanonicalBytes(root2)
	posE := bytes.Index(canon2, []byte{0x12, 0x02, 0xc3, 0xa9})
	posA2 := bytes.Index(canon2, []byte{0x12, 0x01, 'a'})
	if !(posA2 >= 0 && posE > posA2) {
		t.Fatalf("byte sort wrong: a=%d é=%d canon=%x", posA2, posE, canon2)
	}
}

// TestDuplicateCanonicalKeysHoldWholeClaim is the statement's central
// defensive rule: keys equal after normalization put the ENTIRE claim into
// pending review; neither entry is kept; no attributes are published even
// when the supplied digests match the deterministic canonical bytes.
func TestDuplicateCanonicalKeysHoldWholeClaim(t *testing.T) {
	t.Run("composed vs decomposed unicode key", func(t *testing.T) {
		// "café" precomposed (U+00E9) vs "cafe" + combining acute (U+0301).
		root := ic.NewMap(
			ic.Entry(ic.TextKey("café"), ic.NewText("first")),
			ic.Entry(ic.TextKey("café"), ic.NewText("second")),
		)
		data := ic.Encode(root)
		canon, conflicts := ic.CanonicalBytes(root)
		if len(conflicts) != 1 {
			t.Fatalf("conflicts = %d, want 1: %+v", len(conflicts), conflicts)
		}
		cf := conflicts[0]
		if cf.CanonicalKey != "café" {
			t.Fatalf("canonical key = %q, want café", cf.CanonicalKey)
		}
		if len(cf.Entries) != 2 {
			t.Fatalf("conflict entries = %d, want both wire entries retained", len(cf.Entries))
		}

		// Digests are computed over the deterministic canonical stream that
		// keeps both entries (stable wire-order tie break). Even with valid
		// issuer digests the claim must stay pending.
		exp := ic.Expectations{
			OriginalSHA256:  digestBytes(data),
			CanonicalSHA256: digestBytes(canon),
		}
		claim, err := ic.VerifyBytes(data, exp)
		if err != nil {
			t.Fatal(err)
		}
		if claim.Status != ic.StatusPending {
			t.Fatalf("status = %q, want pending", claim.Status)
		}
		if claim.Reason != ic.ReasonDuplicateCanonical {
			t.Fatalf("reason = %q", claim.Reason)
		}
		if claim.Attributes != nil {
			t.Fatal("pending claim must not publish any attributes")
		}
		if claim.Verified() {
			t.Fatal("pending claim must not be verified")
		}
		if _, ok := claim.Attr("café"); ok {
			t.Fatal("Attr lookup must fail on pending claim")
		}
		// Both conflicting entries remain visible in the parsed tree.
		if len(claim.Root.Entries) != 2 {
			t.Fatalf("root entries = %d, want 2 (nothing discarded)", len(claim.Root.Entries))
		}
		names := []string{claim.Root.Entries[0].Key.Text, claim.Root.Entries[1].Key.Text}
		if names[0] != "café" || names[1] != "café" {
			t.Fatalf("wire keys not retained verbatim: %q / %q", names[0], names[1])
		}
	})

	t.Run("text key vs byte key same canonical bytes", func(t *testing.T) {
		root := ic.NewMap(
			ic.Entry(ic.TextKey("id"), ic.NewInt(ic.Int8, 1)),
			ic.Entry(ic.BytesKey([]byte("id")), ic.NewInt(ic.Int8, 2)),
		)
		_, conflicts := ic.CanonicalBytes(root)
		if len(conflicts) != 1 || len(conflicts[0].Entries) != 2 {
			t.Fatalf("expected one cross-type collision with 2 entries: %+v", conflicts)
		}
	})

	t.Run("same key with different chunk boundaries", func(t *testing.T) {
		// Hand-build a wire document whose two byte-string keys spell "ab"
		// via different chunkings: one frame vs two frames.
		data := buildChunkKeyCollisionDoc(t)
		d := ic.NewDecoder(ic.Expectations{})
		if err := d.Feed(data); err != nil {
			t.Fatalf("feed collision doc: %v", err)
		}
		claim, err := d.Finish()
		if err != nil {
			t.Fatalf("finish: %v", err)
		}
		if claim.Status != ic.StatusPending {
			t.Fatalf("status = %q, want pending", claim.Status)
		}
		if len(claim.Conflicts) != 1 {
			t.Fatalf("conflicts = %d, want 1", len(claim.Conflicts))
		}
		if len(claim.Root.Entries) != 2 {
			t.Fatalf("both key entries must survive: %d", len(claim.Root.Entries))
		}
		// The two keys carry different chunk frame counts/positions.
		if len(claim.Root.Entries[0].Key.Chunks) != 1 || len(claim.Root.Entries[1].Key.Chunks) != 2 {
			t.Fatalf("expected chunkings 1 and 2 frames, got %d / %d",
				len(claim.Root.Entries[0].Key.Chunks), len(claim.Root.Entries[1].Key.Chunks))
		}
	})

	t.Run("collision inside nested map holds root claim", func(t *testing.T) {
		root := ic.NewMap(
			ic.Entry(ic.TextKey("outer"), ic.NewMap(
				ic.Entry(ic.TextKey("k"), ic.NewText("a")),
				ic.Entry(ic.TextKey("k"), ic.NewText("b")), // exact duplicate in nested map
			)),
		)
		_, conflicts := ic.CanonicalBytes(root)
		if len(conflicts) != 1 {
			t.Fatalf("nested conflict not detected: %+v", conflicts)
		}
		if len(conflicts[0].Path) != 1 || conflicts[0].Path[0] != "outer" {
			t.Fatalf("conflict path = %v, want [outer]", conflicts[0].Path)
		}
		data := ic.Encode(root)
		claim, err := ic.VerifyBytes(data, ic.Expectations{})
		if err != nil {
			t.Fatal(err)
		}
		if claim.Status != ic.StatusPending || claim.Attributes != nil {
			t.Fatalf("nested collision must hold whole claim pending: status=%q attrs=%v", claim.Status, claim.Attributes)
		}
	})
}

// buildChunkKeyCollisionDoc builds:
//
//	ICL1 v1 map(2):
//	  key #1: bytes "ab" in one final frame
//	  value #1: text "one"
//	  key #2: bytes "ab" in two frames ("a" non-final, "b" final)
//	  value #2: text "two"
func buildChunkKeyCollisionDoc(t *testing.T) []byte {
	t.Helper()
	var b []byte
	b = append(b, ic.Magic...)
	b = append(b, ic.Version)
	b = append(b, ic.TagMap, 0x02)

	// key 1: TagBytes, one final frame len2 "ab"
	b = append(b, ic.TagBytes, ic.FlagLastChunk, 0x02, 'a', 'b')
	// value 1: text "one"
	b = append(b, ic.TagText, ic.FlagLastChunk, 0x03, 'o', 'n', 'e')

	// key 2: TagBytes, frame1 flags=0 len1 'a'; frame2 flags=LAST len1 'b'
	b = append(b, ic.TagBytes, 0x00, 0x01, 'a', ic.FlagLastChunk, 0x01, 'b')
	// value 2: text "two"
	b = append(b, ic.TagText, ic.FlagLastChunk, 0x03, 't', 'w', 'o')
	return b
}
