package cabinet

import (
	"bytes"
	"errors"
	"fmt"
	"io"
	mathrand "math/rand"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"testing"
)

// ---------------------------------------------------------------------------
// Physical read-range recording: a small read must touch only the involved
// segment frames plus metadata, never the unrelated bulk ciphertext.
// ---------------------------------------------------------------------------

func TestPhysicalReadAccountingSmallRange(t *testing.T) {
	const segSize int64 = 64
	const n = 4096 // exactly 64 full segments of 64 plaintext bytes
	keys := mustKeySet(t)
	c, store, log := newTestCabinet(t, "physical-small", keys, segSize)
	content := deterministicContent(n, 11)
	info := mustSeal(t, c, content)
	if info.SegmentCount != n/int(segSize) {
		t.Fatalf("segment count = %d, want %d", info.SegmentCount, n/int(segSize))
	}
	frameBytesPerSeg := int64(nonceSize+gcmTagSize) + segSize // 92
	var totalFrameBytes int64
	for _, s := range info.Segments {
		totalFrameBytes += s.FrameLen
		if s.FrameLen != frameBytesPerSeg {
			t.Fatalf("frame %d len = %d, want %d", s.Seq, s.FrameLen, frameBytesPerSeg)
		}
	}

	log.Reset()
	// Plaintext [200,220) lies entirely inside segment 3, whose plaintext
	// interval is [192,256) with 64-byte segments.
	got, err := c.ReadRange(200, 220)
	if err != nil {
		t.Fatalf("ReadRange(200,220): %v", err)
	}
	if !bytes.Equal(got, content[200:220]) {
		t.Fatal("small range content mismatch")
	}

	events := log.Events()
	if len(events) < 3 {
		t.Fatalf("expected trailer+directory+segment events, got %d: %+v", len(events), events)
	}
	if events[0].Kind != ReadKindTrailer || events[1].Kind != ReadKindDirectory {
		t.Fatalf("read order must verify trailer then directory first, got %s then %s",
			events[0].Kind, events[1].Kind)
	}
	segEvents := log.SegmentEvents()
	if len(segEvents) != 1 {
		t.Fatalf("small range must read exactly 1 segment frame, got %d events: %+v",
			len(segEvents), segEvents)
	}
	ev := segEvents[0]
	if ev.SegmentSeq != 3 {
		t.Errorf("read segment seq = %d, want 3", ev.SegmentSeq)
	}
	if ev.Version != info.Version {
		t.Errorf("segment event version = %d, want %d", ev.Version, info.Version)
	}
	wantLayout := info.Segments[3]
	if ev.Offset != wantLayout.Offset || ev.Size != wantLayout.FrameLen {
		t.Errorf("segment read range = [%d,%d) (size %d), want [%d,%d) (size %d)",
			ev.Offset, ev.Offset+ev.Size, ev.Size,
			wantLayout.Offset, wantLayout.Offset+wantLayout.FrameLen, wantLayout.FrameLen)
	}
	if !ev.OK {
		t.Error("recorded segment read was not OK")
	}

	segmentBytes := log.SegmentBytesRead()
	if segmentBytes != frameBytesPerSeg {
		t.Errorf("ciphertext bytes physically read = %d, want one frame %d",
			segmentBytes, frameBytesPerSeg)
	}
	if segmentBytes >= totalFrameBytes {
		t.Errorf("small read touched %d segment bytes; total ciphertext frames = %d",
			segmentBytes, totalFrameBytes)
	}
	if ratio := float64(segmentBytes) / float64(totalFrameBytes); ratio > 0.05 {
		t.Errorf("small read touched %.1f%% of all ciphertext, expected < 5%%", ratio*100)
	}

	// The raw tracker wrapper must independently see the same narrow pattern.
	rawLog := NewReadLog()
	tracked := &TrackedStore{Store: store, Tracker: rawLog}
	rawCab, err := Open("physical-small", keys, tracked, WithSegmentSize(segSize))
	if err != nil {
		t.Fatalf("Open with TrackedStore: %v", err)
	}
	rawLog.Reset()
	if _, err := rawCab.ReadRange(200, 220); err != nil {
		t.Fatalf("raw-tracked read: %v", err)
	}
	regionStart := info.Segments[0].Offset
	regionEnd := info.Segments[len(info.Segments)-1].Offset +
		info.Segments[len(info.Segments)-1].FrameLen
	var rawSegmentReads []ReadEvent
	for _, e := range rawLog.Events() {
		if e.Kind != ReadKindRaw {
			continue
		}
		if e.Offset >= regionStart && e.Offset+e.Size <= regionEnd {
			rawSegmentReads = append(rawSegmentReads, e)
		}
	}
	if len(rawSegmentReads) != 1 {
		t.Fatalf("raw reads inside segment region = %d, want exactly 1: %+v",
			len(rawSegmentReads), rawSegmentReads)
	}
	r := rawSegmentReads[0]
	if r.Offset != wantLayout.Offset || r.Size != wantLayout.FrameLen {
		t.Errorf("raw segment read = [%d,%d), want frame [%d,%d)",
			r.Offset, r.Offset+r.Size, wantLayout.Offset, wantLayout.Offset+wantLayout.FrameLen)
	}
}

