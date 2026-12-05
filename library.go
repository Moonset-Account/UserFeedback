package cliphist

import "unicode/utf8"

// Copy records text as a new clipboard history entry. The whole item
// receives one fresh, independent SourceID, which is returned alongside
// the EntryID. Pasting the same text twice calls Copy twice and therefore
// produces two distinct sources: revoking one copy masks only that copy.
func (l *Library) Copy(text string) (EntryID, SourceID) {
	l.mu.Lock()
	defer l.mu.Unlock()

	id := l.allocEntryLocked()
	src := l.allocSourceLocked()
	n := utf8.RuneCountInString(text)

	spans := []Span(nil)
	if n > 0 {
		spans = []Span{{Start: 0, End: n, Sources: []SourceID{src}}}
	}
	l.entries[id] = &versionedEntry{
		id:      id,
		current: entryVersion{text: text, spans: spans},
	}
	return id, src
}

// Entry returns an independent snapshot of the current version of id.
func (l *Library) Entry(id EntryID) (Entry, error) {
	l.mu.RLock()
	defer l.mu.RUnlock()
	ve, ok := l.entries[id]
	if !ok {
		return Entry{}, ErrEntryNotFound
	}
	return l.snapshotLocked(ve), nil
}

// List returns snapshots of every entry ordered by EntryID.
func (l *Library) List() []Entry {
	l.mu.RLock()
	defer l.mu.RUnlock()
	ids := make([]EntryID, 0, len(l.entries))
	for id := range l.entries {
		ids = append(ids, id)
	}
	// EntryIDs are allocated monotonically; map iteration is randomized.
	for i := 1; i < len(ids); i++ {
		for j := i; j > 0 && ids[j-1] > ids[j]; j-- {
			ids[j-1], ids[j] = ids[j], ids[j-1]
		}
	}
	out := make([]Entry, 0, len(ids))
	for _, id := range ids {
		out = append(out, l.snapshotLocked(l.entries[id]))
	}
	return out
}

// Revoke permanently marks src as revoked. It applies to every entry that
// still carries src, including entries created later by derivation,
// because revocation membership is global and rendering consults it at
// view time. Revoking an unknown source is a harmless no-op.
func (l *Library) Revoke(src SourceID) {
	l.mu.Lock()
	defer l.mu.Unlock()
	l.revoked[src] = struct{}{}
}

// IsRevoked reports whether src has been revoked.
func (l *Library) IsRevoked(src SourceID) bool {
	l.mu.RLock()
	defer l.mu.RUnlock()
	_, ok := l.revoked[src]
	return ok
}

// Render returns the current text of entry id with every character whose
// span still contains a revoked source replaced by MaskRune. Characters
// are masked one-for-one so the rendered string has the same rune length
// as the original; masking is computed on demand and never edits stored
// text, which is why later undos cannot resurrect revoked characters.
func (l *Library) Render(id EntryID) (string, error) {
	l.mu.RLock()
	defer l.mu.RUnlock()
	ve, ok := l.entries[id]
	if !ok {
		return "", ErrEntryNotFound
	}
	return renderVersion(ve.current, l.revoked), nil
}

// RenderSnapshot renders an Entry snapshot previously returned by Entry or
// List against the library's current revocation set. It lets callers open
// an old stored snapshot and see precisely the parts that are still
// carrying a revoked source.
func (l *Library) RenderSnapshot(e Entry) string {
	l.mu.RLock()
	defer l.mu.RUnlock()
	return renderVersion(entryVersion{text: e.Text, spans: e.Spans}, l.revoked)
}

// renderVersion is lock-free and shared by Render and RenderSnapshot.
func renderVersion(v entryVersion, revoked map[SourceID]struct{}) string {
	runes := []rune(v.text)
	masked := make([]rune, len(runes))
	copy(masked, runes)
	for _, s := range v.spans {
		hit := false
		for _, src := range s.Sources {
			if _, ok := revoked[src]; ok {
				hit = true
				break
			}
		}
		if !hit {
			continue
		}
		for p := s.Start; p < s.End && p < len(masked); p++ {
			masked[p] = MaskRune
		}
	}
	return string(masked)
}
