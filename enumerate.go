package delegation

import (
	"fmt"
)

// skNode is a partially instantiated pattern tree: concrete type chosen, value
// represented as a constant / shared variable / independent-any slot / none.
type skNode struct {
	typ      string
	kind     ValueKind
	constVal string
	varName  string
	domain   []string // legal values for Var and Any slots of the chosen type
	children []*skNode
}

// choiceGroup is one finite assignment dimension when expanding skeletons:
// either a shared pattern variable (all occurrences must agree) or one
// independent ValueAny leaf.
type choiceGroup struct {
	key     string // variable name, or a unique id for an any-slot
	values  []string
	any     *skNode // non-nil for an Any slot
	varName string  // non-empty for a shared variable
}

// enumerateAppTrees returns every distinct schema-valid concrete tree in the
// union of the application patterns' languages. The cap bounds the number of
// distinct emitted trees; exceeding it returns ErrEnumerationLimit.
//
// Completeness argument: every generated tree is a schema-valid instantiation
// of an app pattern (so it is signable); conversely any schema-valid tree
// matching an app pattern induces a type choice, an optional-presence choice
// and a variable assignment that the generator enumerates.
func enumerateAppTrees(sch *Schema, apps []*Pattern, maxDistinct int) ([]*Node, error) {
	seen := make(map[string]struct{})
	var trees []*Node
	for _, p := range apps {
		if p == nil || p.Root == nil {
			continue
		}
		sks := genSkeletons(p.Root, sch, sch.MaxDepth, "")
		if err := collectSkeletons(sks, sch, seen, &trees, maxDistinct); err != nil {
			return nil, err
		}
	}
	return trees, nil
}

func collectSkeletons(sks []*skNode, sch *Schema, seen map[string]struct{}, trees *[]*Node, maxDistinct int) error {
	for _, sk := range sks {
		groups, err := buildChoiceGroups(sk)
		if err != nil {
			return err
		}
		assign := make(map[string]string, len(groups))
		anys := make(map[*skNode]string)
		if err := cartesian(groups, 0, assign, anys, func() error {
			tree := materialize(sk, assign, anys)
			if err := sch.ValidateTree(tree); err != nil {
				// Defensive: generator should only produce schema-valid trees,
				// but filter anything inconsistent rather than trust the builder.
				return nil
			}
			key := CanonicalKey(tree)
			if _, ok := seen[key]; ok {
				return nil
			}
			seen[key] = struct{}{}
			*trees = append(*trees, tree)
			if maxDistinct > 0 && len(*trees) > maxDistinct {
				return ErrEnumerationLimit
			}
			return nil
		}); err != nil {
			return err
		}
	}
	return nil
}

// buildChoiceGroups collects shared-variable domains as intersections across
// all occurrence types and one independent group per Any leaf.
func buildChoiceGroups(root *skNode) ([]choiceGroup, error) {
	var varDomains = make(map[string][]string)
	var varOrder []string
	var anySlots []*skNode

	var walk func(*skNode)
	walk = func(s *skNode) {
		if s == nil {
			return
		}
		switch s.kind {
		case ValueVar:
			if d, ok := varDomains[s.varName]; ok {
				varDomains[s.varName] = intersectStrings(d, s.domain)
			} else {
				varDomains[s.varName] = append([]string(nil), s.domain...)
				varOrder = append(varOrder, s.varName)
			}
		case ValueAny:
			anySlots = append(anySlots, s)
		}
		for _, c := range s.children {
			walk(c)
		}
	}
	walk(root)

	groups := make([]choiceGroup, 0, len(varOrder)+len(anySlots))
	for _, name := range varOrder {
		dom := varDomains[name]
		if len(dom) == 0 {
			// No common enum value across the variable's occurrence types:
			// this skeleton has no valid assignment.
			return nil, nil
		}
		groups = append(groups, choiceGroup{key: "var:" + name, varName: name, values: dom})
	}
	for i, s := range anySlots {
		groups = append(groups, choiceGroup{
			key:    fmt.Sprintf("any:%d", i),
			any:    s,
			values: append([]string(nil), s.domain...),
		})
	}
	return groups, nil
}

// cartesian enumerates all assignments of the finite choice groups.
func cartesian(groups []choiceGroup, idx int, assign map[string]string, anys map[*skNode]string, emit func() error) error {
	if idx == len(groups) {
		return emit()
	}
	g := groups[idx]
	if len(g.values) == 0 {
		return nil
	}
	for _, v := range g.values {
		if g.varName != "" {
			assign[g.varName] = v
		} else if g.any != nil {
			anys[g.any] = v
		}
		if err := cartesian(groups, idx+1, assign, anys, emit); err != nil {
			return err
		}
	}
	if g.varName != "" {
		delete(assign, g.varName)
	} else if g.any != nil {
		delete(anys, g.any)
	}
	return nil
}

