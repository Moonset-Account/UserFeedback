package channelbinding

import (
	"errors"
	"testing"
)

func TestAssembleFragments_ScatteredInterleavedAndDedup(t *testing.T) {
	extA := Extension{ID: "ext.flow-control", Version: 1, Data: patternBytes(0xA1, 40)}
	extB := Extension{ID: "ext.ack-window", Version: 2, Data: patternBytes(0xB2, 25)}

	fragsA, err := SplitExtension(extA, 7) // 6 pieces: 7*5 + 5
	if err != nil {
		t.Fatal(err)
	}
	fragsB, err := SplitExtension(extB, 5) // 5 pieces of 5
	if err != nil {
		t.Fatal(err)
	}
	if len(fragsA) != 6 || len(fragsB) != 5 {
		t.Fatalf("split sizes A=%d B=%d", len(fragsA), len(fragsB))
	}

	// Deterministic interleaved arrival order on the transport; B's first
	// fragment appears before A's, and indexes are deliberately out of order.
	wire := []Fragment{
		fragsB[0], fragsA[0],
		fragsB[1], fragsA[3], // A index 3 arrives early
		fragsB[2], fragsA[1],
		fragsB[3], fragsA[4],
		fragsB[4], fragsA[2],
		fragsA[5],
		// Retransmission of A index 2 with identical bytes: must collapse.
		fragsA[2],
	}

	assembled, err := AssembleFragments(wire)
	if err != nil {
		t.Fatalf("AssembleFragments: %v", err)
	}
	if len(assembled) != 2 {
		t.Fatalf("expected exactly 2 logical extensions, got %d", len(assembled))
	}
	byID := map[string]Extension{}
	for _, e := range assembled {
		byID[e.ID] = e
	}
	gotA, ok := byID[extA.ID]
	if !ok {
		t.Fatal("extA missing from assembly")
	}
	if gotA.Version != extA.Version || string(gotA.Data) != string(extA.Data) {
		t.Fatalf("extA reassembly mismatch: version=%d dataEqual=%v",
			gotA.Version, string(gotA.Data) == string(extA.Data))
	}
	gotB := byID[extB.ID]
	if gotB.Version != extB.Version || string(gotB.Data) != string(extB.Data) {
		t.Fatal("extB reassembly mismatch")
	}

	// AssembleFragments returns groups in first-fragment appearance order;
	// here extB's first fragment reached the wire first, so group order is
	// [extB, extA]. The binding's extension order is instead the joint
	// acknowledgment order established by transcript replay ([extA, extB]).
	if assembled[0].ID != extB.ID || assembled[1].ID != extA.ID {
		t.Fatalf("assembly group order = [%s, %s], want first-seen [ext.ack-window, ext.flow-control]",
			assembled[0].ID, assembled[1].ID)
	}

	// Binding-level proof: a context built from the scattered assembly in
	// acknowledgment order equals one built from the whole logical extensions.
	ackOrdered := []Extension{byID[extA.ID], byID[extB.ID]}
	fromFragments := mustNewContext(t, 1, ackOrdered)
	fromWhole := mustNewContext(t, 1, []Extension{extA, extB})
	if mustBind(t, fromFragments) != mustBind(t, fromWhole) {
		t.Fatal("fragment-assembled extensions produced a different binding")
	}

	// Reversing acknowledgment order must change the binding.
	reversed := mustNewContext(t, 1, []Extension{extB, extA})
	if mustBind(t, reversed) == mustBind(t, fromWhole) {
		t.Fatal("extension acknowledgment order did not affect the binding")
	}

	// Feeding the same logical extension twice still counts it once.
	dupLogical := mustNewContext(t, 1, []Extension{extA, extA, extB})
	if len(dupLogical.Extensions) != 2 {
		t.Fatalf("duplicate logical extension counted: %d extensions", len(dupLogical.Extensions))
	}
	if mustBind(t, dupLogical) != mustBind(t, fromWhole) {
		t.Fatal("repeated logical extension changed the binding")
	}
}