// TestPhysicalAccountingCrossingRange checks a range spanning seven segments
// reads exactly those seven complete frames and no others.
func TestPhysicalAccountingCrossingRange(t *testing.T) {
	const segSize int64 = 32
	const n = 4096 // 128 segments
	keys := mustKeySet(t)
	c, _, log := newTestCabinet(t, "physical-cross", keys, segSize)
	content := deterministicContent(n, 21)
	info := mustSeal(t, c, content)
	log.Reset()

	// [10,200): plaintext coverage is segments 0..6 (see expectedSegmentSeqs).
	got, err := c.ReadRange(10, 200)
	if err != nil {
		t.Fatalf("ReadRange(10,200): %v", err)
	}
	if !bytes.Equal(got, content[10:200]) {
		t.Fatal("crossing range content mismatch")
	}
	wantSeqs := expectedSegmentSeqs(info.Segments, 10, 200)
	if len(wantSeqs) != 7 || !sameUint64Set(wantSeqs, []uint64{0, 1, 2, 3, 4, 5, 6}) {
		t.Fatalf("expected segments 0..6, got %v", wantSeqs)
	}
	gotEvents := log.SegmentEvents()
	if len(gotEvents) != len(wantSeqs) {
		t.Fatalf("segment read count = %d, want %d", len(gotEvents), len(wantSeqs))
	}
	gotSeqs := make([]uint64, 0, len(gotEvents))
	var bytesRead int64
	for _, e := range gotEvents {
		gotSeqs = append(gotSeqs, e.SegmentSeq)
		bytesRead += e.Size
		lay := info.Segments[e.SegmentSeq]
		if e.Offset != lay.Offset || e.Size != lay.FrameLen {
			t.Errorf("event for seq %d is [%d,%d), layout [%d,%d)",
				e.SegmentSeq, e.Offset, e.Offset+e.Size, lay.Offset, lay.Offset+lay.FrameLen)
		}
	}
	if !sameUint64Set(gotSeqs, wantSeqs) {
		t.Fatalf("physically read seqs %v, want %v", gotSeqs, wantSeqs)
	}
	var wantBytes int64
	for _, s := range info.Segments {
		for _, seq := range wantSeqs {
			if s.Seq == seq {
				wantBytes += s.FrameLen
			}
		}
	}
	if bytesRead != wantBytes {
		t.Errorf("segment bytes read = %d, want %d", bytesRead, wantBytes)
	}
	// Frames are contiguous, so the reads form one contiguous interval from
	// segment 0's start to segment 6's end.
	first := info.Segments[0]
	last := info.Segments[6]
	if bytesRead != last.Offset+last.FrameLen-first.Offset {
		t.Errorf("involved frames do not form the expected contiguous span")
	}
}

// TestScatteredInterleavedRanges issues many small reads at scattered offsets
// and verifies the union of physical segment reads matches the union of
// mathematically involved segments, with per-call re-read counts.
func TestScatteredInterleavedRanges(t *testing.T) {
	const segSize int64 = 32
	const n = 8192 // 256 segments
	keys := mustKeySet(t)
	c, _, log := newTestCabinet(t, "scattered", keys, segSize)
	content := deterministicContent(n, 31)
	info := mustSeal(t, c, content)
	log.Reset()

	ranges := [][2]int64{
		{0, 1},
		{n - 1, n},
		{1000, 1033},
		{4096, 4100},
		{33, 64},
		{63, 65},
		{7999, 8192},
		{2048, 2049},
	}
	expectedCount := map[uint64]int{}
	expectedUnion := map[uint64]struct{}{}
	for _, r := range ranges {
		got, err := c.ReadRange(r[0], r[1])
		if err != nil {
			t.Fatalf("ReadRange(%d,%d): %v", r[0], r[1], err)
		}
		want := content[int(r[0]):int(r[1])]
		if !bytes.Equal(got, want) {
			t.Fatalf("ReadRange(%d,%d) content mismatch", r[0], r[1])
		}
		for _, seq := range expectedSegmentSeqs(info.Segments, r[0], r[1]) {
			expectedCount[seq]++
			expectedUnion[seq] = struct{}{}
		}
	}

	actualCount := map[uint64]int{}
	for _, e := range log.SegmentEvents() {
		actualCount[e.SegmentSeq]++
	}
	if len(actualCount) != len(expectedUnion) {
		t.Fatalf("touched %d distinct segments, expected %d",
			len(actualCount), len(expectedUnion))
	}
	for seq, wantN := range expectedCount {
		if actualCount[seq] != wantN {
			t.Errorf("segment %d read %d times, expected %d", seq, actualCount[seq], wantN)
		}
	}
	for seq := range actualCount {
		if _, ok := expectedUnion[seq]; !ok {
			t.Errorf("unexpected physical read of unrelated segment %d", seq)
		}
	}
}

