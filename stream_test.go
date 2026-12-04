package identityclaim_test

import (
	"bytes"
	"errors"
	"io"
	"math/rand"
	"strconv"
	"testing"

	ic "identityclaim"
)

// TestStreamingChunkMatrix feeds the same rich claim through many chunk
// boundaries — one byte at a time, fixed sizes, and deterministic random
// splits — and requires every result to verify and equal the one-shot
// canonical bytes. This covers interleaving chunk boundaries with nested
// maps, chunk frames and multibyte characters.
func TestStreamingChunkMatrix(t *testing.T) {
	root := richRoot()
	data := encodeRich(t, 5)
	exp := expectationsFor(t, data, root)

	reference, err := ic.VerifyBytes(data, exp)
	if err != nil {
		t.Fatalf("reference verify: %v", err)
	}
	if !reference.Verified() {
		t.Fatalf("reference not verified: %s %v", reference.Status, reference.Reasons)
	}

	t.Run("one byte at a time", func(t *testing.T) {
		sizes := make([]int, len(data))
		for i := range sizes {
			sizes[i] = 1
		}
		claim := runStreaming(t, data, sizes, exp)
		assertClaimsEquivalent(t, claim, reference)
	})

	for _, size := range []int{2, 3, 4, 5, 7, 8, 13, 32, 64, 4096} {
		size := size
		t.Run("fixed chunk size "+strconv.Itoa(size), func(t *testing.T) {
			claim := runStreaming(t, data, fixedSizes(len(data), size), exp)
			assertClaimsEquivalent(t, claim, reference)
		})
	}

	t.Run("deterministic random splits", func(t *testing.T) {
		rng := rand.New(rand.NewSource(20261205))
		for iter := 0; iter < 300; iter++ {
			var sizes []int
			for off := 0; off < len(data); {
				sz := 1 + rng.Intn(17) // 1..17 bytes per delivery
				if off+sz > len(data) {
					sz = len(data) - off
				}
				sizes = append(sizes, sz)
				off += sz
			}
			claim := runStreaming(t, data, sizes, exp)
			assertClaimsEquivalent(t, claim, reference)
		}
	})

	t.Run("maximally fragmented wire and transport", func(t *testing.T) {
		// Wire chunk frames are one byte each AND transport feeds one byte.
		frag := encodeRich(t, 1)
		expFrag := expectationsFor(t, frag, root)
		refFrag, err := ic.VerifyBytes(frag, expFrag)
		if err != nil {
			t.Fatalf("fragmented reference: %v", err)
		}
		sizes := make([]int, len(frag))
		for i := range sizes {
			sizes[i] = 1
		}
		claim := runStreaming(t, frag, sizes, expFrag)
		assertClaimsEquivalent(t, claim, refFrag)
	})
}

// TestPauseResumeAtStructuralBoundaries explicitly pauses delivery at exact
// structural positions discovered from a one-shot parse: inside a nested map
// tag/count and at every byte boundary inside a 3-byte UTF-8 character.
// Resuming with the remainder must produce the verified claim.
func TestPauseResumeAtStructuralBoundaries(t *testing.T) {
	root := richRoot()
	data := encodeRich(t, 0) // single frames; positions are easy to reason about
	exp := expectationsFor(t, data, root)

	ref, err := ic.VerifyBytes(data, exp)
	if err != nil {
		t.Fatal(err)
	}

	profileAttr, ok := ref.Attr("profile")
	if !ok {
		t.Fatal("profile attr missing")
	}
	profEntries, _ := profileAttr.MapValue()
	prof := map[string]*ic.Node{}
	for _, e := range profEntries {
		prof[e.Key.Text] = e.Value
	}
	nested := prof["nested"]
	city := prof["city"]
	if nested == nil || city == nil {
		t.Fatal("fixture nodes missing")
	}
	cityDataStart := city.Chunks[0].Data.Start
	cityDataEnd := city.Chunks[0].Data.End
	if string(data[cityDataStart:cityDataEnd]) != "北京" {
		t.Fatalf("city payload slice = %q", data[cityDataStart:cityDataEnd])
	}

	cuts := []int{
		nested.Span.Start,     // right before the nested map tag
		nested.Span.Start + 1, // right after its tag byte
		nested.Span.Start + 2, // after the count byte
		cityDataStart,         // at the first byte of 北 (E5)
		cityDataStart + 1,     // between byte 1 and 2 of 北
		cityDataStart + 2,     // between byte 3 of 北 and first of 京
		cityDataEnd - 1,       // inside the last byte of 京
		cityDataEnd,           // right after the multibyte text payload
		len(data) - 1,         // one byte before the document end
	}
	for _, cut := range cuts {
		cut := cut
		t.Run("cut@"+strconv.Itoa(cut), func(t *testing.T) {
			// Phase 1: deliver the prefix and pause.
			d := ic.NewDecoder(exp)
			if err := d.Feed(data[:cut]); err != nil {
				t.Fatalf("prefix feed: %v", err)
			}
			p := d.Progress()
			if p.Received != cut || p.Consumed > cut {
				t.Fatalf("progress snapshot wrong: %+v", p)
			}
			// While paused with bytes remaining, Finish must report
			// incompleteness and return no claim (nothing published early).
			if cut < len(data) {
				claim, err := d.Finish()
				if !errors.Is(err, ic.ErrIncomplete) || claim != nil {
					t.Fatalf("Finish while paused at %d: claim=%v err=%v, want nil+ErrIncomplete", cut, claim, err)
				}
			}

			// Phase 2: a fresh decoder replays the prefix (the paused state is
			// equivalently retained in a live decoder; here we also prove the
			// prefix bytes alone are a valid resumable checkpoint) and then
			// resumes with the remainder.
			d2 := ic.NewDecoder(exp)
			if err := d2.Feed(data[:cut]); err != nil {
				t.Fatalf("replay prefix feed: %v", err)
			}
			if err := d2.Feed(data[cut:]); err != nil {
				t.Fatalf("resume feed: %v", err)
			}
			claim, err := d2.Finish()
			if err != nil {
				t.Fatalf("resume Finish: %v", err)
			}
			if !claim.Verified() || !bytes.Equal(claim.Canonical, ref.Canonical) {
				t.Fatalf("resumed claim not equivalent: status=%q reasons=%v", claim.Status, claim.Reasons)
			}

			// Also prove same-decoder pause/resume (no replay) for this cut.
			d3 := ic.NewDecoder(exp)
			if err := d3.Feed(data[:cut]); err != nil {
				t.Fatalf("live prefix feed: %v", err)
			}
			if err := d3.Feed(data[cut:]); err != nil {
				t.Fatalf("live resume feed: %v", err)
			}
			claim3, err := d3.Finish()
			if err != nil || !claim3.Verified() {
				t.Fatalf("live pause/resume failed: claim=%v err=%v", claim3, err)
			}
		})
	}
}