func materialize(s *skNode, vars map[string]string, anys map[*skNode]string) *Node {
	n := &Node{Type: s.typ}
	switch s.kind {
	case ValueNone:
		n.Value = ""
	case ValueConst:
		n.Value = s.constVal
	case ValueVar:
		n.Value = vars[s.varName]
	case ValueAny:
		n.Value = anys[s]
	}
	for _, c := range s.children {
		n.Children = append(n.Children, materialize(c, vars, anys))
	}
	return n
}

// genSkeletons enumerates all structural/type/value-descriptor skeletons for a
// pattern node at a position whose parent concrete type is parentType ("" for
// the root). budget is the maximum number of nodes allowed on the path from
// this node downward, including this node (>=1).
func genSkeletons(pn *PNode, sch *Schema, budget int, parentType string) []*skNode {
	if pn == nil || budget < 1 {
		return nil
	}
	types := positionTypes(pn, sch, parentType)
	var out []*skNode
	for _, t := range types {
		desc, ok := valueDescriptor(pn.Value, sch, t)
		if !ok {
			continue
		}
		childCombos := genChildCombinations(pn.Children, sch, budget-1, t)
		for _, kids := range childCombos {
			out = append(out, &skNode{
				typ:      t,
				kind:     desc.kind,
				constVal: desc.constVal,
				varName:  desc.varName,
				domain:   desc.domain,
				children: kids,
			})
		}
	}
	return out
}

// positionTypes resolves the concrete type choices allowed at this pattern
// position by the schema's root list or child table.
func positionTypes(pn *PNode, sch *Schema, parentType string) []string {
	var allowed []string
	if parentType == "" {
		allowed = sch.RootTypes
	} else {
		allowed = sch.AllowedChildren[parentType]
	}
	if IsWildcardType(pn.Type) {
		return dedupeStrings(allowed)
	}
	for _, t := range allowed {
		if t == pn.Type {
			return []string{pn.Type}
		}
	}
	return nil
}

type valueDesc struct {
	kind     ValueKind
	constVal string
	varName  string
	domain   []string
}

// valueDescriptor resolves the value dimension for a chosen concrete type.
// It returns ok=false when this type cannot satisfy the pattern's value spec
// (e.g. a variable on a type without an enum domain).
func valueDescriptor(vm ValueMatch, sch *Schema, t string) (valueDesc, bool) {
	switch vm.Kind {
	case ValueNone:
		return valueDesc{kind: ValueNone}, true
	case ValueConst:
		domain, isTerminal := sch.TerminalValues[t]
		if !isTerminal || !containsString(domain, vm.Const) {
			return valueDesc{}, false
		}
		return valueDesc{kind: ValueConst, constVal: vm.Const}, true
	case ValueVar:
		domain, isTerminal := sch.TerminalValues[t]
		if !isTerminal || len(domain) == 0 {
			return valueDesc{}, false
		}
		return valueDesc{kind: ValueVar, varName: vm.Var, domain: append([]string(nil), domain...)}, true
	case ValueAny:
		domain, isTerminal := sch.TerminalValues[t]
		if !isTerminal || len(domain) == 0 {
			return valueDesc{}, false
		}
		return valueDesc{kind: ValueAny, domain: append([]string(nil), domain...)}, true
	default:
		return valueDesc{}, false
	}
}

// genChildCombinations produces every ordered list of present child skeleton
// roots for the slots. Optional slots contribute either no child or one
// instantiated subtree; required slots must contribute one.
func genChildCombinations(slots []PSlot, sch *Schema, childBudget int, parentType string) [][]*skNode {
	// optionsPerSlot[i] holds possible single-child roots; nil means "absent"
	// and is only present for optional slots.
	var optionsPerSlot [][]*skNode
	for _, slot := range slots {
		var opts []*skNode
		if slot.Optional {
			opts = append(opts, nil)
		}
		opts = append(opts, genSkeletons(slot.Node, sch, childBudget, parentType)...)
		if !slot.Optional && len(opts) == 0 {
			return nil
		}
		optionsPerSlot = append(optionsPerSlot, opts)
	}

	var out [][]*skNode
	var rec func(i int, cur []*skNode)
	rec = func(i int, cur []*skNode) {
		if i == len(optionsPerSlot) {
			combo := make([]*skNode, len(cur))
			copy(combo, cur)
			out = append(out, combo)
			return
		}
		for _, opt := range optionsPerSlot[i] {
			if opt != nil {
				cur = append(cur, opt)
			}
			rec(i+1, cur)
			if opt != nil {
				cur = cur[:len(cur)-1]
			}
		}
	}
	rec(0, nil)
	return out
}