// ---------------------------------------------------------------------------
// All-or-nothing reads: a failure in the last involved segment must surface
// as an error with nil result, never partial plaintext.
// ---------------------------------------------------------------------------

// faultStore fails ReadAt at exactly one physical offset (the last segment
// frame in the full-range read).
type faultStore struct {
	Store
	failOffset int64
	failErr    error
}

func (f *faultStore) ReadAt(p []byte, off int64) (int, error) {
	if off == f.failOffset {
		return 0, f.failErr
	}
	return f.Store.ReadAt(p, off)
}

func TestLastSegmentIOFailureReturnsNil(t *testing.T) {
	const segSize int64 = 16
	const n = 200 // 12 full segments (192 bytes) + final 8-byte segment (seq 12)
	keys := mustKeySet(t)
	store := NewMemoryStore()
	c, err := Create("failure-io", keys, store, WithSegmentSize(segSize))
	if err != nil {
		t.Fatal(err)
	}
	content := deterministicContent(n, 5)
	info := mustSeal(t, c, content)
	last := info.Segments[len(info.Segments)-1]
	if last.Seq != 12 || last.PlainLen != 8 {
		t.Fatalf("unexpected last layout: %+v", last)
	}

	log := NewReadLog()
	fault := &faultStore{
		Store:      store,
		failOffset: last.Offset,
		failErr:    errors.New("synthetic physical io fault"),
	}
	fc, err := Open("failure-io", keys, fault,
		WithSegmentSize(segSize), WithReadTracker(log))
	if err != nil {
		t.Fatalf("Open over fault store: %v", err)
	}

	got, err := fc.ReadRange(0, int64(n))
	if err == nil {
		t.Fatal("expected error when last segment read fails, got nil")
	}
	if got != nil {
		t.Fatalf("failed read must return nil result, got %d bytes", len(got))
	}
	if !errors.Is(err, ErrStore) {
		t.Errorf("error %v does not wrap ErrStore", err)
	}
	// The verify phase progressed through every earlier segment; the failed
	// final call returned zero bytes so it has no success event.
	seqs := log.SegmentEvents()
	if len(seqs) != 12 {
		t.Fatalf("expected 12 successful earlier segment reads, got %d: %+v",
			len(seqs), seqs)
	}
	for i, e := range seqs {
		if e.SegmentSeq != uint64(i) {
			t.Fatalf("earlier segment read order wrong at %d: seq %d", i, e.SegmentSeq)
		}
	}
}

func TestLastSegmentAuthenticationFailureReturnsNil(t *testing.T) {
	const segSize int64 = 16
	const n = 200
	keys := mustKeySet(t)
	c, store, log := newTestCabinet(t, "failure-auth-last", keys, segSize)
	content := deterministicContent(n, 6)
	info := mustSeal(t, c, content)
	last := info.Segments[len(info.Segments)-1]

	// Flip one ciphertext byte inside the last frame (after the 12-byte nonce).
	pos := last.Offset + nonceSize + 1
	raw := store.Bytes()
	raw[pos] ^= 0xff
	if _, err := store.WriteAt([]byte{raw[pos]}, pos); err != nil {
		t.Fatal(err)
	}
	log.Reset()

	got, err := c.ReadRange(0, int64(n))
	if err == nil {
		t.Fatal("expected authentication error for tampered last segment")
	}
	if got != nil {
		t.Fatalf("tampered last segment must yield nil result, got %d bytes", len(got))
	}
	if !errors.Is(err, ErrSegmentAuth) {
		t.Fatalf("error %v does not wrap ErrSegmentAuth", err)
	}
	// All thirteen frames were physically read; only the last failed auth.
	if len(log.SegmentEvents()) != 13 {
		t.Fatalf("expected all 13 segment reads attempted, got %d", len(log.SegmentEvents()))
	}
}

func TestEarlierSegmentAuthenticationFailureReturnsNil(t *testing.T) {
	const segSize int64 = 16
	const n = 200
	keys := mustKeySet(t)
	c, store, _ := newTestCabinet(t, "failure-auth-early", keys, segSize)
	content := deterministicContent(n, 7)
	info := mustSeal(t, c, content)
	// Tamper segment 2 while reading the whole archive.
	target := info.Segments[2]
	pos := target.Offset + nonceSize + 3
	raw := store.Bytes()
	raw[pos] ^= 0x01
	if _, err := store.WriteAt([]byte{raw[pos]}, pos); err != nil {
		t.Fatal(err)
	}
	got, err := c.ReadRange(0, int64(n))
	if !errors.Is(err, ErrSegmentAuth) {
		t.Fatalf("expected ErrSegmentAuth, got %v", err)
	}
	if got != nil {
		t.Fatalf("failure in earlier segment must return nil, got %d bytes", len(got))
	}
}

