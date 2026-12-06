package pruner

import "math"

// colSet is the allowed value set on one axis inside a box: NULL may be
// included and the integers form an inclusive interval [lo, hi].
type colSet struct {
	hasNull bool
	lo      int64
	hi      int64
}

func universe(d Domain) colSet {
	return colSet{hasNull: d.Nullable, lo: d.Lo, hi: d.Hi}
}

func universeAll(doms [3]Domain) box {
	return box{sets: [3]colSet{universe(doms[0]), universe(doms[1]), universe(doms[2])}}
}

func (c colSet) empty() bool { return c.lo > c.hi && !c.hasNull }

// intersect intersects two axis sets. NULL survives only when both sides
// allow it; the integer intervals overlap only when both carry integers,
// otherwise the result has no integer portion (a NULL-only or empty set
// must not leak its meaningless bounds into the intersection).
func (c colSet) intersect(o colSet) colSet {
	out := colSet{hasNull: c.hasNull && o.hasNull}
	if c.lo <= c.hi && o.lo <= o.hi {
		lo := c.lo
		if o.lo > lo {
			lo = o.lo
		}
		hi := c.hi
		if o.hi < hi {
			hi = o.hi
		}
		out.lo, out.hi = lo, hi
	} else {
		// At least one side has no integers; represent an empty interval.
		out.lo, out.hi = 1, 0
	}
	return out
}

func (c colSet) contains(v Value) bool {
	if v.Null {
		return c.hasNull
	}
	return v.Int >= c.lo && v.Int <= c.hi
}

// minValue returns the smallest value in the set, which always exists.
func (c colSet) minValue() Value {
	if c.hasNull {
		return Value{Null: true}
	}
	return Value{Int: c.lo}
}

// greaterValue returns the smallest set value strictly greater than v.
// ok is false when none exists. NULL sorts before every integer.
func (c colSet) greaterValue(v Value) (Value, bool) {
	if v.Null {
		if c.lo <= c.hi {
			return Value{Int: c.lo}, true
		}
		return Value{}, false
	}
	next := v.Int + 1
	if next == math.MaxInt64 { // int64 overflow guard; 32-bit domains never hit this
		return Value{}, false
	}
	if next < c.lo {
		next = c.lo
	}
	if next <= c.hi {
		return Value{Int: next}, true
	}
	return Value{}, false
}

// box is an axis-aligned Cartesian product of three column sets.
type box struct {
	sets [3]colSet
}

func (b box) empty() bool {
	return b.sets[0].empty() || b.sets[1].empty() || b.sets[2].empty()
}

func intersectBox(a, b box) box {
	return box{sets: [3]colSet{
		a.sets[0].intersect(b.sets[0]),
		a.sets[1].intersect(b.sets[1]),
		a.sets[2].intersect(b.sets[2]),
	}}
}

// region is a union of boxes covering exactly the keys on which a
// (sub-)predicate takes one particular tri-state outcome.
type region struct {
	boxes []box
}

func (r *region) add(b box) {
	if !b.empty() {
		r.boxes = append(r.boxes, b)
	}
}

// normalize removes duplicate boxes. Containment pruning is deliberately
// avoided: boxes may mix NULL markers and integer intervals on one axis in
// ways whose subset relation is subtle, and correctness never depends on
// shrinking the union.
func (r region) normalize() region {
	seen := make(map[box]bool, len(r.boxes))
	kept := make([]box, 0, len(r.boxes))
	for _, b := range r.boxes {
		if !seen[b] {
			seen[b] = true
			kept = append(kept, b)
		}
	}
	return region{boxes: kept}
}

func intersectRegions(a, b region) region {
	out := region{}
	for _, x := range a.boxes {
		for _, y := range b.boxes {
			out.add(intersectBox(x, y))
		}
	}
	return out.normalize()
}

func unionRegions(a, b region) region {
	out := region{boxes: make([]box, 0, len(a.boxes)+len(b.boxes))}
	out.boxes = append(out.boxes, a.boxes...)
	out.boxes = append(out.boxes, b.boxes...)
	return out.normalize()
}

