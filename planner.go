// Package moeprefetch implements an exact prefetch planner for small
// mixture-of-experts routing trees.
//
// The planner models a single exclusive transfer channel that can load one
// expert at a time, a finite node-local cache, and a router that reveals the
// chosen child only when a node's computation finishes. It uses exact rational
// arithmetic (math/big.Rat) over a finite beat-level state graph to compute the
// policy with minimal expected waiting beats, and can replay that policy along
// any concrete router path.
//
// The solver is an iterative reverse-order dynamic program: nodes are processed
// in tree postorder, compute states in decreasing remaining-compute order, and
// waiting states in decreasing elapsed-wait order. Every referenced value has
// therefore already been filled in, so the evaluation is acyclic by
// construction and cannot recurse into a state that is still being computed.
package moeprefetch

import (
	"errors"
	"fmt"
	"math/big"
	"sort"
	"strings"
)

// Event kinds emitted during a replay.
const (
	// EventWaitBeat is emitted once per beat spent inside a node's waiting
	// phase. It is the only event that increases the waiting tally.
	EventWaitBeat = "wait_beat"
	// EventLoadStart marks an expert starting to occupy the transfer channel.
	EventLoadStart = "load_start"
	// EventLoadProgress marks a beat on which an already running load keeps
	// occupying the exclusive channel.
	EventLoadProgress = "load_progress"
	// EventLoadComplete marks an expert finishing its load and entering cache.
	EventLoadComplete = "load_complete"
	// EventLoadCancel marks a still-running load being cancelled. The beats
	// already spent on it are not refunded.
	EventLoadCancel = "load_cancel"
	// EventEvict marks a cached idle expert being evicted to free a cache slot.
	EventEvict = "evict"
	// EventComputeBeat is emitted once per beat of node computation.
	EventComputeBeat = "compute_beat"
	// EventNodeEnter marks entry into a node (its waiting phase begins).
	EventNodeEnter = "node_enter"
	// EventAnnounce marks the router revealing the next child at node exit.
	EventAnnounce = "announce"
)

// ExpertSpec describes one expert's load duration in beats.
type ExpertSpec struct {
	// ID is the unique expert identifier.
	ID string
	// LoadBeats is the number of beats the exclusive channel must spend
	// loading this expert. Must be positive.
	LoadBeats int
}

// ChildSpec describes a routing child and the rational probability of it.
type ChildSpec struct {
	// NodeID identifies the child routing node.
	NodeID string
	// ProbNum is the numerator of the branch probability.
	ProbNum int64
	// ProbDen is the denominator of the branch probability. Must be positive.
	ProbDen int64
}

// NodeSpec describes one node of the routing tree.
type NodeSpec struct {
	// ID is the unique node identifier.
	ID string
	// ExpertIDs lists the experts that must be resident in cache before this
	// node's computation may start.
	ExpertIDs []string
	// ComputeBeats is the node's fixed computation duration, during which
	// prefetching on the channel may overlap. Zero is allowed (leaf with no
	// compute window).
	ComputeBeats int
	// Children are the routing successors. Empty means a leaf. Probabilities
	// of non-leaf nodes must sum to one.
	Children []ChildSpec
}

// Tree is the full planner input: a small routing tree plus cache geometry.
type Tree struct {
	// Experts lists every expert that may appear. At most six experts are
	// supported, and each ID must be unique.
	Experts []ExpertSpec
	// Nodes is the set of routing nodes.
	Nodes []NodeSpec
	// RootID is the entry node.
	RootID string
	// CacheSlots is the exclusive node-local cache capacity. It must be at
	// least the largest expert set any single node requires.
	CacheSlots int
	// InitialCache optionally names experts already resident at root entry.
	InitialCache []string
}

