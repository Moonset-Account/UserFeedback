package readahead

import (
	"container/heap"
	"fmt"
	"sort"
	"time"
)

const (
	kindEvent = iota
	kindGap
	goalKey = "\x00readahead-goal"
)

type activeRead struct {
	segment Segment
	start   time.Duration
	end     time.Duration
}

type nodeState struct {
	key      string
	kind     int
	event    int
	at       time.Duration // Event phase: nominal touch arrival
	now      time.Duration // Gap phase: channel is free at this time
	deadline time.Duration // Gap phase: nominal arrival of next event
	cache    cacheSet
	cacheKey string
	active   *activeRead
}

func activeKey(a *activeRead) string {
	if a == nil {
		return "-"
	}
	return fmt.Sprintf("%d@%d-%d", a.segment.ID, int64(a.start), int64(a.end))
}

func eventStateKey(st *nodeState) string {
	return fmt.Sprintf("E:%d:%d:%s:%s", st.event, int64(st.at), st.cacheKey, activeKey(st.active))
}

func gapStateKey(st *nodeState) string {
	return fmt.Sprintf("G:%d:%d:%d:%s", st.event, int64(st.now), int64(st.deadline), st.cacheKey)
}

type planFragment struct {
	reads     []ScheduledRead
	waits     []WaitInterval
	evictions []Eviction
	goalAt    time.Duration
	isGoal    bool
}

type parentLink struct {
	parent   string
	fragment planFragment
}

type heapNode struct {
	key   string
	state *nodeState
	dist  int64
	index int
}

type priorityQueue []*heapNode

func (q priorityQueue) Len() int { return len(q) }

func (q priorityQueue) Less(i, j int) bool { return q[i].dist < q[j].dist }

func (q priorityQueue) Swap(i, j int) {
	q[i], q[j] = q[j], q[i]
	q[i].index = i
	q[j].index = j
}

func (q *priorityQueue) Push(x any) {
	item := x.(*heapNode)
	item.index = len(*q)
	*q = append(*q, item)
}

func (q *priorityQueue) Pop() any {
	old := *q
	n := len(old)
	item := old[n-1]
	old[n-1] = nil
	item.index = -1
	*q = old[:n-1]
	return item
}

type planner struct {
	input     Input
	locations []PageLocation
	segments  []Segment
}

type searcher struct {
	planner  *planner
	queue    priorityQueue
	best     map[string]int64
	parents  map[string]parentLink
	startKey string
}

// Solve returns a minimum-total-blocking read-ahead and eviction plan.
func Solve(input Input) (*Result, error) {
	locations, err := validateInput(input)
	if err != nil {
		return nil, err
	}
	if len(input.Trace) == 0 {
		return &Result{
			Reads:         []ScheduledRead{},
			Waits:         []WaitInterval{},
			Evictions:     []Eviction{},
			TotalBlocking: 0,
			FinishTime:    0,
			EventCount:    0,
		}, nil
	}

	segments := buildSegments(input, locations)
	p := &planner{input: input, locations: locations, segments: segments}
	return p.search()
}

func (p *planner) search() (*Result, error) {
	initial := initialCacheSet(p.input)
	start := &nodeState{
		kind:     kindEvent,
		event:    0,
		at:       0,
		cache:    initial,
		cacheKey: cacheKey(initial),
	}
	start.key = eventStateKey(start)

	s := &searcher{
		planner:  p,
		queue:    priorityQueue{},
		best:     map[string]int64{start.key: 0},
		parents:  map[string]parentLink{},
		startKey: start.key,
	}
	heap.Init(&s.queue)
	heap.Push(&s.queue, &heapNode{key: start.key, state: start, dist: 0})

	var goalDistance int64 = -1
	for s.queue.Len() > 0 {
		item := heap.Pop(&s.queue).(*heapNode)
		if item.dist != s.best[item.key] {
			continue
		}
		if item.key == goalKey {
			goalDistance = item.dist
			break
		}
		if item.state == nil {
			continue
		}
		if item.state.kind == kindEvent {
			s.expandEvent(item.state, item.dist)
		} else {
			s.expandGap(item.state, item.dist)
		}
	}

	if goalDistance < 0 {
		return nil, ErrNoPlan
	}
	return s.assemble(goalDistance)
}