func TestAssembleFragments_ErrorClasses(t *testing.T) {
	good := Extension{ID: "e", Version: 1, Data: []byte("hello")}
	frags, _ := SplitExtension(good, 2) // indices 0,1,2 (data "he","ll","o")

	// Drop index 1 of "e": the reassembler must report the gap.
	withGap := []Fragment{frags[0], frags[2]}
	if _, err := AssembleFragments(withGap); !errors.Is(err, ErrFragmentIncomplete) {
		t.Fatalf("missing index err = %v, want ErrFragmentIncomplete", err)
	}

	conflictData := []Fragment{
		{ExtensionID: "e", Index: 0, Total: 2, Data: []byte("aa")},
		{ExtensionID: "e", Index: 0, Total: 2, Data: []byte("bb")},
		{ExtensionID: "e", Index: 1, Total: 2, Data: []byte("cc")},
	}
	if _, err := AssembleFragments(conflictData); !errors.Is(err, ErrFragmentConflict) {
		t.Fatalf("conflicting retransmit err = %v, want ErrFragmentConflict", err)
	}

	totalChange := []Fragment{
		{ExtensionID: "e", Index: 0, Total: 2, Data: []byte("aa")},
		{ExtensionID: "e", Index: 0, Total: 3, Data: []byte("aa")},
	}
	if _, err := AssembleFragments(totalChange); !errors.Is(err, ErrFragmentConflict) {
		t.Fatalf("total change err = %v, want ErrFragmentConflict", err)
	}

	versionChange := []Fragment{
		{ExtensionID: "e", Version: 1, Index: 0, Total: 1, Data: []byte("a")},
		{ExtensionID: "e", Version: 2, Index: 0, Total: 1, Data: []byte("a")},
	}
	if _, err := AssembleFragments(versionChange); !errors.Is(err, ErrFragmentConflict) {
		t.Fatalf("version change err = %v, want ErrFragmentConflict", err)
	}

	invalidIndex := []Fragment{{ExtensionID: "e", Index: 2, Total: 2, Data: nil}}
	if _, err := AssembleFragments(invalidIndex); !errors.Is(err, ErrFragmentInvalid) {
		t.Fatalf("index out of range err = %v, want ErrFragmentInvalid", err)
	}
	zeroTotal := []Fragment{{ExtensionID: "e", Index: 0, Total: 0}}
	if _, err := AssembleFragments(zeroTotal); !errors.Is(err, ErrFragmentInvalid) {
		t.Fatalf("zero total err = %v, want ErrFragmentInvalid", err)
	}
	emptyID := []Fragment{{Index: 0, Total: 1}}
	if _, err := AssembleFragments(emptyID); !errors.Is(err, ErrFragmentInvalid) {
		t.Fatalf("empty id err = %v, want ErrFragmentInvalid", err)
	}
}

func TestSplitExtension_RoundTrip(t *testing.T) {
	payload := patternBytes(0x77, 100)
	ex := Extension{ID: "x", Version: 3, Data: payload}
	for _, chunk := range []int{1, 2, 3, 7, 16, 100, 1000} {
		frags, err := SplitExtension(ex, chunk)
		if err != nil {
			t.Fatalf("chunk %d: %v", chunk, err)
		}
		assembled, err := AssembleFragments(frags)
		if err != nil {
			t.Fatalf("chunk %d reassemble: %v", chunk, err)
		}
		if len(assembled) != 1 || string(assembled[0].Data) != string(payload) {
			t.Fatalf("chunk %d round-trip mismatch", chunk)
		}
		for i, f := range frags {
			if f.Index != uint32(i) || f.Total != uint32(len(frags)) {
				t.Fatalf("chunk %d fragment %d indexing wrong", chunk, i)
			}
		}
	}

	empty := Extension{ID: "empty", Data: nil}
	frags, err := SplitExtension(empty, 8)
	if err != nil {
		t.Fatal(err)
	}
	if len(frags) != 1 || frags[0].Total != 1 {
		t.Fatalf("empty payload should produce one fragment, got %+v", frags)
	}
	if _, err := SplitExtension(ex, 0); err == nil {
		t.Fatal("SplitExtension with chunkSize 0 should fail")
	}
}
