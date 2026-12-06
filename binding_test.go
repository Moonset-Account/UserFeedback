package channelbinding

import (
	"bytes"
	"errors"
	"strings"
	"testing"
)

func TestCanonicalEncoding_TypedLengthFraming(t *testing.T) {
	c := mustNewContext(t, 1, testExtensions())
	raw, err := c.CanonicalBytes()
	if err != nil {
		t.Fatalf("CanonicalBytes: %v", err)
	}

	// Walk the top-level TLV stream and verify every frame's tag and length.
	wantTags := []byte{tagDomain, tagGeneration, tagParty, tagParty, tagSelection, tagExtensions}
	var gotTags []byte
	off := 0
	for off < len(raw) {
		f, n, err := readTLV(raw[off:])
		if err != nil {
			t.Fatalf("readTLV at offset %d: %v", off, err)
		}
		if n <= 0 {
			t.Fatalf("readTLV returned zero consumption at %d", off)
		}
		gotTags = append(gotTags, f.Tag)
		off += n
	}
	if off != len(raw) {
		t.Fatalf("TLV walk consumed %d of %d bytes", off, len(raw))
	}
	if !bytes.Equal(gotTags, wantTags) {
		t.Fatalf("top-level tag sequence = %v, want %v", gotTags, wantTags)
	}

	// The first frame must carry the domain separator as its typed payload.
	first, _, err := readTLV(raw)
	if err != nil {
		t.Fatal(err)
	}
	if first.Tag != tagDomain || string(first.Payload) != DomainSeparator {
		t.Fatalf("domain frame = tag %#x payload %q", first.Tag, first.Payload)
	}

	// Length prefixes must be present and correct: re-parse the generation
	// frame (second frame) and check its 8-byte big-endian payload.
	_, n1, _ := readTLV(raw)
	genField, _, err := readTLV(raw[n1:])
	if err != nil {
		t.Fatal(err)
	}
	if genField.Tag != tagGeneration || len(genField.Payload) != 8 {
		t.Fatalf("generation frame malformed: tag=%#x len=%d", genField.Tag, len(genField.Payload))
	}
}

func TestBinding_Deterministic(t *testing.T) {
	c1 := mustNewContext(t, 1, testExtensions())
	c2 := mustNewContext(t, 1, testExtensions())
	b1, err := c1.CanonicalBytes()
	if err != nil {
		t.Fatal(err)
	}
	b2, err := c2.CanonicalBytes()
	if err != nil {
		t.Fatal(err)
	}
	if !bytes.Equal(b1, b2) {
		t.Fatal("identical contexts produced different canonical bytes")
	}
	d1 := mustBind(t, c1)
	d2 := mustBind(t, c2)
	if d1 != d2 {
		t.Fatal("identical contexts produced different digests")
	}
	if !strings.HasPrefix(d1.Hex(), d1.Hex()[:16]) || len(d1.Hex()) != 64 {
		t.Fatalf("unexpected hex digest length: %d", len(d1.Hex()))
	}
}

func TestBinding_RoleSymmetricFromBothEndpoints(t *testing.T) {
	sel := testSelection()
	exts := testExtensions()

	initView, err := NewEndpointContext(1, RoleInitiator, testInitNonce, testRespNonce, sel, exts)
	if err != nil {
		t.Fatal(err)
	}
	respView, err := NewEndpointContext(1, RoleResponder, testRespNonce, testInitNonce, sel, exts)
	if err != nil {
		t.Fatal(err)
	}
	if !initView.Equal(respView) {
		d := FirstContextDifference(initView, respView)
		t.Fatalf("endpoint views differ: %v", d)
	}
	di := mustBind(t, initView)
	dr := mustBind(t, respView)
	if di != dr {
		t.Fatalf("opposite endpoint views recomputed different bindings:\ninit=%s\nresp=%s", di, dr)
	}

	// The canonical party order is role-sorted regardless of input order.
	reordered, err := NewContext(1, []Party{
		{Role: RoleResponder, Nonce: testRespNonce},
		{Role: RoleInitiator, Nonce: testInitNonce},
	}, sel, exts)
	if err != nil {
		t.Fatal(err)
	}
	if !reordered.Equal(initView) {
		t.Fatal("party input order changed canonical encoding")
	}
}