func (s *searcher) relax(srcKey string, distance int64, state *nodeState, fragment planFragment) {
	key := state.key
	if old, ok := s.best[key]; ok && distance >= old {
		return
	}
	s.best[key] = distance
	s.parents[key] = parentLink{parent: srcKey, fragment: fragment}
	heap.Push(&s.queue, &heapNode{key: key, state: state, dist: distance})
}

func (s *searcher) relaxGoal(srcKey string, distance int64, fragment planFragment) {
	fragment.isGoal = true
	if old, ok := s.best[goalKey]; ok && distance >= old {
		return
	}
	s.best[goalKey] = distance
	s.parents[goalKey] = parentLink{parent: srcKey, fragment: fragment}
	heap.Push(&s.queue, &heapNode{key: goalKey, state: nil, dist: distance})
}

func (p *planner) makeRead(seg Segment, start, end time.Duration, kind string) ScheduledRead {
	cfg := p.input.Config
	return ScheduledRead{
		Layer:          seg.Layer,
		StartOffset:    seg.StartOffset,
		EndOffset:      seg.EndOffset,
		PageCount:      seg.PageCount,
		Start:          start,
		End:            end,
		Duration:       end - start,
		FixedLatency:   cfg.FixedLatency,
		PerPageLatency: cfg.PerPageLatency,
		Cost:           end - start,
		Kind:           kind,
	}
}