// Event is one beat-level entry of a policy replay.
type Event struct {
	// Beat is the global, zero-based beat index on which the event occurs.
	Beat int
	// Kind is one of the Event* constants.
	Kind string
	// NodeID is the node whose phase produced the event ("" if not node bound).
	NodeID string
	// ExpertID is the expert the event concerns ("" for node-level events).
	ExpertID string
	// Cache is a sorted snapshot of the cache contents after this event.
	Cache []string
	// InFlight names the expert occupying the channel after this event, or "".
	InFlight string
	// Remaining is the channel time left on InFlight after this event (0 if none).
	Remaining int
	// WaitingBeats is the cumulative waiting tally including this event.
	WaitingBeats int
	// ChildID is the announced child for EventAnnounce events, otherwise "".
	ChildID string
}

// Trace is the replay of the optimal policy along one concrete router path.
type Trace struct {
	// Path is the sequence of visited node IDs, beginning with the root.
	Path []string
	// Events is the full beat-level timeline.
	Events []Event
	// TotalWaitingBeats is the sum of wait beats actually incurred on the path.
	TotalWaitingBeats int
	// CacheAtEnter maps node ID to the sorted cache contents when that node's
	// waiting phase began.
	CacheAtEnter map[string][]string
	// CacheAtAnnounce maps node ID to the sorted cache contents when the
	// router announcement was made at that node's exit.
	CacheAtAnnounce map[string][]string
}

// decision is the action stored per DP state for deterministic replay.
type decision struct {
	kind      string // "idle", "start", "continue", "cancel", "enter"
	expert    int    // started/continued expert, or the expert cancelled (pure cancel)
	cancelled int    // >=0 only for a composite cancel: the load being dropped
	victims   []int  // evicted expert indices for "start"/composite "cancel"
}

// Planner is a solved instance ready for expectation queries and replay.
type Planner struct {
	tree    *Tree
	indices map[string]int // expert ID -> dense index
	names   []string       // dense index -> expert ID
	load    []int
	nodes   map[string]*nodeView
	root    *nodeView
	cache0  uint8

	// Filled tables, keyed by waitStateKey / computeStateKey.
	waitVal    map[string]*big.Rat
	waitPolicy map[string]decision
	compVal    map[string]*big.Rat
	compPolicy map[string]decision

	waitHorizon int
}

type nodeView struct {
	id       string
	idx      int
	spec     *NodeSpec
	req      uint8 // required expert mask
	sub      uint8 // experts reachable in this subtree
	compute  int
	children []*childView
}

type childView struct {
	node *nodeView
	prob *big.Rat
}

// Solve validates the tree and computes the minimum expected waiting beats.
// The returned Planner can replay the optimal policy on any router path.
func Solve(t *Tree) (*Planner, error) {
	if t == nil {
		return nil, errors.New("moeprefetch: nil tree")
	}
	if err := validate(t); err != nil {
		return nil, err
	}

	p := &Planner{
		tree:       t,
		indices:    make(map[string]int, len(t.Experts)),
		names:      make([]string, len(t.Experts)),
		load:       make([]int, len(t.Experts)),
		nodes:      make(map[string]*nodeView, len(t.Nodes)),
		waitVal:    map[string]*big.Rat{},
		waitPolicy: map[string]decision{},
		compVal:    map[string]*big.Rat{},
		compPolicy: map[string]decision{},
	}

	expertIDs := make([]string, len(t.Experts))
	for i, e := range t.Experts {
		expertIDs[i] = e.ID
	}
	sort.Strings(expertIDs)
	for i, id := range expertIDs {
		p.indices[id] = i
		p.names[i] = id
	}
	for _, e := range t.Experts {
		p.load[p.indices[e.ID]] = e.LoadBeats
	}
	for i := range t.Nodes {
		spec := &t.Nodes[i]
		nv := &nodeView{id: spec.ID, idx: i, spec: spec, compute: spec.ComputeBeats}
		for _, id := range spec.ExpertIDs {
			nv.req |= 1 << uint(p.indices[id])
		}
		p.nodes[spec.ID] = nv
	}
	p.root = p.nodes[t.RootID]
	for _, id := range t.InitialCache {
		p.cache0 |= 1 << uint(p.indices[id])
	}
	if err := p.buildLinks(); err != nil {
		return nil, err
	}
	p.computeSubtreeMasks()
	p.waitHorizon = p.computeWaitHorizon()
	p.solve()
	return p, nil
}

