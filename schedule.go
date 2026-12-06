// Package wfqreplay implements a packetized weighted fair queueing replay.
//
// The virtual clock is the clock of an ideal fluid weighted-fair server. It
// advances only while at least one flow has ideal backlog and distributes the
// fixed link rate in proportion to flow weights. Packets are selected by
// their exact virtual finish tags; the real egress transmits each selected
// packet atomically and never preempts it.
package wfqreplay

import (
	"container/heap"
	"errors"
	"fmt"
	"math/big"
	"sort"
)

// ErrInvalidInput is returned when an input trace violates the scheduler's
// integer, positive-value, or flow-consistency constraints.
var ErrInvalidInput = errors.New("wfqreplay: invalid input")

// FlowSpec describes a weighted flow.
type FlowSpec struct {
	// ID is the stable flow identifier.
	ID string
	// Weight is the positive integer fair-sharing weight.
	Weight int64
}

// PacketSpec is one input packet. Arrival, Length and Weight are integer
// values in the problem's time/length units. Weight is optional when the
// flow's weight is supplied in Input.Flows; otherwise every packet carrying
// the same Flow must supply the same positive Weight.
type PacketSpec struct {
	// ID is optional. Empty IDs are replaced by p<original-index>.
	ID string
	// Flow identifies the flow.
	Flow string
	// Arrival is the integer arrival time, must be non-negative.
	Arrival int64
	// Length is the positive packet length in link units.
	Length int64
	// Weight is the flow weight when Flows does not define this flow.
	Weight int64
}

// Input is a complete replay trace.
type Input struct {
	// Rate is the fixed positive egress rate in length units per time unit.
	Rate int64
	// Flows optionally defines flow weights.
	Flows []FlowSpec
	// Packets are the complete packet trace.
	Packets []PacketSpec
}

// PacketTrace contains the exact tags and actual egress interval for one
// input packet. All time and tag values are exact rational numbers.
type PacketTrace struct {
	// Index is the zero-based position in Input.Packets.
	Index int `json:"index"`
	// ID is the packet identifier.
	ID string `json:"id"`
	// Flow is the flow identifier.
	Flow string `json:"flow"`
	// EnqueueOrder is the one-based order in which the packet enters the
	// scheduler's arrival queue: arrival time, then original input position.
	EnqueueOrder int `json:"enqueueOrder"`
	// Arrival is the integer input arrival time.
	Arrival int64 `json:"arrival"`
	// Length is the integer packet length.
	Length int64 `json:"length"`
	// Weight is the resolved positive flow weight.
	Weight int64 `json:"weight"`
	// VirtualStart is max(V(arrival), previous packet finish tag of flow).
	VirtualStart *big.Rat `json:"virtualStart"`
	// VirtualFinish is VirtualStart + Length/Weight.
	VirtualFinish *big.Rat `json:"virtualFinish"`
	// ActualStart is the exact real egress start time.
	ActualStart *big.Rat `json:"actualStart"`
	// ActualFinish is ActualStart + Length/Rate.
	ActualFinish *big.Rat `json:"actualFinish"`
	// SendOrder is the one-based position in the actual send order.
	SendOrder int `json:"sendOrder"`
}

// IdealEmptyEvent records a moment at which a flow's ideal fluid backlog
// reaches zero. RealTime is on the same real time axis as packet arrivals and
// actual transmission intervals. VirtualClock is V(RealTime).
type IdealEmptyEvent struct {
	Flow            string   `json:"flow"`
	LastPacketIndex int      `json:"lastPacketIndex"`
	RealTime        *big.Rat `json:"realTime"`
	VirtualClock    *big.Rat `json:"virtualClock"`
}

// SpecialInterval describes the required reconciliation case: the ideal fluid
// server has already emptied Flow at IdealEmptyAt, while the last packet of
// that ideal busy epoch is still present at the packetized egress until
// ActualFinish. The virtual clock removed the flow's weight at IdealEmptyAt;
// the non-preemptive real packet transmission is unaffected.
type SpecialInterval struct {
	Flow            string   `json:"flow"`
	LastPacketIndex int      `json:"lastPacketIndex"`
	IdealEmptyAt    *big.Rat `json:"idealEmptyAt"`
	ActualStart     *big.Rat `json:"actualStart"`
	ActualFinish    *big.Rat `json:"actualFinish"`
}