// ---------------------------------------------------------------------------
// Directory authentication and key/identity binding.
// ---------------------------------------------------------------------------

func TestDirectoryTamperAndWrongKeys(t *testing.T) {
	keys := mustKeySet(t)
	c, store, _ := newTestCabinet(t, "dir-tamper", keys, 32)
	content := deterministicContent(500, 8)
	info := mustSeal(t, c, content)

	// Flip a byte inside the authenticated directory body.
	dirPos := info.DirectoryOff + 40
	raw := store.Bytes()
	raw[dirPos] ^= 0x80
	if _, err := store.WriteAt([]byte{raw[dirPos]}, dirPos); err != nil {
		t.Fatal(err)
	}
	if _, err := c.ReadRange(0, 10); !errors.Is(err, ErrDirectoryAuth) {
		t.Fatalf("tampered directory read err = %v, want ErrDirectoryAuth", err)
	}
	// Open must also reject the tampered directory.
	if _, err := Open("dir-tamper", keys, store); !errors.Is(err, ErrDirectoryAuth) {
		t.Fatalf("Open tampered directory err = %v, want ErrDirectoryAuth", err)
	}

	// A fresh isolated cabinet for the MAC corruption and key checks.
	keys2 := mustKeySet(t)
	c2, store2, _ := newTestCabinet(t, "dir-mac", keys2, 32)
	info2 := mustSeal(t, c2, content)
	macPos := info2.DirectoryOff + info2.DirectoryLen - 1
	raw2 := store2.Bytes()
	raw2[macPos] ^= 0xff
	if _, err := store2.WriteAt([]byte{raw2[macPos]}, macPos); err != nil {
		t.Fatal(err)
	}
	if _, err := c2.ReadRange(0, 10); !errors.Is(err, ErrDirectoryAuth) {
		t.Fatalf("tampered MAC err = %v, want ErrDirectoryAuth", err)
	}

	// Key/identity checks run against a separate, untampered cabinet so the
	// MAC corruption above cannot confound them.
	keys3 := mustKeySet(t)
	_, store3, _ := newTestCabinet(t, "dir-keys", keys3, 32)
	c3, err := Open("dir-keys", keys3, store3, WithSegmentSize(32))
	if err != nil {
		t.Fatalf("Open fresh key-check cabinet: %v", err)
	}
	mustSeal(t, c3, content)

	// Wrong manifest key: directory HMAC fails at Open.
	wrongManifest, err := NewKeySet(bytes.Repeat([]byte{0x01}, 32), keys3.MasterKey)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := Open("dir-keys", wrongManifest, store3); !errors.Is(err, ErrDirectoryAuth) {
		t.Fatalf("wrong manifest key err = %v, want ErrDirectoryAuth", err)
	}

	// Correct manifest key but wrong master key: directory verifies, segments fail.
	wrongMaster, err := NewKeySet(keys3.ManifestKey, bytes.Repeat([]byte{0x02}, 32))
	if err != nil {
		t.Fatal(err)
	}
	wc, err := Open("dir-keys", wrongMaster, store3, WithSegmentSize(32))
	if err != nil {
		t.Fatalf("Open with wrong master key should pass directory auth: %v", err)
	}
	if _, err := wc.ReadRange(0, 10); !errors.Is(err, ErrSegmentAuth) {
		t.Fatalf("wrong master key read err = %v, want ErrSegmentAuth", err)
	}

	// Wrong archive identity is rejected at the header.
	if _, err := Open("different-id", keys3, store3); !errors.Is(err, ErrInvalidContainer) {
		t.Fatalf("wrong archive id err = %v, want ErrInvalidContainer", err)
	}
}

func TestTrailerTamperDetected(t *testing.T) {
	keys := mustKeySet(t)
	c, store, _ := newTestCabinet(t, "trailer-tamper", keys, 32)
	mustSeal(t, c, deterministicContent(100, 1))
	size, _ := store.Size()
	// Corrupt the trailer magic.
	pos := size - trailerSize
	raw := store.Bytes()
	raw[pos] ^= 0xFF
	if _, err := store.WriteAt([]byte{raw[pos]}, pos); err != nil {
		t.Fatal(err)
	}
	if _, err := c.ReadRange(0, 1); err == nil {
		t.Fatal("corrupt trailer must be rejected")
	}
}

// ---------------------------------------------------------------------------
// Versioning: independent contexts, chain walk, per-version reads, nonce
// uniqueness.
// ---------------------------------------------------------------------------