// ExpectedWaiting returns the minimal expected waiting beats from root entry
// as an exact rational number.
func (p *Planner) ExpectedWaiting() *big.Rat {
	return new(big.Rat).Set(p.waitVal[waitStateKey(p.root, p.cache0, -1, 0, 0)])
}

func validate(t *Tree) error {
	if len(t.Experts) == 0 {
		return errors.New("moeprefetch: tree must declare at least one expert")
	}
	if len(t.Experts) > 6 {
		return errors.New("moeprefetch: at most six experts are supported")
	}
	seen := map[string]bool{}
	maxReq := 0
	for _, e := range t.Experts {
		if e.ID == "" {
			return errors.New("moeprefetch: expert ID must not be empty")
		}
		if seen[e.ID] {
			return fmt.Errorf("moeprefetch: duplicate expert ID %q", e.ID)
		}
		seen[e.ID] = true
		if e.LoadBeats <= 0 {
			return fmt.Errorf("moeprefetch: expert %q must have positive LoadBeats", e.ID)
		}
	}
	if len(t.Nodes) == 0 {
		return errors.New("moeprefetch: tree must contain at least one node")
	}
	nodeIDs := map[string]bool{}
	for _, n := range t.Nodes {
		if n.ID == "" {
			return errors.New("moeprefetch: node ID must not be empty")
		}
		if nodeIDs[n.ID] {
			return fmt.Errorf("moeprefetch: duplicate node ID %q", n.ID)
		}
		nodeIDs[n.ID] = true
		if n.ComputeBeats < 0 {
			return fmt.Errorf("moeprefetch: node %q has negative ComputeBeats", n.ID)
		}
		if len(n.ExpertIDs) > len(t.Experts) {
			return fmt.Errorf("moeprefetch: node %q requires more experts than exist", n.ID)
		}
		reqLocal := map[string]bool{}
		for _, id := range n.ExpertIDs {
			if !seen[id] {
				return fmt.Errorf("moeprefetch: node %q requires unknown expert %q", n.ID, id)
			}
			if reqLocal[id] {
				return fmt.Errorf("moeprefetch: node %q lists expert %q more than once", n.ID, id)
			}
			reqLocal[id] = true
		}
		if len(n.ExpertIDs) > maxReq {
			maxReq = len(n.ExpertIDs)
		}
		for _, c := range n.Children {
			if c.ProbDen <= 0 {
				return fmt.Errorf("moeprefetch: node %q child %q has non-positive probability denominator", n.ID, c.NodeID)
			}
			if c.ProbNum < 0 {
				return fmt.Errorf("moeprefetch: node %q child %q has negative probability", n.ID, c.NodeID)
			}
		}
	}
	if !nodeIDs[t.RootID] {
		return fmt.Errorf("moeprefetch: root %q is not a known node", t.RootID)
	}
	if t.CacheSlots <= 0 {
		return errors.New("moeprefetch: CacheSlots must be positive")
	}
	if t.CacheSlots < maxReq {
		return fmt.Errorf("moeprefetch: CacheSlots %d cannot hold the largest node expert set of %d", t.CacheSlots, maxReq)
	}
	if t.CacheSlots > len(t.Experts) {
		return errors.New("moeprefetch: CacheSlots exceeds the number of experts")
	}
	initial := map[string]bool{}
	for _, id := range t.InitialCache {
		if !seen[id] {
			return fmt.Errorf("moeprefetch: InitialCache references unknown expert %q", id)
		}
		if initial[id] {
			return fmt.Errorf("moeprefetch: InitialCache lists expert %q more than once", id)
		}
		initial[id] = true
	}
	if len(t.InitialCache) > t.CacheSlots {
		return errors.New("moeprefetch: InitialCache exceeds CacheSlots")
	}
	return nil
}

