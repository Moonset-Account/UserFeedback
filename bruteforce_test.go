package moeprefetch

import (
	"fmt"
	"math/big"
	"math/rand"
	"sort"
	"testing"
)

// bruteForce is an independent, deliberately simple DFS solver that explores
// every legal channel action without any of the planner's table machinery. It
// exists solely to cross-check that the iterative DP finds the true optimum on
// small randomized instances.
type bruteForce struct {
	load      []int
	req       []uint8
	sub       []uint8
	compBeats []int
	children  [][]bruteChild
	slots     int
	expertCnt int
	probMemo  map[string]*big.Rat
	waitMemo  map[string]*big.Rat
	compMemo  map[string]*big.Rat
}

type bruteChild struct {
	node int
	prob *big.Rat
}

func newBruteForce(t *Tree) *bruteForce {
	idx := map[string]int{}
	ids := make([]string, len(t.Experts))
	for i, e := range t.Experts {
		ids[i] = e.ID
	}
	sort.Strings(ids)
	for i, id := range ids {
		idx[id] = i
	}
	nodeIdx := map[string]int{}
	b := &bruteForce{
		load:      make([]int, len(t.Experts)),
		req:       make([]uint8, len(t.Nodes)),
		sub:       make([]uint8, len(t.Nodes)),
		compBeats: make([]int, len(t.Nodes)),
		children:  make([][]bruteChild, len(t.Nodes)),
		slots:     t.CacheSlots,
		expertCnt: len(t.Experts),
		probMemo:  map[string]*big.Rat{},
		waitMemo:  map[string]*big.Rat{},
		compMemo:  map[string]*big.Rat{},
	}
	for _, e := range t.Experts {
		b.load[idx[e.ID]] = e.LoadBeats
	}
	for i, n := range t.Nodes {
		nodeIdx[n.ID] = i
		var m uint8
		for _, e := range n.ExpertIDs {
			m |= 1 << uint(idx[e])
		}
		b.req[i] = m
		b.compBeats[i] = n.ComputeBeats
	}
	for i, n := range t.Nodes {
		for _, c := range n.Children {
			b.children[i] = append(b.children[i], bruteChild{
				node: nodeIdx[c.NodeID],
				prob: big.NewRat(c.ProbNum, c.ProbDen),
			})
		}
	}
	// Subtree masks via postorder DFS from root.
	root := nodeIdx[t.RootID]
	var dfs func(int) uint8
	dfs = func(n int) uint8 {
		m := b.req[n]
		for _, c := range b.children[n] {
			m |= dfs(c.node)
		}
		b.sub[n] = m
		return m
	}
	dfs(root)
	return b
}

func (b *bruteForce) pop(m uint8) int { return popcount(m) }

// bruteLimit bounds brute-force depth: no optimal schedule needs more waiting
// beats than two full passes over all expert loads.
func (b *bruteForce) bruteLimit() int {
	sum := 0
	for _, l := range b.load {
		sum += l
	}
	return 2*sum + b.expertCnt*4 + 16
}

// wait evaluates a waiting-phase decision moment at node n. d is the depth in
// channel beats from node entry, which keeps the memoized DFS strictly acyclic.
func (b *bruteForce) wait(n int, cache uint8, inf, r, d int) *big.Rat {
	key := fmt.Sprintf("w|%d|%d|%d|%d|%d", n, cache, inf, r, d)
	if v, ok := b.waitMemo[key]; ok {
		return v
	}
	if d > b.bruteLimit() {
		return big.NewRat(int64(b.bruteLimit()+1), 1)
	}
	if cache&b.req[n] == b.req[n] {
		if inf >= 0 && b.pop(cache) >= b.slots && cache&(1<<uint(inf)) == 0 {
			v := b.compVal(n, cache, -1, 0, b.compBeats[n], d)
			b.waitMemo[key] = v
			return v
		}
		v := b.compVal(n, cache, inf, r, b.compBeats[n], d)
		b.waitMemo[key] = v
		return v
	}
	best := (*big.Rat)(nil)
	take := func(v *big.Rat) {
		if best == nil || v.Cmp(best) < 0 {
			best = new(big.Rat).Set(v)
		}
	}
	one := big.NewRat(1, 1)
	if inf >= 0 {
		// Continue.
		nc, ninf, nr := b.advance(cache, inf, r)
		take(new(big.Rat).Add(one, b.wait(n, nc, ninf, nr, d+1)))
		// Cancel + start each missing required expert.
		for e := 0; e < b.expertCnt; e++ {
			bit := uint8(1 << uint(e))
			if cache&bit != 0 || b.req[n]&bit == 0 {
				continue
			}
			nc2 := b.evict(n, cache, e)
			if nc2 == nil {
				continue
			}
			nnc, ninf, nr := b.advance(*nc2, e, b.load[e])
			take(new(big.Rat).Add(one, b.wait(n, nnc, ninf, nr, d+1)))
		}
	} else {
		for e := 0; e < b.expertCnt; e++ {
			bit := uint8(1 << uint(e))
			if cache&bit != 0 || b.req[n]&bit == 0 {
				continue
			}
			nc2 := b.evict(n, cache, e)
			if nc2 == nil {
				continue
			}
			nnc, ninf, nr := b.advance(*nc2, e, b.load[e])
			take(new(big.Rat).Add(one, b.wait(n, nnc, ninf, nr, d+1)))
		}
	}
	if best == nil {
		panic("brute: infeasible wait")
	}
	b.waitMemo[key] = best
	return best
}