// Result is the complete deterministic replay result. PacketTraces are in
// original Input.Packets order; SendOrder contains original packet indexes in
// actual transmission order.
type Result struct {
	Rate             int64             `json:"rate"`
	PacketTraces     []PacketTrace     `json:"packets"`
	SendOrder        []int             `json:"sendOrder"`
	SendIDs          []string          `json:"sendIds"`
	IdealEmptyEvents []IdealEmptyEvent `json:"idealEmptyEvents"`
	SpecialIntervals []SpecialInterval `json:"specialIntervals"`
}

type job struct {
	spec          PacketSpec
	index         int
	enqueueSeq    int
	weight        int64
	arrivalRat    *big.Rat
	lengthRat     *big.Rat
	virtualStart  *big.Rat
	virtualFinish *big.Rat
	actualStart   *big.Rat
	actualFinish  *big.Rat
	sendOrder     int
}

type virtualSim struct {
	rate       int64
	weights    map[string]int64
	now        *big.Rat
	virtual    *big.Rat
	backlog    map[string]*big.Rat
	lastFinish map[string]*big.Rat
	lastPacket map[string]int
	events     []IdealEmptyEvent
}

// Schedule validates in, computes exact WFQ-style virtual tags with an ideal
// fluid GPS clock, and replays the non-preemptive fixed-rate egress.
func Schedule(in Input) (*Result, error) {
	jobs, weights, err := normalize(in)
	if err != nil {
		return nil, err
	}

	sim := &virtualSim{
		rate:       in.Rate,
		weights:    weights,
		now:        new(big.Rat),
		virtual:    new(big.Rat),
		backlog:    make(map[string]*big.Rat),
		lastFinish: make(map[string]*big.Rat),
		lastPacket: make(map[string]int),
	}

	ordered := make([]*job, len(jobs))
	copy(ordered, jobs)
	sort.SliceStable(ordered, func(i, j int) bool {
		if ordered[i].spec.Arrival != ordered[j].spec.Arrival {
			return ordered[i].spec.Arrival < ordered[j].spec.Arrival
		}
		return ordered[i].index < ordered[j].index
	})
	for seq, j := range ordered {
		j.enqueueSeq = seq + 1
	}

	// Compute tags at integer arrival points. advanceTo also processes ideal
	// flow-empty events that happen between arrivals, so the active weight
	// sum is always the GPS active set rather than the actual queue set.
	for _, j := range ordered {
		target := big.NewRat(j.spec.Arrival, 1)
		sim.advanceTo(target)

		start := cloneRat(sim.virtual)
		if previous := sim.lastFinish[j.spec.Flow]; previous != nil && previous.Cmp(start) > 0 {
			start = cloneRat(previous)
		}
		j.virtualStart = start
		increment := new(big.Rat).SetFrac64(j.spec.Length, j.weight)
		j.virtualFinish = new(big.Rat).Add(start, increment)

		sim.lastFinish[j.spec.Flow] = cloneRat(j.virtualFinish)
		sim.lastPacket[j.spec.Flow] = j.index

		backlog := sim.backlog[j.spec.Flow]
		if backlog == nil {
			backlog = new(big.Rat)
			sim.backlog[j.spec.Flow] = backlog
		}
		backlog.Add(backlog, j.lengthRat)
	}

	// Drain the ideal server after the final arrival to record empty events
	// that occur while the real egress is still transmitting packets.
	sim.advanceUntilDrained()

	replayActualEgress(in.Rate, ordered)

	result := &Result{
		Rate:             in.Rate,
		PacketTraces:     make([]PacketTrace, len(jobs)),
		SendOrder:        make([]int, 0, len(jobs)),
		SendIDs:          make([]string, 0, len(jobs)),
		IdealEmptyEvents: append([]IdealEmptyEvent(nil), sim.events...),
	}

	for _, j := range jobs {
		id := j.spec.ID
		if id == "" {
			id = fmt.Sprintf("p%d", j.index)
		}
		result.PacketTraces[j.index] = PacketTrace{
			Index:         j.index,
			ID:            id,
			Flow:          j.spec.Flow,
			EnqueueOrder:  j.enqueueSeq,
			Arrival:       j.spec.Arrival,
			Length:        j.spec.Length,
			Weight:        j.weight,
			VirtualStart:  cloneRat(j.virtualStart),
			VirtualFinish: cloneRat(j.virtualFinish),
			ActualStart:   cloneRat(j.actualStart),
			ActualFinish:  cloneRat(j.actualFinish),
			SendOrder:     j.sendOrder,
		}
	}

	for _, j := range orderedBySendOrder(jobs) {
		result.SendOrder = append(result.SendOrder, j.index)
		result.SendIDs = append(result.SendIDs, result.PacketTraces[j.index].ID)
	}

	for _, event := range sim.events {
		last := jobs[event.LastPacketIndex]
		if event.RealTime.Cmp(last.actualFinish) < 0 {
			result.SpecialIntervals = append(result.SpecialIntervals, SpecialInterval{
				Flow:            event.Flow,
				LastPacketIndex: event.LastPacketIndex,
				IdealEmptyAt:    cloneRat(event.RealTime),
				ActualStart:     cloneRat(last.actualStart),
				ActualFinish:    cloneRat(last.actualFinish),
			})
		}
	}

	return result, nil
}

