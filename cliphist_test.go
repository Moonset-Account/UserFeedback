package cliphist

import (
	"errors"
	"strings"
	"testing"
	"unicode/utf8"
)

// mask builds a string of n MaskRune characters; assertions compare
// against it so tests never hard-code the glyph.
func mask(n int) string {
	return strings.Repeat(string(MaskRune), n)
}

func mustRender(t *testing.T, l *Library, id EntryID) string {
	t.Helper()
	s, err := l.Render(id)
	if err != nil {
		t.Fatalf("Render(%d): %v", id, err)
	}
	return s
}

func mustEntry(t *testing.T, l *Library, id EntryID) Entry {
	t.Helper()
	e, err := l.Entry(id)
	if err != nil {
		t.Fatalf("Entry(%d): %v", id, err)
	}
	return e
}

func TestCopyRenderRevokeBasic(t *testing.T) {
	l := New()

	id1, src1 := l.Copy("alpha")
	id2, src2 := l.Copy("alpha") // same text, independent copy/source

	if id1 == id2 || src1 == src2 {
		t.Fatalf("copies must be independent: ids %d/%d sources %d/%d", id1, id2, src1, src2)
	}
	if got := mustRender(t, l, id1); got != "alpha" {
		t.Fatalf("before revocation render = %q", got)
	}

	l.Revoke(src1)
	if !l.IsRevoked(src1) {
		t.Fatal("IsRevoked should report src1 revoked")
	}
	if l.IsRevoked(src2) {
		t.Fatal("src2 must not be revoked")
	}

	// Only the copy whose source was revoked is masked; the other copy of
	// the same text stays readable.
	if got := mustRender(t, l, id1); got != mask(5) {
		t.Fatalf("revoked copy render = %q, want %q", got, mask(5))
	}
	if got := mustRender(t, l, id2); got != "alpha" {
		t.Fatalf("untouched copy render = %q", got)
	}

	// Revoking an unknown source id is a safe no-op.
	l.Revoke(SourceID(9999))
}

func TestExplicitRangeMapping(t *testing.T) {
	l := New()
	aID, aSrc := l.Copy("abcdef") // indices 0..5
	bID, bSrc := l.Copy("XYZ")

	// Build "ab-XYZ-ef": prefix from a, middle from b, suffix from a.
	res, err := l.Transform(TransformSpec{
		Text:   "abXYZef",
		Inputs: []EntryID{aID, bID},
		RangeMaps: []RangeMap{
			{Input: aID, In: Interval{0, 2}, Out: Interval{0, 2}},
			{Input: bID, In: Interval{0, 3}, Out: Interval{2, 5}},
			{Input: aID, In: Interval{4, 6}, Out: Interval{5, 7}},
		},
	})
	if err != nil {
		t.Fatalf("Transform: %v", err)
	}

	wantSpans := []Span{
		{Start: 0, End: 2, Sources: []SourceID{aSrc}},
		{Start: 2, End: 5, Sources: []SourceID{bSrc}},
		{Start: 5, End: 7, Sources: []SourceID{aSrc}},
	}
	if !spansEqual(res.Entry.Spans, wantSpans) {
		t.Fatalf("spans = %+v, want %+v", res.Entry.Spans, wantSpans)
	}

	// Revoke only b: precisely the middle three characters are masked.
	l.Revoke(bSrc)
	if got := mustRender(t, l, res.ID); got != "ab"+mask(3)+"ef" {
		t.Fatalf("after b revoked render = %q", got)
	}
	// Revoke a as well: the parts derived from a are masked too, but the
	// already-masked middle stays masked.
	l.Revoke(aSrc)
	if got := mustRender(t, l, res.ID); got != mask(7) {
		t.Fatalf("after both revoked render = %q", got)
	}
}

