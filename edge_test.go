package cliphist

import (
	"testing"
)

func TestReplaceLengthVariations(t *testing.T) {
	// Shrink: replace 3 characters with 1, then check span continuity and
	// masking behavior on every boundary position.
	l := New()
	id, src := l.Copy("abcdef")
	res, err := l.Replace(id, Interval{1, 4}, "X") // bcd -> X
	if err != nil {
		t.Fatalf("shrink Replace: %v", err)
	}
	if res.Entry.Text != "aXef" {
		t.Fatalf("shrink text = %q", res.Entry.Text)
	}
	// Every output position must carry the original source (the
	// replacement inherits it), so revoking it masks all four.
	l.Revoke(src)
	if got := mustRender(t, l, res.ID); got != mask(4) {
		t.Fatalf("shrink masking = %q", got)
	}

	// Grow: replace 1 character with 4 in a fresh library.
	l2 := New()
	id2, src2 := l2.Copy("abcdef")
	res2, err := l2.Replace(id2, Interval{2, 3}, "WXYZ") // c -> WXYZ
	if err != nil {
		t.Fatalf("grow Replace: %v", err)
	}
	if res2.Entry.Text != "abWXYZdef" {
		t.Fatalf("grow text = %q", res2.Entry.Text)
	}
	// Approved source masks only the four inserted characters.
	l2.Revoke(res2.Approved[0].Source)
	if got := mustRender(t, l2, res2.ID); got != "ab"+mask(4)+"def" {
		t.Fatalf("grow approved masking = %q", got)
	}
	// Original source masks everything (inserted text inherits it too).
	l2.Revoke(src2)
	if got := mustRender(t, l2, res2.ID); got != mask(9) {
		t.Fatalf("grow full masking = %q", got)
	}

	// Replace at the very end of the text.
	l3 := New()
	id3, src3 := l3.Copy("abc")
	res3, err := l3.Replace(id3, Interval{2, 3}, "ZZ")
	if err != nil {
		t.Fatalf("tail Replace: %v", err)
	}
	if res3.Entry.Text != "abZZ" {
		t.Fatalf("tail text = %q", res3.Entry.Text)
	}
	l3.Revoke(src3)
	if got := mustRender(t, l3, res3.ID); got != mask(4) {
		t.Fatalf("tail masking = %q", got)
	}
}

func TestReplaceDeletion(t *testing.T) {
	l := New()
	id, src := l.Copy("abcdef")

	// Delete the middle two characters: no approved source is allocated.
	res, err := l.Replace(id, Interval{2, 4}, "")
	if err != nil {
		t.Fatalf("deletion Replace: %v", err)
	}
	if res.Entry.Text != "abef" || len(res.Approved) != 0 {
		t.Fatalf("deletion result = %+v", res)
	}
	// Spans must still tile the whole remaining text.
	if !spansCover(res.Entry.Spans, 4) {
		t.Fatalf("deletion spans do not tile text: %+v", res.Entry.Spans)
	}
	l.Revoke(src)
	if got := mustRender(t, l, res.ID); got != mask(4) {
		t.Fatalf("deletion masking = %q", got)
	}
}

func TestEditInsertionAndDeletionSpans(t *testing.T) {
	l := New()
	id, _ := l.Copy("abcdef")

	// Pure insertion at position 2: existing text keeps its source, typed
	// text gets an independent one.
	edited, editSrc, err := l.Edit(id, Interval{2, 2}, "XY")
	if err != nil {
		t.Fatalf("insertion Edit: %v", err)
	}
	if edited.Text != "abXYcdef" || editSrc == 0 {
		t.Fatalf("insertion result = %q src=%d", edited.Text, editSrc)
	}
	if !spansCover(edited.Spans, 8) {
		t.Fatalf("insertion spans do not tile: %+v", edited.Spans)
	}
	l.Revoke(editSrc)
	if got := mustRender(t, l, id); got != "ab"+mask(2)+"cdef" {
		t.Fatalf("typed-source masking = %q", got)
	}
	if _, err := l.Undo(id); err != nil {
		t.Fatalf("Undo: %v", err)
	}
	if got := mustRender(t, l, id); got != "abcdef" {
		t.Fatalf("undo insertion = %q", got)
	}

	// Pure deletion through Edit.
	if _, _, err := l.Edit(id, Interval{0, 2}, ""); err != nil {
		t.Fatalf("deletion Edit: %v", err)
	}
	e, err := l.Entry(id)
	if err != nil {
		t.Fatal(err)
	}
	if e.Text != "cdef" || !spansCover(e.Spans, 4) {
		t.Fatalf("deletion result = %+v", e)
	}
}