func TestBinding_SensitiveToRecordedFields(t *testing.T) {
	base := mustNewContext(t, 1, testExtensions())
	baseDigest := mustBind(t, base)

	cases := []struct {
		name string
		mut  func(*Context)
	}{
		{"generation", func(c *Context) { c.Generation = 2 }},
		{"initiator nonce", func(c *Context) { c.Parties[0].Nonce[0] ^= 0xFF }},
		{"responder nonce", func(c *Context) { c.Parties[1].Nonce[3] ^= 0x01 }},
		{"choice value", func(c *Context) { c.Selection.Choices[0].Value = "tampered" }},
		{"extension payload", func(c *Context) { c.Extensions[0].Data[0] ^= 0xFF }},
		{"extension version", func(c *Context) { c.Extensions[1].Version = 99 }},
		{"extension order", func(c *Context) {
			c.Extensions[0], c.Extensions[1] = c.Extensions[1], c.Extensions[0]
		}},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			mut := base.Clone()
			tc.mut(mut)
			if err := mut.validate(); err != nil {
				// Order swap / field mutations stay valid; anything rejected is
				// still a distinct preimage path but we want valid contexts.
				t.Fatalf("mutated context invalid: %v", err)
			}
			d := mustBind(t, mut)
			if d == baseDigest {
				t.Fatalf("binding did not change after mutating %s", tc.name)
			}
		})
	}

	// Choice insertion order is canonicalized (a confirmed set): shuffling
	// choice order must NOT change the binding.
	shuffledSel := Selection{Choices: []Choice{
		{Key: "hash", Value: "SHA-256"},
		{Key: "version", Value: "local-channel-1"},
		{Key: "cipher", Value: "SYNTH-AEAD-256"},
	}}
	shuffled := mustNewContext(t, 1, testExtensions())
	shuffled.Selection = shuffledSel
	normalized, err := NewContext(1, shuffled.Parties, shuffledSel, testExtensions())
	if err != nil {
		t.Fatal(err)
	}
	if mustBind(t, normalized) != baseDigest {
		t.Fatal("choice order affected the canonical binding")
	}
}

func TestVerifyBinding(t *testing.T) {
	c := mustNewContext(t, 1, testExtensions())
	d := mustBind(t, c)

	ok, err := Verify(c, d)
	if err != nil || !ok {
		t.Fatalf("Verify correct digest: ok=%v err=%v", ok, err)
	}

	tampered := d
	tampered[0] ^= 0x01
	ok, err = Verify(c, tampered)
	if err != nil {
		t.Fatalf("Verify tampered returned error: %v", err)
	}
	if ok {
		t.Fatal("Verify accepted a tampered digest")
	}

	ok, err = VerifyHex(c, d.Hex())
	if err != nil || !ok {
		t.Fatalf("VerifyHex roundtrip: ok=%v err=%v", ok, err)
	}
	if _, err := VerifyHex(c, "not-hex"); err == nil {
		t.Fatal("VerifyHex accepted non-hex input")
	}
	if _, err := VerifyHex(c, "abcd"); err == nil {
		t.Fatal("VerifyHex accepted wrong-length digest")
	}
}