func (s *searcher) expandEvent(st *nodeState, distance int64) {
	p := s.planner
	i := st.event
	n := len(p.input.Trace)
	event := p.input.Trace[i]
	loc := p.locations[i]
	arrival := st.at
	cfg := p.input.Config

	if cacheHas(st.cache, loc) {
		touchEnd := arrival
		if i == n-1 {
			s.relaxGoal(st.key, distance, planFragment{goalAt: touchEnd})
			return
		}

		deadline := touchEnd + event.ComputationGap
		if st.active == nil {
			next := &nodeState{
				kind:     kindGap,
				event:    i,
				now:      touchEnd,
				deadline: deadline,
				cache:    st.cache,
				cacheKey: st.cacheKey,
			}
			next.key = gapStateKey(next)
			s.relax(st.key, distance, next, planFragment{})
			return
		}

		active := st.active
		if active.end <= deadline {
			outcomes := applySegment(st.cache, active.segment, active.end, cfg.MaxResidentPages)
			for _, outcome := range outcomes {
				next := &nodeState{
					kind:     kindGap,
					event:    i,
					now:      active.end,
					deadline: deadline,
					cache:    outcome.cache,
					cacheKey: cacheKey(outcome.cache),
				}
				next.key = gapStateKey(next)
				frag := planFragment{}
				if outcome.eviction != nil {
					frag.evictions = []Eviction{*outcome.eviction}
				}
				s.relax(st.key, distance, next, frag)
			}
			return
		}

		next := &nodeState{
			kind:     kindEvent,
			event:    i + 1,
			at:       deadline,
			cache:    st.cache,
			cacheKey: st.cacheKey,
			active:   active,
		}
		next.key = eventStateKey(next)
		s.relax(st.key, distance, next, planFragment{})
		return
	}

	// The requested page is not resident. An in-flight segment covering it
	// resolves the touch when that read completes.
	if st.active != nil && st.active.segment.contains(loc) {
		touchEnd := st.active.end
		wait := WaitInterval{
			EventIndex: i,
			Page:       event.Page,
			Start:      arrival,
			End:        touchEnd,
			Duration:   touchEnd - arrival,
			Reason:     "miss",
		}
		added := int64(wait.Duration)
		outcomes := applySegment(st.cache, st.active.segment, touchEnd, cfg.MaxResidentPages)
		for _, outcome := range outcomes {
			frag := planFragment{waits: []WaitInterval{wait}}
			if outcome.eviction != nil {
				frag.evictions = []Eviction{*outcome.eviction}
			}
			if i == n-1 {
				frag.goalAt = touchEnd
				s.relaxGoal(st.key, distance+added, frag)
				continue
			}
			next := &nodeState{
				kind:     kindGap,
				event:    i,
				now:      touchEnd,
				deadline: touchEnd + event.ComputationGap,
				cache:    outcome.cache,
				cacheKey: cacheKey(outcome.cache),
			}
			next.key = gapStateKey(next)
			s.relax(st.key, distance+added, next, frag)
		}
		return
	}

	containing := segmentsContaining(p.segments, loc)

	// A different read is still using the single channel. Finish it first,
	// then start the segment that contains the blocked page.
	if st.active != nil {
		active := st.active
		activeEnd := active.end
		firstOutcomes := applySegment(st.cache, active.segment, activeEnd, cfg.MaxResidentPages)
		for _, first := range firstOutcomes {
			for _, seg := range containing {
				readStart := activeEnd
				readEnd := readStart + seg.cost(cfg)
				secondOutcomes := applySegment(first.cache, seg, readEnd, cfg.MaxResidentPages)
				for _, second := range secondOutcomes {
					wait := WaitInterval{
						EventIndex: i,
						Page:       event.Page,
						Start:      arrival,
						End:        readEnd,
						Duration:   readEnd - arrival,
						Reason:     "miss",
					}
					frag := planFragment{
						reads: []ScheduledRead{p.makeRead(seg, readStart, readEnd, "on-demand")},
						waits: []WaitInterval{wait},
					}
					if first.eviction != nil {
						frag.evictions = append(frag.evictions, *first.eviction)
					}
					if second.eviction != nil {
						frag.evictions = append(frag.evictions, *second.eviction)
					}
					added := int64(wait.Duration)
					if i == n-1 {
						frag.goalAt = readEnd
						s.relaxGoal(st.key, distance+added, frag)
						continue
					}
					next := &nodeState{
						kind:     kindGap,
						event:    i,
						now:      readEnd,
						deadline: readEnd + event.ComputationGap,
						cache:    second.cache,
						cacheKey: cacheKey(second.cache),
					}
					next.key = gapStateKey(next)
					s.relax(st.key, distance+added, next, frag)
				}
			}
		}
		return
	}

	// The channel is idle at the nominal touch arrival.
	for _, seg := range containing {
		readStart := arrival
		readEnd := readStart + seg.cost(cfg)
		outcomes := applySegment(st.cache, seg, readEnd, cfg.MaxResidentPages)
		for _, outcome := range outcomes {
			wait := WaitInterval{
				EventIndex: i,
				Page:       event.Page,
				Start:      arrival,
				End:        readEnd,
				Duration:   readEnd - arrival,
				Reason:     "miss",
			}
			frag := planFragment{
				reads: []ScheduledRead{p.makeRead(seg, readStart, readEnd, "on-demand")},
				waits: []WaitInterval{wait},
			}
			if outcome.eviction != nil {
				frag.evictions = []Eviction{*outcome.eviction}
			}
			added := int64(wait.Duration)
			if i == n-1 {
				frag.goalAt = readEnd
				s.relaxGoal(st.key, distance+added, frag)
				continue
			}
			next := &nodeState{
				kind:     kindGap,
				event:    i,
				now:      readEnd,
				deadline: readEnd + event.ComputationGap,
				cache:    outcome.cache,
				cacheKey: cacheKey(outcome.cache),
			}
			next.key = gapStateKey(next)
			s.relax(st.key, distance+added, next, frag)
		}
	}
}