func TestWholeBlockConservative(t *testing.T) {
	l := New()
	aID, aSrc := l.Copy("secret")
	bID, bSrc := l.Copy("public")

	// A conversion that only declares a whole-block relationship: the
	// library must conservatively attach ALL input sources to the whole
	// output, so revoking either source masks everything.
	res, err := l.Transform(TransformSpec{
		Text:       "mangled",
		Inputs:     []EntryID{aID, bID},
		WholeBlock: true,
	})
	if err != nil {
		t.Fatalf("whole-block Transform: %v", err)
	}
	want := []Span{{Start: 0, End: 7, Sources: []SourceID{aSrc, bSrc}}}
	if !spansEqual(res.Entry.Spans, want) {
		t.Fatalf("whole-block spans = %+v, want %+v", res.Entry.Spans, want)
	}

	l.Revoke(aSrc)
	if got := mustRender(t, l, res.ID); got != mask(7) {
		t.Fatalf("conservative masking failed: %q", got)
	}
	// Original entries are untouched by the transform.
	if got := mustRender(t, l, bID); got != "public" {
		t.Fatalf("source entry mutated: %q", got)
	}
}

func TestApprovedReplacementIndependentSource(t *testing.T) {
	l := New()
	id, src := l.Copy("abcdef")

	// Replace "cd" (2..4) with an approved "XY". The replacement gets an
	// independent source and no lineage to the replaced text.
	res, err := l.Replace(id, Interval{2, 4}, "XY")
	if err != nil {
		t.Fatalf("Replace: %v", err)
	}
	if res.Entry.Text != "abXYef" {
		t.Fatalf("replaced text = %q", res.Entry.Text)
	}
	if len(res.Approved) != 1 {
		t.Fatalf("want one approved source, got %d", len(res.Approved))
	}
	appr := res.Approved[0]
	if appr.Range != (Interval{2, 4}) || appr.Source == 0 || appr.Source == src {
		t.Fatalf("approved source allocation wrong: %+v", appr)
	}

	// Revoking the original source masks every position that still
	// carries it. The approved replacement inherits the original source,
	// so it is masked too; the replacement's independent source remains
	// available to be revoked on its own.
	l.Revoke(src)
	if got := mustRender(t, l, res.ID); got != mask(6) {
		t.Fatalf("inherited replacement must mask when original source is revoked: %q", got)
	}

	// In a fresh library, revoking only the approved source masks just
	// the replacement, because the prefix/suffix never carry it.
	l2 := New()
	id2, src2 := l2.Copy("abcdef")
	res2, err := l2.Replace(id2, Interval{2, 4}, "XY")
	if err != nil {
		t.Fatalf("Replace: %v", err)
	}
	l2.Revoke(res2.Approved[0].Source)
	if got := mustRender(t, l2, res2.ID); got != "ab"+mask(2)+"ef" {
		t.Fatalf("approved revocation render = %q", got)
	}
	if l2.IsRevoked(src2) {
		t.Fatal("original source must remain unrevoked")
	}

	// A non-inheriting approved range (plain Transform) stays readable
	// even when every input source is revoked: its characters carry only
	// the independent source.
	l3 := New()
	id3, src3 := l3.Copy("ab")
	res3, err := l3.Transform(TransformSpec{
		Text:   "aXYb",
		Inputs: []EntryID{id3},
		RangeMaps: []RangeMap{
			{Input: id3, In: Interval{0, 1}, Out: Interval{0, 1}},
			{Input: id3, In: Interval{1, 2}, Out: Interval{3, 4}},
		},
		ApprovedRanges: []Interval{{1, 3}},
	})
	if err != nil {
		t.Fatalf("non-inheriting transform: %v", err)
	}
	l3.Revoke(src3)
	if got := mustRender(t, l3, res3.ID); got != mask(1)+"XY"+mask(1) {
		t.Fatalf("independent approved text should survive: %q", got)
	}
}

func TestRepeatedPasteBothCopiesMasked(t *testing.T) {
	l := New()
	first, s1 := l.Copy("data")
	second, s2 := l.Copy("data")

	// A concatenation contains both pastes; each keeps its own source.
	res, err := l.Concat([]ConcatPart{{Entry: first}, {Entry: second}})
	if err != nil {
		t.Fatalf("Concat: %v", err)
	}
	if res.Entry.Text != "datadata" {
		t.Fatalf("concat text = %q", res.Entry.Text)
	}

	l.Revoke(s1)
	if got := mustRender(t, l, res.ID); got != mask(4)+"data" {
		t.Fatalf("after first paste revoked: %q", got)
	}
	// The security officer then revokes the second paste too: both halves
	// of the combined entry are masked, and both original entries as well.
	l.Revoke(s2)
	if got := mustRender(t, l, res.ID); got != mask(8) {
		t.Fatalf("after both pastes revoked: %q", got)
	}
	if got := mustRender(t, l, first); got != mask(4) {
		t.Fatalf("first original not masked: %q", got)
	}
	if got := mustRender(t, l, second); got != mask(4) {
		t.Fatalf("second original not masked: %q", got)
	}
}