func (p *Planner) buildLinks() error {
	indeg := map[string]int{}
	for i := range p.tree.Nodes {
		spec := &p.tree.Nodes[i]
		nv := p.nodes[spec.ID]
		if len(spec.Children) == 0 {
			continue
		}
		sum := new(big.Rat)
		seenChild := map[string]bool{}
		for _, c := range spec.Children {
			cn, ok := p.nodes[c.NodeID]
			if !ok {
				return fmt.Errorf("moeprefetch: node %q references unknown child %q", spec.ID, c.NodeID)
			}
			if seenChild[c.NodeID] {
				return fmt.Errorf("moeprefetch: node %q lists child %q more than once", spec.ID, c.NodeID)
			}
			seenChild[c.NodeID] = true
			indeg[c.NodeID]++
			pr := new(big.Rat).SetFrac(big.NewInt(c.ProbNum), big.NewInt(c.ProbDen))
			sum.Add(sum, pr)
			nv.children = append(nv.children, &childView{node: cn, prob: pr})
		}
		if sum.Cmp(big.NewRat(1, 1)) != 0 {
			return fmt.Errorf("moeprefetch: node %q child probabilities sum to %s, want 1", spec.ID, sum.RatString())
		}
		sort.Slice(nv.children, func(a, b int) bool {
			return nv.children[a].node.id < nv.children[b].node.id
		})
	}
	if indeg[p.root.id] != 0 {
		return errors.New("moeprefetch: routing graph is not a tree (root has an incoming edge)")
	}
	visited := map[string]int{}
	var walk func(n *nodeView) error
	walk = func(n *nodeView) error {
		visited[n.id]++
		if visited[n.id] > 1 {
			return fmt.Errorf("moeprefetch: routing graph is not a tree (node %q reachable twice)", n.id)
		}
		for _, c := range n.children {
			if err := walk(c.node); err != nil {
				return err
			}
		}
		return nil
	}
	if err := walk(p.root); err != nil {
		return err
	}
	if len(visited) != len(p.nodes) {
		return errors.New("moeprefetch: routing graph contains unreachable nodes")
	}
	return nil
}

func (p *Planner) computeSubtreeMasks() {
	post := make([]*nodeView, 0, len(p.nodes))
	var dfs func(n *nodeView)
	dfs = func(n *nodeView) {
		for _, c := range n.children {
			dfs(c.node)
		}
		post = append(post, n)
	}
	dfs(p.root)
	for _, n := range post {
		m := n.req
		for _, c := range n.children {
			m |= c.node.sub
		}
		n.sub = m
	}
}

// ---- Iterative dynamic program ---------------------------------------------
//
// A state is fully described by:
//
//	waiting: (node, cache mask, in-flight expert or -1, its remaining beats r,
//	         elapsed wait beats t)
//	compute: (node, cache mask, in-flight expert or -1, its remaining beats r,
//	         remaining compute beats c)
//
// Every channel beat decrements r and, in the waiting phase, increments t;
// every compute beat decrements c; announcement edges descend to a child whose
// tables are already built. Nodes are therefore solved in postorder, and within
// a node compute rows are filled for c from 0 upward while waiting rows are
// filled for t from the horizon downward, because a waiting decision at t only
// references the wait row at t+1 and compute rows, while a compute row at c
// only references c-1 and child wait rows at t=0.
//
// Cancellation is a zero-time control decision: it frees the channel without
// consuming a beat (the beats already spent are sunk) and, inside the waiting
// phase, is evaluated together with immediately starting the replacement load,
// which then consumes the current beat.

func waitStateKey(n *nodeView, cache uint8, inf, r, t int) string {
	return fmt.Sprintf("W|%s|%d|%d|%d|%d", n.id, cache, inf, r, t)
}

func computeStateKey(n *nodeView, cache uint8, inf, r, c int) string {
	return fmt.Sprintf("C|%s|%d|%d|%d|%d", n.id, cache, inf, r, c)
}

// computeWaitHorizon bounds the waiting beats that need to be tabulated per
// node. A no-cancellation policy simply loads every missing required expert
// once, costing at most S = sum of all expert load beats. Any policy spending
// 2S beats is therefore strictly dominated, so an optimal policy never waits
// more than S beats inside a node; 2S is used as a generous finite horizon.
func (p *Planner) computeWaitHorizon() int {
	s := 0
	for _, e := range p.load {
		s += e
	}
	return 2 * s
}

