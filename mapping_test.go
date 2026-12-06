package bodysig

import (
	"bytes"
	"testing"
)

// cut splits data into chunks of the given size.
func cut(data []byte, size int) [][]byte {
	var out [][]byte
	for i := 0; i < len(data); i += size {
		j := i + size
		if j > len(data) {
			j = len(data)
		}
		out = append(out, data[i:j])
	}
	return out
}

// TestEverySourceByteAccounted verifies that the segments partition the
// entire input: each source byte belongs to exactly one segment, whether it
// became canonical output, was folded, or was deleted.
func TestEverySourceByteAccounted(t *testing.T) {
	inputs := []string{
		"", "a", "a\r\n", "a\r\n\r\n", "a\r\n\r\n\r\n", "a  b\t\r\n", "  \r\n",
		"\r\n\r\n", "a\r\n \t \r\n\r\n", "a\n\n\nb", " \t ", "a\rb", "a\r\r\nb\r\n",
		"a\r\n\r\n\r\nB\r\n", "x \t y\t \r\n \r\n\r\n",
	}
	for _, in := range inputs {
		for _, m := range []Mode{Strict, Relaxed} {
			b, err := Canonicalize([][]byte{[]byte(in)}, m)
			if err != nil {
				t.Fatal(err)
			}
			seen := make([]int, len(in))
			for _, s := range b.Segments {
				for _, sp := range s.Source {
					if sp.Start < 0 || sp.End > len(in) || sp.Start > sp.End {
						t.Fatalf("%q/%s: bad span %v", in, m, sp)
					}
					for i := sp.Start; i < sp.End; i++ {
						seen[i]++
					}
				}
				if s.SourceBytes != 0 {
					got := 0
					for _, sp := range s.Source {
						got += sp.Len()
					}
					if got != s.SourceBytes {
						t.Fatalf("%q/%s: sourceBytes %d but spans cover %d", in, m, s.SourceBytes, got)
					}
				}
			}
			for i, c := range seen {
				if c != 1 {
					t.Fatalf("%q/%s: source byte %d seen %d times, want 1", in, m, i, c)
				}
			}
		}
	}
}

func TestFoldedRunKeepsWholeSource(t *testing.T) {
	in := []byte("ab \t\t cd")
	b, err := Canonicalize([][]byte{in}, Relaxed)
	if err != nil {
		t.Fatal(err)
	}
	if string(b.Canonical) != "ab cd" {
		t.Fatalf("canonical %q", b.Canonical)
	}
	var folded []Segment
	for _, s := range b.Segments {
		if s.Folded {
			folded = append(folded, s)
		}
	}
	if len(folded) != 1 {
		t.Fatalf("want exactly one folded segment, got %d", len(folded))
	}
	if len(folded[0].Source) != 1 || folded[0].Source[0] != (Span{2, 6}) {
		t.Fatalf("folded source %v, want [{2 6}]", folded[0].Source)
	}
	covered := coverage(b.Segments, len(b.Canonical))
	if !containsSpan(covered, Span{2, 6}) {
		t.Fatalf("covered spans %v do not include the whole folded run", covered)
	}
}

func TestChunkBoundaryIndependent(t *testing.T) {
	data := []byte("To: bob\r\nSubject: hi\r\n\r\nBody  \ttext\r\n \r\n\r\n\r\n")
	for _, m := range []Mode{Strict, Relaxed} {
		whole, err := Canonicalize([][]byte{data}, m)
		if err != nil {
			t.Fatal(err)
		}
		wantCov := coverage(whole.Segments, len(whole.Canonical))
		for size := 1; size <= len(data)+1; size++ {
			var parts [][]byte
			if size <= len(data) {
				parts = cut(data, size)
			} else {
				parts = [][]byte{data}
			}
			got, err := Canonicalize(parts, m)
			if err != nil {
				t.Fatal(err)
			}
			if !bytes.Equal(got.Canonical, whole.Canonical) {
				t.Fatalf("%s chunk=%d canonical %q, want %q", m, size, got.Canonical, whole.Canonical)
			}
			if cov := coverage(got.Segments, len(got.Canonical)); !sameSpans(cov, wantCov) {
				t.Fatalf("%s chunk=%d coverage %v, want %v", m, size, cov, wantCov)
			}
		}
	}
}

// TestSplitCRLFPair covers a CRLF whose CR and LF land in different chunks.
func TestSplitCRLFPair(t *testing.T) {
	cases := []struct {
		whole string
		parts [][]byte
	}{
		{"a\r\n\r\n", [][]byte{[]byte("a\r"), []byte("\n"), []byte("\r\n")}},
		{"a\r\n\r\n\r\n", [][]byte{[]byte("a\r"), []byte("\n\r"), []byte("\n"), []byte("\r\n")}},
	}
	for _, c := range cases {
		for _, m := range []Mode{Strict, Relaxed} {
			whole := mustCanon(t, [][]byte{[]byte(c.whole)}, m)
			split := mustCanon(t, c.parts, m)
			if string(split) != string(whole) {
				t.Fatalf("%s: split %q want %q", m, split, whole)
			}
		}
	}
}

