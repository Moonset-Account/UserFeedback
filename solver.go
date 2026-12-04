// Package readplan plans reads of blocks spread over several rotating disks.
//
// Model summary (see README for the full description):
//
//   - Time is measured in whole ticks. Every disk rotates at a constant rate:
//     a point at absolute angle a on the platter is under the head at times t
//     with (disk.StartAngle + t) == a (mod disk.TicksPerRev).
//   - A replica of a block occupies the arc [StartAngle, StartAngle+Length)
//     of one track of one disk. It can only be read by starting exactly at
//     StartAngle, and once started it is transferred continuously for exactly
//     Length ticks.
//   - Seeking moves the head from one track to another and takes
//     SeekTicks[|from-to|] ticks (the last table entry is repeated for
//     distances beyond the table). The platter keeps rotating during a seek,
//     so the angular position when the seek ends is the position at the end
//     of the seek.
//   - Every disk can seek independently, but all disks share a single host
//     bus. A transfer occupies the bus for its whole length. Disks have no
//     buffer, so a disk that reaches its block start while the bus is busy
//     has to skip one or more whole revolutions (and this is allowed on
//     purpose, so that a block that can only be read from another disk can
//     have the bus first).
//   - A block is only readable once every block it depends on has finished
//     its transfer.
//
// Solve selects one replica per block and an order of transfers that
// minimises the completion time of the final transfer (the makespan).
package readplan

import (
	"fmt"
	"sort"
)

// MaxBlocks is the largest number of blocks the planner accepts.
const MaxBlocks = 9

// Disk describes one rotating disk.
type Disk struct {
	// TicksPerRev is the number of ticks of one full revolution (> 0).
	TicksPerRev int
	// StartTrack is the track the head sits on at time 0 (>= 0).
	StartTrack int
	// StartAngle is the angular phase of the disk at time 0: the head sees
	// absolute angle a at time t when (StartAngle+t) mod TicksPerRev == a.
	StartAngle int
	// SeekTicks[d] is the seek duration in ticks for a distance of d tracks.
	// The last entry is reused for distances larger than len(SeekTicks)-1.
	SeekTicks []int
}

// Replica is one physical copy of a block.
type Replica struct {
	Disk       int
	Track      int
	StartAngle int // 0 <= StartAngle < disk.TicksPerRev
	Length     int // 1 <= Length <= disk.TicksPerRev
}

// Block is one logical block together with the copies that hold it.
type Block struct {
	ID       string
	Replicas []Replica
	Depends  []string // IDs of blocks that must finish transferring first
}

// Problem is the complete input of the planner.
type Problem struct {
	Disks  []Disk
	Blocks []Block
}

// ReadStep is one read of one block from one replica: the seek, the wait for
// the block to come under the head, and the transfer on the shared bus.
type ReadStep struct {
	Block string
	Disk  int
	// FromTrack is the track the head was on before this read's seek.
	FromTrack int
	Track     int
	// SeekStart is when the head becomes free for this read (the end of the
	// previous read on the same disk, or 0).
	SeekStart int
	// SeekEnd is SeekStart plus the seek duration.
	SeekEnd int
	// EarliestStart is the first moment after the seek at which the head is
	// over the block's start angle. TransferStart is this moment, possibly
	// pushed forward by whole revolutions when the bus or the transfer
	// order requires it.
	EarliestStart int
	TransferStart int
	TransferEnd   int
	// SkippedTurns is the number of whole revolutions the head passed over
	// the block's start while waiting for the bus (0 when the block was read
	// at the first opportunity).
	SkippedTurns int
}

// WaitTicks returns the number of ticks between the end of the seek and the
// start of the transfer.
func (s ReadStep) WaitTicks() int { return s.TransferStart - s.SeekEnd }

// DiskTimeline lists, in execution order, the reads performed by one disk.
type DiskTimeline struct {
	Disk  int
	Steps []ReadStep
}

// Plan is the result of Solve.
type Plan struct {
	// Makespan is the completion tick of the last transfer.
	Makespan int
	// Bus lists the transfers in bus order (TransferStart is non-decreasing).
	Bus []ReadStep
	// Disks lists the same reads grouped by disk. Disks without reads have an
	// empty Steps slice.
	Disks []DiskTimeline
}

// -------------------------------------------------------------------------
// Validation
// -------------------------------------------------------------------------