// infeasible is the penalty assigned to enumerated-but-unreachable states. It
// exceeds every real policy cost (bounded by the wait horizon) by a wide margin.
func (p *Planner) infeasible() *big.Rat {
	return big.NewRat(int64(10*(p.waitHorizon+1)), 1)
}

// allMasks returns every cache mask compatible with the cache capacity.
func (p *Planner) allMasks() []uint8 {
	out := []uint8{}
	for m := uint8(0); m < 1<<uint(len(p.load)); m++ {
		if popcount(m) <= p.tree.CacheSlots {
			out = append(out, m)
		}
	}
	return out
}

// channelStates enumerates the (inf, r) channel configurations: idle (-1, 0)
// plus each expert with each positive remaining load time up to its LoadBeats.
func (p *Planner) channelStates() [][2]int {
	out := [][2]int{{-1, 0}}
	for e, l := range p.load {
		for r := 1; r <= l; r++ {
			out = append(out, [2]int{e, r})
		}
	}
	return out
}

func (p *Planner) solve() {
	masks := p.allMasks()
	chanStates := p.channelStates()

	post := make([]*nodeView, 0, len(p.nodes))
	var dfs func(n *nodeView)
	dfs = func(n *nodeView) {
		for _, c := range n.children {
			dfs(c.node)
		}
		post = append(post, n)
	}
	dfs(p.root)

	one := big.NewRat(1, 1)

	for _, n := range post {
		// --- Compute rows: c from 0 .. compute. c=0 is the announcement edge.
		for c := 0; c <= n.compute; c++ {
			for _, cache := range masks {
				for _, cr := range chanStates {
					inf, r := cr[0], cr[1]
					key := computeStateKey(n, cache, inf, r, c)
					if c == 0 {
						p.compVal[key] = p.announceValue(n, cache, inf, r)
						continue
					}
					best := new(big.Rat)
					var bestDec decision
					have := false
					consider := func(candKey string, dec decision) {
						cand, ok := p.compVal[candKey]
						if !ok {
							// Unreachable successor state: no legal continuation
							// exists through this action, skip it.
							return
						}
						if !have || cand.Cmp(best) < 0 {
							best.Set(cand)
							bestDec = dec
							have = true
						}
					}
					if inf >= 0 {
						nc, ninf, nr := advanceLoad(cache, inf, r)
						consider(computeStateKey(n, nc, ninf, nr, c-1),
							decision{kind: "continue", expert: inf})
					} else {
						// Idle channel option.
						consider(computeStateKey(n, cache, -1, 0, c-1),
							decision{kind: "idle"})
						// Start any reachable, not-yet-cached expert that fits.
						for e := 0; e < len(p.load); e++ {
							bit := uint8(1 << uint(e))
							if cache&bit != 0 || n.sub&bit == 0 {
								continue
							}
							victims := p.evictionCandidates(n, cache, e)
							if victims == nil {
								continue
							}
							nc := cache
							for _, v := range victims {
								nc &^= 1 << uint(v)
							}
							nnc, ninf, nr := advanceLoad(nc, e, p.load[e])
							consider(computeStateKey(n, nnc, ninf, nr, c-1),
								decision{kind: "start", expert: e, victims: victims})
						}
					}
					if !have {
						// Enumerated but physically unreachable state (e.g. a
						// full cache with an in-flight expert that has no slot).
						// Assign a finite penalty larger than any real policy so
						// reachable states are never drawn toward it.
						best.Set(p.infeasible())
						bestDec = decision{kind: "idle"}
					}
					p.compVal[key] = best
					p.compPolicy[key] = bestDec
				}
			}
		}

		// --- Waiting rows: t from horizon down to 0. Row t references only
		// wait row t+1 (already filled) and compute rows (already filled).
		for t := p.waitHorizon; t >= 0; t-- {
			for _, cache := range masks {
				for _, cr := range chanStates {
					inf, r := cr[0], cr[1]
					key := waitStateKey(n, cache, inf, r, t)
					if t == p.waitHorizon {
						// Safety net: an optimal policy always satisfies the
						// requirements well before the horizon; mark any state
						// still unresolved here as prohibitively expensive so a
						// finite value exists for every enumerated state.
						p.waitVal[key] = big.NewRat(int64(p.waitHorizon+1), 1)
						p.waitPolicy[key] = decision{kind: "enter"}
						continue
					}
					if cache&n.req == n.req {
						// Requirements resident: computation starts; an in-flight
						// expert that cannot fit is cancelled for free first.
						if inf >= 0 && popcount(cache) >= p.tree.CacheSlots && cache&(1<<uint(inf)) == 0 {
							p.waitVal[key] = p.compVal[computeStateKey(n, cache, -1, 0, n.compute)]
							p.waitPolicy[key] = decision{kind: "cancel", expert: inf}
						} else {
							p.waitVal[key] = p.compVal[computeStateKey(n, cache, inf, r, n.compute)]
							p.waitPolicy[key] = decision{kind: "enter"}
						}
						continue
					}

					best := new(big.Rat)
					var bestDec decision
					have := false
					consider := func(candKey string, dec decision) {
						next, ok := p.waitVal[candKey]
						if !ok {
							return // unreachable successor state
						}
						// Every waiting-phase action consumes exactly one beat.
						cand := new(big.Rat).Add(one, next)
						if !have || cand.Cmp(best) < 0 {
							best.Set(cand)
							bestDec = dec
							have = true
						}
					}
					idleStarts := p.waitStartCandidates(n, cache)
					if inf >= 0 {
						// Continue the running load for one waiting beat.
						nc, ninf, nr := advanceLoad(cache, inf, r)
						consider(waitStateKey(n, nc, ninf, nr, t+1),
							decision{kind: "continue", expert: inf})
						// Cancel for free and immediately start a required expert;
						// the new load consumes this waiting beat.
						for _, sc := range idleStarts {
							nc := cache
							for _, v := range sc.victims {
								nc &^= 1 << uint(v)
							}
							nnc, ninf, nr := advanceLoad(nc, sc.expert, p.load[sc.expert])
							consider(waitStateKey(n, nnc, ninf, nr, t+1),
								decision{kind: "cancel", expert: sc.expert, cancelled: inf, victims: sc.victims})
						}
					} else {
						for _, sc := range idleStarts {
							nc := cache
							for _, v := range sc.victims {
								nc &^= 1 << uint(v)
							}
							nnc, ninf, nr := advanceLoad(nc, sc.expert, p.load[sc.expert])
							consider(waitStateKey(n, nnc, ninf, nr, t+1),
								decision{kind: "start", expert: sc.expert, victims: sc.victims})
						}
					}
					if !have {
						// Unreachable waiting state: penalize rather than abort,
						// keeping every enumerated cell finite.
						best.Set(p.infeasible())
						bestDec = decision{kind: "enter"}
					}
					p.waitVal[key] = best
					p.waitPolicy[key] = bestDec
				}
			}
		}
	}
}

