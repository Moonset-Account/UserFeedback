package consentring_test

import (
	"reflect"
	"sync"
	"testing"

	"consentring"
)

// newTestCache builds a cache with a guard where:
//   - consent-v1 grants "share" and "archive";
//   - consent-v2 grants only "archive" (adjacent blocks may differ);
//   - both purposes are currently active at save time.
func newTestCache(t *testing.T, capacity int) (*consentring.Cache, *consentring.ConsentGuard) {
	t.Helper()
	g := consentring.NewConsentGuard()
	g.RegisterVersion("consent-v1", "share", "archive")
	g.RegisterVersion("consent-v2", "archive")
	g.SetPurposeActive("share", true)
	g.SetPurposeActive("archive", true)
	c, err := consentring.NewCache(capacity, g)
	if err != nil {
		t.Fatalf("NewCache(%d): unexpected error: %v", capacity, err)
	}
	return c, g
}

// ramp returns n samples whose value at sequence start+i is start+i+1.
func ramp(start int64, n int) []int16 {
	s := make([]int16, n)
	for i := range s {
		s[i] = int16(start + int64(i) + 1)
	}
	return s
}

// assertPartition verifies the hard length invariant and that markers tile the
// clip exactly from offset 0 to len(Samples).
func assertPartition(t *testing.T, clip *consentring.Clip) {
	t.Helper()
	if clip == nil {
		t.Fatal("clip is nil")
	}
	if len(clip.Samples) != clip.Request.Length {
		t.Fatalf("len(Samples)=%d but Request.Length=%d (time length changed)",
			len(clip.Samples), clip.Request.Length)
	}
	covered := 0
	for i, m := range clip.Markers {
		if m.Offset != covered {
			t.Fatalf("marker[%d] starts at %d, expected %d; markers=%+v", i, m.Offset, covered, clip.Markers)
		}
		if m.Length <= 0 {
			t.Fatalf("marker[%d] has non-positive length %d", i, m.Length)
		}
		if m.Offset+m.Length > len(clip.Samples) {
			t.Fatalf("marker[%d] ends beyond samples: %+v", i, m)
		}
		covered += m.Length
	}
	if covered != len(clip.Samples) {
		t.Fatalf("markers cover %d samples but clip has %d", covered, len(clip.Samples))
	}
}

// reasonSlice expands markers into one reason per output sample.
func reasonSlice(clip *consentring.Clip) []consentring.Reason {
	out := make([]consentring.Reason, len(clip.Samples))
	for _, m := range clip.Markers {
		for i := m.Offset; i < m.Offset+m.Length; i++ {
			out[i] = m.Reason
		}
	}
	return out
}

func mustSave(t *testing.T, c *consentring.Cache, req consentring.SaveRequest) *consentring.Clip {
	t.Helper()
	clip, err := c.Save(req)
	if err != nil {
		t.Fatalf("Save(%+v): unexpected error: %v", req, err)
	}
	assertPartition(t, clip)
	return clip
}

func TestSaveNormalTwoAdjacentBlocks(t *testing.T) {
	c, _ := newTestCache(t, 16)

	if err := c.Write(consentring.Block{
		Instance: "boot-1", Channel: "mic", StartSeq: 0,
		Samples: []int16{1, 2, 3, 4, 5}, Consent: "consent-v1",
	}); err != nil {
		t.Fatal(err)
	}
	if err := c.Write(consentring.Block{
		Instance: "boot-1", Channel: "mic", StartSeq: 5,
		Samples: []int16{6, 7, 8, 9, 10}, Consent: "consent-v1",
	}); err != nil {
		t.Fatal(err)
	}

	clip := mustSave(t, c, consentring.SaveRequest{
		Instance: "boot-1", Channel: "mic", StartSeq: 0, Length: 10, Purpose: "share",
	})

	wantSamples := []int16{1, 2, 3, 4, 5, 6, 7, 8, 9, 10}
	if !reflect.DeepEqual(clip.Samples, wantSamples) {
		t.Fatalf("samples = %v, want %v", clip.Samples, wantSamples)
	}
	wantMarkers := []consentring.Marker{{Offset: 0, Length: 10, Reason: consentring.ReasonAllowed}}
	if !reflect.DeepEqual(clip.Markers, wantMarkers) {
		t.Fatalf("markers = %+v, want %+v", clip.Markers, wantMarkers)
	}
	for i, want := range []consentring.Reason{
		consentring.ReasonAllowed, consentring.ReasonAllowed,
		consentring.ReasonAllowed, consentring.ReasonAllowed,
		consentring.ReasonAllowed, consentring.ReasonAllowed,
		consentring.ReasonAllowed, consentring.ReasonAllowed,
		consentring.ReasonAllowed, consentring.ReasonAllowed,
	} {
		if got := clip.ReasonAt(i); got != want {
			t.Fatalf("ReasonAt(%d) = %q, want %q", i, got, want)
		}
	}
	if denied := clip.DeniedMarkers(); len(denied) != 0 {
		t.Fatalf("expected no denied markers, got %+v", denied)
	}
}

