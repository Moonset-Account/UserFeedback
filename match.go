package delegation

// bindings is a rollback-able map of equality-variable bindings scoped to one
// top-level Pattern match. The trail records variable names on their first
// binding so speculative alignment branches can be undone.
type bindings struct {
	values map[string]string
	trail  []string
}

func newBindings() *bindings {
	return &bindings{values: make(map[string]string)}
}

func (b *bindings) snapshot() int { return len(b.trail) }

func (b *bindings) rollback(snap int) {
	for _, name := range b.trail[snap:] {
		delete(b.values, name)
	}
	b.trail = b.trail[:snap]
}

// bind unifies name with val. It returns false on a conflicting binding.
func (b *bindings) bind(name, val string) bool {
	if cur, ok := b.values[name]; ok {
		return cur == val
	}
	b.values[name] = val
	b.trail = append(b.trail, name)
	return true
}

// matchPNode matches a pattern node against a concrete node. On failure all
// bindings made while attempting this node are rolled back; on success the
// bindings remain for the caller's subsequent alignment steps.
func matchPNode(pn *PNode, n *Node, sch *Schema, b *bindings) bool {
	snap := b.snapshot()
	if matchPNodeTraced(pn, n, sch, b) {
		return true
	}
	b.rollback(snap)
	return false
}

func matchPNodeTraced(pn *PNode, n *Node, sch *Schema, b *bindings) bool {
	if pn == nil || n == nil {
		return false
	}
	if !typeMatches(pn.Type, n.Type) {
		return false
	}
	hasTerminal := n.Value != ""
	if !valueMatches(pn.Value, n.Value, hasTerminal, b) {
		return false
	}
	return matchSlots(pn.Children, n.Children, sch, b)
}

func typeMatches(patternType, gotType string) bool {
	return IsWildcardType(patternType) || patternType == gotType
}

func valueMatches(vm ValueMatch, got string, hasTerminal bool, b *bindings) bool {
	switch vm.Kind {
	case ValueAny:
		// For a schema-valid request a non-empty value is a legal enum value.
		return hasTerminal
	case ValueNone:
		return !hasTerminal && got == ""
	case ValueConst:
		return hasTerminal && got == vm.Const
	case ValueVar:
		return hasTerminal && b.bind(vm.Var, got)
	default:
		return false
	}
}

// matchSlots aligns ordered pattern slots to ordered request children.
//
// Semantics (exact cover):
//   - every request child must be aligned to exactly one slot, in order;
//   - every required slot must align to a request child;
//   - an optional slot may either align to one request child or be skipped;
//   - alignment is found by exhaustive backtracking over the choices.
//
// This is what makes patterns with optional subtrees and ambiguous alignment
// positions match correctly rather than relying on a greedy scan.
func matchSlots(slots []PSlot, kids []*Node, sch *Schema, b *bindings) bool {
	var search func(si, ci int) bool
	search = func(si, ci int) bool {
		// All request children consumed: every remaining slot must be optional
		// and simply absent.
		if ci == len(kids) {
			for ; si < len(slots); si++ {
				if !slots[si].Optional {
					return false
				}
			}
			return true
		}
		// Request children remain but no slots remain: exact cover fails.
		if si == len(slots) {
			return false
		}

		slot := slots[si]

		// Choice 1: align this slot with kids[ci].
		snap := b.snapshot()
		if matchPNode(slot.Node, kids[ci], sch, b) {
			if search(si+1, ci+1) {
				return true
			}
		}
		b.rollback(snap)

		// Choice 2: skip this slot, permitted only for optional subtrees.
		if slot.Optional && search(si+1, ci) {
			return true
		}
		return false
	}
	return search(0, 0)
}