// compareValue orders values with NULL first.
func compareValue(a, b Value) int {
	switch {
	case a.Null && b.Null:
		return 0
	case a.Null:
		return -1
	case b.Null:
		return 1
	case a.Int < b.Int:
		return -1
	case a.Int > b.Int:
		return 1
	default:
		return 0
	}
}

func compareKey(a, b Key) int {
	for i := 0; i < 3; i++ {
		if c := compareValue(a[i], b[i]); c != 0 {
			return c
		}
	}
	return 0
}

// outcome is one Kleene three-valued-logic result.
type outcome int

const (
	isFalse outcome = iota
	unknown
	isTrue
)

// triRegion holds the exact TRUE, FALSE and UNKNOWN regions of a predicate.
// The three unions are disjoint and together cover the whole key space.
// UNKNOWN is tracked explicitly so NOT preserves it and the Kleene AND/OR
// rules can distinguish UNKNOWN from a definite boolean.
type triRegion struct {
	t region
	f region
	u region
}

func notTri(x triRegion) triRegion {
	// NOT swaps TRUE and FALSE; UNKNOWN is unchanged.
	return triRegion{t: x.f, f: x.t, u: x.u}
}

// andTri combines two tri-regions under Kleene AND. From the nine truth
// combinations, with no FALSE present and not both TRUE:
//
//	T = a.T ∩ b.T
//	F = a.F ∪ b.F
//	U = (a.U ∩ b.T) ∪ (a.T ∩ b.U) ∪ (a.U ∩ b.U)
//	  = (a.U ∩ (b.T ∪ b.U)) ∪ (a.T ∩ b.U)
func andTri(a, b triRegion) triRegion {
	t := intersectRegions(a.t, b.t)
	f := unionRegions(a.f, b.f)
	bTU := unionRegions(b.t, b.u)
	u := unionRegions(intersectRegions(a.u, bTU), intersectRegions(a.t, b.u))
	return triRegion{t: t, f: f, u: u}
}

// orTri combines two tri-regions under Kleene OR. With no TRUE present and
// not both FALSE:
//
//	T = a.T ∪ b.T
//	F = a.F ∩ b.F
//	U = (a.U ∩ b.F) ∪ (a.F ∩ b.U) ∪ (a.U ∩ b.U)
//	  = (a.U ∩ (b.F ∪ b.U)) ∪ (a.F ∩ b.U)
func orTri(a, b triRegion) triRegion {
	t := unionRegions(a.t, b.t)
	f := intersectRegions(a.f, b.f)
	bFU := unionRegions(b.f, b.u)
	u := unionRegions(intersectRegions(a.u, bFU), intersectRegions(a.f, b.u))
	return triRegion{t: t, f: f, u: u}
}

// intsOnly builds an axis set carrying integers [lo, hi] and no NULL,
// clipped to the column domain.
func intsOnly(d Domain, lo, hi int64) colSet {
	if lo < d.Lo {
		lo = d.Lo
	}
	if hi > d.Hi {
		hi = d.Hi
	}
	return colSet{lo: lo, hi: hi}
}

// nonNullSet is the integer-only portion of a domain (NULL excluded).
func nonNullSet(d Domain) colSet {
	return colSet{lo: d.Lo, hi: d.Hi}
}

// nullOnly carries just the NULL marker of a nullable column; on a
// non-nullable column it is an empty set.
func nullOnly(d Domain) colSet {
	return colSet{hasNull: d.Nullable, lo: 1, hi: 0}
}

// singleColBox builds a universe box with one axis replaced by set.
func singleColBox(doms [3]Domain, col int, set colSet) box {
	b := universeAll(doms)
	b.sets[col] = set
	return b
}

