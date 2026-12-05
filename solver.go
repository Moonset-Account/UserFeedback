package quotaiso

import (
	"fmt"
	"sort"
	"strings"
)

// RequestKind selects the family of legal tenant requests used when
// computing the worst-case guarantee and when replaying a tenant.
type RequestKind int

const (
	// AllRequests treats every non-empty subset of logical pages as a legal
	// request. This is the strict (most adversarial) interpretation and the
	// default.
	AllRequests RequestKind = iota

	// SingletonRequests treats only single-page requests ({l}) as legal; it
	// models a tenant that freely chooses exactly which one page to update
	// each round (the small-device "free choice" replay).
	SingletonRequests
)

// game holds the device-wide constants shared by every state reachable from
// one initial state, and the memoization table for the minimax value.
type game struct {
	m, n        int
	allowed     [][]int
	maxMigrate  int
	kind        RequestKind
	memo        map[string]int
	allRequests [][]map[int]bool // every legal request, built once
}

func newGame(s *State, kind RequestKind) *game {
	return &game{
		m:           len(s.Life),
		n:           len(s.Map),
		allowed:     s.Allowed,
		maxMigrate:  s.MaxMigration,
		kind:        kind,
		memo:        map[string]int{},
		allRequests: legalRequests(len(s.Map), kind),
	}
}

// legalRequests enumerates every legal request for n logical pages.
func legalRequests(n int, kind RequestKind) [][]map[int]bool {
	var out [][]map[int]bool
	if kind == SingletonRequests {
		for l := 0; l < n; l++ {
			out = append(out, []map[int]bool{{l: true}})
		}
		return out
	}
	// All non-empty subsets, in increasing bit-mask order for determinism.
	for mask := 1; mask < (1 << n); mask++ {
		req := map[int]bool{}
		for l := 0; l < n; l++ {
			if mask&(1<<l) != 0 {
				req[l] = true
			}
		}
		out = append(out, []map[int]bool{req})
	}
	return out
}

// stateKey is the memoization key: life vector plus current mapping fully
// determine a node because the device geometry and migration bound are fixed
// for the whole game.
func stateKey(s *State) string {
	var b strings.Builder
	for _, l := range s.Life {
		b.WriteString(fmt.Sprintf("%d,", l))
	}
	b.WriteByte('|')
	for _, p := range s.Map {
		b.WriteString(fmt.Sprintf("%d,", p))
	}
	return b.String()
}

// value returns the number of rounds that can be guaranteed from state s:
//
//	value(s) = min over legal requests r of ( 0 if no plan exists for r
//	                                         else 1 + max over plans of value(successor) )
//
// The tenant (adversary) chooses the request to minimize the count; the
// controller chooses a feasible plan to maximize it. Every transition
// consumes at least one unit of life, so the state graph is a DAG and plain
// memoized recursion terminates.
func (g *game) value(s *State) int {
	key := stateKey(s)
	if v, ok := g.memo[key]; ok {
		return v
	}
	best := -1
	for _, group := range g.allRequests {
		req := group[0]
		plans, err := s.EnumeratePlans(req)
		if err != nil || len(plans) == 0 {
			best = 0
			break
		}
		worstForRequest := 0
		for _, plan := range plans {
			next := s.applyPlan(plan)
			// Each plan yields a distinct successor: a plan's final mapping
			// uniquely identifies it, so no successor de-duplication is needed.
			if v := g.value(next); v > worstForRequest {
				worstForRequest = v
			}
		}
		guaranteed := 1 + worstForRequest
		if best == -1 || guaranteed < best {
			best = guaranteed
		}
	}
	g.memo[key] = best
	return best
}

// bestPlan returns the feasible plan for request whose successor state has the
// greatest worst-case guarantee. Choosing optimally (rather than greedily) is
// what lets a tenant be served for the full public quota under every legal
// request sequence. Ties are broken by EnumeratePlans' deterministic order.
func (g *game) bestPlan(s *State, req map[int]bool) (Plan, bool) {
	plans, err := s.EnumeratePlans(req)
	if err != nil || len(plans) == 0 {
		return Plan{}, false
	}
	bestIdx, bestVal := 0, -1
	for i, plan := range plans {
		next := s.applyPlan(plan)
		if v := g.value(next); v > bestVal {
			bestVal, bestIdx = v, i
		}
	}
	return plans[bestIdx], true
}

// GuaranteedRounds computes the worst-case guaranteed round count for a
// single initial state under the given request family.
func GuaranteedRounds(initial *State, kind RequestKind) (int, error) {
	if initial == nil {
		return 0, fmt.Errorf("initial state is nil")
	}
	g := newGame(initial, kind)
	return g.value(initial), nil
}

// Quota is the common, public guarantee signed for every possible device
// state. It deliberately does not expose which state is real.
type Quota struct {
	// PublicRounds is the same number returned to every state: the minimum
	// of the per-state worst-case guarantees.
	PublicRounds int

	// perState records each state's own guarantee for diagnostics/tests.
	perState []int
	kind     RequestKind
}

