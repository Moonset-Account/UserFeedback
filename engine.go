package blindingaudit

import (
	"errors"
	"fmt"
	"sort"
	"strings"
	"time"
)

// Audit replays the input in the given event order and reports, for every
// audited pair of sealed opinions, whether both readers were still blind to
// the sample when each opinion was written.
//
// Replay rules:
//   - A reader's knowledge consists only of anonymous sample ids whose true
//     names it has acquired. Delivery never happens outside the explicitly
//     named groups of a discussion.
//   - A discussion captures its sender's knowledge at SentAt and delivers it
//     at ReceivedAt. Only groups named by both FromGroups and ToGroups are
//     transmitted.
//   - A group is a bijection between its anonymous samples and their true
//     names. Knowing all but one correspondence inside a group determines the
//     remaining one.
//   - Events are replayed in time order. At equal times an unblinding is
//     applied before a discussion is sent, and a discussion is sent before it
//     is received, so the order is deterministic.
//   - A loss is effective for a sealed opinion when the loss time is not
//     later than the opinion's WrittenAt. An event and an opinion at the same
//     instant are therefore treated as a breach; this is the conservative
//     choice for a double-blind audit.
func Audit(in Input) (Report, error) {
	if err := validate(&in); err != nil {
		return Report{}, err
	}

	trueNames := make(map[string]string, len(in.Samples))
	for id, name := range in.Samples {
		trueNames[id] = name
	}

	groups := make(map[string]Group, len(in.Groups))
	for _, g := range in.Groups {
		groups[g.ID] = g
	}

	readerLab := make(map[string]string, len(in.Readers))
	for _, r := range in.Readers {
		readerLab[r.ID] = r.Lab
	}

	// knowledge tracks, per reader, the anonymous ids whose true names are
	// known. losses records the first acquisition for each reader/sample.
	knowledge := make(map[string]map[string]struct{}, len(in.Readers))
	for _, r := range in.Readers {
		knowledge[r.ID] = make(map[string]struct{})
	}
	losses := make(map[sampleKey]*Loss)
	var trace []*Loss

	record := func(readerID, sampleID string, at time.Time, cause Cause, sourceID, fromReaderID, groupID string, basis []KnownPair) {
		if _, known := knowledge[readerID][sampleID]; known {
			return
		}
		knowledge[readerID][sampleID] = struct{}{}
		l := &Loss{
			ReaderID:     readerID,
			SampleID:     sampleID,
			TrueName:     trueNames[sampleID],
			At:           at,
			Cause:        cause,
			SourceID:     sourceID,
			FromReaderID: fromReaderID,
			GroupID:      groupID,
			Basis:        basis,
		}
		losses[sampleKey{readerID, sampleID}] = l
		trace = append(trace, l)
	}

	deduce := func(readerID string, at time.Time) {
		for {
			changed := false
			// Iterate groups in input order for a deterministic basis.
			for _, g := range in.Groups {
				unknown := ""
				missing := 0
				var basis []KnownPair
				for _, sampleID := range g.Samples {
					if _, known := knowledge[readerID][sampleID]; known {
						basis = append(basis, KnownPair{SampleID: sampleID, TrueName: trueNames[sampleID]})
						continue
					}
					missing++
					unknown = sampleID
				}
				if len(g.Samples) < 2 || missing != 1 {
					continue
				}
				sort.Slice(basis, func(i, j int) bool { return basis[i].SampleID < basis[j].SampleID })
				record(readerID, unknown, at, CauseExclusion, "", "", g.ID, basis)
				changed = true
				break
			}
			if !changed {
				return
			}
		}
	}

	// Knowledge that exists before replay starts.
	for _, r := range in.Readers {
		for _, sampleID := range r.KnownSamples {
			record(r.ID, sampleID, time.Time{}, CausePreKnown, "", "", "", nil)
		}
	}
	for _, r := range in.Readers {
		deduce(r.ID, time.Time{})
	}

	type event struct {
		at       time.Time
		priority int
		index    int
		kind     byte // 'u' unblinding, 's' send, 'r' receive
		payload  int
	}
	events := make([]event, 0, len(in.Unblindings)+2*len(in.Discussions))
	for i, u := range in.Unblindings {
		events = append(events, event{at: u.At, priority: 0, index: i, kind: 'u', payload: i})
	}
	for i, d := range in.Discussions {
		events = append(events, event{at: d.SentAt, priority: 1, index: i, kind: 's', payload: i})
		events = append(events, event{at: d.ReceivedAt, priority: 2, index: i, kind: 'r', payload: i})
	}
	sort.SliceStable(events, func(i, j int) bool {
		if events[i].at != events[j].at {
			return events[i].at.Before(events[j].at)
		}
		if events[i].priority != events[j].priority {
			return events[i].priority < events[j].priority
		}
		return events[i].index < events[j].index
	})

	// snapshots holds the sender's knowledge captured when a message left.
	type snapshot map[string]string // sample id -> true name
	snapshots := make([]snapshot, len(in.Discussions))

	for _, ev := range events {
		switch ev.kind {
		case 'u':
			u := in.Unblindings[ev.payload]
			targets := map[string]struct{}{}
			if u.All {
				for id := range trueNames {
					targets[id] = struct{}{}
				}
			} else {
				for _, id := range u.Samples {
					targets[id] = struct{}{}
				}
				for _, gid := range u.Groups {
					for _, id := range groups[gid].Samples {
						targets[id] = struct{}{}
					}
				}
			}
			ids := make([]string, 0, len(targets))
			for id := range targets {
				ids = append(ids, id)
			}
			sort.Strings(ids)
			readers := u.Readers
			if len(readers) == 0 {
				for _, r := range in.Readers {
					readers = append(readers, r.ID)
				}
			}
			for _, readerID := range readers {
				for _, sampleID := range ids {
					record(readerID, sampleID, u.At, CauseUnblinding, u.ID, "", "", nil)
				}
				deduce(readerID, u.At)
			}
		case 's':
			d := in.Discussions[ev.payload]
			known := make(snapshot, len(knowledge[d.FromReaderID]))
			for sampleID := range knowledge[d.FromReaderID] {
				known[sampleID] = trueNames[sampleID]
			}
			snapshots[ev.payload] = known
		case 'r':
			d := in.Discussions[ev.payload]
			scoped := sharedGroups(d, groups)
			known := snapshots[ev.payload]
			if known == nil {
				known = snapshot{}
			}
			ids := make([]string, 0)
			for _, gid := range scoped {
				for _, sampleID := range groups[gid].Samples {
					if _, ok := known[sampleID]; ok {
						ids = append(ids, sampleID)
					}
				}
			}
			sort.Strings(ids)
			for _, sampleID := range ids {
				record(d.ToReaderID, sampleID, d.ReceivedAt, CauseTransmission, d.ID, d.FromReaderID, "", nil)
			}
			deduce(d.ToReaderID, d.ReceivedAt)
		}
	}

	// Replace the internal loss pointers with ordered values.
	sort.SliceStable(trace, func(i, j int) bool {
		if trace[i].At != trace[j].At {
			return trace[i].At.Before(trace[j].At)
		}
		return false // stable: creation order is already the tie-break
	})
	reportLosses := make([]Loss, len(trace))
	for i, l := range trace {
		l.Order = i
		reportLosses[i] = *l
	}

	pairs := resolveComparisons(in, readerLab, losses)

	rep := Report{
		Pairs:          pairs,
		Losses:         reportLosses,
		AllDoubleBlind: true,
	}
	if len(reportLosses) > 0 {
		first := reportLosses[0]
		rep.FirstLoss = &first
	}
	for i := range reportLosses {
		if reportLosses[i].Cause == CauseTransmission || reportLosses[i].Cause == CauseExclusion {
			leak := reportLosses[i]
			rep.FirstLeak = &leak
			break
		}
	}
	for i := range rep.Pairs {
		if rep.Pairs[i].DoubleBlind {
			rep.DoubleBlindPairs++
			continue
		}
		rep.AllDoubleBlind = false
		rep.BreachedPairs++
	}
	return rep, nil
}