func TestSaveCrossTailWrapAndOverwritePreservesLength(t *testing.T) {
	// Capacity 8: a single 16-sample block wraps exactly one full lap.
	c, _ := newTestCache(t, 8)
	if err := c.Write(consentring.Block{
		Instance: "boot-1", Channel: "mic", StartSeq: 0,
		Samples: ramp(0, 16), // seq s -> value s+1
		Consent: "consent-v1",
	}); err != nil {
		t.Fatal(err)
	}

	// Request [4, 12): sequences 4..7 were overwritten by sequences 12..15
	// sitting in the same slots; sequences 8..11 are live across the wrap.
	clip := mustSave(t, c, consentring.SaveRequest{
		Instance: "boot-1", Channel: "mic", StartSeq: 4, Length: 8, Purpose: "share",
	})
	wantSamples := []int16{0, 0, 0, 0, 9, 10, 11, 12}
	if !reflect.DeepEqual(clip.Samples, wantSamples) {
		t.Fatalf("cross-tail samples = %v, want %v", clip.Samples, wantSamples)
	}
	wantMarkers := []consentring.Marker{
		{Offset: 0, Length: 4, Reason: consentring.ReasonUnavailable},
		{Offset: 4, Length: 4, Reason: consentring.ReasonAllowed},
	}
	if !reflect.DeepEqual(clip.Markers, wantMarkers) {
		t.Fatalf("cross-tail markers = %+v, want %+v", clip.Markers, wantMarkers)
	}
	wantReasons := []consentring.Reason{
		consentring.ReasonUnavailable, consentring.ReasonUnavailable,
		consentring.ReasonUnavailable, consentring.ReasonUnavailable,
		consentring.ReasonAllowed, consentring.ReasonAllowed,
		consentring.ReasonAllowed, consentring.ReasonAllowed,
	}
	if got := reasonSlice(clip); !reflect.DeepEqual(got, wantReasons) {
		t.Fatalf("reasons = %v, want %v", got, wantReasons)
	}

	// A full [0,16) request keeps the exact 16-sample time length; the
	// first lap is evicted silence, the second lap is real audio.
	full := mustSave(t, c, consentring.SaveRequest{
		Instance: "boot-1", Channel: "mic", StartSeq: 0, Length: 16, Purpose: "share",
	})
	wantFull := make([]int16, 16)
	for seq := 8; seq < 16; seq++ {
		wantFull[seq] = int16(seq + 1)
	}
	if !reflect.DeepEqual(full.Samples, wantFull) {
		t.Fatalf("full-range samples = %v, want %v", full.Samples, wantFull)
	}
	if len(full.Samples) != 16 {
		t.Fatalf("full range length = %d, want 16", len(full.Samples))
	}
}

func TestSaveWrapMappingWithAllPositionsLiveAcrossPhysicalEnd(t *testing.T) {
	// Write exactly one capacity window starting mid-array: sequences 5..12
	// occupy slots 5,6,7,0,1,2,3,4. A request crossing the physical array tail
	// must read every sample correctly through the modulo mapping.
	c, _ := newTestCache(t, 8)
	if err := c.Write(consentring.Block{
		Instance: "boot-1", Channel: "mic", StartSeq: 5,
		Samples: ramp(5, 8), // values 6..13 at seq 5..12
		Consent: "consent-v1",
	}); err != nil {
		t.Fatal(err)
	}
	clip := mustSave(t, c, consentring.SaveRequest{
		Instance: "boot-1", Channel: "mic", StartSeq: 5, Length: 8, Purpose: "share",
	})
	want := []int16{6, 7, 8, 9, 10, 11, 12, 13}
	if !reflect.DeepEqual(clip.Samples, want) {
		t.Fatalf("wrap-across-end samples = %v, want %v", clip.Samples, want)
	}
	if len(clip.Markers) != 1 || clip.Markers[0].Reason != consentring.ReasonAllowed {
		t.Fatalf("expected one allowed marker, got %+v", clip.Markers)
	}
}

