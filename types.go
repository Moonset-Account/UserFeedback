package cliphist

import (
	"sort"
	"sync"
)

// SourceID identifies an origin of characters.
//
// Every Copy assigns one fresh SourceID to the whole copied item, so two
// pastes of the same textual content get distinct sources and can be
// revoked independently. An approved replacement string receives another
// independent SourceID, which carries no provenance from the text it
// replaced.
type SourceID uint64

// EntryID identifies one clipboard history entry.
type EntryID uint64

// MaskRune replaces any rendered character whose span still carries a
// revoked source. It is a single fixed rune, one per masked character, so
// masking never changes the length of the rendered text.
const MaskRune = '█'

// Interval is a half-open interval of rune (character) offsets:
// [Start, End). All offsets used by the library count Unicode code points,
// not bytes, so offsets stay stable for multi-byte text.
type Interval struct {
	Start int
	End   int
}

// Len reports the interval length in characters.
func (iv Interval) Len() int { return iv.End - iv.Start }

// Span attaches the union of sources to every output character in the
// half-open interval [Start, End). A character may carry several sources
// (for example a whole-block transform whose output conservatively
// inherits every input source).
type Span struct {
	Start   int
	End     int
	Sources []SourceID
}

// entryVersion is one immutable point in an entry's local edit history.
// Transforms push a new entry instead of mutating this one, while user
// edits push another version onto the same entry so the edit can later be
// undone. Revocation never mutates versions: masking is computed from the
// global revocation set at render time, which is what guarantees that an
// undo cannot make already-revoked text readable again.
type entryVersion struct {
	text  string
	spans []Span
}

// Entry is an externally visible snapshot of one history entry version.
// The library returns values (never internal pointers) and copies the
// span slices, so callers cannot mutate library state through a snapshot.
type Entry struct {
	ID    EntryID
	Text  string
	Spans []Span
}

// versionedEntry bundles the current version with the stack of versions
// that Undo can restore.
type versionedEntry struct {
	id      EntryID
	current entryVersion
	// history holds prior versions, oldest first; the last element is the
	// version restored by the next Undo. Only user edits push here.
	history []entryVersion
}

// Library is a clipboard history with character-interval provenance
// tracking and source revocation. It is safe for concurrent use.
type Library struct {
	mu sync.RWMutex

	entries map[EntryID]*versionedEntry
	// sources that a security officer has revoked. Membership is global
	// and permanent, so every entry and every future derivation consults
	// the same set when rendering.
	revoked map[SourceID]struct{}

	nextSource SourceID
	nextEntry  EntryID
}

// New creates an empty Library.
func New() *Library {
	return &Library{
		entries: make(map[EntryID]*versionedEntry),
		revoked: make(map[SourceID]struct{}),
	}
}

func (l *Library) allocSourceLocked() SourceID {
	l.nextSource++
	return l.nextSource
}

func (l *Library) allocEntryLocked() EntryID {
	l.nextEntry++
	return l.nextEntry
}

// cloneSpans returns a deep enough copy of spans for handing out in an
// Entry snapshot or storing before a mutation.
func cloneSpans(in []Span) []Span {
	if len(in) == 0 {
		return nil
	}
	out := make([]Span, len(in))
	for i, s := range in {
		srcs := make([]SourceID, len(s.Sources))
		copy(srcs, s.Sources)
		out[i] = Span{Start: s.Start, End: s.End, Sources: srcs}
	}
	return out
}

func cloneVersion(v entryVersion) entryVersion {
	return entryVersion{text: v.text, spans: cloneSpans(v.spans)}
}

// snapshotLocked builds an external Entry snapshot from internal state.
func (l *Library) snapshotLocked(ve *versionedEntry) Entry {
	return Entry{
		ID:    ve.id,
		Text:  ve.current.text,
		Spans: cloneSpans(ve.current.spans),
	}
}

// sortedSources returns the source set of s as a sorted, deduplicated
// slice. Spans keep sorted sources so two spans with the same provenance
// are structurally equal and can be merged.
func sortedSources(set map[SourceID]struct{}) []SourceID {
	if len(set) == 0 {
		return nil
	}
	out := make([]SourceID, 0, len(set))
	for src := range set {
		out = append(out, src)
	}
	sort.Slice(out, func(i, j int) bool { return out[i] < out[j] })
	return out
}

// mergeSpans joins adjacent spans that carry exactly the same source set.
func mergeSpans(spans []Span) []Span {
	if len(spans) <= 1 {
		return spans
	}
	out := make([]Span, 0, len(spans))
	out = append(out, Span{
		Start:   spans[0].Start,
		End:     spans[0].End,
		Sources: append([]SourceID(nil), spans[0].Sources...),
	})
	for i := 1; i < len(spans); i++ {
		prev := &out[len(out)-1]
		cur := spans[i]
		if prev.End == cur.Start && sameSources(prev.Sources, cur.Sources) {
			prev.End = cur.End
			continue
		}
		out = append(out, Span{
			Start:   cur.Start,
			End:     cur.End,
			Sources: append([]SourceID(nil), cur.Sources...),
		})
	}
	return out
}

func sameSources(a, b []SourceID) bool {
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