func TestVersionChainAndIndependentContexts(t *testing.T) {
	keys := mustKeySet(t)
	c, store, _ := newTestCabinet(t, "versioned", keys, 16)

	emptyInfo, err := c.LatestInfo()
	if err != nil {
		t.Fatal(err)
	}
	if emptyInfo.Version != 1 || emptyInfo.TotalLength != 0 {
		t.Fatalf("initial state = v%d total %d", emptyInfo.Version, emptyInfo.TotalLength)
	}

	v1 := deterministicContent(130, 1) // 9 segments of 16 except last (2)
	i1 := mustSeal(t, c, v1)
	v2 := deterministicContent(250, 2) // 16 segments (15*16=240 + 10)
	i2 := mustSeal(t, c, v2)
	if i1.Version != 2 || i2.Version != 3 {
		t.Fatalf("sealed versions = %d,%d want 2,3", i1.Version, i2.Version)
	}
	if i1.PrevVersion != 1 || i2.PrevVersion != 2 {
		t.Fatalf("prev links = %d,%d want 1,2", i1.PrevVersion, i2.PrevVersion)
	}

	versions, err := c.Versions()
	if err != nil {
		t.Fatalf("Versions: %v", err)
	}
	if len(versions) != 3 {
		t.Fatalf("Versions count = %d, want 3", len(versions))
	}
	for i, wantVer := range []uint64{1, 2, 3} {
		if versions[i].Version != wantVer {
			t.Errorf("versions[%d] = v%d, want v%d", i, versions[i].Version, wantVer)
		}
	}
	if versions[1].PrevVersion != 1 || versions[2].PrevVersion != 2 {
		t.Errorf("chain prev versions wrong: %+v %+v", versions[1], versions[2])
	}

	// Latest defaults to the newest version.
	latest, err := c.ReadRange(0, int64(len(v2)))
	if err != nil {
		t.Fatal(err)
	}
	if !bytes.Equal(latest, v2) {
		t.Fatal("latest read did not return v2 content")
	}
	// Explicit older version remains readable with its own context.
	old, err := c.ReadVersionRange(i1.Version, 0, int64(len(v1)))
	if err != nil {
		t.Fatalf("read v%d: %v", i1.Version, err)
	}
	if !bytes.Equal(old, v1) {
		t.Fatal("explicit v1 read mismatch")
	}
	empty, err := c.ReadVersionRange(1, 0, 0)
	if err != nil || len(empty) != 0 {
		t.Fatalf("read empty v1 range: got %d bytes err=%v", len(empty), err)
	}
	if _, err := c.ReadVersionRange(99, 0, 1); !errors.Is(err, ErrVersionNotFound) {
		t.Fatalf("missing version err = %v, want ErrVersionNotFound", err)
	}
	if _, err := c.ReadVersionRange(i2.Version, 0, int64(len(v2)+1)); !errors.Is(err, ErrRangeOutOfBounds) {
		t.Fatal("version range beyond length must be out of bounds")
	}

	// Per-version derived data keys are independent.
	k2, err := deriveDataKey(keys.MasterKey, "versioned", 2)
	if err != nil {
		t.Fatal(err)
	}
	k3, err := deriveDataKey(keys.MasterKey, "versioned", 3)
	if err != nil {
		t.Fatal(err)
	}
	if bytes.Equal(k2, k3) {
		t.Fatal("derived data keys for distinct versions are identical")
	}
	// HKDF output must match a direct independent derivation call shape.
	if len(k2) != aesKeySize {
		t.Fatalf("derived key length = %d", len(k2))
	}

	// Nonce uniqueness guard inside one context.
	ctx, err := newEncryptionContext("versioned", 2, keys.MasterKey)
	if err != nil {
		t.Fatal(err)
	}
	seen := make(map[[nonceSize]byte]struct{}, 128)
	for seq := uint64(0); seq < 128; seq++ {
		frame, err := ctx.sealSegment(seq, []byte("same plaintext payload"))
		if err != nil {
			t.Fatalf("seal seq %d: %v", seq, err)
		}
		var nonce [nonceSize]byte
		copy(nonce[:], frame[:nonceSize])
		if _, dup := seen[nonce]; dup {
			t.Fatalf("nonce reuse at seq %d", seq)
		}
		seen[nonce] = struct{}{}
	}

	// End-to-end: every frame nonce stored for v2 is distinct.
	nonceSet := make(map[[nonceSize]byte]struct{})
	for _, s := range i1.Segments {
		frame := make([]byte, s.FrameLen)
		if _, err := store.ReadAt(frame, s.Offset); err != nil {
			t.Fatal(err)
		}
		var nonce [nonceSize]byte
		copy(nonce[:], frame[:nonceSize])
		if _, dup := nonceSet[nonce]; dup {
			t.Fatalf("duplicate stored nonce in v2 segment seq %d", s.Seq)
		}
		nonceSet[nonce] = struct{}{}
	}
}