func TestSaveOverwriteSameSequenceUsesNewBlockConsent(t *testing.T) {
	c, _ := newTestCache(t, 16)

	// First block owns sequences 0..3 under consent-v1 (grants share).
	if err := c.Write(consentring.Block{
		Instance: "boot-1", Channel: "mic", StartSeq: 0,
		Samples: []int16{10, 20, 30, 40}, Consent: "consent-v1",
	}); err != nil {
		t.Fatal(err)
	}
	// Overwrite sequences 1..2 with a block captured under consent-v2,
	// which does not grant "share".
	if err := c.Write(consentring.Block{
		Instance: "boot-1", Channel: "mic", StartSeq: 1,
		Samples: []int16{200, 300}, Consent: "consent-v2",
	}); err != nil {
		t.Fatal(err)
	}

	clip := mustSave(t, c, consentring.SaveRequest{
		Instance: "boot-1", Channel: "mic", StartSeq: 0, Length: 4, Purpose: "share",
	})
	// seq0/seq3 keep v1 audio; overwritten seq1/seq2 are silence with the
	// new block's consent version reported as marker detail.
	wantSamples := []int16{10, 0, 0, 40}
	if !reflect.DeepEqual(clip.Samples, wantSamples) {
		t.Fatalf("overwrite samples = %v, want %v", clip.Samples, wantSamples)
	}
	wantMarkers := []consentring.Marker{
		{Offset: 0, Length: 1, Reason: consentring.ReasonAllowed},
		{Offset: 1, Length: 2, Reason: consentring.ReasonCaptureConsent, Detail: "consent-v2"},
		{Offset: 3, Length: 1, Reason: consentring.ReasonAllowed},
	}
	if !reflect.DeepEqual(clip.Markers, wantMarkers) {
		t.Fatalf("overwrite markers = %+v, want %+v", clip.Markers, wantMarkers)
	}
}

func TestSaveAdjacentBlocksDifferentAuthorization(t *testing.T) {
	c, _ := newTestCache(t, 32)

	if err := c.Write(consentring.Block{
		Instance: "boot-1", Channel: "mic", StartSeq: 0,
		Samples: ramp(0, 5), Consent: "consent-v1", // grants share
	}); err != nil {
		t.Fatal(err)
	}
	if err := c.Write(consentring.Block{
		Instance: "boot-1", Channel: "mic", StartSeq: 5,
		Samples: ramp(5, 5), Consent: "consent-v2", // does not grant share
	}); err != nil {
		t.Fatal(err)
	}

	// Request "share": the two adjacent blocks have different authorization,
	// so the clip is split at the exact block boundary and the second half
	// is fixed-length silence. Total length stays 10.
	clip := mustSave(t, c, consentring.SaveRequest{
		Instance: "boot-1", Channel: "mic", StartSeq: 0, Length: 10, Purpose: "share",
	})
	wantSamples := []int16{1, 2, 3, 4, 5, 0, 0, 0, 0, 0}
	if !reflect.DeepEqual(clip.Samples, wantSamples) {
		t.Fatalf("adjacent-auth share samples = %v, want %v", clip.Samples, wantSamples)
	}
	wantMarkers := []consentring.Marker{
		{Offset: 0, Length: 5, Reason: consentring.ReasonAllowed},
		{Offset: 5, Length: 5, Reason: consentring.ReasonCaptureConsent, Detail: "consent-v2"},
	}
	if !reflect.DeepEqual(clip.Markers, wantMarkers) {
		t.Fatalf("adjacent-auth markers = %+v, want %+v", clip.Markers, wantMarkers)
	}

	// Request "archive", which both versions granted: the whole interval is
	// valid and the original time length/audio is restored.
	archive := mustSave(t, c, consentring.SaveRequest{
		Instance: "boot-1", Channel: "mic", StartSeq: 0, Length: 10, Purpose: "archive",
	})
	wantArchive := []int16{1, 2, 3, 4, 5, 6, 7, 8, 9, 10}
	if !reflect.DeepEqual(archive.Samples, wantArchive) {
		t.Fatalf("archive samples = %v, want %v", archive.Samples, wantArchive)
	}
	if len(archive.Markers) != 1 || archive.Markers[0].Reason != consentring.ReasonAllowed {
		t.Fatalf("archive markers = %+v, want single allowed", archive.Markers)
	}
}