// announceValue evaluates the router announcement at a compute boundary.
func (p *Planner) announceValue(n *nodeView, cache uint8, inf, r int) *big.Rat {
	if len(n.children) == 0 {
		return big.NewRat(0, 1) // leaf: inference ends
	}
	exp := new(big.Rat)
	for _, ch := range n.children {
		// The in-flight load and its remaining time carry identically into
		// every announced successor; each child restarts its wait tally at 0.
		child := p.waitVal[waitStateKey(ch.node, cache, inf, r, 0)]
		exp.Add(exp, new(big.Rat).Mul(ch.prob, child))
	}
	return exp
}

// advanceLoad applies one channel beat to a running load and returns the
// resulting cache, in-flight index (-1 if it just completed) and remaining time.
func advanceLoad(cache uint8, inf, r int) (uint8, int, int) {
	nr := r - 1
	if nr == 0 {
		return cache | (1 << uint(inf)), -1, 0
	}
	return cache, inf, nr
}

type startCandidate struct {
	expert  int
	victims []int
}

// waitStartCandidates enumerates every missing required expert that an idle
// channel could legally start from this cache, including required evictions.
func (p *Planner) waitStartCandidates(n *nodeView, cache uint8) []startCandidate {
	out := []startCandidate{}
	for e := 0; e < len(p.load); e++ {
		bit := uint8(1 << uint(e))
		if cache&bit != 0 || n.req&bit == 0 {
			continue
		}
		victims := p.evictionCandidates(n, cache, e)
		if victims == nil {
			continue
		}
		out = append(out, startCandidate{expert: e, victims: victims})
	}
	return out
}