func (s *searcher) expandGap(st *nodeState, distance int64) {
	p := s.planner
	i := st.event
	deadline := st.deadline
	now := st.now

	// Stop issuing reads in this gap and let the next touch occur.
	nextEvent := &nodeState{
		kind:     kindEvent,
		event:    i + 1,
		at:       deadline,
		cache:    st.cache,
		cacheKey: st.cacheKey,
	}
	nextEvent.key = eventStateKey(nextEvent)
	s.relax(st.key, distance, nextEvent, planFragment{})

	// Issue one more read. Reads that finish by the next touch create another
	// gap decision; a read still running at the next touch becomes active.
	for _, seg := range p.segments {
		if !p.segmentHasUsefulFuturePage(seg, i, st.cache) {
			continue
		}

		start := now
		end := start + seg.cost(p.input.Config)
		read := p.makeRead(seg, start, end, "read-ahead")
		readFragment := planFragment{reads: []ScheduledRead{read}}

		if end <= deadline {
			outcomes := applySegment(st.cache, seg, end, p.input.Config.MaxResidentPages)
			for _, outcome := range outcomes {
				frag := readFragment
				if outcome.eviction != nil {
					frag.evictions = []Eviction{*outcome.eviction}
				}
				next := &nodeState{
					kind:     kindGap,
					event:    i,
					now:      end,
					deadline: deadline,
					cache:    outcome.cache,
					cacheKey: cacheKey(outcome.cache),
				}
				next.key = gapStateKey(next)
				s.relax(st.key, distance, next, frag)
			}
			continue
		}

		active := &activeRead{segment: seg, start: start, end: end}
		next := &nodeState{
			kind:     kindEvent,
			event:    i + 1,
			at:       deadline,
			cache:    st.cache,
			cacheKey: st.cacheKey,
			active:   active,
		}
		next.key = eventStateKey(next)
		s.relax(st.key, distance, next, readFragment)
	}
}

func (p *planner) segmentHasUsefulFuturePage(seg Segment, currentEvent int, cache cacheSet) bool {
	for j := currentEvent + 1; j < len(p.input.Trace); j++ {
		loc := p.locations[j]
		if seg.contains(loc) && !cacheHas(cache, loc) {
			return true
		}
	}
	return false
}

func (s *searcher) assemble(goalDistance int64) (*Result, error) {
	var fragments []planFragment
	current := goalKey
	for current != s.startKey {
		link, ok := s.parents[current]
		if !ok {
			return nil, ErrNoPlan
		}
		fragments = append(fragments, link.fragment)
		current = link.parent
	}
	for left, right := 0, len(fragments)-1; left < right; left, right = left+1, right-1 {
		fragments[left], fragments[right] = fragments[right], fragments[left]
	}

	var reads []ScheduledRead
	var waits []WaitInterval
	var evictions []Eviction
	finishTime := time.Duration(0)
	for _, frag := range fragments {
		reads = append(reads, frag.reads...)
		waits = append(waits, frag.waits...)
		evictions = append(evictions, frag.evictions...)
		if frag.isGoal {
			finishTime = frag.goalAt
		}
	}

	sort.SliceStable(reads, func(i, j int) bool {
		if reads[i].Start != reads[j].Start {
			return reads[i].Start < reads[j].Start
		}
		if reads[i].End != reads[j].End {
			return reads[i].End < reads[j].End
		}
		if reads[i].Layer != reads[j].Layer {
			return reads[i].Layer < reads[j].Layer
		}
		return reads[i].StartOffset < reads[j].StartOffset
	})
	for i := range reads {
		reads[i].Sequence = i + 1
	}

	sort.SliceStable(waits, func(i, j int) bool { return waits[i].EventIndex < waits[j].EventIndex })
	sort.SliceStable(evictions, func(i, j int) bool { return evictions[i].At < evictions[j].At })

	if reads == nil {
		reads = []ScheduledRead{}
	}
	if waits == nil {
		waits = []WaitInterval{}
	}
	if evictions == nil {
		evictions = []Eviction{}
	}

	return &Result{
		Reads:         reads,
		Waits:         waits,
		Evictions:     evictions,
		TotalBlocking: time.Duration(goalDistance),
		FinishTime:    finishTime,
		EventCount:    len(s.planner.input.Trace),
		ReadCount:     len(reads),
	}, nil
}