// Validate checks the input for structural problems and returns the first
// problem found. It does not check optimality.
func Validate(p Problem) error {
	if len(p.Blocks) > MaxBlocks {
		return fmt.Errorf("at most %d blocks are supported, got %d", MaxBlocks, len(p.Blocks))
	}
	seen := make(map[string]int, len(p.Blocks))
	for i, b := range p.Blocks {
		if b.ID == "" {
			return fmt.Errorf("block %d: empty ID", i)
		}
		if _, dup := seen[b.ID]; dup {
			return fmt.Errorf("block %q: duplicate ID", b.ID)
		}
		seen[b.ID] = i
		if len(b.Replicas) == 0 {
			return fmt.Errorf("block %q: no replicas", b.ID)
		}
		for j, r := range b.Replicas {
			if r.Disk < 0 || r.Disk >= len(p.Disks) {
				return fmt.Errorf("block %q replica %d: disk %d out of range", b.ID, j, r.Disk)
			}
			d := p.Disks[r.Disk]
			if d.TicksPerRev <= 0 {
				return fmt.Errorf("disk %d: TicksPerRev must be positive", r.Disk)
			}
			if r.Track < 0 {
				return fmt.Errorf("block %q replica %d: negative track %d", b.ID, j, r.Track)
			}
			if r.StartAngle < 0 || r.StartAngle >= d.TicksPerRev {
				return fmt.Errorf("block %q replica %d: start angle %d outside [0,%d)", b.ID, j, r.StartAngle, d.TicksPerRev)
			}
			if r.Length <= 0 || r.Length > d.TicksPerRev {
				return fmt.Errorf("block %q replica %d: length %d outside [1,%d]", b.ID, j, r.Length, d.TicksPerRev)
			}
		}
	}
	for i, d := range p.Disks {
		if d.TicksPerRev <= 0 {
			return fmt.Errorf("disk %d: TicksPerRev must be positive", i)
		}
		if d.StartTrack < 0 {
			return fmt.Errorf("disk %d: negative start track %d", i, d.StartTrack)
		}
		if d.StartAngle < 0 || d.StartAngle >= d.TicksPerRev {
			return fmt.Errorf("disk %d: start angle %d outside [0,%d)", i, d.StartAngle, d.TicksPerRev)
		}
		if len(d.SeekTicks) == 0 {
			return fmt.Errorf("disk %d: empty seek table", i)
		}
		for k, s := range d.SeekTicks {
			if s < 0 {
				return fmt.Errorf("disk %d: negative seek time %d at distance %d", i, s, k)
			}
		}
	}
	for _, b := range p.Blocks {
		for _, dep := range b.Depends {
			if _, ok := seen[dep]; !ok {
				return fmt.Errorf("block %q: unknown dependency %q", b.ID, dep)
			}
			if dep == b.ID {
				return fmt.Errorf("block %q: depends on itself", b.ID)
			}
		}
	}
	// Cycle detection over the dependency graph.
	const (
		white = 0
		grey  = 1
		black = 2
	)
	color := make([]int, len(p.Blocks))
	var visit func(int) error
	visit = func(i int) error {
		switch color[i] {
		case grey:
			return fmt.Errorf("block %q: dependency cycle", p.Blocks[i].ID)
		case black:
			return nil
		}
		color[i] = grey
		for _, dep := range p.Blocks[i].Depends {
			if err := visit(seen[dep]); err != nil {
				return err
			}
		}
		color[i] = black
		return nil
	}
	for i := range p.Blocks {
		if err := visit(i); err != nil {
			return err
		}
	}
	return nil
}

// -------------------------------------------------------------------------
// Geometry helpers
// -------------------------------------------------------------------------

// rotationAligned returns the first t >= at at which the head on the given
// disk is over targetAngle. Angles and phases are in ticks. The head is at
// absolute angle (diskPhase+t) mod period at time t, so we need
// t == targetAngle-diskPhase (mod period).
func rotationAligned(at, targetAngle, diskPhase, period int) int {
	off := ((targetAngle-diskPhase)%period + period) % period
	atOff := ((at % period) + period) % period
	delta := ((off-atOff)%period + period) % period
	return at + delta
}

func seekDuration(table []int, from, to int) int {
	d := from - to
	if d < 0 {
		d = -d
	}
	if d >= len(table) {
		d = len(table) - 1
	}
	return table[d]
}

// -------------------------------------------------------------------------
// Placement
// -------------------------------------------------------------------------

type placement struct {
	seekStart     int
	seekEnd       int
	earliestStart int
	start         int
	end           int
	skipped       int
}

// place computes when a read of rep can start on a disk whose head has been
// free since diskFree and sits on track, given that the bus is busy until
// busEnd.
func (p Problem) place(diskFree, track int, rep Replica, busEnd int) placement {
	d := p.Disks[rep.Disk]
	period := d.TicksPerRev
	seek := seekDuration(d.SeekTicks, track, rep.Track)
	ready := diskFree + seek
	first := rotationAligned(ready, rep.StartAngle, d.StartAngle, period)
	start := first
	skipped := 0
	if start < busEnd {
		n := (busEnd - start + period - 1) / period
		start += n * period
		skipped = n
	}
	return placement{
		seekStart:     diskFree,
		seekEnd:       ready,
		earliestStart: first,
		start:         start,
		end:           start + rep.Length,
		skipped:       skipped,
	}
}