func TestSaveTwoGatesCaptureVersionAndCurrentPurpose(t *testing.T) {
	t.Run("capture version denies even when purpose active", func(t *testing.T) {
		c, g := newTestCache(t, 16)
		if err := c.Write(consentring.Block{
			Instance: "d", Channel: "c", StartSeq: 0,
			Samples: []int16{1, 2, 3}, Consent: "consent-v2",
		}); err != nil {
			t.Fatal(err)
		}
		if !g.PurposeActive("share") {
			t.Fatal("precondition: share should be active")
		}
		clip := mustSave(t, c, consentring.SaveRequest{
			Instance: "d", Channel: "c", StartSeq: 0, Length: 3, Purpose: "share",
		})
		if !reflect.DeepEqual(clip.Samples, []int16{0, 0, 0}) {
			t.Fatalf("samples = %v, want silence", clip.Samples)
		}
		if len(clip.Markers) != 1 || clip.Markers[0].Reason != consentring.ReasonCaptureConsent {
			t.Fatalf("markers = %+v, want single capture-consent-denied", clip.Markers)
		}
	})

	t.Run("save-time inactive denies even when capture version granted", func(t *testing.T) {
		c, g := newTestCache(t, 16)
		if err := c.Write(consentring.Block{
			Instance: "d", Channel: "c", StartSeq: 0,
			Samples: []int16{1, 2, 3}, Consent: "consent-v1",
		}); err != nil {
			t.Fatal(err)
		}
		g.SetPurposeActive("share", false)
		clip := mustSave(t, c, consentring.SaveRequest{
			Instance: "d", Channel: "c", StartSeq: 0, Length: 3, Purpose: "share",
		})
		if !reflect.DeepEqual(clip.Samples, []int16{0, 0, 0}) {
			t.Fatalf("samples = %v, want silence", clip.Samples)
		}
		want := []consentring.Marker{{Offset: 0, Length: 3, Reason: consentring.ReasonPurposeInactive}}
		if !reflect.DeepEqual(clip.Markers, want) {
			t.Fatalf("markers = %+v, want %+v", clip.Markers, want)
		}
	})

	t.Run("unknown recorded version is denied by capture gate", func(t *testing.T) {
		c, _ := newTestCache(t, 16)
		if err := c.Write(consentring.Block{
			Instance: "d", Channel: "c", StartSeq: 0,
			Samples: []int16{7}, Consent: "never-registered",
		}); err != nil {
			t.Fatal(err)
		}
		clip := mustSave(t, c, consentring.SaveRequest{
			Instance: "d", Channel: "c", StartSeq: 0, Length: 1, Purpose: "share",
		})
		if clip.Samples[0] != 0 {
			t.Fatalf("unknown version sample = %d, want silence", clip.Samples[0])
		}
		if clip.Markers[0].Reason != consentring.ReasonCaptureConsent || clip.Markers[0].Detail != "never-registered" {
			t.Fatalf("marker = %+v, want capture-consent-denied with version detail", clip.Markers[0])
		}
	})

	t.Run("both gates pass keeps audio", func(t *testing.T) {
		c, _ := newTestCache(t, 16)
		if err := c.Write(consentring.Block{
			Instance: "d", Channel: "c", StartSeq: 0,
			Samples: []int16{42}, Consent: "consent-v1",
		}); err != nil {
			t.Fatal(err)
		}
		clip := mustSave(t, c, consentring.SaveRequest{
			Instance: "d", Channel: "c", StartSeq: 0, Length: 1, Purpose: "share",
		})
		if clip.Samples[0] != 42 || clip.Markers[0].Reason != consentring.ReasonAllowed {
			t.Fatalf("unexpected clip: samples=%v markers=%+v", clip.Samples, clip.Markers)
		}
	})
}

func TestRevocationChannelOnlyLeavesOtherChannelUntouched(t *testing.T) {
	c, g := newTestCache(t, 16)
	if err := c.Write(consentring.Block{
		Instance: "boot-1", Channel: "left", StartSeq: 0,
		Samples: []int16{1, 2, 3, 4, 5, 6}, Consent: "consent-v1",
	}); err != nil {
		t.Fatal(err)
	}
	if err := c.Write(consentring.Block{
		Instance: "boot-1", Channel: "right", StartSeq: 0,
		Samples: []int16{101, 102, 103, 104, 105, 106}, Consent: "consent-v1",
	}); err != nil {
		t.Fatal(err)
	}

	id := g.Revoke(consentring.Revocation{
		ID: "revoke-right-channel", Instance: "boot-1", Channel: "right",
	})
	if id != "revoke-right-channel" {
		t.Fatalf("Revoke returned id %q", id)
	}

	left := mustSave(t, c, consentring.SaveRequest{
		Instance: "boot-1", Channel: "left", StartSeq: 0, Length: 6, Purpose: "share",
	})
	if !reflect.DeepEqual(left.Samples, []int16{1, 2, 3, 4, 5, 6}) {
		t.Fatalf("left samples = %v, want original", left.Samples)
	}
	if len(left.Markers) != 1 || left.Markers[0].Reason != consentring.ReasonAllowed {
		t.Fatalf("left markers = %+v, want allowed", left.Markers)
	}

	right := mustSave(t, c, consentring.SaveRequest{
		Instance: "boot-1", Channel: "right", StartSeq: 0, Length: 6, Purpose: "share",
	})
	if !reflect.DeepEqual(right.Samples, []int16{0, 0, 0, 0, 0, 0}) {
		t.Fatalf("right samples = %v, want fixed silence", right.Samples)
	}
	wantMarkers := []consentring.Marker{{
		Offset: 0, Length: 6, Reason: consentring.ReasonRevoked, Detail: "revoke-right-channel",
	}}
	if !reflect.DeepEqual(right.Markers, wantMarkers) {
		t.Fatalf("right markers = %+v, want %+v", right.Markers, wantMarkers)
	}
}