func normalize(in Input) ([]*job, map[string]int64, error) {
	if in.Rate <= 0 {
		return nil, nil, fmt.Errorf("%w: rate must be positive, got %d", ErrInvalidInput, in.Rate)
	}
	if len(in.Packets) == 0 {
		return nil, nil, fmt.Errorf("%w: at least one packet is required", ErrInvalidInput)
	}

	weights := make(map[string]int64)
	for _, flow := range in.Flows {
		if flow.ID == "" {
			return nil, nil, fmt.Errorf("%w: flow id must not be empty", ErrInvalidInput)
		}
		if flow.Weight <= 0 {
			return nil, nil, fmt.Errorf("%w: flow %q weight must be positive, got %d", ErrInvalidInput, flow.ID, flow.Weight)
		}
		if existing, ok := weights[flow.ID]; ok && existing != flow.Weight {
			return nil, nil, fmt.Errorf("%w: duplicate flow %q has conflicting weights %d and %d", ErrInvalidInput, flow.ID, existing, flow.Weight)
		}
		weights[flow.ID] = flow.Weight
	}

	jobs := make([]*job, len(in.Packets))
	for i, p := range in.Packets {
		if p.Flow == "" {
			return nil, nil, fmt.Errorf("%w: packet %d has empty flow", ErrInvalidInput, i)
		}
		if p.Arrival < 0 {
			return nil, nil, fmt.Errorf("%w: packet %d arrival must be non-negative, got %d", ErrInvalidInput, i, p.Arrival)
		}
		if p.Length <= 0 {
			return nil, nil, fmt.Errorf("%w: packet %d length must be positive, got %d", ErrInvalidInput, i, p.Length)
		}

		weight := p.Weight
		if flowWeight, ok := weights[p.Flow]; ok {
			if weight != 0 && weight != flowWeight {
				return nil, nil, fmt.Errorf("%w: packet %d weight %d conflicts with flow %q weight %d", ErrInvalidInput, i, weight, p.Flow, flowWeight)
			}
			weight = flowWeight
		}
		if weight <= 0 {
			return nil, nil, fmt.Errorf("%w: packet %d flow %q needs a positive weight", ErrInvalidInput, i, p.Flow)
		}
		if existing, ok := weights[p.Flow]; ok && existing != weight {
			return nil, nil, fmt.Errorf("%w: flow %q has inconsistent packet weights", ErrInvalidInput, p.Flow)
		}
		weights[p.Flow] = weight

		id := p.ID
		if id == "" {
			id = fmt.Sprintf("p%d", i)
		}
		jobs[i] = &job{
			spec:       p,
			index:      i,
			weight:     weight,
			arrivalRat: big.NewRat(p.Arrival, 1),
			lengthRat:  big.NewRat(p.Length, 1),
		}
		jobs[i].spec.ID = id
	}

	return jobs, weights, nil
}

func (s *virtualSim) advanceTo(target *big.Rat) {
	s.advance(target)
}

func (s *virtualSim) advanceUntilDrained() {
	s.advance(nil)
}