func TestIdenticalPlaintextAcrossVersionsProducesDifferentFrames(t *testing.T) {
	keys := mustKeySet(t)
	c, store, _ := newTestCabinet(t, "same-plain", keys, 16)
	payload := bytes.Repeat([]byte("cabinet-recording-segment-"), 16)
	iA := mustSeal(t, c, payload) // version 2
	iB := mustSeal(t, c, payload) // version 3
	if iA.Version == iB.Version {
		t.Fatal("versions must differ")
	}
	fA := make([]byte, iA.Segments[0].FrameLen)
	fB := make([]byte, iB.Segments[0].FrameLen)
	if _, err := store.ReadAt(fA, iA.Segments[0].Offset); err != nil {
		t.Fatal(err)
	}
	if _, err := store.ReadAt(fB, iB.Segments[0].Offset); err != nil {
		t.Fatal(err)
	}
	if bytes.Equal(fA, fB) {
		t.Fatal("identical plaintext in two versions produced identical frames; " +
			"expected distinct per-version keys/nonces")
	}
	// Both versions still decrypt correctly.
	gA, err := c.ReadVersionRange(iA.Version, 0, int64(len(payload)))
	if err != nil {
		t.Fatal(err)
	}
	gB, err := c.ReadVersionRange(iB.Version, 0, int64(len(payload)))
	if err != nil {
		t.Fatal(err)
	}
	if !bytes.Equal(gA, payload) || !bytes.Equal(gB, payload) {
		t.Fatal("versioned round trip mismatch")
	}
}

func TestAADBindsArchiveVersionSeqAndLength(t *testing.T) {
	keys := mustKeySet(t)
	base := aadFor("arc", 1, 0, 10)
	variants := map[string][]byte{
		"archive-id": aadFor("other", 1, 0, 10),
		"version":    aadFor("arc", 2, 0, 10),
		"sequence":   aadFor("arc", 1, 1, 10),
		"plain-len":  aadFor("arc", 1, 0, 11),
	}
	for name, a := range variants {
		if bytes.Equal(base, a) {
			t.Errorf("AAD missing %s binding: encodings identical", name)
		}
	}

	ctx, err := newEncryptionContext("arc", 1, keys.MasterKey)
	if err != nil {
		t.Fatal(err)
	}
	frame, err := ctx.sealSegment(3, make([]byte, 5))
	if err != nil {
		t.Fatal(err)
	}
	if _, err := ctx.openSegment(3, 5, frame); err != nil {
		t.Fatalf("correct AAD open failed: %v", err)
	}
	// Same frame length but a different committed sequence changes the AAD and
	// must be rejected by GCM.
	if _, err := ctx.openSegment(4, 5, frame); !errors.Is(err, ErrSegmentAuth) {
		t.Fatalf("sequence-mismatched AAD open err = %v, want ErrSegmentAuth", err)
	}
	// Length mismatch is caught by the layout length check before AEAD.
	if _, err := ctx.openSegment(3, 6, frame); err == nil {
		t.Fatal("expected frame length/layout mismatch error")
	}
}

// ---------------------------------------------------------------------------
// File-backed store end to end, including absence of plaintext on disk.
// ---------------------------------------------------------------------------

func TestFileStoreEndToEndAndNoPlaintextOnDisk(t *testing.T) {
	path := filepath.Join(t.TempDir(), "cabinet.bin")
	keys := mustKeySet(t)

	fs, err := CreateFileStore(path)
	if err != nil {
		t.Fatalf("CreateFileStore: %v", err)
	}
	c, err := Create(ArchiveID("file-archive"), keys, fs, WithSegmentSize(32))
	if err != nil {
		t.Fatalf("Create: %v", err)
	}
	marker := []byte("PLAINTEXT-MARKER-ZXQ-48805-SECRET")
	content := append(append([]byte{}, marker...), deterministicContent(5000, 7)...)
	info := mustSeal(t, c, content)
	if err := fs.Sync(); err != nil {
		t.Fatalf("Sync: %v", err)
	}
	if err := fs.Close(); err != nil {
		t.Fatalf("Close: %v", err)
	}

	raw, err := os.ReadFile(path)
	if err != nil {
		t.Fatalf("read raw container: %v", err)
	}
	if bytes.Contains(raw, marker) {
		t.Fatal("plaintext marker bytes appear verbatim in the on-disk container")
	}
	if !bytes.Contains(raw, []byte(magicContainer)) {
		t.Fatal("container magic missing from file")
	}
	if int64(len(raw)) != info.DirectoryOff+info.DirectoryLen+trailerSize {
		t.Fatalf("file size %d != expected layout end %d",
			len(raw), info.DirectoryOff+info.DirectoryLen+trailerSize)
	}

	fs2, err := OpenFileStore(path)
	if err != nil {
		t.Fatalf("OpenFileStore: %v", err)
	}
	defer fs2.Close()
	log := NewReadLog()
	c2, err := Open("file-archive", keys, fs2,
		WithSegmentSize(32), WithReadTracker(log))
	if err != nil {
		t.Fatalf("Open existing file cabinet: %v", err)
	}

	// Random sub-range spanning the marker and many segments.
	for _, r := range [][2]int64{{0, 64}, {100, 200}, {int64(len(content)) - 50, int64(len(content))}, {1000, 1001}} {
		got, err := c2.ReadRange(r[0], r[1])
		if err != nil {
			t.Fatalf("file ReadRange(%d,%d): %v", r[0], r[1], err)
		}
		if !bytes.Equal(got, content[int(r[0]):int(r[1])]) {
			t.Fatalf("file ReadRange(%d,%d) mismatch", r[0], r[1])
		}
	}
	if len(log.SegmentEvents()) == 0 {
		t.Fatal("file-backed reads should record segment events")
	}

	// A second seal on the reopened handle appends a new version (the first
	// seal was version 2 after the empty v1 directory) and the file remains
	// readable with the old version intact.
	more := deterministicContent(900, 9)
	i3 := mustSeal(t, c2, more)
	if i3.Version != 3 {
		t.Fatalf("reopened cabinet next version = %d, want 3", i3.Version)
	}
	gotMore, err := c2.ReadRange(0, int64(len(more)))
	if err != nil {
		t.Fatal(err)
	}
	if !bytes.Equal(gotMore, more) {
		t.Fatal("new version round trip mismatch after reopen")
	}
	gotOld, err := c2.ReadVersionRange(info.Version, 0, int64(len(content)))
	if err != nil {
		t.Fatalf("old version after append: %v", err)
	}
	if !bytes.Equal(gotOld, content) {
		t.Fatal("old version content changed after appending new version")
	}
}