// scalarRegion summarizes a scalar column-vs-literal comparison. A NULL
// column value is always UNKNOWN; the TRUE and FALSE regions partition the
// non-NULL integers, and UNKNOWN is exactly the NULL slice of the column.
func scalarRegion(doms [3]Domain, c *ScalarCmp) triRegion {
	d := doms[c.Col]
	tr, fr := region{}, region{}
	mk := func(set colSet) box { return singleColBox(doms, c.Col, set) }
	switch c.Op {
	case OpEQ:
		tr.add(mk(intsOnly(d, c.Rhs, c.Rhs)))
		fr.add(mk(intsOnly(d, d.Lo, c.Rhs-1)))
		fr.add(mk(intsOnly(d, c.Rhs+1, d.Hi)))
	case OpNE:
		tr.add(mk(intsOnly(d, d.Lo, c.Rhs-1)))
		tr.add(mk(intsOnly(d, c.Rhs+1, d.Hi)))
		fr.add(mk(intsOnly(d, c.Rhs, c.Rhs)))
	case OpLT:
		tr.add(mk(intsOnly(d, d.Lo, c.Rhs-1)))
		fr.add(mk(intsOnly(d, c.Rhs, d.Hi)))
	case OpLE:
		tr.add(mk(intsOnly(d, d.Lo, c.Rhs)))
		fr.add(mk(intsOnly(d, c.Rhs+1, d.Hi)))
	case OpGT:
		tr.add(mk(intsOnly(d, c.Rhs+1, d.Hi)))
		fr.add(mk(intsOnly(d, d.Lo, c.Rhs)))
	case OpGE:
		tr.add(mk(intsOnly(d, c.Rhs, d.Hi)))
		fr.add(mk(intsOnly(d, d.Lo, c.Rhs-1)))
	}
	ur := region{}
	if d.Nullable {
		ur.add(singleColBox(doms, c.Col, nullOnly(d)))
	}
	return triRegion{t: tr.normalize(), f: fr.normalize(), u: ur.normalize()}
}

// isNullRegion summarizes Col IS NULL / Col IS NOT NULL, which never yield
// UNKNOWN.
func isNullRegion(doms [3]Domain, n *IsNull) triRegion {
	nullBox := singleColBox(doms, n.Col, nullOnly(doms[n.Col]))
	notNullBox := singleColBox(doms, n.Col, nonNullSet(doms[n.Col]))
	if n.Negated {
		return triRegion{
			t: region{boxes: []box{notNullBox}}.normalize(),
			f: region{boxes: []box{nullBox}}.normalize(),
		}
	}
	return triRegion{
		t: region{boxes: []box{nullBox}}.normalize(),
		f: region{boxes: []box{notNullBox}}.normalize(),
	}
}

// decidingBoxes returns the box cover of keys whose row comparison is
// decided exactly at position k with the deciding axis taking an integer
// value in axisSet. The scan skips every position where either side is
// NULL, so at each earlier position i<k the key is either NULL (skipped,
// when the column allows it) or, when comparable, equal to the integer
// literal; a genuinely unequal comparable value would have decided earlier.
// The deciding axis itself must be non-NULL, and the suffix k+1..2 is free
// because a size already settled there is unaffected by later NULLs.
func decidingBoxes(doms [3]Domain, fixed [3]Value, k int, axisSet colSet) []box {
	// Enumerate the NULL/equal choice on each prefix position.
	prefixChoices := make([][]colSet, k)
	for i := 0; i < k; i++ {
		var choices []colSet
		if doms[i].Nullable {
			choices = append(choices, nullOnly(doms[i]))
		}
		if !fixed[i].Null {
			if eq := intsOnly(doms[i], fixed[i].Int, fixed[i].Int); !eq.empty() {
				choices = append(choices, eq)
			}
		} else {
			// Literal NULL: every non-NULL key value is simply skipped too.
			if nn := nonNullSet(doms[i]); !nn.empty() {
				choices = append(choices, nn)
			}
		}
		prefixChoices[i] = choices
	}
	var boxes []box
	var build func(i int, b box)
	build = func(i int, b box) {
		if i == k {
			b.sets[k] = axisSet
			for m := k + 1; m < 3; m++ {
				b.sets[m] = universe(doms[m])
			}
			if !b.empty() {
				boxes = append(boxes, b)
			}
			return
		}
		for _, choice := range prefixChoices[i] {
			nb := b
			nb.sets[i] = choice
			build(i+1, nb)
		}
	}
	build(0, universeAll(doms))
	return boxes
}

// eqAllBox builds the singleton box equal to an all-integer literal row.
// A literal outside its column domain clips to an empty interval, making
// the whole box empty so it contributes nothing.
func eqAllBox(doms [3]Domain, rhs [3]Value) box {
	b := universeAll(doms)
	for i := 0; i < 3; i++ {
		b.sets[i] = intsOnly(doms[i], rhs[i].Int, rhs[i].Int)
	}
	return b
}