func TestOldEntryMasksOnlyStillCarriedParts(t *testing.T) {
	l := New()
	id, src := l.Copy("abcdef")
	old := mustEntry(t, l, id)

	// Approve a replacement inside a derived entry: the replacement no
	// longer carries src.
	derived, err := l.Replace(id, Interval{2, 4}, "XY")
	if err != nil {
		t.Fatalf("Replace: %v", err)
	}

	l.Revoke(src)

	// Opening the old snapshot masks exactly the parts still carrying the
	// source: the whole old item did carry it, so all of it is masked.
	if got := l.RenderSnapshot(old); got != mask(6) {
		t.Fatalf("old snapshot render = %q", got)
	}
	// In the derived entry the replacement still carries the original
	// source as well as its own, so revoking the original masks all six
	// positions; the independent approved source would mask only the two
	// replacement characters if revoked on its own.
	if got := mustRender(t, l, derived.ID); got != mask(6) {
		t.Fatalf("derived partial masking = %q", got)
	}
	l.Revoke(derived.Approved[0].Source)
	if got := mustRender(t, l, derived.ID); got != mask(6) {
		t.Fatalf("double revocation still fully masked: %q", got)
	}
}

func TestDerivationInheritsRevocation(t *testing.T) {
	l := New()
	id, src := l.Copy("abcdef")
	l.Revoke(src)

	// Revocation happens BEFORE the derivation: extracting from an old
	// entry must still produce a fully masked new entry.
	ex, err := l.Extract(id, Interval{1, 5})
	if err != nil {
		t.Fatalf("Extract after revocation: %v", err)
	}
	if ex.Entry.Text != "bcde" {
		t.Fatalf("extracted text = %q", ex.Entry.Text)
	}
	if got := mustRender(t, l, ex.ID); got != mask(4) {
		t.Fatalf("derivation must inherit prior revocation: %q", got)
	}

	// A chain of further derivations keeps inheriting it.
	ex2, err := l.Extract(ex.ID, Interval{0, 2})
	if err != nil {
		t.Fatalf("second Extract: %v", err)
	}
	if got := mustRender(t, l, ex2.ID); got != mask(2) {
		t.Fatalf("chained derivation masking = %q", got)
	}

	// Whole-block derivation after revocation is masked as well.
	other, _ := l.Copy("zz")
	wb, err := l.Transform(TransformSpec{
		Text:       "out",
		Inputs:     []EntryID{ex2.ID, other},
		WholeBlock: true,
	})
	if err != nil {
		t.Fatalf("whole-block after revocation: %v", err)
	}
	if got := mustRender(t, l, wb.ID); got != mask(3) {
		t.Fatalf("whole-block derivation masking = %q", got)
	}
}

func TestEditUndoDoesNotRestoreRevokedText(t *testing.T) {
	l := New()
	id, src := l.Copy("abcdef")

	// User edits the entry locally, typing independently sourced text.
	edited, editSrc, err := l.Edit(id, Interval{2, 4}, "XY")
	if err != nil {
		t.Fatalf("Edit: %v", err)
	}
	if edited.Text != "abXYef" || editSrc == 0 {
		t.Fatalf("edit result text=%q src=%d", edited.Text, editSrc)
	}
	if !l.CanUndo(id) {
		t.Fatal("CanUndo should be true after an edit")
	}
	if got := mustRender(t, l, id); got != "abXYef" {
		t.Fatalf("render before revocation = %q", got)
	}

	// Revoke the ORIGINAL source while the edited version is current.
	l.Revoke(src)
	if got := mustRender(t, l, id); got != mask(2)+"XY"+mask(2) {
		t.Fatalf("edited render with original revoked = %q", got)
	}

	// Undo the edit: the old characters come back structurally, but the
	// global revocation still applies, so they must not become readable.
	restored, err := l.Undo(id)
	if err != nil {
		t.Fatalf("Undo: %v", err)
	}
	if restored.Text != "abcdef" {
		t.Fatalf("undo restored text = %q, want abcdef", restored.Text)
	}
	if got := mustRender(t, l, id); got != mask(6) {
		t.Fatalf("UNDO MUST NOT RESTORE REVOKED TEXT: got %q", got)
	}
	if l.CanUndo(id) {
		t.Fatal("undo stack should be empty after one undo")
	}
	if _, err := l.Undo(id); !errors.Is(err, ErrNothingToUndo) {
		t.Fatalf("second Undo err = %v, want ErrNothingToUndo", err)
	}

	// The independently typed source was never revoked.
	if l.IsRevoked(editSrc) {
		t.Fatal("user-typed source must be independent and unrevoked")
	}
}