func TestRevocationSeqRangeOnlySplitsInsideAndAcrossBlocks(t *testing.T) {
	c, g := newTestCache(t, 32)

	// Two adjacent blocks per channel: [0,4) and [4,8). The revoked interval
	// [2,6) cuts through both blocks and crosses their boundary at seq 4.
	writeChannel := func(ch consentring.ChannelID, first, second []int16) {
		t.Helper()
		if err := c.Write(consentring.Block{
			Instance: "boot-1", Channel: ch, StartSeq: 0,
			Samples: first, Consent: "consent-v1",
		}); err != nil {
			t.Fatal(err)
		}
		if err := c.Write(consentring.Block{
			Instance: "boot-1", Channel: ch, StartSeq: 4,
			Samples: second, Consent: "consent-v1",
		}); err != nil {
			t.Fatal(err)
		}
	}
	writeChannel("left", []int16{1, 2, 3, 4}, []int16{10, 11, 12, 13})
	writeChannel("right", []int16{100, 101, 102, 103}, []int16{200, 201, 202, 203})

	g.Revoke(consentring.Revocation{
		ID: "revoke-seq-2-to-6", Instance: "boot-1",
		Range: &consentring.SeqRange{Start: 2, End: 6}, // Channel empty => every channel
	})

	wantMarkers := []consentring.Marker{
		{Offset: 0, Length: 2, Reason: consentring.ReasonAllowed},
		{Offset: 2, Length: 4, Reason: consentring.ReasonRevoked, Detail: "revoke-seq-2-to-6"},
		{Offset: 6, Length: 2, Reason: consentring.ReasonAllowed},
	}

	left := mustSave(t, c, consentring.SaveRequest{
		Instance: "boot-1", Channel: "left", StartSeq: 0, Length: 8, Purpose: "share",
	})
	if !reflect.DeepEqual(left.Samples, []int16{1, 2, 0, 0, 0, 0, 12, 13}) {
		t.Fatalf("left samples = %v", left.Samples)
	}
	if !reflect.DeepEqual(left.Markers, wantMarkers) {
		t.Fatalf("left markers = %+v, want %+v", left.Markers, wantMarkers)
	}

	right := mustSave(t, c, consentring.SaveRequest{
		Instance: "boot-1", Channel: "right", StartSeq: 0, Length: 8, Purpose: "share",
	})
	if !reflect.DeepEqual(right.Samples, []int16{100, 101, 0, 0, 0, 0, 202, 203}) {
		t.Fatalf("right samples = %v", right.Samples)
	}
	if !reflect.DeepEqual(right.Markers, wantMarkers) {
		t.Fatalf("right markers = %+v, want %+v", right.Markers, wantMarkers)
	}

	// Half-open boundary: [0,1) revokes exactly sequence 0.
	g.Revoke(consentring.Revocation{
		ID: "revoke-seq-0", Instance: "boot-1", Channel: "left",
		Range: &consentring.SeqRange{Start: 0, End: 1},
	})
	boundary := mustSave(t, c, consentring.SaveRequest{
		Instance: "boot-1", Channel: "left", StartSeq: 0, Length: 8, Purpose: "share",
	})
	// seq0 now revoked (newest matching rule wins detail); seq2..5 still
	// revoked by the interval rule; seq1,6,7 allowed.
	if boundary.Samples[0] != 0 || boundary.Markers[0].Reason != consentring.ReasonRevoked ||
		boundary.Markers[0].Detail != "revoke-seq-0" || boundary.Markers[0].Length != 1 {
		t.Fatalf("boundary marker at seq0 wrong: samples=%v markers=%+v", boundary.Samples, boundary.Markers)
	}
}