// rowRegion summarizes a full-row comparison. A NULL at a position makes
// that position incomparable and the scan moves to the next column; the
// first position with two non-NULL unequal integers decides the result.
// Each deciding box fixes the comparable prefix, forces the deciding axis
// to a non-NULL integer, and splits only the strictly-less /
// strictly-greater halves there. An equal value never decides because the
// scan continues, so the fully-equal row is handled separately and is
// reachable only when the whole literal row is non-NULL. Everything that is
// neither TRUE nor FALSE is collected as the UNKNOWN region.
func rowRegion(doms [3]Domain, r *RowCmp) triRegion {
	tr, fr := region{}, region{}
	for k := 0; k < 3; k++ {
		if r.Rhs[k].Null {
			// A NULL literal position is incomparable and cannot decide.
			continue
		}
		d := doms[k]
		lessSet := intsOnly(d, d.Lo, r.Rhs[k].Int-1)
		greaterSet := intsOnly(d, r.Rhs[k].Int+1, d.Hi)
		lessBoxes := decidingBoxes(doms, r.Rhs, k, lessSet)
		greaterBoxes := decidingBoxes(doms, r.Rhs, k, greaterSet)
		addAll := func(dst *region, bs []box) {
			for _, b := range bs {
				dst.add(b)
			}
		}
		switch r.Op {
		case OpLT, OpLE:
			addAll(&tr, lessBoxes)
			addAll(&fr, greaterBoxes)
		case OpGT, OpGE:
			addAll(&tr, greaterBoxes)
			addAll(&fr, lessBoxes)
		case OpEQ:
			addAll(&fr, lessBoxes)
			addAll(&fr, greaterBoxes)
		case OpNE:
			addAll(&tr, lessBoxes)
			addAll(&tr, greaterBoxes)
		}
	}
	// Fully-equal, no-decision row. Reachable only with an all-integer
	// literal; any surviving NULL leaves the result UNKNOWN.
	allInteger := true
	for i := 0; i < 3; i++ {
		if r.Rhs[i].Null {
			allInteger = false
		}
	}
	if allInteger {
		allEq := eqAllBox(doms, r.Rhs)
		switch r.Op {
		case OpEQ, OpLE, OpGE:
			tr.add(allEq)
		case OpNE, OpLT, OpGT:
			fr.add(allEq)
		}
	}
	tr = tr.normalize()
	fr = fr.normalize()
	ur := rowUnknownBoxes(doms, r.Rhs)
	return triRegion{t: tr, f: fr, u: ur.normalize()}
}

// rowUnknownBoxes builds the exact UNKNOWN region of a row comparison: no
// position carries two comparable unequal integers (so no decision), and at
// least one position is NULL on either side (otherwise the fully-equal row
// would settle to a boolean). At a non-NULL literal the key must either be
// NULL (if the column allows it) or equal the literal; at a NULL literal
// every key value is incomparable. The "at least one NULL" requirement is
// enforced by anchoring one NULL position in turn, with the remaining axes
// free within their incomparable/equal choices.
func rowUnknownBoxes(doms [3]Domain, rhs [3]Value) region {
	out := region{}
	for anchor := 0; anchor < 3; anchor++ {
		// Anchor must be capable of carrying a NULL on at least one side.
		if rhs[anchor].Null {
			// Literal NULL: any key value is incomparable here, so anchor
			// with the full domain and build the rest freely.
		} else if !doms[anchor].Nullable {
			continue // cannot force a key NULL and literal is non-NULL
		}
		var build func(i int, b box)
		build = func(i int, b box) {
			if i == 3 {
				if !b.empty() {
					out.add(b)
				}
				return
			}
			choices := unknownAxisChoices(doms, rhs, i, anchor)
			for _, ch := range choices {
				nb := b
				nb.sets[i] = ch
				build(i+1, nb)
			}
		}
		build(0, universeAll(doms))
	}
	return out
}