// evictionCandidates returns the deterministically chosen set of idle cached
// experts to evict so that expert target can occupy a slot, or nil if no legal
// slot can be made. Experts required by the current node are pinned: running
// experts cannot be evicted.
func (p *Planner) evictionCandidates(n *nodeView, cache uint8, target int) []int {
	if popcount(cache) < p.tree.CacheSlots {
		return []int{}
	}
	bit := uint8(1 << uint(target))
	if cache&bit != 0 {
		return []int{}
	}
	freeable := []int{}
	for e := 0; e < len(p.load); e++ {
		if cache&(1<<uint(e)) != 0 && n.req&(1<<uint(e)) == 0 {
			freeable = append(freeable, e)
		}
	}
	if len(freeable) == 0 {
		return nil
	}
	sort.Ints(freeable) // deterministic victim ordering
	return freeable[:1]
}

func popcount(m uint8) int {
	count := 0
	for m != 0 {
		m &= m - 1
		count++
	}
	return count
}

// ---- Replay ----------------------------------------------------------------

// Replay walks the optimal policy along an explicit router path. The path is
// the sequence of node IDs beginning at the root and descending one child at
// each announcement; a single-element path replays just the root.
func (p *Planner) Replay(path []string) (*Trace, error) {
	if len(path) == 0 {
		return nil, errors.New("moeprefetch: replay path must not be empty")
	}
	if path[0] != p.root.id {
		return nil, fmt.Errorf("moeprefetch: replay path must start at root %q, got %q", p.root.id, path[0])
	}
	route := make([]*nodeView, len(path))
	for i, id := range path {
		nv, ok := p.nodes[id]
		if !ok {
			return nil, fmt.Errorf("moeprefetch: replay path references unknown node %q", id)
		}
		route[i] = nv
		if i > 0 {
			parent := route[i-1]
			found := false
			for _, ch := range parent.children {
				if ch.node.id == id {
					found = true
					break
				}
			}
			if !found {
				return nil, fmt.Errorf("moeprefetch: node %q is not a child of %q", id, parent.id)
			}
		}
	}

	tr := &Trace{
		Path:            append([]string(nil), path...),
		CacheAtEnter:    map[string][]string{},
		CacheAtAnnounce: map[string][]string{},
	}
	cache := p.cache0
	inf := -1
	r := 0
	beat := 0
	waited := 0

	emit := func(kind, nodeID, expertID, childID string) {
		tr.Events = append(tr.Events, Event{
			Beat:         beat,
			Kind:         kind,
			NodeID:       nodeID,
			ExpertID:     expertID,
			Cache:        append([]string(nil), p.expertNames(cache)...),
			InFlight:     p.inflightName(inf),
			Remaining:    r,
			WaitingBeats: waited,
			ChildID:      childID,
		})
	}

	for depth, n := range route {
		emit(EventNodeEnter, n.id, "", "")
		tr.CacheAtEnter[n.id] = append([]string(nil), p.expertNames(cache)...)

		// Waiting phase. t counts waiting beats consumed inside this node and
		// indexes the same row the iterative DP filled. The loop follows the
		// stored policy until it reaches an "enter"/pure-"cancel" decision.
		t := 0
		for {
			dec := p.waitPolicy[waitStateKey(n, cache, inf, r, t)]
			if dec.kind == "enter" {
				break
			}
			switch dec.kind {
			case "start":
				for _, v := range dec.victims {
					cache &^= 1 << uint(v)
					emit(EventEvict, n.id, p.expertID(v), "")
				}
				inf = dec.expert
				r = p.load[dec.expert]
				emit(EventLoadStart, n.id, p.expertID(dec.expert), "")
			case "continue":
				emit(EventLoadProgress, n.id, p.expertID(inf), "")
			case "cancel":
				if dec.cancelled < 0 {
					// Pure cancellation immediately before compute entry: the
					// named expert is dropped and no replacement is started.
					emit(EventLoadCancel, n.id, p.expertID(dec.expert), "")
					inf = -1
					r = 0
					break
				}
				// Composite zero-time decision: drop the running load (spent
				// beats sunk), free any required slot, and start the
				// replacement expert immediately on the idle channel.
				emit(EventLoadCancel, n.id, p.expertID(dec.cancelled), "")
				inf = -1
				r = 0
				for _, v := range dec.victims {
					cache &^= 1 << uint(v)
					emit(EventEvict, n.id, p.expertID(v), "")
				}
				inf = dec.expert
				r = p.load[dec.expert]
				emit(EventLoadStart, n.id, p.expertID(dec.expert), "")
			default:
				panic("moeprefetch: corrupt waiting policy (kind " + dec.kind + ")")
			}
			// A pure pre-compute cancellation consumes no beat; every other
			// action consumes exactly one channel beat.
			if dec.kind == "cancel" && dec.cancelled < 0 {
				break
			}
			waited++
			beat++
			t++
			if inf >= 0 {
				r--
				if r == 0 {
					cache |= 1 << uint(inf)
					emit(EventLoadComplete, n.id, p.expertID(inf), "")
					inf = -1
				}
			}
			emit(EventWaitBeat, n.id, "", "")
		}

		// Compute phase: channel work overlaps for free.
		for left := n.compute; left > 0; left-- {
			dec := p.compPolicy[computeStateKey(n, cache, inf, r, left)]
			switch dec.kind {
			case "idle":
				// channel stays idle for this beat
			case "start":
				for _, v := range dec.victims {
					cache &^= 1 << uint(v)
					emit(EventEvict, n.id, p.expertID(v), "")
				}
				inf = dec.expert
				r = p.load[dec.expert]
				emit(EventLoadStart, n.id, p.expertID(dec.expert), "")
			case "continue":
				emit(EventLoadProgress, n.id, p.expertID(inf), "")
			default:
				panic("moeprefetch: corrupt compute policy (kind " + dec.kind + ")")
			}
			beat++
			if inf >= 0 {
				r--
				if r == 0 {
					cache |= 1 << uint(inf)
					emit(EventLoadComplete, n.id, p.expertID(inf), "")
					inf = -1
				}
			}
			emit(EventComputeBeat, n.id, "", "")
		}

		if depth+1 < len(route) {
			childID := route[depth+1].id
			emit(EventAnnounce, n.id, "", childID)
			tr.CacheAtAnnounce[n.id] = append([]string(nil), p.expertNames(cache)...)
		} else {
			tr.CacheAtAnnounce[n.id] = append([]string(nil), p.expertNames(cache)...)
		}
	}

	tr.TotalWaitingBeats = waited
	return tr, nil
}