// IssueQuota computes one common public quota for a set of possible states of
// the same device. All states must share geometry, allow-lists and migration
// bound; only life vectors and mappings may differ.
func IssueQuota(states []*State, kind RequestKind) (*Quota, error) {
	if len(states) == 0 {
		return nil, fmt.Errorf("at least one state is required")
	}
	for i, s := range states {
		if s == nil {
			return nil, fmt.Errorf("state %d is nil", i)
		}
		if i > 0 && !states[0].sameShape(s) {
			return nil, fmt.Errorf("state %d does not share the device shape of state 0", i)
		}
	}
	q := &Quota{PublicRounds: -1, perState: make([]int, len(states)), kind: kind}
	for i, s := range states {
		// GuaranteedRounds cannot error here: nil states were rejected above.
		v, _ := GuaranteedRounds(s, kind)
		q.perState[i] = v
		if q.PublicRounds == -1 || v < q.PublicRounds {
			q.PublicRounds = v
		}
	}
	return q, nil
}

// PerStateGuarantees returns a copy of the individual per-state guarantees,
// mainly for diagnostics. The public value must be used for isolation.
func (q *Quota) PerStateGuarantees() []int {
	return append([]int(nil), q.perState...)
}

// RejectKind classifies a tenant-facing refusal so callers can assert the
// precise reason together with the round number.
type RejectKind int

const (
	// RejectInvalidRequest: malformed request (empty or unknown page).
	RejectInvalidRequest RejectKind = iota

	// RejectNoPlan: the request is legal but no feasible write/migration
	// plan exists in the current state.
	RejectNoPlan

	// RejectQuotaExhausted: the public round count has already been served.
	RejectQuotaExhausted
)

// RoundError locates any mid-stream refusal at a specific round. Rounds are
// 1-based; the round carried here is the round that could not be completed.
type RoundError struct {
	Round int
	Kind  RejectKind
	msg   string
}

func (e *RoundError) Error() string {
	return fmt.Sprintf("round %d: %s", e.Round, e.msg)
}

// Manager replays one tenant against one concrete device state while enforcing
// the common public quota. Each successful deduction returns the concrete
// write/migration plan for that round. All tenants stop uniformly once the
// public round count is reached, regardless of the underlying state.
type Manager struct {
	state   *State
	quota   *Quota
	game    *game // solver with the memoized guarantee table
	round   int   // number of rounds already completed
	plans   []Plan
	stopped bool
}

// NewManager binds a concrete state and the common quota. The state must
// match the shape used to issue the quota.
func NewManager(state *State, quota *Quota) (*Manager, error) {
	if state == nil {
		return nil, fmt.Errorf("state is nil")
	}
	if quota == nil {
		return nil, fmt.Errorf("quota is nil")
	}
	return &Manager{
		state: state.clone(),
		quota: quota,
		game:  newGame(state, quota.kind),
		round: 0,
	}, nil
}

// PublicRounds returns the uniform public quota enforced by this manager.
func (m *Manager) PublicRounds() int { return m.quota.PublicRounds }

// CompletedRounds reports how many full rounds have already been served.
func (m *Manager) CompletedRounds() int { return m.round }

// Plans returns independent deep copies of the plans produced for the rounds
// completed so far.
func (m *Manager) Plans() []Plan {
	out := make([]Plan, len(m.plans))
	for i, p := range m.plans {
		out[i] = p.clone()
	}
	return out
}

// Snapshot returns an independent copy of the current device state.
func (m *Manager) Snapshot() *State { return m.state.clone() }

// Deduct services one round. request lists the logical pages the tenant wants
// to update. On success the chosen plan is returned, the state is advanced and
// the round counter is incremented. Any failure is a *RoundError locating the
// offending round.
func (m *Manager) Deduct(request map[int]bool) (Plan, error) {
	round := m.round + 1

	// Uniform stop: once the public quota has been served, refuse with the
	// same behavior for every state.
	if m.round >= m.quota.PublicRounds {
		m.stopped = true
		return Plan{}, &RoundError{Round: round, Kind: RejectQuotaExhausted,
			msg: fmt.Sprintf("public quota of %d round(s) exhausted", m.quota.PublicRounds)}
	}

	if err := validateRequest(request, len(m.state.Map)); err != nil {
		return Plan{}, &RoundError{Round: round, Kind: RejectInvalidRequest, msg: err.Error()}
	}

	plan, ok := m.game.bestPlan(m.state, request)
	if !ok {
		// The request was already validated above, so a failure here means a
		// legal request that the current state cannot service.
		return Plan{}, &RoundError{Round: round, Kind: RejectNoPlan,
			msg: "no feasible write/migration plan for this request in the current state"}
	}
	m.state = m.state.applyPlan(plan)
	m.round++
	m.plans = append(m.plans, plan)
	return plan.clone(), nil
}

// Stopped reports whether the manager has refused because the public quota is
// exhausted.
func (m *Manager) Stopped() bool { return m.stopped }

func validateRequest(request map[int]bool, n int) error {
	if len(request) == 0 {
		return fmt.Errorf("request must update at least one logical page")
	}
	pages := make([]int, 0, len(request))
	for l, on := range request {
		if !on {
			return fmt.Errorf("request contains a page set to false")
		}
		if l < 0 || l >= n {
			return fmt.Errorf("request references logical page %d outside [0,%d)", l, n)
		}
		pages = append(pages, l)
	}
	sort.Ints(pages)
	return nil
}