func TestRevocationPurposeScoped(t *testing.T) {
	c, g := newTestCache(t, 8)
	if err := c.Write(consentring.Block{
		Instance: "d", Channel: "c", StartSeq: 0,
		Samples: []int16{1, 2}, Consent: "consent-v1",
	}); err != nil {
		t.Fatal(err)
	}
	g.Revoke(consentring.Revocation{ID: "rev-share-only", Instance: "d", Purpose: "share"})

	share := mustSave(t, c, consentring.SaveRequest{
		Instance: "d", Channel: "c", StartSeq: 0, Length: 2, Purpose: "share",
	})
	if share.Markers[0].Reason != consentring.ReasonRevoked || share.Markers[0].Detail != "rev-share-only" {
		t.Fatalf("share should be revoked: %+v", share.Markers)
	}
	archive := mustSave(t, c, consentring.SaveRequest{
		Instance: "d", Channel: "c", StartSeq: 0, Length: 2, Purpose: "archive",
	})
	if !reflect.DeepEqual(archive.Samples, []int16{1, 2}) || archive.Markers[0].Reason != consentring.ReasonAllowed {
		t.Fatalf("archive should remain allowed: samples=%v markers=%+v", archive.Samples, archive.Markers)
	}
}

func TestInstanceRestartSequenceRestartsAndCacheIsolation(t *testing.T) {
	c, g := newTestCache(t, 4)

	// Old boot epoch writes sequences from zero.
	if err := c.Write(consentring.Block{
		Instance: "boot-1", Channel: "mic", StartSeq: 0,
		Samples: []int16{10, 11, 12, 13}, Consent: "consent-v1",
	}); err != nil {
		t.Fatal(err)
	}
	// Device restart: new instance id, sequence numbering again from zero,
	// different samples that would collide modulo the small capacity.
	if err := c.Write(consentring.Block{
		Instance: "boot-2", Channel: "mic", StartSeq: 0,
		Samples: []int16{20, 21, 22, 23}, Consent: "consent-v1",
	}); err != nil {
		t.Fatal(err)
	}

	newBoot := mustSave(t, c, consentring.SaveRequest{
		Instance: "boot-2", Channel: "mic", StartSeq: 0, Length: 4, Purpose: "share",
	})
	if !reflect.DeepEqual(newBoot.Samples, []int16{20, 21, 22, 23}) {
		t.Fatalf("new instance read old cache data: samples=%v", newBoot.Samples)
	}

	oldBoot := mustSave(t, c, consentring.SaveRequest{
		Instance: "boot-1", Channel: "mic", StartSeq: 0, Length: 4, Purpose: "share",
	})
	if !reflect.DeepEqual(oldBoot.Samples, []int16{10, 11, 12, 13}) {
		t.Fatalf("old instance cache changed: samples=%v", oldBoot.Samples)
	}

	// A save request for an instance that never existed gets whole-clip
	// markers and exact silence, never data from another instance.
	unknown := mustSave(t, c, consentring.SaveRequest{
		Instance: "boot-9", Channel: "mic", StartSeq: 0, Length: 4, Purpose: "share",
	})
	if !reflect.DeepEqual(unknown.Samples, []int16{0, 0, 0, 0}) {
		t.Fatalf("unknown instance samples = %v", unknown.Samples)
	}
	if want := ([]consentring.Marker{{Offset: 0, Length: 4, Reason: consentring.ReasonUnknownInstance}}); !reflect.DeepEqual(unknown.Markers, want) {
		t.Fatalf("unknown instance markers = %+v, want %+v", unknown.Markers, want)
	}

	// Requesting beyond boot-2's written window keeps length and marks the
	// never-written tail unavailable; old boot-1 slots must not leak.
	long := mustSave(t, c, consentring.SaveRequest{
		Instance: "boot-2", Channel: "mic", StartSeq: 0, Length: 8, Purpose: "share",
	})
	if !reflect.DeepEqual(long.Samples, []int16{20, 21, 22, 23, 0, 0, 0, 0}) {
		t.Fatalf("boot-2 long samples = %v", long.Samples)
	}
	if want := []consentring.Marker{
		{Offset: 0, Length: 4, Reason: consentring.ReasonAllowed},
		{Offset: 4, Length: 4, Reason: consentring.ReasonUnavailable},
	}; !reflect.DeepEqual(long.Markers, want) {
		t.Fatalf("boot-2 long markers = %+v, want %+v", long.Markers, want)
	}

	// A revocation scoped to the old instance must not touch the new one.
	g.Revoke(consentring.Revocation{ID: "rev-old-boot", Instance: "boot-1", Channel: "mic"})
	afterRevokeNew := mustSave(t, c, consentring.SaveRequest{
		Instance: "boot-2", Channel: "mic", StartSeq: 0, Length: 4, Purpose: "share",
	})
	if afterRevokeNew.Markers[0].Reason != consentring.ReasonAllowed {
		t.Fatalf("new instance affected by old-instance revocation: %+v", afterRevokeNew.Markers)
	}
	afterRevokeOld := mustSave(t, c, consentring.SaveRequest{
		Instance: "boot-1", Channel: "mic", StartSeq: 0, Length: 4, Purpose: "share",
	})
	if afterRevokeOld.Markers[0].Reason != consentring.ReasonRevoked ||
		afterRevokeOld.Markers[0].Detail != "rev-old-boot" {
		t.Fatalf("old instance should be revoked: %+v", afterRevokeOld.Markers)
	}

	// Dropping the old epoch removes it entirely; new instance remains.
	c.DropInstance("boot-1")
	if c.InstanceExists("boot-1") {
		t.Fatal("DropInstance did not remove boot-1")
	}
	dropped := mustSave(t, c, consentring.SaveRequest{
		Instance: "boot-1", Channel: "mic", StartSeq: 0, Length: 2, Purpose: "share",
	})
	if dropped.Markers[0].Reason != consentring.ReasonUnknownInstance {
		t.Fatalf("dropped instance should be unknown: %+v", dropped.Markers)
	}
}

