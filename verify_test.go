package bodysig

import (
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"testing"
)

func digestOf(s string) [32]byte { return sha256.Sum256([]byte(s)) }

func hexOf(s string) string {
	d := digestOf(s)
	return hex.EncodeToString(d[:])
}

func TestVerifyMatchAndMismatch(t *testing.T) {
	for _, m := range []Mode{Strict, Relaxed} {
		body := "Subject: hi\r\n\r\nHello \tworld\r\n\r\n\r\n"
		canon := mustCanon(t, chunks(body), m)
		want := digestOf(string(canon))
		res, err := Verify(Request{Chunks: chunks(body), Mode: m, Expected: want})
		if err != nil {
			t.Fatal(err)
		}
		if !res.Match {
			t.Fatalf("%s: digest %s of canonical %q did not match", m, res.ActualHex(), canon)
		}
		if res.CoveredBytes != len(canon) || res.NormalizedLen != len(canon) {
			t.Fatalf("%s: covered=%d len=%d", m, res.CoveredBytes, res.NormalizedLen)
		}
		// A digest of the raw body must not match unless raw == canonical.
		raw := digestOf(body)
		if raw != want {
			res2, err := Verify(Request{Chunks: chunks(body), Mode: m, Expected: raw})
			if err != nil {
				t.Fatal(err)
			}
			if res2.Match {
				t.Fatalf("%s: raw digest unexpectedly matched", m)
			}
		}
	}
}

func TestVerifyHexRoundTrip(t *testing.T) {
	body := "line one\r\nline two\r\n\r\n\r\n"
	canon := mustCanon(t, chunks(body), Strict)
	res, err := VerifyHex(chunks(body), Strict, nil, hexOf(string(canon)))
	if err != nil {
		t.Fatal(err)
	}
	if !res.Match {
		t.Fatalf("VerifyHex did not match canonical %q", canon)
	}
}

func TestDecodeDigest(t *testing.T) {
	h := hexOf("abc")
	if _, err := DecodeDigest(h); err != nil {
		t.Fatal(err)
	}
	if _, err := DecodeDigest("  " + h + "\n"); err != nil {
		t.Fatalf("surrounding whitespace should be ignored: %v", err)
	}
	bad := []string{"", "zz", h[:62], h + "00", "  xyz  "}
	for _, s := range bad {
		if _, err := DecodeDigest(s); !errors.Is(err, ErrInvalidDigest) {
			t.Fatalf("DecodeDigest(%q) = %v, want ErrInvalidDigest", s, err)
		}
	}
}

func TestNegativeLimitRejected(t *testing.T) {
	neg := -1
	if _, err := Verify(Request{Chunks: chunks("x"), Mode: Strict, Limit: &neg}); !errors.Is(err, ErrNegativeLimit) {
		t.Fatalf("want ErrNegativeLimit, got %v", err)
	}
}

// TestLimitAppliesToCanonical checks that a raw body longer than the limit
// still verifies when its canonical form fits, and that cutting is done on
// the canonical bytes, not on the raw ones.
func TestLimitAppliesToCanonical(t *testing.T) {
	raw := "abcdefgh\r\n\r\n\r\n" // 14 raw bytes
	limit := 10                   // canonical "abcdefgh\r\n" is 10 bytes
	canon := mustCanon(t, chunks(raw), Strict)
	if len(canon) != limit {
		t.Fatalf("canonical %q has %d bytes, test expects %d", canon, len(canon), limit)
	}
	res, err := Verify(Request{Chunks: chunks(raw), Mode: Strict, Limit: &limit, Expected: digestOf(string(canon))})
	if err != nil {
		t.Fatal(err)
	}
	if !res.Match {
		t.Fatalf("limit %d should cover the whole canonical body %q, digest got %s", limit, canon, res.ActualHex())
	}
	if res.LimitExceeded {
		t.Fatal("limit equal to the canonical length must not be exceeded")
	}
	if !sameSpans(res.Covered, []Span{{0, 10}}) {
		t.Fatalf("covered %v, want [{0 10}]", res.Covered)
	}
}

