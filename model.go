package disccompare

import "sort"

type trackModel struct {
	track     Track
	flatStart int
	flatEnd   int
}

type readingModel struct {
	reading    Reading
	n          int
	tracks     []trackModel
	samples    []Sample
	unreadable []byte
}

func prepareReading(r Reading) (*readingModel, error) {
	if !r.OffsetRange.Valid() {
		return nil, ErrInvalidOffsetRange
	}

	m := &readingModel{reading: r}
	for _, t := range r.Tracks {
		start := m.n
		m.n += len(t.Samples)
		m.tracks = append(m.tracks, trackModel{
			track:     t,
			flatStart: start,
			flatEnd:   m.n,
		})
		m.samples = append(m.samples, t.Samples...)
	}

	m.unreadable = make([]byte, m.n)

	for _, tm := range m.tracks {
		bad := normalizeIntervals(tm.track.Unreadable, len(tm.track.Samples))
		for _, iv := range bad {
			for p := tm.flatStart + iv.Start; p < tm.flatStart+iv.End; p++ {
				m.unreadable[p] = 1
			}
		}
	}

	for _, iv := range normalizeIntervals(r.Unreadable, m.n) {
		for p := iv.Start; p < iv.End; p++ {
			m.unreadable[p] = 1
		}
	}

	return m, nil
}

func (m *readingModel) readable(flatIndex int) bool {
	return flatIndex >= 0 && flatIndex < m.n && m.unreadable[flatIndex] == 0
}

// trackIndexAt returns the track containing flatIndex. At a boundary it returns
// the track beginning at that boundary.
func (m *readingModel) trackIndexAt(flatIndex int) int {
	idx := sort.Search(len(m.tracks), func(i int) bool {
		return m.tracks[i].flatEnd > flatIndex
	})
	if idx >= len(m.tracks) {
		return len(m.tracks) - 1
	}
	return idx
}

func (m *readingModel) refAt(flatIndex int) SampleRef {
	if len(m.tracks) == 0 {
		return SampleRef{ReadingID: m.reading.ID, FlatIndex: flatIndex, LocalIndex: flatIndex}
	}
	idx := m.trackIndexAt(flatIndex)
	tm := m.tracks[idx]
	return SampleRef{
		ReadingID:  m.reading.ID,
		TrackIndex: idx,
		TrackID:    tm.track.ID,
		FlatIndex:  flatIndex,
		LocalIndex: flatIndex - tm.flatStart,
	}
}

// span builds a source span for the half-open flat interval [start,end).
// When includeSamples is true, a copy of the paired samples is attached.
func (m *readingModel) span(start, end int, includeSamples bool) ReadingSpan {
	span := ReadingSpan{
		ReadingID: m.reading.ID,
		Flat:      Interval{Start: start, End: end},
	}
	if start >= end || len(m.tracks) == 0 {
		return span
	}

	first := m.trackIndexAt(start)
	last := m.trackIndexAt(end - 1)
	for idx := first; idx <= last && idx < len(m.tracks); idx++ {
		tm := m.tracks[idx]
		if tm.flatEnd <= start || tm.flatStart >= end {
			continue
		}
		localStart := maxInt(start, tm.flatStart) - tm.flatStart
		localEnd := minInt(end, tm.flatEnd) - tm.flatStart
		span.Parts = append(span.Parts, TrackSpan{
			TrackIndex: idx,
			TrackID:    tm.track.ID,
			Local:      Interval{Start: localStart, End: localEnd},
		})
		if includeSamples {
			src := tm.track.Samples[localStart:localEnd]
			copied := make([]Sample, len(src))
			copy(copied, src)
			span.Samples = append(span.Samples, copied...)
		}
	}
	return span
}