func TestSaveUnknownChannelMarker(t *testing.T) {
	c, _ := newTestCache(t, 8)
	if err := c.Write(consentring.Block{
		Instance: "d", Channel: "left", StartSeq: 0,
		Samples: []int16{1, 2}, Consent: "consent-v1",
	}); err != nil {
		t.Fatal(err)
	}
	clip := mustSave(t, c, consentring.SaveRequest{
		Instance: "d", Channel: "missing", StartSeq: 0, Length: 2, Purpose: "share",
	})
	if !reflect.DeepEqual(clip.Samples, []int16{0, 0}) {
		t.Fatalf("samples = %v", clip.Samples)
	}
	want := []consentring.Marker{{Offset: 0, Length: 2, Reason: consentring.ReasonUnknownChannel}}
	if !reflect.DeepEqual(clip.Markers, want) {
		t.Fatalf("markers = %+v, want %+v", clip.Markers, want)
	}
}

func TestSaveChannelsMultiTrackPreservesLength(t *testing.T) {
	c, _ := newTestCache(t, 16)
	if err := c.Write(consentring.Block{
		Instance: "d", Channel: "L", StartSeq: 0,
		Samples: []int16{1, 2, 3, 4}, Consent: "consent-v1",
	}); err != nil {
		t.Fatal(err)
	}
	if err := c.Write(consentring.Block{
		Instance: "d", Channel: "R", StartSeq: 0,
		Samples: []int16{10, 20, 30, 40}, Consent: "consent-v1",
	}); err != nil {
		t.Fatal(err)
	}

	multi, err := c.SaveChannels(consentring.MultiSaveRequest{
		Instance: "d", Purpose: "share", StartSeq: 0, Length: 4,
		Channels: []consentring.ChannelID{"L", "R"},
	})
	if err != nil {
		t.Fatalf("SaveChannels: %v", err)
	}
	if len(multi.Tracks) != 2 {
		t.Fatalf("tracks = %d, want 2", len(multi.Tracks))
	}
	if multi.Tracks[0].Channel != "L" || !reflect.DeepEqual(multi.Tracks[0].Clip.Samples, []int16{1, 2, 3, 4}) {
		t.Fatalf("track L wrong: %+v", multi.Tracks[0])
	}
	if multi.Tracks[1].Channel != "R" || !reflect.DeepEqual(multi.Tracks[1].Clip.Samples, []int16{10, 20, 30, 40}) {
		t.Fatalf("track R wrong: %+v", multi.Tracks[1])
	}
	for _, tr := range multi.Tracks {
		assertPartition(t, tr.Clip)
	}

	if _, err := c.SaveChannels(consentring.MultiSaveRequest{
		Instance: "d", Purpose: "share", Length: 4,
	}); err == nil {
		t.Fatal("expected error for empty Channels")
	}
	if _, err := c.SaveChannels(consentring.MultiSaveRequest{
		Instance: "d", Purpose: "share", Length: 4,
		Channels: []consentring.ChannelID{"L", "L"},
	}); err == nil {
		t.Fatal("expected error for duplicate Channels")
	}
}