func TestEditUndoInterleavingRevokeBeforeEdit(t *testing.T) {
	l := New()
	id, src := l.Copy("abcdef")
	l.Revoke(src) // revoked first, user edits afterwards

	if _, _, err := l.Edit(id, Interval{0, 6}, "fresh"); err != nil {
		t.Fatalf("Edit after revocation: %v", err)
	}
	// The new user-typed content has its own source and is readable.
	if got := mustRender(t, l, id); got != "fresh" {
		t.Fatalf("typed content should be readable: %q", got)
	}
	// Undo must reveal only masked old text, never the secret.
	if _, err := l.Undo(id); err != nil {
		t.Fatalf("Undo: %v", err)
	}
	if got := mustRender(t, l, id); got != mask(6) {
		t.Fatalf("undo after prior revocation leaked text: %q", got)
	}
}

func TestRuneOffsetsAreCharacterBased(t *testing.T) {
	l := New()
	id, src := l.Copy("你好世界abc") // 4 CJK + 3 ASCII = 7 runes, 15 bytes
	if n, _ := l.TextLen(id); n != 7 {
		t.Fatalf("TextLen = %d, want 7 runes", n)
	}
	ex, err := l.Extract(id, Interval{0, 4}) // first four CJK characters
	if err != nil {
		t.Fatalf("Extract CJK: %v", err)
	}
	if ex.Entry.Text != "你好世界" || utf8.RuneCountInString(ex.Entry.Text) != 4 {
		t.Fatalf("extracted CJK = %q", ex.Entry.Text)
	}
	l.Revoke(src)
	if got := mustRender(t, l, ex.ID); got != strings.Repeat(string(MaskRune), 4) {
		t.Fatalf("CJK masking = %q", got)
	}
	if utf8.RuneCountInString(mustRender(t, l, id)) != 7 {
		t.Fatal("masking must preserve rune length")
	}
}

func TestConcatMergeAndInterleaving(t *testing.T) {
	l := New()
	aID, aSrc := l.Copy("ab")
	bID, bSrc := l.Copy("cd")

	res, err := l.Concat([]ConcatPart{{Entry: aID}, {Entry: bID}})
	if err != nil {
		t.Fatalf("Concat: %v", err)
	}
	want := []Span{
		{Start: 0, End: 2, Sources: []SourceID{aSrc}},
		{Start: 2, End: 4, Sources: []SourceID{bSrc}},
	}
	if !spansEqual(res.Entry.Spans, want) {
		t.Fatalf("concat spans = %+v want %+v", res.Entry.Spans, want)
	}

	// Interleave: revoke a, edit over the boundary with independently
	// sourced text, revoke b, then undo — neither secret may reappear.
	l.Revoke(aSrc)
	if got := mustRender(t, l, res.ID); got != mask(2)+"cd" {
		t.Fatalf("interleave step 1: %q", got)
	}
	if _, _, err := l.Edit(res.ID, Interval{1, 3}, "ZZ"); err != nil {
		t.Fatalf("boundary Edit: %v", err)
	}
	if got := mustRender(t, l, res.ID); got != mask(1)+"ZZ"+"d" {
		t.Fatalf("interleave step 2: %q", got)
	}
	l.Revoke(bSrc)
	if got := mustRender(t, l, res.ID); got != mask(1)+"ZZ"+mask(1) {
		t.Fatalf("interleave step 3: %q", got)
	}
	if _, err := l.Undo(res.ID); err != nil {
		t.Fatalf("Undo: %v", err)
	}
	if got := mustRender(t, l, res.ID); got != mask(4) {
		t.Fatalf("interleave undo leaked text: %q", got)
	}
}