// -------------------------------------------------------------------------
// Search
// -------------------------------------------------------------------------

type choice struct {
	block   int
	replica int
}

type memoEntry struct {
	busEnd int
	free   []int
	track  []int
}

type solver struct {
	p        Problem
	n        int
	nd       int
	deps     []uint16
	full     uint16
	best     int
	bestSeq  []choice
	haveBest bool
	memo     map[uint16][]memoEntry
	memoCap  int
}

// Solve returns an optimal plan (earliest completion of the final block) or a
// validation error.
func Solve(p Problem) (*Plan, error) {
	if err := Validate(p); err != nil {
		return nil, err
	}
	s := &solver{
		p:       p,
		n:       len(p.Blocks),
		nd:      len(p.Disks),
		memo:    make(map[uint16][]memoEntry),
		memoCap: 256,
	}
	if s.n > 0 {
		s.full = (1 << uint(s.n)) - 1
	}
	s.deps = make([]uint16, s.n)
	idx := make(map[string]int, s.n)
	for i, b := range p.Blocks {
		idx[b.ID] = i
	}
	for i, b := range p.Blocks {
		for _, dep := range b.Depends {
			s.deps[i] |= 1 << uint(idx[dep])
		}
	}
	free := make([]int, s.nd)
	track := make([]int, s.nd)
	for i, d := range p.Disks {
		// At time 0 the head is on StartTrack, so StartAngle is exactly the
		// phase reference.
		free[i] = 0
		track[i] = d.StartTrack
	}
	// A greedy pass supplies a good initial upper bound.
	s.greedy(free, track)
	if s.n == 0 {
		s.best = 0
		s.haveBest = true
	} else {
		// If the lower bound equals the greedy result, it is optimal.
		if lb := s.lowerBound(0, free, track, 0); s.haveBest && s.best <= lb {
			return s.reconstruct(s.bestSeq), nil
		}
		s.dfs(0, free, track, 0, nil)
	}
	if !s.haveBest {
		return nil, fmt.Errorf("no schedule produced")
	}
	return s.reconstruct(s.bestSeq), nil
}

func (s *solver) greedy(free, track []int) {
	nfree := append([]int(nil), free...)
	ntrack := append([]int(nil), track...)
	var done uint16
	busEnd := 0
	seq := make([]choice, 0, s.n)
	for done != s.full {
		found := false
		bestEnd, bestStart := 0, 0
		var best choice
		var bestPl placement
		for b := 0; b < s.n; b++ {
			if done&(1<<uint(b)) != 0 || s.deps[b]&^done != 0 {
				continue
			}
			for r, rep := range s.p.Blocks[b].Replicas {
				pl := s.p.place(nfree[rep.Disk], ntrack[rep.Disk], rep, busEnd)
				if !found || pl.end < bestEnd || (pl.end == bestEnd && pl.start < bestStart) {
					found = true
					bestEnd, bestStart = pl.end, pl.start
					best = choice{block: b, replica: r}
					bestPl = pl
				}
			}
		}
		if !found {
			return // unreachable for a validated problem
		}
		seq = append(seq, best)
		done |= 1 << uint(best.block)
		rep := s.p.Blocks[best.block].Replicas[best.replica]
		nfree[rep.Disk] = bestPl.end
		ntrack[rep.Disk] = rep.Track
		busEnd = bestPl.end
	}
	s.best = busEnd
	s.bestSeq = seq
	s.haveBest = true
}

func (s *solver) dfs(done uint16, free, track []int, busEnd int, seq []choice) {
	if done == s.full {
		if !s.haveBest || busEnd < s.best {
			s.best = busEnd
			s.bestSeq = append([]choice(nil), seq...)
			s.haveBest = true
		}
		return
	}
	if lb := s.lowerBound(done, free, track, busEnd); s.haveBest && lb >= s.best {
		return
	}
	if s.dominated(done, busEnd, free, track) {
		return
	}

	type candidate struct {
		block   int
		replica int
		pl      placement
	}
	var cands []candidate
	for b := 0; b < s.n; b++ {
		if done&(1<<uint(b)) != 0 || s.deps[b]&^done != 0 {
			continue
		}
		for r := range s.p.Blocks[b].Replicas {
			rep := s.p.Blocks[b].Replicas[r]
			pl := s.p.place(free[rep.Disk], track[rep.Disk], rep, busEnd)
			if s.haveBest && pl.end >= s.best {
				continue
			}
			cands = append(cands, candidate{block: b, replica: r, pl: pl})
		}
	}
	sort.Slice(cands, func(i, j int) bool {
		a, b := cands[i], cands[j]
		if a.pl.end != b.pl.end {
			return a.pl.end < b.pl.end
		}
		if a.pl.start != b.pl.start {
			return a.pl.start < b.pl.start
		}
		if a.block != b.block {
			return a.block < b.block
		}
		return a.replica < b.replica
	})
	s.insert(done, busEnd, free, track)
	for _, c := range cands {
		if s.haveBest && c.pl.end >= s.best {
			continue
		}
		rep := s.p.Blocks[c.block].Replicas[c.replica]
		nfree := append([]int(nil), free...)
		ntrack := append([]int(nil), track...)
		nfree[rep.Disk] = c.pl.end
		ntrack[rep.Disk] = rep.Track
		seq = append(seq, choice{block: c.block, replica: c.replica})
		s.dfs(done|1<<uint(c.block), nfree, ntrack, c.pl.end, seq)
		seq = seq[:len(seq)-1]
	}
}