func sharedGroups(d Discussion, groups map[string]Group) []string {
	from := make(map[string]struct{}, len(d.FromGroups))
	for _, id := range d.FromGroups {
		from[id] = struct{}{}
	}
	var shared []string
	for _, id := range d.ToGroups {
		if _, ok := from[id]; ok {
			shared = append(shared, id)
		}
	}
	sort.Strings(shared)
	return shared
}

type sampleKey struct {
	readerID string
	sampleID string
}

func resolveComparisons(in Input, readerLab map[string]string, losses map[sampleKey]*Loss) []PairResult {
	readings := make(map[string]Reading, len(in.Readings))
	for _, r := range in.Readings {
		readings[r.ID] = r
	}

	var pairs []Comparison
	if len(in.Comparisons) > 0 {
		pairs = in.Comparisons
	} else {
		bySample := make(map[string][]Reading)
		for _, r := range in.Readings {
			bySample[r.SampleID] = append(bySample[r.SampleID], r)
		}
		samples := make([]string, 0, len(bySample))
		for id := range bySample {
			samples = append(samples, id)
		}
		sort.Strings(samples)
		for _, sampleID := range samples {
			rs := bySample[sampleID]
			labs := make(map[string][]Reading)
			for _, r := range rs {
				lab := readerLab[r.ReaderID]
				labs[lab] = append(labs[lab], r)
			}
			if len(labs) != 2 {
				continue
			}
			labIDs := make([]string, 0, 2)
			for lab := range labs {
				labIDs = append(labIDs, lab)
			}
			sort.Strings(labIDs)
			if len(labs[labIDs[0]]) != 1 || len(labs[labIDs[1]]) != 1 {
				continue
			}
			pairs = append(pairs, Comparison{
				LeftReadingID:  labs[labIDs[0]][0].ID,
				RightReadingID: labs[labIDs[1]][0].ID,
			})
		}
	}

	results := make([]PairResult, 0, len(pairs))
	for _, c := range pairs {
		left, right := readings[c.LeftReadingID], readings[c.RightReadingID]
		// Validation already guaranteed these exist and share a sample.
		lp := readingState(left, readerLab, losses)
		rp := readingState(right, readerLab, losses)
		res := PairResult{
			ID:          comparisonID(c),
			SampleID:    left.SampleID,
			Left:        lp,
			Right:       rp,
			DoubleBlind: lp.Blind && rp.Blind,
		}
		if !lp.Blind && lp.Loss != nil {
			res.Breaches = append(res.Breaches, *lp.Loss)
		}
		if !rp.Blind && rp.Loss != nil {
			res.Breaches = append(res.Breaches, *rp.Loss)
		}
		sort.SliceStable(res.Breaches, func(i, j int) bool {
			if res.Breaches[i].At != res.Breaches[j].At {
				return res.Breaches[i].At.Before(res.Breaches[j].At)
			}
			return res.Breaches[i].Order < res.Breaches[j].Order
		})
		if len(res.Breaches) > 0 {
			first := res.Breaches[0]
			res.FirstLoss = &first
			for i := range res.Breaches {
				if res.Breaches[i].Cause == CauseTransmission || res.Breaches[i].Cause == CauseExclusion {
					leak := res.Breaches[i]
					res.FirstLeak = &leak
					break
				}
			}
		}
		results = append(results, res)
	}
	return results
}