// ---------------------------------------------------------------------------
// io.ReaderAt adapter and concurrency.
// ---------------------------------------------------------------------------

func TestRangeReaderReaderAt(t *testing.T) {
	keys := mustKeySet(t)
	c, _, _ := newTestCabinet(t, "range-reader", keys, 16)
	content := deterministicContent(5000, 12)
	mustSeal(t, c, content)

	rr, err := c.NewRangeReader(0)
	if err != nil {
		t.Fatal(err)
	}
	if rr.Len() != int64(len(content)) {
		t.Fatalf("RangeReader.Len = %d, want %d", rr.Len(), len(content))
	}

	// io.SectionReader + io.ReadFull exercises the idiomatic random-read path.
	section := io.NewSectionReader(rr, 123, 456)
	buf := make([]byte, 456)
	if _, err := io.ReadFull(section, buf); err != nil {
		t.Fatalf("ReadFull via SectionReader: %v", err)
	}
	if !bytes.Equal(buf, content[123:579]) {
		t.Fatal("SectionReader content mismatch")
	}

	p := make([]byte, 10)
	n, err := rr.ReadAt(p, 100)
	if err != nil || n != 10 {
		t.Fatalf("ReadAt exact: n=%d err=%v", n, err)
	}
	if !bytes.Equal(p, content[100:110]) {
		t.Fatal("direct ReadAt mismatch")
	}
	if _, err := rr.ReadAt(make([]byte, 10), int64(len(content))-5); !errors.Is(err, ErrRangeOutOfBounds) {
		t.Errorf("overshooting ReadAt err = %v, want ErrRangeOutOfBounds", err)
	}
	if _, err := rr.ReadAt(make([]byte, 1), int64(len(content))); !errors.Is(err, io.EOF) {
		t.Errorf("ReadAt at EOF err = %v, want io.EOF", err)
	}
}

func TestConcurrentRandomReads(t *testing.T) {
	keys := mustKeySet(t)
	c, _, _ := newTestCabinet(t, "concurrent", keys, 1024)
	content := deterministicContent(256*1024, 9)
	mustSeal(t, c, content)

	var wg sync.WaitGroup
	errCh := make(chan error, 64)
	for g := 0; g < 32; g++ {
		wg.Add(1)
		go func(g int) {
			defer wg.Done()
			rng := mathrand.New(mathrand.NewSource(int64(g) + 1))
			for i := 0; i < 40; i++ {
				a := rng.Int63n(int64(len(content)) + 1)
				b := rng.Int63n(int64(len(content)) + 1)
				if a > b {
					a, b = b, a
				}
				got, err := c.ReadRange(a, b)
				if err != nil {
					select {
					case errCh <- fmt.Errorf("goroutine %d range [%d,%d): %w", g, a, b, err):
					default:
					}
					return
				}
				if !bytes.Equal(got, content[int(a):int(b)]) {
					select {
					case errCh <- fmt.Errorf("goroutine %d range [%d,%d) mismatch", g, a, b):
					default:
					}
					return
				}
			}
		}(g)
	}
	wg.Wait()
	close(errCh)
	for err := range errCh {
		t.Error(err)
	}
}

// ---------------------------------------------------------------------------
// API validation and custom tracker.
// ---------------------------------------------------------------------------

type countingTracker struct {
	mu    sync.Mutex
	count int
	kinds map[ReadKind]int
}

func (t *countingTracker) Observe(e ReadEvent) {
	t.mu.Lock()
	defer t.mu.Unlock()
	t.count++
	if t.kinds == nil {
		t.kinds = make(map[ReadKind]int)
	}
	t.kinds[e.Kind]++
}