// TestLimitTruncatesCanonical checks a limit shorter than the canonical body:
// the covered prefix is hashed and the truncated digest must match.
func TestLimitTruncatesCanonical(t *testing.T) {
	raw := "abcdefgh\r\n\r\n"
	canon := mustCanon(t, chunks(raw), Strict) // "abcdefgh\r\n"
	limit := 5
	prefix := canon[:limit]
	res, err := Verify(Request{Chunks: chunks(raw), Mode: Strict, Limit: &limit, Expected: digestOf(string(prefix))})
	if err != nil {
		t.Fatal(err)
	}
	if !res.Match {
		t.Fatalf("prefix %q should match, got %s", prefix, res.ActualHex())
	}
	if !res.LimitExceeded {
		t.Fatal("limit shorter than canonical must be exceeded")
	}
	if res.CoveredBytes != limit {
		t.Fatalf("coveredBytes %d, want %d", res.CoveredBytes, limit)
	}
}

// TestLimitOnEmptyBodies covers the two all-empty encodings under a limit.
func TestLimitOnEmptyBodies(t *testing.T) {
	// Strict canonicalizes an empty body to "\r\n" (2 bytes).
	full := digestOf("\r\n")
	res, err := Verify(Request{Chunks: nil, Mode: Strict, Expected: full})
	if err != nil {
		t.Fatal(err)
	}
	if !res.Match || res.NormalizedLen != 2 {
		t.Fatalf("strict empty: match=%v len=%d", res.Match, res.NormalizedLen)
	}
	if len(res.Covered) != 0 {
		t.Fatalf("synthesized CRLF must have no source, got %v", res.Covered)
	}

	// Relaxed canonicalizes an empty body to "".
	empty := sha256.Sum256(nil)
	res, err = Verify(Request{Chunks: nil, Mode: Relaxed, Expected: empty})
	if err != nil {
		t.Fatal(err)
	}
	if !res.Match || res.NormalizedLen != 0 || res.CoveredBytes != 0 {
		t.Fatalf("relaxed empty: match=%v len=%d covered=%d", res.Match, res.NormalizedLen, res.CoveredBytes)
	}

	// A limit larger than the canonical length is not exceeded.
	wide := 100
	res, err = Verify(Request{Chunks: nil, Mode: Relaxed, Limit: &wide, Expected: empty})
	if err != nil {
		t.Fatal(err)
	}
	if res.LimitExceeded || !res.Match {
		t.Fatalf("wide limit: exceeded=%v match=%v", res.LimitExceeded, res.Match)
	}
}

// TestChunkedVerifyMatchesContiguous runs the whole verification over every
// chunk size, including splits inside CRLF pairs.
func TestChunkedVerifyMatchesContiguous(t *testing.T) {
	raw := []byte("Hi  there\t\t\r\n \r\n\r\n\r\n")
	limit := 9
	for _, m := range []Mode{Strict, Relaxed} {
		whole := mustCanon(t, [][]byte{raw}, m)
		prefix := whole
		if len(prefix) > limit {
			prefix = prefix[:limit]
		}
		expected := digestOf(string(prefix))
		want, err := Verify(Request{Chunks: [][]byte{raw}, Mode: m, Limit: &limit, Expected: expected})
		if err != nil {
			t.Fatal(err)
		}
		for size := 1; size <= len(raw)+1; size++ {
			var parts [][]byte
			if size > len(raw) {
				parts = [][]byte{raw}
			} else {
				parts = cut(raw, size)
			}
			got, err := Verify(Request{Chunks: parts, Mode: m, Limit: &limit, Expected: expected})
			if err != nil {
				t.Fatal(err)
			}
			if got.Match != want.Match || got.CoveredBytes != want.CoveredBytes || !sameSpans(got.Covered, want.Covered) {
				t.Fatalf("%s size=%d: match=%v covered=%d spans=%v; want match=%v covered=%d spans=%v",
					m, size, got.Match, got.CoveredBytes, got.Covered,
					want.Match, want.CoveredBytes, want.Covered)
			}
		}
	}
}

// TestChunkSpansSplits exercises the helper that maps an absolute span back
// to per-chunk offsets.
func TestChunkSpansSplits(t *testing.T) {
	sizes := []int{2, 0, 3, 4}
	got := ChunkSpans(Span{Start: 1, End: 7}, sizes)
	want := []ChunkSpan{{Chunk: 0, Start: 1, End: 2}, {Chunk: 2, Start: 0, End: 3}, {Chunk: 3, Start: 0, End: 2}}
	if len(got) != len(want) {
		t.Fatalf("got %v want %v", got, want)
	}
	for i := range got {
		if got[i] != want[i] {
			t.Fatalf("got %v want %v", got, want)
		}
	}
}