func TestNewContext_ValidationAndDedup(t *testing.T) {
	goodParties := []Party{
		{Role: RoleInitiator, Nonce: testInitNonce},
		{Role: RoleResponder, Nonce: testRespNonce},
	}

	if _, err := NewContext(0, goodParties, testSelection(), nil); !errors.Is(err, ErrInvalidContext) {
		t.Fatalf("zero generation err = %v", err)
	}
	if _, err := NewContext(1, goodParties[:1], testSelection(), nil); !errors.Is(err, ErrInvalidContext) {
		t.Fatalf("one party err = %v", err)
	}
	badRole := []Party{
		{Role: Role(99), Nonce: testInitNonce},
		{Role: RoleResponder, Nonce: testRespNonce},
	}
	if _, err := NewContext(1, badRole, testSelection(), nil); !errors.Is(err, ErrInvalidRole) {
		t.Fatalf("bad role err = %v", err)
	}
	emptyNonce := []Party{
		{Role: RoleInitiator, Nonce: []byte{}},
		{Role: RoleResponder, Nonce: testRespNonce},
	}
	if _, err := NewContext(1, emptyNonce, testSelection(), nil); !errors.Is(err, ErrEmptyNonce) {
		t.Fatalf("empty nonce err = %v", err)
	}
	dupRole := []Party{
		{Role: RoleInitiator, Nonce: testInitNonce},
		{Role: RoleInitiator, Nonce: testRespNonce},
	}
	if _, err := NewContext(1, dupRole, testSelection(), nil); !errors.Is(err, ErrInvalidContext) {
		t.Fatalf("duplicate role err = %v", err)
	}
	dupChoice := Selection{Choices: []Choice{
		{Key: "k", Value: "a"}, {Key: "k", Value: "b"},
	}}
	if _, err := NewContext(1, goodParties, dupChoice, nil); !errors.Is(err, ErrDuplicateChoice) {
		t.Fatalf("duplicate choice err = %v", err)
	}
	if _, err := NewContext(1, goodParties, Selection{Choices: []Choice{{Key: "", Value: "x"}}}, nil); !errors.Is(err, ErrInvalidContext) {
		t.Fatalf("empty choice key err = %v", err)
	}
	if _, err := NewContext(1, goodParties, testSelection(), []Extension{{ID: "", Data: []byte("x")}}); !errors.Is(err, ErrInvalidContext) {
		t.Fatalf("empty extension id err = %v", err)
	}
	conflict := []Extension{
		{ID: "e", Version: 1, Data: []byte("aaa")},
		{ID: "e", Version: 1, Data: []byte("bbb")},
	}
	if _, err := NewContext(1, goodParties, testSelection(), conflict); !errors.Is(err, ErrConflictingExtension) {
		t.Fatalf("conflicting extension err = %v", err)
	}

	// Identical repeats of the same logical extension collapse to one.
	same := []Extension{
		{ID: "e", Version: 1, Data: []byte("payload")},
		{ID: "e", Version: 1, Data: []byte("payload")},
	}
	c, err := NewContext(1, goodParties, testSelection(), same)
	if err != nil {
		t.Fatalf("identical duplicate extension: %v", err)
	}
	if len(c.Extensions) != 1 {
		t.Fatalf("duplicate logical extension counted %d times", len(c.Extensions))
	}
}

func TestFirstByteDifference(t *testing.T) {
	if off, eq := FirstByteDifference([]byte("abc"), []byte("abc")); !eq || off != 3 {
		t.Fatalf("equal slices: off=%d eq=%v", off, eq)
	}
	off, eq := FirstByteDifference([]byte("abc"), []byte("axc"))
	if eq || off != 1 {
		t.Fatalf("diff at 1: off=%d eq=%v", off, eq)
	}
	off, eq = FirstByteDifference([]byte("abc"), []byte("abcd"))
	if eq || off != 3 {
		t.Fatalf("prefix length diff: off=%d eq=%v", off, eq)
	}
}

func TestNewNonce(t *testing.T) {
	n, err := NewNonce(32)
	if err != nil || len(n) != 32 {
		t.Fatalf("NewNonce(32): len=%d err=%v", len(n), err)
	}
	n2, _ := NewNonce(32)
	if bytes.Equal(n, n2) {
		t.Fatal("two random nonces were identical")
	}
	if _, err := NewNonce(0); err == nil {
		t.Fatal("NewNonce(0) should fail")
	}
}