func TestFanOutAndUnionProvenance(t *testing.T) {
	l := New()
	aID, aSrc := l.Copy("ab")
	bID, bSrc := l.Copy("cd")

	// One output interval claims both input intervals as its origin: the
	// output chars carry the union of both sources.
	res, err := l.Transform(TransformSpec{
		Text:   "WXYZ",
		Inputs: []EntryID{aID, bID},
		RangeMaps: []RangeMap{
			{Input: aID, In: Interval{0, 2}, Out: Interval{0, 2}},
			{Input: bID, In: Interval{0, 2}, Out: Interval{2, 4}},
		},
		ApprovedRanges: []Interval{{1, 3}},
	})
	if err != nil {
		t.Fatalf("Transform: %v", err)
	}
	// Positions: 0={a}, 1={a,appr}, 2={b,appr}, 3={b}
	got := spanSourcesAt(res.Entry.Spans, 1)
	if !sourceSetEqual(got, []SourceID{aSrc, res.Approved[0].Source}) {
		t.Fatalf("position 1 sources = %v", got)
	}
	l.Revoke(aSrc)
	// Position 0 masks (a), position 1 still masks because it retains a,
	// position 2 stays readable (b + approved), position 3 readable.
	if got := mustRender(t, l, res.ID); got != mask(2)+"YZ" {
		t.Fatalf("union masking = %q", got)
	}
	l.Revoke(bSrc)
	if got := mustRender(t, l, res.ID); got != mask(4) {
		t.Fatalf("full masking = %q", got)
	}
}

