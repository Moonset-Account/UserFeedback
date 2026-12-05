package cliphist

import (
	"fmt"
	"unicode/utf8"
)

// Edit applies one local user edit to an existing entry in place: the
// half-open rune interval iv is replaced by newText. Unlike Transform it
// does not create a new entry; instead the previous version is pushed onto
// the entry's undo stack. Unchanged characters keep their provenance,
// while the typed text newText receives a fresh independent source (the
// same treatment as an approved replacement, because the user authored
// it). Deletion (empty newText) creates no source.
//
// Editing never consults the revocation set. Revocation is stored
// globally and applied only at render time, which is what makes the
// "undo cannot make revoked text readable again" guarantee possible.
func (l *Library) Edit(id EntryID, iv Interval, newText string) (Entry, SourceID, error) {
	l.mu.Lock()
	defer l.mu.Unlock()

	ve, ok := l.entries[id]
	if !ok {
		return Entry{}, 0, fmt.Errorf("%w: %d", ErrEntryNotFound, id)
	}
	runes := []rune(ve.current.text)
	n := len(runes)
	if err := validateInterval(iv, n); err != nil {
		return Entry{}, 0, err
	}
	rep := []rune(newText)
	out := make([]rune, 0, n-iv.Len()+len(rep))
	out = append(out, runes[:iv.Start]...)
	repStart := iv.Start
	repEnd := repStart + len(rep)
	out = append(out, rep...)
	out = append(out, runes[iv.End:]...)

	cov := newCoverage(len(out))
	// Provenance of the unchanged prefix and suffix is rebuilt through a
	// coverage object so spans that straddle the edit boundary are split
	// correctly.
	prefix := Interval{0, iv.Start}
	for _, s := range ve.current.spans {
		if s.End <= prefix.Start || s.Start >= prefix.End {
			continue
		}
		cov.attach(Interval{maxInt(s.Start, prefix.Start), minInt(s.End, prefix.End)}, s.Sources)
	}
	if iv.End < n {
		suffixOut := Interval{repEnd, repEnd + (n - iv.End)}
		for _, s := range ve.current.spans {
			if s.End <= iv.End || s.Start >= n {
				continue
			}
			lo := maxInt(s.Start, iv.End)
			hi := minInt(s.End, n)
			outLo := suffixOut.Start + (lo - iv.End)
			outHi := suffixOut.Start + (hi - iv.End)
			cov.attach(Interval{outLo, outHi}, s.Sources)
		}
	}

	var editSrc SourceID
	if len(rep) > 0 {
		editSrc = l.allocSourceLocked()
		cov.addSource(Interval{repStart, repEnd}, editSrc)
	}

	for pos := 0; pos < len(out); pos++ {
		if len(cov.sets[pos]) == 0 {
			return Entry{}, 0, fmt.Errorf("%w: position %d after edit", ErrOutputNotCovered, pos)
		}
	}
	newVersion := entryVersion{text: string(out), spans: cov.spans()}

	ve.history = append(ve.history, cloneVersion(ve.current))
	ve.current = newVersion
	return l.snapshotLocked(ve), editSrc, nil
}

// Undo reverts the last user edit on entry id, restoring the previous
// text and provenance version. The global revocation set is untouched, so
// any source revoked before or after the edit still masks the same
// characters after the undo: an undo never makes revoked text readable
// again. Only user edits are undoable; transforms produce new entries and
// therefore have no undo stack.
func (l *Library) Undo(id EntryID) (Entry, error) {
	l.mu.Lock()
	defer l.mu.Unlock()

	ve, ok := l.entries[id]
	if !ok {
		return Entry{}, fmt.Errorf("%w: %d", ErrEntryNotFound, id)
	}
	if len(ve.history) == 0 {
		return Entry{}, ErrNothingToUndo
	}
	last := ve.history[len(ve.history)-1]
	ve.history = ve.history[:len(ve.history)-1]
	ve.current = last
	return l.snapshotLocked(ve), nil
}

// CanUndo reports whether id has an edit to undo.
func (l *Library) CanUndo(id EntryID) bool {
	l.mu.RLock()
	defer l.mu.RUnlock()
	ve, ok := l.entries[id]
	return ok && len(ve.history) > 0
}

func minInt(a, b int) int {
	if a < b {
		return a
	}
	return b
}

func maxInt(a, b int) int {
	if a > b {
		return a
	}
	return b
}

// TextLen returns the rune length of entry id's current text.
func (l *Library) TextLen(id EntryID) (int, error) {
	l.mu.RLock()
	defer l.mu.RUnlock()
	ve, ok := l.entries[id]
	if !ok {
		return 0, fmt.Errorf("%w: %d", ErrEntryNotFound, id)
	}
	return utf8.RuneCountInString(ve.current.text), nil
}