func (b *bruteForce) compVal(n int, cache uint8, inf, r, c, d int) *big.Rat {
	ckey := fmt.Sprintf("c|%d|%d|%d|%d|%d", n, cache, inf, r, c)
	if v, ok := b.compMemo[ckey]; ok {
		return v
	}
	if c == 0 {
		if len(b.children[n]) == 0 {
			return big.NewRat(0, 1)
		}
		exp := new(big.Rat)
		for _, ch := range b.children[n] {
			// The child restarts its own wait depth at zero.
			exp.Add(exp, new(big.Rat).Mul(ch.prob, b.wait(ch.node, cache, inf, r, 0)))
		}
		return exp
	}
	best := (*big.Rat)(nil)
	take := func(v *big.Rat) {
		if best == nil || v.Cmp(best) < 0 {
			best = new(big.Rat).Set(v)
		}
	}
	if inf >= 0 {
		nc, ninf, nr := b.advance(cache, inf, r)
		take(b.compVal(n, nc, ninf, nr, c-1, d))
	} else {
		take(b.compVal(n, cache, -1, 0, c-1, d)) // idle
		for e := 0; e < b.expertCnt; e++ {
			bit := uint8(1 << uint(e))
			if cache&bit != 0 || b.sub[n]&bit == 0 {
				continue
			}
			nc2 := b.evict(n, cache, e)
			if nc2 == nil {
				continue
			}
			nnc, ninf, nr := b.advance(*nc2, e, b.load[e])
			take(b.compVal(n, nnc, ninf, nr, c-1, d))
		}
	}
	if best == nil {
		panic("brute: infeasible compute")
	}
	b.compMemo[ckey] = best
	return best
}

func (b *bruteForce) advance(cache uint8, inf, r int) (uint8, int, int) {
	nr := r - 1
	if nr == 0 {
		return cache | (1 << uint(inf)), -1, 0
	}
	return cache, inf, nr
}

// evict returns the cache after freeing a slot for target, or nil if pinned.
func (b *bruteForce) evict(n int, cache uint8, target int) *uint8 {
	if b.pop(cache) < b.slots {
		c := cache
		return &c
	}
	bit := uint8(1 << uint(target))
	if cache&bit != 0 {
		c := cache
		return &c
	}
	for e := 0; e < b.expertCnt; e++ {
		if cache&(1<<uint(e)) != 0 && b.req[n]&(1<<uint(e)) == 0 {
			nc := cache &^ (1 << uint(e))
			return &nc
		}
	}
	return nil
}