// unknownAxisChoices returns the per-axis sets for an UNKNOWN-row box with
// the given anchored NULL position.
func unknownAxisChoices(doms [3]Domain, rhs [3]Value, i, anchor int) []colSet {
	d := doms[i]
	if i == anchor {
		if rhs[i].Null {
			// Incomparable regardless of the key value.
			return []colSet{universe(d)}
		}
		// Force a key NULL to guarantee a NULL is present.
		return []colSet{nullOnly(d)}
	}
	if rhs[i].Null {
		// Literal NULL: every key value stays incomparable.
		return []colSet{universe(d)}
	}
	var choices []colSet
	if d.Nullable {
		choices = append(choices, nullOnly(d))
	}
	if eq := intsOnly(d, rhs[i].Int, rhs[i].Int); !eq.empty() {
		choices = append(choices, eq)
	}
	return choices
}

func buildTri(p Predicate, doms [3]Domain) triRegion {
	switch e := p.(type) {
	case *And:
		acc := triRegion{t: region{boxes: []box{universeAll(doms)}}}
		for _, c := range e.Children {
			acc = andTri(acc, buildTri(c, doms))
		}
		return acc
	case *Or:
		acc := triRegion{f: region{boxes: []box{universeAll(doms)}}}
		for _, c := range e.Children {
			acc = orTri(acc, buildTri(c, doms))
		}
		return acc
	case *Not:
		return notTri(buildTri(e.Child, doms))
	case *ScalarCmp:
		return scalarRegion(doms, e)
	case *RowCmp:
		return rowRegion(doms, e)
	case *IsNull:
		return isNullRegion(doms, e)
	default:
		panic("pruner: unknown predicate node")
	}
}

// ceilKey returns the smallest key in b that is >= lo, and whether one
// exists. It is a lexicographic ceiling over three axes.
//
// It walks axes left to right. On axis i it first tries to keep lo[i]; if
// the box cannot hold lo[i] it advances to the smallest box value above
// lo[i] and fills the suffix with box minimums. If neither move is possible
// the axis is exhausted, so it backtracks to the nearest earlier axis that
// can be advanced past its current value, after which every later axis is
// reset to its box minimum (the advanced axis is strictly above lo, so the
// minimum suffix still keeps the whole key at or above lo).
func ceilKey(b box, lo Key) (Key, bool) {
	if b.empty() {
		return Key{}, false
	}
	var k Key
	i := 0
	for i < 3 {
		if b.sets[i].contains(lo[i]) {
			// Stay equal to the lower bound and continue right.
			k[i] = lo[i]
			i++
			continue
		}
		// Cannot equal lo[i]. Try a strictly larger value on this axis.
		if v, ok := b.sets[i].greaterValue(lo[i]); ok {
			k[i] = v
			for m := i + 1; m < 3; m++ {
				k[m] = b.sets[m].minValue()
			}
			return k, true
		}
		// Axis i is exhausted: carry left. Find the nearest earlier axis
		// whose current value can be advanced.
		j := i - 1
		for ; j >= 0; j-- {
			if nv, ok := b.sets[j].greaterValue(k[j]); ok {
				k[j] = nv
				for m := j + 1; m < 3; m++ {
					k[m] = b.sets[m].minValue()
				}
				return k, true
			}
		}
		return Key{}, false
	}
	return k, true
}

// witnessInPartition returns the smallest key in b intersecting the
// half-open partition [part.Lo, part.Hi).
func witnessInPartition(b box, part Partition) (Key, bool) {
	k, ok := ceilKey(b, part.Lo)
	if !ok {
		return Key{}, false
	}
	if compareKey(k, part.Hi) >= 0 {
		return Key{}, false
	}
	return k, true
}

// Prune keeps exactly the partitions that contain at least one key making
// pred TRUE, and pairs each retained partition with the lexicographically
// smallest such key. The input order of partitions is preserved. Domains
// and predicates are read-only inputs.
func Prune(partitions []Partition, doms [3]Domain, pred Predicate) []Witness {
	tr := buildTri(pred, doms).t
	out := make([]Witness, 0, len(partitions))
	for _, part := range partitions {
		var best Key
		found := false
		for _, b := range tr.boxes {
			k, ok := witnessInPartition(b, part)
			if !ok {
				continue
			}
			if !found || compareKey(k, best) < 0 {
				best, found = k, true
			}
		}
		if found {
			out = append(out, Witness{Partition: part, Key: best})
		}
	}
	return out
}