func TestValidationErrors(t *testing.T) {
	l := New()
	id, _ := l.Copy("abc")
	missing := EntryID(999)

	cases := []struct {
		name string
		run  func() error
		want error
	}{
		{"empty transform text", func() error {
			_, err := l.Transform(TransformSpec{Text: "", Inputs: []EntryID{id}, WholeBlock: true})
			return err
		}, ErrEmptyText},
		{"unknown input entry", func() error {
			_, err := l.Transform(TransformSpec{Text: "x", Inputs: []EntryID{missing}, WholeBlock: true})
			return err
		}, ErrEntryNotFound},
		{"duplicate inputs", func() error {
			_, err := l.Transform(TransformSpec{Text: "x", Inputs: []EntryID{id, id}, WholeBlock: true})
			return err
		}, ErrDuplicateInput},
		{"whole block without inputs", func() error {
			_, err := l.Transform(TransformSpec{Text: "x", WholeBlock: true})
			return err
		}, ErrOutputNotCovered},
		{"bad input interval", func() error {
			_, err := l.Transform(TransformSpec{
				Text: "x", Inputs: []EntryID{id},
				RangeMaps: []RangeMap{{Input: id, In: Interval{2, 1}, Out: Interval{0, 1}}},
			})
			return err
		}, ErrInvalidInterval},
		{"output interval out of bounds", func() error {
			_, err := l.Transform(TransformSpec{
				Text: "x", Inputs: []EntryID{id},
				RangeMaps: []RangeMap{{Input: id, In: Interval{0, 1}, Out: Interval{0, 5}}},
			})
			return err
		}, ErrInvalidInterval},
		{"uncovered output gap", func() error {
			_, err := l.Transform(TransformSpec{
				Text: "xy", Inputs: []EntryID{id},
				RangeMaps: []RangeMap{{Input: id, In: Interval{0, 1}, Out: Interval{0, 1}}},
			})
			return err
		}, ErrOutputNotCovered},
		{"overlapping output maps union sources", func() error {
			_, err := l.Transform(TransformSpec{
				Text: "xy", Inputs: []EntryID{id},
				RangeMaps: []RangeMap{
					{Input: id, In: Interval{0, 1}, Out: Interval{0, 2}},
					{Input: id, In: Interval{1, 2}, Out: Interval{0, 1}},
				},
			})
			return err
		}, nil},
		{"map input not listed", func() error {
			other, _ := l.Copy("z")
			_, err := l.Transform(TransformSpec{
				Text: "z", Inputs: []EntryID{id},
				RangeMaps: []RangeMap{{Input: other, In: Interval{0, 1}, Out: Interval{0, 1}}},
			})
			return err
		}, ErrEntryNotFound},
		{"approved range out of bounds", func() error {
			_, err := l.Transform(TransformSpec{
				Text: "x", Inputs: []EntryID{id}, WholeBlock: true,
				ApprovedRanges: []Interval{{0, 5}},
			})
			return err
		}, ErrApprovedRangeInvalid},
		{"approved ranges overlap", func() error {
			_, err := l.Transform(TransformSpec{
				Text: "xyz", Inputs: []EntryID{id}, WholeBlock: true,
				ApprovedRanges: []Interval{{0, 2}, {1, 3}},
			})
			return err
		}, ErrApprovedOverlap},
		{"entry not found render", func() error { _, err := l.Render(missing); return err }, ErrEntryNotFound},
		{"entry not found edit", func() error {
			_, _, err := l.Edit(missing, Interval{0, 1}, "x")
			return err
		}, ErrEntryNotFound},
		{"edit bad interval", func() error {
			_, _, err := l.Edit(id, Interval{0, 9}, "x")
			return err
		}, ErrInvalidInterval},
		{"extract empty interval", func() error {
			_, err := l.Extract(id, Interval{1, 1})
			return err
		}, ErrEmptyText},
		{"replace deletes everything", func() error {
			_, err := l.Replace(id, Interval{0, 3}, "")
			return err
		}, ErrEmptyText},
		{"concat duplicate", func() error {
			_, err := l.Concat([]ConcatPart{{Entry: id}, {Entry: id}})
			return err
		}, ErrDuplicateInput},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			err := tc.run()
			if tc.want == nil {
				if err != nil {
					t.Fatalf("expected success, got %v", err)
				}
				return
			}
			if !errors.Is(err, tc.want) {
				t.Fatalf("err = %v, want errors.Is %v", err, tc.want)
			}
		})
	}

	// Whole-block mode must refuse explicit maps rather than silently
	// ignoring them.
	if _, err := l.Transform(TransformSpec{
		Text: "x", Inputs: []EntryID{id}, WholeBlock: true,
		RangeMaps: []RangeMap{{Input: id, In: Interval{0, 1}, Out: Interval{0, 1}}},
	}); err == nil {
		t.Fatal("whole-block transform with range maps must fail")
	}
}

func TestSnapshotsAreIndependent(t *testing.T) {
	l := New()
	id, _ := l.Copy("abc")
	e, err := l.Entry(id)
	if err != nil {
		t.Fatal(err)
	}
	e.Spans[0].Sources[0] = SourceID(424242)
	e.Text = "tampered"

	again := mustEntry(t, l, id)
	if again.Text != "abc" || again.Spans[0].Sources[0] == SourceID(424242) {
		t.Fatalf("caller mutation leaked into library state: %+v", again)
	}
	if got := mustRender(t, l, id); got != "abc" {
		t.Fatalf("render after snapshot tampering = %q", got)
	}
}

// ---- small comparison helpers ----

func spansEqual(a, b []Span) bool {
	if len(a) != len(b) {
		return false
	}
	for i := range a {
		if a[i].Start != b[i].Start || a[i].End != b[i].End || !sourceSetEqual(a[i].Sources, b[i].Sources) {
			return false
		}
	}
	return true
}

func sourceSetEqual(a, b []SourceID) bool {
	if len(a) != len(b) {
		return false
	}
	seen := make(map[SourceID]int)
	for _, s := range a {
		seen[s]++
	}
	for _, s := range b {
		seen[s]--
	}
	for _, v := range seen {
		if v != 0 {
			return false
		}
	}
	return true
}

func spanSourcesAt(spans []Span, pos int) []SourceID {
	for _, s := range spans {
		if pos >= s.Start && pos < s.End {
			return append([]SourceID(nil), s.Sources...)
		}
	}
	return nil
}