func comparisonID(c Comparison) string {
	if c.ID != "" {
		return c.ID
	}
	return c.LeftReadingID + "::" + c.RightReadingID
}

func readingState(r Reading, readerLab map[string]string, losses map[sampleKey]*Loss) ReadingState {
	st := ReadingState{
		ReadingID: r.ID,
		ReaderID:  r.ReaderID,
		Lab:       readerLab[r.ReaderID],
		SampleID:  r.SampleID,
		WrittenAt: r.WrittenAt,
		Opinion:   r.Opinion,
		Blind:     true,
	}
	l, ok := losses[sampleKey{r.ReaderID, r.SampleID}]
	if !ok || l.At.After(r.WrittenAt) {
		return st
	}
	cp := *l
	st.Blind = false
	st.Loss = &cp
	return st
}

// validate enforces the structural rules of the input and returns every
// problem it finds, joined into one error.
func validate(in *Input) error {
	var problems []error
	bad := func(format string, args ...interface{}) {
		problems = append(problems, fmt.Errorf(format, args...))
	}

	if len(in.Samples) == 0 && (len(in.Readings) > 0 || len(in.Comparisons) > 0) {
		bad("samples: at least one sample mapping is required")
	}
	for id, name := range in.Samples {
		if strings.TrimSpace(id) == "" {
			bad("samples: empty sample id")
		}
		if strings.TrimSpace(name) == "" {
			bad("samples: sample %q has an empty true name", id)
		}
	}

	groupIDs := make(map[string]struct{}, len(in.Groups))
	for _, g := range in.Groups {
		if strings.TrimSpace(g.ID) == "" {
			bad("groups: empty group id")
			continue
		}
		if _, dup := groupIDs[g.ID]; dup {
			bad("groups: duplicate group id %q", g.ID)
			continue
		}
		groupIDs[g.ID] = struct{}{}
		if len(g.Samples) == 0 {
			bad("groups: group %q has no samples", g.ID)
			continue
		}
		seen := map[string]struct{}{}
		names := map[string]string{}
		for _, sampleID := range g.Samples {
			if _, ok := in.Samples[sampleID]; !ok {
				bad("groups: group %q references unknown sample %q", g.ID, sampleID)
				continue
			}
			if _, dup := seen[sampleID]; dup {
				bad("groups: group %q repeats sample %q", g.ID, sampleID)
				continue
			}
			seen[sampleID] = struct{}{}
			name := in.Samples[sampleID]
			if other, dup := names[name]; dup {
				bad("groups: group %q maps both %q and %q to true name %q; members must have distinct true names", g.ID, other, sampleID, name)
				continue
			}
			names[name] = sampleID
		}
	}

	readerIDs := make(map[string]struct{}, len(in.Readers))
	for _, r := range in.Readers {
		if strings.TrimSpace(r.ID) == "" {
			bad("readers: empty reader id")
			continue
		}
		if _, dup := readerIDs[r.ID]; dup {
			bad("readers: duplicate reader id %q", r.ID)
			continue
		}
		readerIDs[r.ID] = struct{}{}
		if strings.TrimSpace(r.Lab) == "" {
			bad("readers: reader %q has an empty lab", r.ID)
		}
		for _, sampleID := range r.KnownSamples {
			if _, ok := in.Samples[sampleID]; !ok {
				bad("readers: reader %q pre-knows unknown sample %q", r.ID, sampleID)
			}
		}
	}

	readingIDs := make(map[string]struct{}, len(in.Readings))
	for _, r := range in.Readings {
		if strings.TrimSpace(r.ID) == "" {
			bad("readings: empty reading id")
			continue
		}
		if _, dup := readingIDs[r.ID]; dup {
			bad("readings: duplicate reading id %q", r.ID)
			continue
		}
		readingIDs[r.ID] = struct{}{}
		if _, ok := readerIDs[r.ReaderID]; !ok {
			bad("readings: reading %q references unknown reader %q", r.ID, r.ReaderID)
		}
		if _, ok := in.Samples[r.SampleID]; !ok {
			bad("readings: reading %q references unknown sample %q", r.ID, r.SampleID)
		}
		if r.WrittenAt.IsZero() {
			bad("readings: reading %q has a zero written_at", r.ID)
		}
	}

	unblindingIDs := make(map[string]struct{}, len(in.Unblindings))
	for _, u := range in.Unblindings {
		if strings.TrimSpace(u.ID) == "" {
			bad("unblindings: empty unblinding id")
		} else if _, dup := unblindingIDs[u.ID]; dup {
			bad("unblindings: duplicate unblinding id %q", u.ID)
		} else {
			unblindingIDs[u.ID] = struct{}{}
		}
		if u.At.IsZero() {
			bad("unblindings: unblinding %q has a zero at", u.ID)
		}
		if !u.All && len(u.Samples) == 0 && len(u.Groups) == 0 {
			bad("unblindings: unblinding %q selects nothing", u.ID)
		}
		for _, sampleID := range u.Samples {
			if _, ok := in.Samples[sampleID]; !ok {
				bad("unblindings: unblinding %q references unknown sample %q", u.ID, sampleID)
			}
		}
		for _, gid := range u.Groups {
			if _, ok := groupIDs[gid]; !ok {
				bad("unblindings: unblinding %q references unknown group %q", u.ID, gid)
			}
		}
		for _, rid := range u.Readers {
			if _, ok := readerIDs[rid]; !ok {
				bad("unblindings: unblinding %q references unknown reader %q", u.ID, rid)
			}
		}
	}

	discussionIDs := make(map[string]struct{}, len(in.Discussions))
	for _, d := range in.Discussions {
		if strings.TrimSpace(d.ID) == "" {
			bad("discussions: empty discussion id")
		} else if _, dup := discussionIDs[d.ID]; dup {
			bad("discussions: duplicate discussion id %q", d.ID)
		} else {
			discussionIDs[d.ID] = struct{}{}
		}
		if d.SentAt.IsZero() || d.ReceivedAt.IsZero() {
			bad("discussions: discussion %q needs non-zero sent_at and received_at", d.ID)
		}
		if d.ReceivedAt.Before(d.SentAt) {
			bad("discussions: discussion %q is received before it is sent", d.ID)
		}
		if _, ok := readerIDs[d.FromReaderID]; !ok {
			bad("discussions: discussion %q references unknown sender %q", d.ID, d.FromReaderID)
		}
		if _, ok := readerIDs[d.ToReaderID]; !ok {
			bad("discussions: discussion %q references unknown receiver %q", d.ID, d.ToReaderID)
		}
		if d.FromReaderID == d.ToReaderID {
			bad("discussions: discussion %q has the same sender and receiver %q", d.ID, d.FromReaderID)
		}
		for _, gid := range append(append([]string{}, d.FromGroups...), d.ToGroups...) {
			if _, ok := groupIDs[gid]; !ok {
				bad("discussions: discussion %q references unknown group %q", d.ID, gid)
			}
		}
	}

	for _, c := range in.Comparisons {
		left, lok := readingByID(in.Readings, c.LeftReadingID)
		right, rok := readingByID(in.Readings, c.RightReadingID)
		if !lok {
			bad("comparisons: unknown left reading %q", c.LeftReadingID)
		}
		if !rok {
			bad("comparisons: unknown right reading %q", c.RightReadingID)
		}
		if c.LeftReadingID == c.RightReadingID {
			bad("comparisons: left and right reading are the same %q", c.LeftReadingID)
		}
		if lok && rok {
			if left.SampleID != right.SampleID {
				bad("comparisons: readings %q and %q refer to different samples", left.ID, right.ID)
			}
			if left.ReaderID == right.ReaderID {
				bad("comparisons: readings %q and %q share reader %q", left.ID, right.ID, left.ReaderID)
			}
		}
	}

	if len(problems) > 0 {
		return errors.Join(problems...)
	}
	return nil
}

func readingByID(readings []Reading, id string) (Reading, bool) {
	for _, r := range readings {
		if r.ID == id {
			return r, true
		}
	}
	return Reading{}, false
}