func (p *Planner) expertID(idx int) string {
	if idx < 0 || idx >= len(p.names) {
		return ""
	}
	return p.names[idx]
}

func (p *Planner) expertNames(mask uint8) []string {
	out := []string{}
	for id, idx := range p.indices {
		if mask&(1<<uint(idx)) != 0 {
			out = append(out, id)
		}
	}
	sort.Strings(out)
	return out
}

func (p *Planner) inflightName(inf int) string {
	if inf < 0 {
		return ""
	}
	return p.expertID(inf)
}

// String renders a compact human-readable summary, useful in test failures.
func (tr *Trace) String() string {
	var b strings.Builder
	fmt.Fprintf(&b, "path=%v totalWait=%d\n", tr.Path, tr.TotalWaitingBeats)
	for _, ev := range tr.Events {
		fmt.Fprintf(&b, "  beat=%d kind=%s node=%s expert=%q cache=%v inflight=%s rem=%d wait=%d",
			ev.Beat, ev.Kind, ev.NodeID, ev.ExpertID, ev.Cache, ev.InFlight, ev.Remaining, ev.WaitingBeats)
		if ev.ChildID != "" {
			fmt.Fprintf(&b, " child=%s", ev.ChildID)
		}
		b.WriteByte('\n')
	}
	return b.String()
}