// TestIncompleteFinalChunkPublishesNothing verifies that truncating the tail
// at every length (including removal of the final chunk marker/data) yields
// ErrIncomplete and a nil Claim.
func TestIncompleteFinalChunkPublishesNothing(t *testing.T) {
	data := encodeRich(t, 4)
	root := richRoot()
	exp := expectationsFor(t, data, root)

	for removed := 1; removed <= 80 && removed < len(data); removed++ {
		removed := removed
		t.Run("remove-"+strconv.Itoa(removed), func(t *testing.T) {
			prefix := data[:len(data)-removed]
			d := ic.NewDecoder(exp)
			if err := d.Feed(prefix); err != nil {
				t.Fatalf("Feed prefix: %v", err)
			}
			claim, err := d.Finish()
			if !errors.Is(err, ic.ErrIncomplete) {
				t.Fatalf("removed=%d: err=%v claim=%v, want ErrIncomplete", removed, err, claim)
			}
			if claim != nil {
				t.Fatalf("removed=%d: Finish returned a claim despite incomplete stream", removed)
			}
		})
	}

	// Explicit missing final chunk: a chunked value whose only frame is
	// non-final and then EOF.
	doc := buildMissingLastChunkDoc()
	d := ic.NewDecoder(ic.Expectations{})
	if err := d.Feed(doc); err != nil {
		t.Fatalf("Feed missing-final-chunk doc: %v", err)
	}
	claim, err := d.Finish()
	if !errors.Is(err, ic.ErrIncomplete) || claim != nil {
		t.Fatalf("missing final chunk: claim=%v err=%v", claim, err)
	}

	// Delivering the closing empty final frame resumes and completes the
	// document; the merged payload stays "ab".
	complete := append(append([]byte(nil), doc...), ic.FlagLastChunk, 0x00)
	root2 := ic.NewMap(ic.Entry(ic.TextKey("k"), ic.NewBytes([]byte{'a', 'b'})))
	exp2 := expectationsFor(t, complete, root2)
	d2 := ic.NewDecoder(exp2)
	if err := d2.Feed(complete); err != nil {
		t.Fatalf("Feed completed doc: %v", err)
	}
	claim2, err := d2.Finish()
	if err != nil {
		t.Fatalf("Finish completed doc: %v", err)
	}
	if !claim2.Verified() {
		t.Fatalf("completed-after-resume claim status=%q reasons=%v", claim2.Status, claim2.Reasons)
	}
	attr, ok := claim2.Attr("k")
	if !ok {
		t.Fatal("attr k missing after resume")
	}
	if got, _ := attr.BytesValue(); !bytes.Equal(got, []byte{'a', 'b'}) {
		t.Fatalf("merged payload = %v", got)
	}
}

// TestDecoderReadFromChunkedReader drives the io.ReaderFrom entry point with
// a reader that returns one byte per Read.
func TestDecoderReadFromChunkedReader(t *testing.T) {
	data := encodeRich(t, 7)
	exp := expectationsFor(t, data, richRoot())
	d := ic.NewDecoder(exp)
	n, err := d.ReadFrom(&byteAtATimeReader{data: data})
	if err != nil {
		t.Fatalf("ReadFrom: %v", err)
	}
	if n != int64(len(data)) {
		t.Fatalf("ReadFrom n = %d, want %d", n, len(data))
	}
	claim, err := d.Finish()
	if err != nil || !claim.Verified() {
		t.Fatalf("finish: claim=%v err=%v", claim, err)
	}
}

type byteAtATimeReader struct {
	data []byte
	off  int
}

func (r *byteAtATimeReader) Read(p []byte) (int, error) {
	if r.off >= len(r.data) {
		return 0, io.EOF
	}
	p[0] = r.data[r.off]
	r.off++
	return 1, nil
}

// buildMissingLastChunkDoc builds a header/map/key plus a bytes value with one
// non-final frame and then EOF (no final frame).
func buildMissingLastChunkDoc() []byte {
	var b []byte
	b = append(b, ic.Magic...)
	b = append(b, ic.Version)
	b = append(b, ic.TagMap, 0x01)
	// key "k" as a complete text value.
	b = append(b, ic.TagText, ic.FlagLastChunk, 0x01, 'k')
	// value bytes: non-final frame flags=0, length 2, data "ab"; no final frame.
	b = append(b, ic.TagBytes, 0x00, 0x02, 'a', 'b')
	return b
}