// advance moves the ideal GPS clock from s.now to target. A nil target means
// process all remaining ideal completion events.
func (s *virtualSim) advance(target *big.Rat) {
	for {
		if target != nil && s.now.Cmp(target) >= 0 {
			return
		}
		if !s.hasBacklog() {
			// During an idle gap the ideal server allocates no rate and the
			// virtual clock is frozen. Jump the real GPS clock to the next
			// integer arrival boundary.
			if target != nil {
				s.now.Set(target)
			}
			return
		}

		weightSum := new(big.Rat)
		for flow, backlog := range s.backlog {
			if backlog.Sign() > 0 {
				weightSum.Add(weightSum, big.NewRat(s.weights[flow], 1))
			}
		}
		if weightSum.Sign() <= 0 {
			// Defensive: validation guarantees every active flow has weight.
			return
		}

		nextCompletion := s.nextCompletionDelta(weightSum)
		step := new(big.Rat)
		if target != nil {
			remaining := new(big.Rat).Sub(target, s.now)
			if remaining.Sign() <= 0 {
				return
			}
			if nextCompletion.Cmp(remaining) <= 0 {
				step.Set(nextCompletion)
			} else {
				step.Set(remaining)
			}
		} else {
			step.Set(nextCompletion)
		}

		// dV = Rate / sum(active weights) * dt.
		virtualDelta := new(big.Rat).Mul(big.NewRat(s.rate, 1), step)
		virtualDelta.Quo(virtualDelta, weightSum)
		s.virtual.Add(s.virtual, virtualDelta)
		s.now.Add(s.now, step)

		// Each active flow receives Rate * w_f / W * dt fluid bits.
		for flow, backlog := range s.backlog {
			if backlog.Sign() <= 0 {
				continue
			}
			service := new(big.Rat).Mul(big.NewRat(s.rate, 1), step)
			service.Mul(service, big.NewRat(s.weights[flow], 1))
			service.Quo(service, weightSum)
			backlog.Sub(backlog, service)
		}

		for flow, backlog := range s.backlog {
			if backlog.Sign() != 0 {
				continue
			}
			lastIndex := s.lastPacket[flow]
			s.events = append(s.events, IdealEmptyEvent{
				Flow:            flow,
				LastPacketIndex: lastIndex,
				RealTime:        cloneRat(s.now),
				VirtualClock:    cloneRat(s.virtual),
			})
			delete(s.backlog, flow)
		}

		if target != nil && s.now.Cmp(target) >= 0 {
			return
		}
	}
}

func (s *virtualSim) hasBacklog() bool {
	for _, backlog := range s.backlog {
		if backlog.Sign() > 0 {
			return true
		}
	}
	return false
}

func (s *virtualSim) nextCompletionDelta(weightSum *big.Rat) *big.Rat {
	var earliest *big.Rat
	for flow, backlog := range s.backlog {
		if backlog.Sign() <= 0 {
			continue
		}
		delta := new(big.Rat).Mul(backlog, weightSum)
		denominator := new(big.Rat).Mul(big.NewRat(s.rate, 1), big.NewRat(s.weights[flow], 1))
		delta.Quo(delta, denominator)
		if earliest == nil || delta.Cmp(earliest) < 0 {
			earliest = delta
		}
	}
	if earliest == nil {
		return new(big.Rat)
	}
	return earliest
}

// readyHeap is a min-heap ordered by virtual finish tag and then enqueue order.
type readyHeap struct {
	jobs []*job
}

func (h readyHeap) Len() int { return len(h.jobs) }

func (h readyHeap) Less(i, j int) bool {
	left, right := h.jobs[i], h.jobs[j]
	if cmp := left.virtualFinish.Cmp(right.virtualFinish); cmp != 0 {
		return cmp < 0
	}
	return left.enqueueSeq < right.enqueueSeq
}

func (h readyHeap) Swap(i, j int) { h.jobs[i], h.jobs[j] = h.jobs[j], h.jobs[i] }

func (h *readyHeap) Push(x any) { h.jobs = append(h.jobs, x.(*job)) }

func (h *readyHeap) Pop() any {
	old := h.jobs
	n := len(old)
	last := old[n-1]
	h.jobs = old[:n-1]
	return last
}

func replayActualEgress(rate int64, orderedByArrival []*job) {
	h := &readyHeap{}
	heap.Init(h)

	nextArrival := 0
	now := new(big.Rat)
	sent := 0

	for sent < len(orderedByArrival) {
		for nextArrival < len(orderedByArrival) &&
			orderedByArrival[nextArrival].arrivalRat.Cmp(now) <= 0 {
			heap.Push(h, orderedByArrival[nextArrival])
			nextArrival++
		}

		if h.Len() == 0 {
			if nextArrival >= len(orderedByArrival) {
				return
			}
			// Idle gap: jump the real egress clock to the next arrival.
			now.Set(orderedByArrival[nextArrival].arrivalRat)
			continue
		}

		selected := heap.Pop(h).(*job)
		selected.actualStart = cloneRat(now)
		duration := new(big.Rat).SetFrac64(selected.spec.Length, rate)
		selected.actualFinish = new(big.Rat).Add(selected.actualStart, duration)
		selected.sendOrder = sent + 1
		sent++
		now = cloneRat(selected.actualFinish)
	}
}

func orderedBySendOrder(jobs []*job) []*job {
	out := make([]*job, len(jobs))
	copy(out, jobs)
	sort.SliceStable(out, func(i, j int) bool {
		return out[i].sendOrder < out[j].sendOrder
	})
	return out
}

func cloneRat(in *big.Rat) *big.Rat {
	if in == nil {
		return nil
	}
	return new(big.Rat).Set(in)
}
