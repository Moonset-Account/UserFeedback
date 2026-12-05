package rewrite

import "testing"

// White-box checks for checkpoint snapshot isolation and version handling
// that cannot be exercised through the external test package.
func TestCheckpointSaveIsDeepCopyAndRestoreValidatesVersion(t *testing.T) {
	reg := NewRegistry()
	reg.MustRegister(Rule{Name: "ab", Auto: LiteralPattern("ab"), Replacement: []byte("B")})
	tr := NewTransformer(reg)

	if _, err := tr.Feed([]byte("a")); err != nil {
		t.Fatal(err)
	}
	cp := tr.Save()
	if len(cp.pending) != 1 || cp.pending[0] != 'a' {
		t.Fatalf("unexpected checkpoint pending %q", cp.pending)
	}

	// Mutating the live pending buffer after Save must not alter the snapshot.
	tr.pending[0] = 'Z'
	if cp.pending[0] != 'a' {
		t.Fatal("Save did not deep-copy pending bytes")
	}

	// Restore copies out of the checkpoint, so later checkpoint reuse is safe.
	if err := tr.Restore(cp); err != nil {
		t.Fatal(err)
	}
	if tr.pending[0] != 'a' {
		t.Fatalf("Restore did not copy checkpoint bytes, pending=%q", tr.pending)
	}

	bad := Checkpoint{version: 42, pending: []byte("x")}
	if err := tr.Restore(bad); err == nil {
		t.Fatal("expected unsupported-version error")
	}
}

func TestCheckpointBinaryRejectsTruncatedAndBadMagic(t *testing.T) {
	cp := Checkpoint{version: checkpointVersion, pending: []byte("abc"), consumed: 7, ended: true}
	raw, err := cp.MarshalBinary()
	if err != nil {
		t.Fatal(err)
	}
	var decoded Checkpoint
	if err := decoded.UnmarshalBinary(raw); err != nil {
		t.Fatalf("round trip: %v", err)
	}
	if decoded.Consumed() != 7 || !decoded.Ended() || string(decoded.Pending()) != "abc" {
		t.Fatalf("decoded checkpoint mismatch: %+v", decoded)
	}

	var short Checkpoint
	if err := short.UnmarshalBinary(raw[:len(raw)-3]); err == nil {
		t.Fatal("expected error for truncated checkpoint")
	}

	tampered := append([]byte(nil), raw...)
	tampered[0] ^= 0xff
	var badMagic Checkpoint
	if err := badMagic.UnmarshalBinary(tampered); err == nil {
		t.Fatal("expected bad-magic error")
	}
}