func TestMultipleEditsThenUndoAll(t *testing.T) {
	l := New()
	id, src := l.Copy("abc")

	if _, _, err := l.Edit(id, Interval{3, 3}, "d"); err != nil { // abcd
		t.Fatal(err)
	}
	if _, _, err := l.Edit(id, Interval{4, 4}, "e"); err != nil { // abcde
		t.Fatal(err)
	}
	if got := mustRender(t, l, id); got != "abcde" {
		t.Fatalf("after two edits = %q", got)
	}
	l.Revoke(src)
	if _, err := l.Undo(id); err != nil { // back to abcd
		t.Fatal(err)
	}
	// "abc" carry the revoked original source; the typed "d" keeps its
	// independent source and stays readable.
	if got := mustRender(t, l, id); got != mask(3)+"d" {
		t.Fatalf("first undo with revoked source = %q", got)
	}
	if _, err := l.Undo(id); err != nil { // back to abc
		t.Fatal(err)
	}
	// Undoing again removes the independently typed "d" entirely; the
	// remaining characters are all revoked.
	if got := mustRender(t, l, id); got != mask(3) {
		t.Fatalf("second undo with revoked source = %q", got)
	}
	if l.CanUndo(id) {
		t.Fatal("undo stack must be empty")
	}
}

func TestWholeBlockThreeInputsAndPartialRevocation(t *testing.T) {
	l := New()
	a, aSrc := l.Copy("a")
	b, bSrc := l.Copy("b")
	c, cSrc := l.Copy("c")

	res, err := l.Transform(TransformSpec{
		Text:       "merged",
		Inputs:     []EntryID{a, b, c},
		WholeBlock: true,
	})
	if err != nil {
		t.Fatal(err)
	}
	// Conservative union: all three sources on every one of six chars.
	want := []Span{{Start: 0, End: 6, Sources: []SourceID{aSrc, bSrc, cSrc}}}
	if !spansEqual(res.Entry.Spans, want) {
		t.Fatalf("union spans = %+v", res.Entry.Spans)
	}
	l.Revoke(bSrc)
	if got := mustRender(t, l, res.ID); got != mask(6) {
		t.Fatalf("whole-block partial revocation = %q", got)
	}
}

func TestSnapshotRenderOfDerivedChains(t *testing.T) {
	l := New()
	base, src := l.Copy("abcdef")
	step1, err := l.Extract(base, Interval{1, 5}) // bcde
	if err != nil {
		t.Fatal(err)
	}
	step2, err := l.Extract(step1.ID, Interval{1, 3}) // cd
	if err != nil {
		t.Fatal(err)
	}
	snap := step2.Entry

	l.Revoke(src)
	// An old snapshot taken before revocation still renders against the
	// current global revocation set.
	if got := l.RenderSnapshot(snap); got != mask(2) {
		t.Fatalf("stale snapshot rendering = %q", got)
	}
}

func TestListOrderAndEmptyCopy(t *testing.T) {
	l := New()
	id1, _ := l.Copy("")
	id2, _ := l.Copy("x")
	list := l.List()
	if len(list) != 2 || list[0].ID != id1 || list[1].ID != id2 {
		t.Fatalf("List = %+v", list)
	}
	if len(list[0].Spans) != 0 || list[0].Text != "" {
		t.Fatalf("empty copy spans = %+v", list[0].Spans)
	}
	// Rendering an empty entry yields an empty string.
	if got := mustRender(t, l, id1); got != "" {
		t.Fatalf("empty render = %q", got)
	}
	// An empty entry cannot feed a whole-block transform on its own
	// because it contributes no sources.
	if _, err := l.Transform(TransformSpec{
		Text: "out", Inputs: []EntryID{id1}, WholeBlock: true,
	}); err == nil {
		t.Fatal("empty input whole-block transform must fail")
	}
}

func spansCover(spans []Span, n int) bool {
	covered := make([]bool, n)
	for _, s := range spans {
		if s.Start < 0 || s.End > n || s.Start >= s.End || len(s.Sources) == 0 {
			return false
		}
		for p := s.Start; p < s.End; p++ {
			if covered[p] {
				return false
			}
			covered[p] = true
		}
	}
	for _, ok := range covered {
		if !ok {
			return false
		}
	}
	return true
}
