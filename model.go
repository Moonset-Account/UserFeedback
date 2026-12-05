// Package quotaiso implements a storage quota isolation module for a shared
// experimental device.
//
// The device is modeled as a set of physical units (flash-style cells). Each
// logical page is mapped at all times to exactly one physical unit. Every
// write that targets a physical unit consumes one unit of that unit's
// remaining erase/write life; a logical-page update and a remap (migration)
// may be merged into the same write, in which case the shared target unit is
// consumed only once in a round.
//
// The module computes, for several possible initial remaining-life vectors
// (device states), the number of full update rounds that can be guaranteed
// against the worst legal sequence of tenant requests, and then signs every
// state the same public quota (the minimum of the per-state guarantees) so
// the public number cannot reveal which confidential job previously used the
// device.
package quotaiso

import (
	"fmt"
	"sort"
)

// State is one possible remaining-erase/write state of the same device.
//
//   - Life[p] is the remaining write life (remaining erase count budget) of
//     physical unit p. A write targeting p in a round decrements it by one.
//   - Map[l] is the physical unit currently hosting logical page l.
//   - Allowed[l] is the set of physical units logical page l is permitted to
//     be mapped to; its current unit must always be a member.
//   - MaxMigration bounds, per round, the number of logical pages that change
//     unit without themselves being updated ("pure migrations").
//
// The physical units are the integer indices 0..len(Life)-1.
type State struct {
	Life         []int
	Map          []int
	Allowed      [][]int
	MaxMigration int
}

// Plan is a feasible per-round write and migration schedule.
type Plan struct {
	// UpdateTarget maps every requested (updated) logical page to the
	// physical unit written for it. An updated page may either stay on its
	// current unit or be remapped, and the remap is merged into the update
	// write (so it never counts against the migration budget).
	UpdateTarget map[int]int

	// MigrationTarget maps every non-updated logical page that is moved in
	// this round to its new physical unit. Its length is the number of pure
	// migrations and must not exceed MaxMigration.
	MigrationTarget map[int]int

	// Written is the sorted set of physical units that receive a write this
	// round. Each such unit loses exactly one life, regardless of how many
	// logical operations target it.
	Written []int
}

// NewState validates, normalizes (deduplicates and sorts allow-lists) and
// copies a candidate state. It is the only supported way to construct a
// State so that all other functions can assume a consistent invariant.
func NewState(life, currentMap []int, allowed [][]int, maxMigration int) (*State, error) {
	m := len(life)
	if m <= 0 {
		return nil, fmt.Errorf("at least one physical unit is required")
	}
	n := len(currentMap)
	if n == 0 {
		return nil, fmt.Errorf("at least one logical page is required")
	}
	if len(allowed) != n {
		return nil, fmt.Errorf("allowed must have one entry per logical page: got %d, want %d", len(allowed), n)
	}
	if maxMigration < 0 {
		return nil, fmt.Errorf("maxMigration must be non-negative")
	}
	for p, l := range life {
		if l < 0 {
			return nil, fmt.Errorf("life of physical unit %d is negative: %d", p, l)
		}
	}

	s := &State{
		Life:         append([]int(nil), life...),
		Map:          append([]int(nil), currentMap...),
		Allowed:      make([][]int, n),
		MaxMigration: maxMigration,
	}

	// Mapping must be an injective assignment of pages onto units.
	occupied := make(map[int]int) // unit -> logical page already there
	for l, p := range s.Map {
		if p < 0 || p >= m {
			return nil, fmt.Errorf("logical page %d maps to unit %d outside [0,%d)", l, p, m)
		}
		if other, ok := occupied[p]; ok {
			return nil, fmt.Errorf("unit %d is mapped by both logical pages %d and %d", p, other, l)
		}
		occupied[p] = l
	}

	for l := 0; l < n; l++ {
		if len(allowed[l]) == 0 {
			return nil, fmt.Errorf("logical page %d has an empty allowed set", l)
		}
		set := make(map[int]struct{}, len(allowed[l]))
		for _, p := range allowed[l] {
			if p < 0 || p >= m {
				return nil, fmt.Errorf("logical page %d allows unit %d outside [0,%d)", l, p, m)
			}
			set[p] = struct{}{}
		}
		if _, ok := set[s.Map[l]]; !ok {
			return nil, fmt.Errorf("current unit %d of logical page %d is not in its allowed set", s.Map[l], l)
		}
		list := make([]int, 0, len(set))
		for p := range set {
			list = append(list, p)
		}
		sort.Ints(list)
		s.Allowed[l] = list
	}
	return s, nil
}

// clone returns an independent deep copy of the state.
func (s *State) clone() *State {
	c := &State{
		Life:         append([]int(nil), s.Life...),
		Map:          append([]int(nil), s.Map...),
		Allowed:      make([][]int, len(s.Allowed)),
		MaxMigration: s.MaxMigration,
	}
	for l := range s.Allowed {
		c.Allowed[l] = append([]int(nil), s.Allowed[l]...)
	}
	return c
}

// sameShape reports whether o describes the same device geometry (number of
// units/pages, allow-lists and migration bound). Several possible states of
// one device must share a shape; only the life vector and current mapping may
// differ.
func (s *State) sameShape(o *State) bool {
	if len(s.Life) != len(o.Life) || len(s.Map) != len(o.Map) ||
		len(s.Allowed) != len(o.Allowed) || s.MaxMigration != o.MaxMigration {
		return false
	}
	for l := range s.Allowed {
		if len(s.Allowed[l]) != len(o.Allowed[l]) {
			return false
		}
		for i := range s.Allowed[l] {
			if s.Allowed[l][i] != o.Allowed[l][i] {
				return false
			}
		}
	}
	return true
}