// lowerBound is an admissible estimate of the final completion tick from the
// given state.
func (s *solver) lowerBound(done uint16, free, track []int, busEnd int) int {
	lb := busEnd
	perBlock := 0
	for b := 0; b < s.n; b++ {
		if done&(1<<uint(b)) != 0 {
			continue
		}
		minLen := 0
		first := true
		minEnd := 0
		firstEnd := true
		for _, rep := range s.p.Blocks[b].Replicas {
			if first || rep.Length < minLen {
				minLen = rep.Length
				first = false
			}
			// The bus is assumed free for this block alone, so this end is a
			// lower bound on any schedule that still has to read the block.
			pl := s.p.place(free[rep.Disk], track[rep.Disk], rep, 0)
			if firstEnd || pl.end < minEnd {
				minEnd = pl.end
				firstEnd = false
			}
		}
		lb += minLen
		if minEnd > perBlock {
			perBlock = minEnd
		}
	}
	if perBlock > lb {
		lb = perBlock
	}
	return lb
}

func (s *solver) dominated(done uint16, busEnd int, free, track []int) bool {
	for _, e := range s.memo[done] {
		if e.busEnd > busEnd {
			continue
		}
		ok := true
		for i := 0; i < s.nd; i++ {
			if e.free[i] > free[i] || e.track[i] != track[i] {
				ok = false
				break
			}
		}
		if ok {
			return true
		}
	}
	return false
}

func (s *solver) insert(done uint16, busEnd int, free, track []int) {
	list := s.memo[done]
	// Drop entries dominated by the new state (same tracks, all times larger
	// or equal).
	kept := list[:0]
	for _, e := range list {
		sameTracks := true
		for i := 0; i < s.nd; i++ {
			if e.track[i] != track[i] {
				sameTracks = false
				break
			}
		}
		if sameTracks {
			worse := e.busEnd >= busEnd
			for i := 0; i < s.nd; i++ {
				if e.free[i] < free[i] {
					worse = false
					break
				}
			}
			if worse {
				continue
			}
		}
		kept = append(kept, e)
	}
	if len(kept) < s.memoCap {
		e := memoEntry{
			busEnd: busEnd,
			free:   append([]int(nil), free...),
			track:  append([]int(nil), track...),
		}
		kept = append(kept, e)
	}
	s.memo[done] = kept
}

// -------------------------------------------------------------------------
// Reconstruction
// -------------------------------------------------------------------------

func (s *solver) reconstruct(seq []choice) *Plan {
	free := make([]int, s.nd)
	track := make([]int, s.nd)
	for i, d := range s.p.Disks {
		free[i] = 0
		track[i] = d.StartTrack
	}
	busEnd := 0
	bus := make([]ReadStep, 0, len(seq))
	perDisk := make([][]ReadStep, s.nd)
	for _, c := range seq {
		b := s.p.Blocks[c.block]
		rep := b.Replicas[c.replica]
		pl := s.p.place(free[rep.Disk], track[rep.Disk], rep, busEnd)
		st := ReadStep{
			Block:         b.ID,
			Disk:          rep.Disk,
			FromTrack:     track[rep.Disk],
			Track:         rep.Track,
			SeekStart:     pl.seekStart,
			SeekEnd:       pl.seekEnd,
			EarliestStart: pl.earliestStart,
			TransferStart: pl.start,
			TransferEnd:   pl.end,
			SkippedTurns:  pl.skipped,
		}
		bus = append(bus, st)
		perDisk[rep.Disk] = append(perDisk[rep.Disk], st)
		free[rep.Disk] = pl.end
		track[rep.Disk] = rep.Track
		busEnd = pl.end
	}
	plan := &Plan{
		Makespan: busEnd,
		Bus:      bus,
		Disks:    make([]DiskTimeline, s.nd),
	}
	for i := 0; i < s.nd; i++ {
		plan.Disks[i] = DiskTimeline{Disk: i, Steps: perDisk[i]}
	}
	return plan
}
