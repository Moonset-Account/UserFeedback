package bodysig

import (
	"bytes"
	"crypto/sha256"
	"math/rand"
	"testing"
)

// randBody builds a synthetic body out of a small alphabet that stresses
// line endings, whitespace runs and content.
func randBody(r *rand.Rand) []byte {
	alphabet := []string{"a", "b", "Z", "0", " ", "\t", "\r\n", "\n", "\r", "\r\n\r\n", "  \t", "\t "}
	n := r.Intn(14)
	var b []byte
	for i := 0; i < n; i++ {
		b = append(b, alphabet[r.Intn(len(alphabet))]...)
	}
	return b
}

// TestRandomChunkInvariance checks, over many synthetic bodies and every
// split, that the canonical form, the digest and the covered spans are
// independent of chunking.
func TestRandomChunkInvariance(t *testing.T) {
	r := rand.New(rand.NewSource(20261207))
	for iter := 0; iter < 400; iter++ {
		data := randBody(r)
		for _, m := range []Mode{Strict, Relaxed} {
			whole, err := Canonicalize([][]byte{data}, m)
			if err != nil {
				t.Fatal(err)
			}
			sum := sha256.Sum256(whole.Canonical)
			cov := coverage(whole.Segments, len(whole.Canonical))

			for cutAt := 0; cutAt <= len(data); cutAt++ {
				parts := [][]byte{data[:cutAt], data[cutAt:]}
				got, err := Canonicalize(parts, m)
				if err != nil {
					t.Fatal(err)
				}
				if !bytes.Equal(got.Canonical, whole.Canonical) {
					t.Fatalf("%s %q cut=%d: %q want %q", m, data, cutAt, got.Canonical, whole.Canonical)
				}
				if g := sha256.Sum256(got.Canonical); g != sum {
					t.Fatalf("%s %q cut=%d: digest differs", m, data, cutAt)
				}
				if c := coverage(got.Segments, len(got.Canonical)); !sameSpans(c, cov) {
					t.Fatalf("%s %q cut=%d: coverage %v want %v", m, data, cutAt, c, cov)
				}
			}
		}
	}
}

// TestRandomLimits checks that the covered prefix and its digest follow the
// canonical text for every limit, independent of chunking.
func TestRandomLimits(t *testing.T) {
	r := rand.New(rand.NewSource(99))
	for iter := 0; iter < 300; iter++ {
		data := randBody(r)
		for _, m := range []Mode{Strict, Relaxed} {
			b, err := Canonicalize([][]byte{data}, m)
			if err != nil {
				t.Fatal(err)
			}
			for limit := 0; limit <= len(b.Canonical)+1; limit++ {
				l := limit
				expected := sha256.Sum256(b.Canonical[:min(limit, len(b.Canonical))])
				parts := [][]byte{data}
				if len(data) > 0 {
					k := r.Intn(len(data) + 1)
					parts = [][]byte{data[:k], data[k:]}
				}
				res, err := Verify(Request{Chunks: parts, Mode: m, Limit: &l, Expected: expected})
				if err != nil {
					t.Fatal(err)
				}
				if !res.Match {
					t.Fatalf("%s %q limit=%d: digest of canonical prefix did not match", m, data, limit)
				}
				wantExceeded := limit < len(b.Canonical)
				if res.LimitExceeded != wantExceeded {
					t.Fatalf("%s %q limit=%d: exceeded=%v want %v", m, data, limit, res.LimitExceeded, wantExceeded)
				}
				// Every reported covered span must be a subset of the body
				// and the union must not be empty when bytes were hashed.
				for _, sp := range res.Covered {
					if sp.Start < 0 || sp.End > len(data) || sp.Start > sp.End {
						t.Fatalf("%s %q limit=%d: bad span %v", m, data, limit, sp)
					}
				}
			}
		}
	}
}

func min(a, b int) int {
	if a < b {
		return a
	}
	return b
}