func (t *countingTracker) snapshot() (int, map[ReadKind]int) {
	t.mu.Lock()
	defer t.mu.Unlock()
	kinds := make(map[ReadKind]int, len(t.kinds))
	for k, v := range t.kinds {
		kinds[k] = v
	}
	return t.count, kinds
}

func TestCustomTrackerReceivesEvents(t *testing.T) {
	keys := mustKeySet(t)
	store := NewMemoryStore()
	ct := &countingTracker{}
	c, err := Create("custom-tracker", keys, store,
		WithSegmentSize(16), WithReadTracker(ct))
	if err != nil {
		t.Fatal(err)
	}
	mustSeal(t, c, deterministicContent(100, 3))
	if _, err := c.ReadRange(10, 20); err != nil {
		t.Fatal(err)
	}
	count, kinds := ct.snapshot()
	if count == 0 {
		t.Fatal("custom tracker received no events")
	}
	if kinds[ReadKindSegment] == 0 {
		t.Errorf("custom tracker saw no segment events: %v", kinds)
	}
	if kinds[ReadKindDirectory] == 0 || kinds[ReadKindTrailer] == 0 {
		t.Errorf("custom tracker missing metadata events: %v", kinds)
	}
}

func TestAPIValidation(t *testing.T) {
	keys := mustKeySet(t)
	store := NewMemoryStore()

	if _, err := Create("", keys, store); !errors.Is(err, ErrInvalidArgument) {
		t.Errorf("empty id Create err = %v", err)
	}
	if _, err := Create("x", nil, store); !errors.Is(err, ErrInvalidKey) {
		t.Errorf("nil keys Create err = %v", err)
	}
	if _, err := Create("x", keys, nil); !errors.Is(err, ErrInvalidArgument) {
		t.Errorf("nil store Create err = %v", err)
	}
	if _, err := Create("x", keys, NewMemoryStore(), WithSegmentSize(0)); !errors.Is(err, ErrInvalidArgument) {
		t.Errorf("segment size 0 err = %v", err)
	}
	if _, err := Create("x", keys, NewMemoryStore(), WithSegmentSize(-1)); !errors.Is(err, ErrInvalidArgument) {
		t.Errorf("negative segment size err = %v", err)
	}
	nonEmpty := NewMemoryStore()
	if _, err := nonEmpty.WriteAt([]byte("already-here"), 0); err != nil {
		t.Fatal(err)
	}
	if _, err := Create("x", keys, nonEmpty); !errors.Is(err, ErrInvalidContainer) {
		t.Errorf("Create on non-empty store err = %v", err)
	}
	if _, err := Open("x", keys, NewMemoryStore()); err == nil {
		t.Error("Open on empty store should fail")
	}
	garbage := NewMemoryStore()
	if _, err := garbage.WriteAt([]byte("not a cabinet at all"), 0); err != nil {
		t.Fatal(err)
	}
	if _, err := Open("x", keys, garbage); err == nil {
		t.Error("Open on garbage store should fail")
	}
	if _, err := NewKeySet(make([]byte, 8), make([]byte, 32)); !errors.Is(err, ErrInvalidKey) {
		t.Errorf("short manifest key err = %v", err)
	}
	if _, err := NewKeySet(make([]byte, 32), make([]byte, 8)); !errors.Is(err, ErrInvalidKey) {
		t.Errorf("short master key err = %v", err)
	}

	// Deterministic key generation from a fixed reader yields the expected
	// 32-byte halves and is reproducible with the same input.
	r1 := strings.NewReader(strings.Repeat("k", 64))
	k1, err := GenerateKeySet(r1)
	if err != nil {
		t.Fatal(err)
	}
	if len(k1.ManifestKey) != manifestKeySize || len(k1.MasterKey) != aesKeySize {
		t.Fatalf("generated key lengths = %d/%d", len(k1.ManifestKey), len(k1.MasterKey))
	}
	if k1.ManifestKey[0] != 'k' || k1.MasterKey[0] != 'k' {
		t.Fatal("fixed-reader key derivation did not consume input as expected")
	}
}

// TestTrackedReaderAtWrapper verifies the standalone raw recorder wrapper.
func TestTrackedReaderAtWrapper(t *testing.T) {
	inner := NewMemoryStore()
	if _, err := inner.WriteAt([]byte("abcdefghijklmnop"), 0); err != nil {
		t.Fatal(err)
	}
	log := NewReadLog()
	tr := &TrackedReaderAt{Inner: inner, Tracker: log}
	p := make([]byte, 4)
	if n, err := tr.ReadAt(p, 8); err != nil || n != 4 {
		t.Fatalf("TrackedReaderAt.ReadAt n=%d err=%v", n, err)
	}
	if string(p) != "ijkl" {
		t.Fatalf("unexpected data %q", p)
	}
	ranges := log.Ranges()
	if len(ranges) != 1 || ranges[0] != (Range{Offset: 8, End: 12}) {
		t.Fatalf("recorded ranges = %+v", ranges)
	}
}
