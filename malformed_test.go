package cabinet

import (
	"bytes"
	"errors"
	"io"
	"testing"
)

// Malformed or truncated structural records must be rejected with the
// appropriate sentinel errors rather than panicking or trusting fields.
// These are defensive parser checks only; the inputs are synthetic bytes.

func TestMalformedHeaderRejected(t *testing.T) {
	cases := map[string][]byte{
		"too-short":   []byte("CABC"),
		"bad-magic":   append([]byte("XXXXXX01"), make([]byte, 20)...),
		"bad-version": append(append([]byte(magicContainer), 0x00, 0x02), make([]byte, 20)...),
	}
	for name, p := range cases {
		t.Run(name, func(t *testing.T) {
			if _, _, err := parseContainerHeader(p); err == nil {
				t.Fatal("expected parse error for malformed header")
			}
		})
	}

	// A header whose declared length contradicts the id length is rejected.
	id := ArchiveID("abc")
	h, err := encodeContainerHeader(id)
	if err != nil {
		t.Fatal(err)
	}
	corrupt := append([]byte(nil), h...)
	corrupt[10] = 0xff // headerLength high byte -> inconsistent
	if _, _, err := parseContainerHeader(corrupt); !errors.Is(err, ErrInvalidContainer) {
		t.Fatalf("inconsistent header length err = %v", err)
	}
}

func TestMalformedDirectoryRejected(t *testing.T) {
	keys := mustKeySet(t)
	valid := &Directory{Version: 1, ArchiveID: "malformed", TotalLength: 0}
	rec, err := encodeDirectoryRecord(valid, keys.ManifestKey)
	if err != nil {
		t.Fatal(err)
	}

	// Truncated record.
	if _, err := parseDirectoryRecord(rec[:len(rec)-10], keys.ManifestKey); !errors.Is(err, ErrDirectoryAuth) &&
		!errors.Is(err, ErrInvalidContainer) {
		t.Fatalf("truncated directory err = %v", err)
	}
	// Wrong key -> HMAC failure.
	if _, err := parseDirectoryRecord(rec, bytes.Repeat([]byte{9}, 32)); !errors.Is(err, ErrDirectoryAuth) {
		t.Fatalf("wrong HMAC key err = %v", err)
	}
	// Flip a body byte -> HMAC failure.
	tampered := append([]byte(nil), rec...)
	tampered[20] ^= 0x01
	if _, err := parseDirectoryRecord(tampered, keys.ManifestKey); !errors.Is(err, ErrDirectoryAuth) {
		t.Fatalf("body flip err = %v", err)
	}
	// Bad magic with a valid-length record -> invalid container.
	badMagic := append([]byte(nil), rec...)
	copy(badMagic[:8], "XXXXXXXX")
	// Recompute MAC? No: magic change breaks HMAC first; that is still a
	// rejection. To reach the magic check with a valid MAC, re-sign.
	body := badMagic[:len(badMagic)-macSize]
	mac := hmacSHA256(keys.ManifestKey, body)
	copy(badMagic[len(badMagic)-macSize:], mac)
	if _, err := parseDirectoryRecord(badMagic, keys.ManifestKey); !errors.Is(err, ErrInvalidContainer) {
		t.Fatalf("bad magic with valid MAC err = %v", err)
	}
	// Oversized segment count claim is rejected by bounds check after MAC.
	badCount := append([]byte(nil), rec...)
	// count field is at body offset dirFixedPrefixLen+len(id)+8.
	countOff := dirFixedPrefixLen + len("malformed") + 8
	badCount[countOff] = 0xff
	badCount[countOff+1] = 0xff
	badCount[countOff+2] = 0xff
	badCount[countOff+3] = 0xff
	body2 := badCount[:len(badCount)-macSize]
	mac2 := hmacSHA256(keys.ManifestKey, body2)
	copy(badCount[len(badCount)-macSize:], mac2)
	if _, err := parseDirectoryRecord(badCount, keys.ManifestKey); !errors.Is(err, ErrInvalidContainer) {
		t.Fatalf("bogus segment count err = %v", err)
	}
}

func TestMalformedTrailerRejected(t *testing.T) {
	if _, err := decodeTrailer(make([]byte, trailerSize-1)); !errors.Is(err, ErrInvalidContainer) {
		t.Fatalf("short trailer err = %v", err)
	}
	b := encodeTrailer(&trailer{LatestVersion: 1, DirOffset: 10, DirLength: 20})
	b[0] ^= 0xFF
	if _, err := decodeTrailer(b); !errors.Is(err, ErrInvalidContainer) {
		t.Fatalf("bad magic trailer err = %v", err)
	}
	bad := encodeTrailer(&trailer{LatestVersion: 0, DirOffset: 10, DirLength: 20})
	if _, err := decodeTrailer(bad); !errors.Is(err, ErrInvalidContainer) {
		t.Fatalf("zero version trailer err = %v", err)
	}
}

func TestMemoryStoreSemantics(t *testing.T) {
	m := NewMemoryStore()
	if _, err := m.WriteAt([]byte("hello"), 2); err != nil {
		t.Fatal(err)
	}
	size, err := m.Size()
	if err != nil || size != 7 {
		t.Fatalf("size = %d err = %v", size, err)
	}
	p := make([]byte, 3)
	if n, err := m.ReadAt(p, 2); err != nil || n != 3 || string(p) != "hel" {
		t.Fatalf("read = %q n=%d err=%v", p, n, err)
	}
	if _, err := m.ReadAt(p, 100); !errors.Is(err, io.EOF) {
		t.Fatalf("read beyond end err = %v, want io.EOF", err)
	}
	if _, err := m.ReadAt(p, -1); err == nil {
		t.Fatal("negative offset read should fail")
	}
	if _, err := m.WriteAt(nil, -1); err == nil {
		t.Fatal("negative offset write should fail")
	}
	got := m.Bytes()
	if string(got) != "\x00\x00hello" {
		t.Fatalf("Bytes snapshot = %q", got)
	}
}

func TestReadLogHelpers(t *testing.T) {
	l := NewReadLog()
	l.Observe(ReadEvent{Kind: ReadKindSegment, Offset: 0, Size: 10, SegmentSeq: 0, OK: true})
	l.Observe(ReadEvent{Kind: ReadKindTrailer, Offset: 900, Size: 40})
	l.Observe(ReadEvent{Kind: ReadKindSegment, Offset: 10, Size: 20, SegmentSeq: 1})
	if l.BytesRead() != 70 {
		t.Errorf("BytesRead = %d, want 70", l.BytesRead())
	}
	if l.SegmentBytesRead() != 30 {
		t.Errorf("SegmentBytesRead = %d, want 30", l.SegmentBytesRead())
	}
	ranges := l.Ranges()
	if len(ranges) != 3 || ranges[0] != (Range{0, 10}) || ranges[2] != (Range{10, 30}) {
		t.Fatalf("Ranges = %+v", ranges)
	}
	l.Reset()
	if len(l.Events()) != 0 || len(l.SegmentEvents()) != 0 {
		t.Fatal("Reset did not clear log")
	}
}