func TestValidationErrors(t *testing.T) {
	g := consentring.NewConsentGuard()
	if _, err := consentring.NewCache(0, g); err == nil {
		t.Fatal("NewCache(0) should fail")
	}
	if _, err := consentring.NewCache(4, nil); err == nil {
		t.Fatal("NewCache(nil guard) should fail")
	}
	c, err := consentring.NewCache(4, g)
	if err != nil {
		t.Fatal(err)
	}

	badBlocks := []consentring.Block{
		{Instance: "", Channel: "c", StartSeq: 0, Samples: []int16{1}, Consent: "v"},
		{Instance: "d", Channel: "", StartSeq: 0, Samples: []int16{1}, Consent: "v"},
		{Instance: "d", Channel: "c", StartSeq: 0, Samples: []int16{1}, Consent: ""},
		{Instance: "d", Channel: "c", StartSeq: -1, Samples: []int16{1}, Consent: "v"},
		{Instance: "d", Channel: "c", StartSeq: 0, Samples: []int16{}, Consent: "v"},
		{Instance: "d", Channel: "c", StartSeq: 0, Samples: nil, Consent: "v"},
	}
	for i, b := range badBlocks {
		if err := c.Write(b); err == nil {
			t.Fatalf("bad block #%d should fail: %+v", i, b)
		}
	}

	badRequests := []consentring.SaveRequest{
		{Instance: "", Channel: "c", StartSeq: 0, Length: 1, Purpose: "share"},
		{Instance: "d", Channel: "", StartSeq: 0, Length: 1, Purpose: "share"},
		{Instance: "d", Channel: "c", StartSeq: 0, Length: 1, Purpose: ""},
		{Instance: "d", Channel: "c", StartSeq: -1, Length: 1, Purpose: "share"},
		{Instance: "d", Channel: "c", StartSeq: 0, Length: 0, Purpose: "share"},
		{Instance: "d", Channel: "c", StartSeq: 0, Length: -3, Purpose: "share"},
	}
	for i, req := range badRequests {
		clip, err := c.Save(req)
		if err == nil {
			t.Fatalf("bad request #%d should fail: %+v (clip=%+v)", i, req, clip)
		}
		if clip != nil {
			t.Fatalf("bad request #%d returned non-nil clip", i)
		}
	}
}

func TestWriteDefensiveCopy(t *testing.T) {
	c, _ := newTestCache(t, 8)
	src := []int16{1, 2, 3}
	b := consentring.Block{
		Instance: "d", Channel: "c", StartSeq: 0, Samples: src, Consent: "consent-v1",
	}
	if err := c.Write(b); err != nil {
		t.Fatal(err)
	}
	src[0] = 999
	src[1] = 998
	clip := mustSave(t, c, consentring.SaveRequest{
		Instance: "d", Channel: "c", StartSeq: 0, Length: 3, Purpose: "share",
	})
	if !reflect.DeepEqual(clip.Samples, []int16{1, 2, 3}) {
		t.Fatalf("cache aliases caller slice: samples=%v", clip.Samples)
	}
}

func TestConcurrentWriteSaveAndRevoke(t *testing.T) {
	c, g := newTestCache(t, 64)

	var wg sync.WaitGroup
	for w := 0; w < 4; w++ {
		wg.Add(1)
		go func(w int) {
			defer wg.Done()
			inst := consentring.InstanceID("boot-c" + string(rune('0'+w)))
			for b := 0; b < 20; b++ {
				start := int64(b * 16)
				_ = c.Write(consentring.Block{
					Instance: inst, Channel: "mic", StartSeq: start,
					Samples: ramp(start, 16), Consent: "consent-v1",
				})
			}
		}(w)
	}
	for s := 0; s < 4; s++ {
		wg.Add(1)
		go func(s int) {
			defer wg.Done()
			for i := 0; i < 100; i++ {
				req := consentring.SaveRequest{
					Instance: consentring.InstanceID("boot-c" + string(rune('0'+s%4))),
					Channel:  "mic",
					StartSeq: int64((i % 8) * 8),
					Length:   32,
					Purpose:  "share",
				}
				clip, err := c.Save(req)
				if err != nil {
					t.Errorf("concurrent Save: %v", err)
					return
				}
				if len(clip.Samples) != 32 {
					t.Errorf("concurrent clip length = %d, want 32", len(clip.Samples))
					return
				}
				assertPartition(t, clip)
			}
		}(s)
	}
	wg.Add(1)
	go func() {
		defer wg.Done()
		for i := 0; i < 10; i++ {
			g.Revoke(consentring.Revocation{
				ID:      "concurrent-rev",
				Channel: "mic",
				Range:   &consentring.SeqRange{Start: int64(i * 7), End: int64(i*7 + 3)},
			})
		}
	}()
	wg.Wait()
}