// EnumeratePlans returns every feasible plan for one round that services
// request. request is the set of logical pages that must be updated this
// round; it must be non-empty.
//
// Rules enforced:
//   - every requested page is written (it may stay on its unit or remap, and
//     an update-time remap is merged and never spends migration budget);
//   - a non-requested page may stay put, or migrate to another allowed unit,
//     and the number of such pure migrations is <= MaxMigration;
//   - the resulting mapping stays injective (one page per unit);
//   - every written unit currently has positive remaining life;
//   - a unit written for several operations in the round is consumed once.
//
// Plans are returned in a deterministic order; the quota manager uses the
// first one.
func (s *State) EnumeratePlans(request map[int]bool) ([]Plan, error) {
	n := len(s.Map)
	m := len(s.Life)
	if len(request) == 0 {
		return nil, fmt.Errorf("request must update at least one logical page")
	}
	updated := make([]bool, n)
	for l := range request {
		if l < 0 || l >= n {
			return nil, fmt.Errorf("request references logical page %d outside [0,%d)", l, n)
		}
		updated[l] = true
	}

	// Deterministic page order. Non-updated pages that may migrate are
	// processed first so they can vacate a unit that an updated page then
	// targets in the same round (migration/update merging). Updated pages,
	// whose writes are mandatory, follow; each group is in index order.
	pageOrder := make([]int, 0, n)
	for l := 0; l < n; l++ {
		if !updated[l] {
			pageOrder = append(pageOrder, l)
		}
	}
	for l := 0; l < n; l++ {
		if updated[l] {
			pageOrder = append(pageOrder, l)
		}
	}

	// homeOwner[p] is the logical page currently sitting on unit p, or -1.
	homeOwner := make([]int, m)
	for p := range homeOwner {
		homeOwner[p] = -1
	}
	for l, p := range s.Map {
		homeOwner[p] = l
	}

	var plans []Plan
	assign := make([]int, n) // chosen target unit per logical page
	used := make([]bool, m)  // units already claimed by an earlier assigned page
	migrations := 0

	var dfs func(i int)
	dfs = func(i int) {
		if i == n {
			written := make(map[int]struct{})
			for _, l := range pageOrder {
				p := assign[l]
				if updated[l] || p != s.Map[l] {
					written[p] = struct{}{}
				}
			}
			writtenList := make([]int, 0, len(written))
			for p := range written {
				writtenList = append(writtenList, p)
			}
			sort.Ints(writtenList)

			plan := Plan{
				UpdateTarget:    map[int]int{},
				MigrationTarget: map[int]int{},
				Written:         writtenList,
			}
			for _, l := range pageOrder {
				switch {
				case updated[l]:
					plan.UpdateTarget[l] = assign[l]
				case assign[l] != s.Map[l]:
					plan.MigrationTarget[l] = assign[l]
				}
			}
			plans = append(plans, plan)
			return
		}

		l := pageOrder[i]
		home := s.Map[l]
		for _, p := range s.Allowed[l] {
			if used[p] {
				continue // claimed by an earlier assigned page
			}
			// Unit p still hosts another page that has not chosen a target
			// yet; it remains occupied until that page moves away. A unit
			// whose home owner is the current page itself is the page's own
			// home and remains selectable (e.g. an in-place update).
			if owner := homeOwner[p]; owner != -1 && owner != l {
				alreadyAssigned := false
				for j := 0; j < i; j++ {
					if pageOrder[j] == owner {
						alreadyAssigned = true
						break
					}
				}
				if !alreadyAssigned {
					continue
				}
			}

			isMigration := !updated[l] && p != home
			if isMigration && migrations >= s.MaxMigration {
				continue
			}
			// A target that receives a write must have positive life left.
			if (updated[l] || p != home) && s.Life[p] <= 0 {
				continue
			}

			assign[l] = p
			used[p] = true
			if isMigration {
				migrations++
			}
			dfs(i + 1)
			if isMigration {
				migrations--
			}
			used[p] = false
		}
	}

	dfs(0)
	return plans, nil
}

// applyPlan produces the state after executing plan. It assumes plan is
// feasible for s (the result of EnumeratePlans).
func (s *State) applyPlan(plan Plan) *State {
	next := s.clone()
	for _, p := range plan.Written {
		next.Life[p]--
	}
	for l, p := range plan.UpdateTarget {
		next.Map[l] = p
	}
	for l, p := range plan.MigrationTarget {
		next.Map[l] = p
	}
	return next
}

// clone returns an independent deep copy of a plan so callers that receive a
// plan cannot mutate the manager's stored record.
func (p Plan) clone() Plan {
	c := Plan{
		UpdateTarget:    make(map[int]int, len(p.UpdateTarget)),
		MigrationTarget: make(map[int]int, len(p.MigrationTarget)),
		Written:         append([]int(nil), p.Written...),
	}
	for k, v := range p.UpdateTarget {
		c.UpdateTarget[k] = v
	}
	for k, v := range p.MigrationTarget {
		c.MigrationTarget[k] = v
	}
	return c
}