// TestPartialCoverFoldedRun checks that a limit inside a folded run still
// reports the entire run's source.
func TestPartialCoverFoldedRun(t *testing.T) {
	in := []byte("ab  cd")
	limit := 3 // covers "ab "
	res, err := Verify(Request{Chunks: [][]byte{in}, Mode: Relaxed, Limit: &limit})
	if err != nil {
		t.Fatal(err)
	}
	if !res.LimitExceeded || res.CoveredBytes != 3 {
		t.Fatalf("limit state: exceeded=%v covered=%d", res.LimitExceeded, res.CoveredBytes)
	}
	// The copied prefix and the folded run are adjacent source bytes, so the
	// merged range is {0 4}; the folded run itself is still recorded whole
	// in Segments (see TestFoldedRunKeepsWholeSource).
	want := []Span{{0, 4}}
	if !sameSpans(res.Covered, want) {
		t.Fatalf("covered %v, want %v", res.Covered, want)
	}
	if !containsSpan(res.Covered, Span{2, 4}) {
		t.Fatalf("folded run {2 4} missing from coverage %v", res.Covered)
	}
}

// TestPartialCoverVerbatimPrefix checks byte-accurate clipping of copied text.
func TestPartialCoverVerbatimPrefix(t *testing.T) {
	in := []byte("abcdef")
	limit := 3
	res, err := Verify(Request{Chunks: [][]byte{in}, Mode: Strict, Limit: &limit})
	if err != nil {
		t.Fatal(err)
	}
	if !sameSpans(res.Covered, []Span{{0, 3}}) {
		t.Fatalf("covered %v, want [{0 3}]", res.Covered)
	}
}

// TestPartialCoverMappedCRLF checks a limit that falls inside a CRLF. The
// covered canonical bytes are "a" and the CR, so the LF at offset 2 is not
// covered.
func TestPartialCoverMappedCRLF(t *testing.T) {
	in := []byte("a\r\n\r\n")
	limit := 2 // "a" + CR
	res, err := Verify(Request{Chunks: [][]byte{in}, Mode: Strict, Limit: &limit})
	if err != nil {
		t.Fatal(err)
	}
	if !sameSpans(res.Covered, []Span{{0, 2}}) {
		t.Fatalf("covered %v, want [{0 2}]", res.Covered)
	}
}

func TestLimitZero(t *testing.T) {
	in := []byte("abc")
	zero := 0
	res, err := Verify(Request{Chunks: [][]byte{in}, Mode: Strict, Limit: &zero})
	if err != nil {
		t.Fatal(err)
	}
	if res.CoveredBytes != 0 || res.Covered != nil || !res.LimitExceeded {
		t.Fatalf("zero limit: coveredBytes=%d covered=%v exceeded=%v", res.CoveredBytes, res.Covered, res.LimitExceeded)
	}
	if res.Match {
		t.Fatal("zero-limit digest must not match a non-empty expectation")
	}
}

// TestCoveredSegmentsFoldedRun checks that the covered view keeps a folded
// run whole, including its complete source span.
func TestCoveredSegmentsFoldedRun(t *testing.T) {
	in := []byte("ab  cd")
	limit := 3 // "ab" + folded SP
	res, err := Verify(Request{Chunks: [][]byte{in}, Mode: Relaxed, Limit: &limit})
	if err != nil {
		t.Fatal(err)
	}
	cs := res.CoveredSegments()
	var got []byte
	for _, s := range cs {
		got = append(got, s.Canon...)
	}
	if len(got) != limit {
		t.Fatalf("covered canonical %q has %d bytes, want %d", got, len(got), limit)
	}
	if string(got) != "ab " {
		t.Fatalf("covered canonical %q, want %q", got, "ab ")
	}
	var folded *Segment
	for i := range cs {
		if cs[i].Folded {
			folded = &cs[i]
		}
	}
	if folded == nil {
		t.Fatal("covered view dropped the folded run")
	}
	if len(folded.Source) != 1 || folded.Source[0] != (Span{2, 4}) || folded.SourceBytes != 2 {
		t.Fatalf("folded covered source %v (bytes %d), want [{2 4}] (2)", folded.Source, folded.SourceBytes)
	}
}

// TestCoveredSegmentsClipsCopy checks that a copied segment is clipped to the
// covered prefix while an atomic one keeps its whole source.
func TestCoveredSegmentsClipsCopy(t *testing.T) {
	in := []byte("abcdef")
	limit := 3
	res, err := Verify(Request{Chunks: [][]byte{in}, Mode: Strict, Limit: &limit})
	if err != nil {
		t.Fatal(err)
	}
	cs := res.CoveredSegments()
	if len(cs) != 1 || string(cs[0].Canon) != "abc" {
		t.Fatalf("covered segments %+v", cs)
	}
	if len(cs[0].Source) != 1 || cs[0].Source[0] != (Span{0, 3}) || cs[0].SourceBytes != 3 {
		t.Fatalf("clipped source %v bytes %d", cs[0].Source, cs[0].SourceBytes)
	}
}

func containsSpan(spans []Span, want Span) bool {
	for _, s := range spans {
		if s.Start <= want.Start && s.End >= want.End {
			return true
		}
	}
	return false
}

func sameSpans(a, b []Span) bool {
	if len(a) != len(b) {
		return false
	}
	for i := range a {
		if a[i] != b[i] {
			return false
		}
	}
	return true
}