// TestBruteForceCrossCheck builds many small random valid trees and asserts the
// iterative planner's expectation equals the independent DFS enumeration.
func TestBruteForceCrossCheck(t *testing.T) {
	rng := rand.New(rand.NewSource(20261204))
	for iter := 0; iter < 60; iter++ {
		expertCnt := 1 + rng.Intn(4) // 1..4 experts keeps brute force small
		experts := make([]ExpertSpec, expertCnt)
		for i := range experts {
			experts[i] = ExpertSpec{ID: string(rune('A' + i)), LoadBeats: 1 + rng.Intn(4)}
		}
		// Two-level tree: root with 1..3 leaf children.
		childCnt := 1 + rng.Intn(3)
		nodes := make([]NodeSpec, 0, childCnt+1)
		rootReq := rng.Intn(expertCnt + 1)
		nodes = append(nodes, NodeSpec{
			ID:           "root",
			ExpertIDs:    pickExperts(rng, experts, rootReq),
			ComputeBeats: rng.Intn(5),
		})
		// Partition probability into childCnt rational pieces summing to 1.
		weights := make([]int, childCnt)
		tot := 0
		for i := range weights {
			weights[i] = 1 + rng.Intn(3)
			tot += weights[i]
		}
		for i := 0; i < childCnt; i++ {
			cid := "leaf" + string(rune('0'+i))
			reqCnt := rng.Intn(expertCnt + 1)
			nodes = append(nodes, NodeSpec{
				ID:           cid,
				ExpertIDs:    pickExperts(rng, experts, reqCnt),
				ComputeBeats: rng.Intn(3),
			})
			nodes[0].Children = append(nodes[0].Children, ChildSpec{
				NodeID: cid, ProbNum: int64(weights[i]), ProbDen: int64(tot),
			})
		}
		maxReq := 1
		for _, n := range nodes {
			if len(n.ExpertIDs) > maxReq {
				maxReq = len(n.ExpertIDs)
			}
		}
		slots := maxReq + rng.Intn(expertCnt-maxReq+1)
		tree := &Tree{
			Experts:    experts,
			Nodes:      nodes,
			RootID:     "root",
			CacheSlots: slots,
		}
		p, err := Solve(tree)
		if err != nil {
			t.Fatalf("iter %d: unexpected solve error: %v", iter, err)
		}
		bf := newBruteForce(tree)
		var rootCache uint8
		want := bf.wait(0, rootCache, -1, 0, 0)
		got := p.ExpectedWaiting()
		if got.Cmp(want) != 0 {
			t.Fatalf("iter %d tree=%+v\nplanner=%s brute=%s", iter, tree, got.RatString(), want.RatString())
		}
	}
}

func pickExperts(rng *rand.Rand, experts []ExpertSpec, k int) []string {
	perm := rng.Perm(len(experts))
	out := make([]string, k)
	for i := 0; i < k; i++ {
		out[i] = experts[perm[i]].ID
	}
	sort.Strings(out)
	return out
}

// TestReplayMatchesBruteForceOnPaths verifies per-path replay waits are
// consistent: the probability-weighted replay waits equal both the planner and
// the brute-force optimum on a fixed hand-built branching instance.
func TestReplayMatchesBruteForceOnPaths(t *testing.T) {
	tree := &Tree{
		Experts: []ExpertSpec{
			{ID: "A", LoadBeats: 3},
			{ID: "B", LoadBeats: 4},
			{ID: "C", LoadBeats: 2},
		},
		Nodes: []NodeSpec{
			{ID: "root", ExpertIDs: []string{"A"}, ComputeBeats: 3, Children: []ChildSpec{
				{NodeID: "b", ProbNum: 3, ProbDen: 5},
				{NodeID: "c", ProbNum: 2, ProbDen: 5},
			}},
			{ID: "b", ExpertIDs: []string{"B"}, ComputeBeats: 1},
			{ID: "c", ExpertIDs: []string{"C"}, ComputeBeats: 1},
		},
		RootID: "root", CacheSlots: 2,
	}
	p, err := Solve(tree)
	if err != nil {
		t.Fatal(err)
	}
	bf := newBruteForce(tree)
	assertRat(t, "brute cross-check", p.ExpectedWaiting(), bf.wait(0, 0, -1, 0, 0))

	type path struct {
		ids  []string
		prob *big.Rat
	}
	paths := []path{
		{[]string{"root", "b"}, big.NewRat(3, 5)},
		{[]string{"root", "c"}, big.NewRat(2, 5)},
	}
	weighted := new(big.Rat)
	for _, pp := range paths {
		tr, err := p.Replay(pp.ids)
		if err != nil {
			t.Fatal(err)
		}
		assertTraceInvariants(t, tr, 2, tree)
		weighted.Add(weighted, new(big.Rat).Mul(pp.prob, big.NewRat(int64(tr.TotalWaitingBeats), 1)))
	}
	assertRat(t, "weighted replays", weighted, p.ExpectedWaiting())
}
