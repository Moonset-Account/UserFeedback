package pruner

import (
	"math"
	"math/rand"
	"testing"
)

// ---------- independent reference evaluator (three-valued logic) ----------

func refCmp(op Op, c int) bool {
	switch op {
	case OpEQ:
		return c == 0
	case OpNE:
		return c != 0
	case OpLT:
		return c < 0
	case OpLE:
		return c <= 0
	case OpGT:
		return c > 0
	default: // OpGE
		return c >= 0
	}
}

func refEval(p Predicate, k Key) outcome {
	switch e := p.(type) {
	case *And:
		anyUnknown := false
		for _, c := range e.Children {
			switch refEval(c, k) {
			case isFalse:
				return isFalse
			case unknown:
				anyUnknown = true
			}
		}
		if anyUnknown {
			return unknown
		}
		return isTrue
	case *Or:
		anyUnknown := false
		for _, c := range e.Children {
			switch refEval(c, k) {
			case isTrue:
				return isTrue
			case unknown:
				anyUnknown = true
			}
		}
		if anyUnknown {
			return unknown
		}
		return isFalse
	case *Not:
		switch refEval(e.Child, k) {
		case isTrue:
			return isFalse
		case isFalse:
			return isTrue
		default:
			return unknown
		}
	case *ScalarCmp:
		v := k[e.Col]
		if v.Null {
			return unknown
		}
		if refCmp(e.Op, intCompare(v.Int, e.Rhs)) {
			return isTrue
		}
		return isFalse
	case *IsNull:
		got := k[e.Col].Null
		want := !e.Negated // IS NULL wants NULL; IS NOT NULL wants non-NULL
		if got == want {
			return isTrue
		}
		return isFalse
	case *RowCmp:
		return refRowCmp(e, k)
	default:
		panic("unknown predicate")
	}
}

func intCompare(a, b int64) int {
	switch {
	case a < b:
		return -1
	case a > b:
		return 1
	default:
		return 0
	}
}

func refRowCmp(e *RowCmp, k Key) outcome {
	for i := 0; i < 3; i++ {
		if k[i].Null || e.Rhs[i].Null {
			continue // NULL equality never decides a position
		}
		if c := intCompare(k[i].Int, e.Rhs[i].Int); c != 0 {
			if refCmp(e.Op, c) {
				return isTrue
			}
			return isFalse
		}
	}
	// No position decided.
	for i := 0; i < 3; i++ {
		if k[i].Null || e.Rhs[i].Null {
			return unknown
		}
	}
	if e.Op == OpEQ || e.Op == OpLE || e.Op == OpGE {
		return isTrue
	}
	// OpNE and the strict ordering operators (<, >) on fully equal rows.
	return isFalse
}

// enumerateKeys lists every legal key of the domains in storage order
// (lexicographic, NULL first). The test domains are deliberately small.
func enumerateKeys(doms [3]Domain) []Key {
	colVals := func(d Domain) []Value {
		vs := make([]Value, 0)
		if d.Nullable {
			vs = append(vs, Value{Null: true})
		}
		for v := d.Lo; v <= d.Hi; v++ {
			vs = append(vs, Value{Int: v})
		}
		return vs
	}
	v0, v1, v2 := colVals(doms[0]), colVals(doms[1]), colVals(doms[2])
	var keys []Key
	for _, a := range v0 {
		for _, b := range v1 {
			for _, c := range v2 {
				keys = append(keys, Key{a, b, c})
			}
		}
	}
	return keys
}

func refPrune(parts []Partition, doms [3]Domain, p Predicate) map[int]Key {
	keys := enumerateKeys(doms)
	// Sentinel upper bound standing for "after every legal key", reused by
	// the random partition generator below.
	top := Key{{Int: math.MaxInt32}, {Int: math.MaxInt32}, {Int: math.MaxInt32}}
	want := map[int]Key{}
	for i, part := range parts {
		for _, k := range keys {
			belowHi := part.Hi == top || compareKey(k, part.Hi) < 0
			if compareKey(k, part.Lo) >= 0 && belowHi && refEval(p, k) == isTrue {
				want[i] = k // keys are emitted in storage order, so this is the minimum
				break
			}
		}
	}
	return want
}

// ---------- random property test against the brute-force reference ----------

func randomDomain(rng *rand.Rand, idx int) Domain {
	lo := int64(rng.Intn(4) - 1)
	hi := lo + int64(rng.Intn(3))
	return Domain{Lo: lo, Hi: hi, Nullable: rng.Intn(2) == 0 || idx == 2}
}

func randomValue(rng *rand.Rand, d Domain) Value {
	if d.Nullable && rng.Intn(4) == 0 {
		return Value{Null: true}
	}
	return Value{Int: d.Lo + rng.Int63n(d.Hi-d.Lo+1)}
}

func randomKey(rng *rand.Rand, doms [3]Domain) Key {
	return Key{randomValue(rng, doms[0]), randomValue(rng, doms[1]), randomValue(rng, doms[2])}
}

func randomPartitions(rng *rand.Rand, doms [3]Domain) []Partition {
	keys := enumerateKeys(doms)
	n := len(keys)
	top := Key{{Int: math.MaxInt32}, {Int: math.MaxInt32}, {Int: math.MaxInt32}}
	clamp := func(x int) int {
		if x < 0 {
			return 0
		}
		if x > n {
			return n
		}
		return x
	}
	boundAt := func(b int) Key {
		if b == n {
			return top
		}
		return keys[b]
	}
	var parts []Partition
	// boundary-aligned slices, including empty [k,k) and NULL-starting ones
	rawCuts := []int{0, 1, n / 3, n / 2, (2 * n) / 3, n - 1, n}
	cuts := make([]int, 0, len(rawCuts))
	for _, c := range rawCuts {
		c = clamp(c)
		if len(cuts) == 0 || cuts[len(cuts)-1] != c {
			cuts = append(cuts, c)
		}
	}
	for _, a := range cuts {
		for _, b := range cuts {
			if a < n && a <= b && rng.Intn(2) == 0 {
				parts = append(parts, Partition{Lo: keys[a], Hi: boundAt(b)})
			}
		}
	}
	// plus a few random slices
	for i := 0; i < 3; i++ {
		a := rng.Intn(n)
		b := a + rng.Intn(n-a+1)
		parts = append(parts, Partition{Lo: keys[a], Hi: boundAt(b)})
	}
	return parts
}

var allOps = []Op{OpEQ, OpNE, OpLT, OpLE, OpGT, OpGE}

func dedupPartitions(parts []Partition) []Partition {
	seen := map[Partition]bool{}
	out := make([]Partition, 0, len(parts))
	for _, p := range parts {
		if !seen[p] {
			seen[p] = true
			out = append(out, p)
		}
	}
	return out
}

func randomPredicate(rng *rand.Rand, doms [3]Domain, depth int) Predicate {
	if depth <= 0 || rng.Intn(3) == 0 {
		switch rng.Intn(3) {
		case 0:
			col := rng.Intn(3)
			d := doms[col]
			return &ScalarCmp{Col: col, Op: allOps[rng.Intn(6)],
				Rhs: d.Lo + rng.Int63n(d.Hi-d.Lo+2) - 1} // literals may sit outside the domain
		case 1:
			var rhs [3]Value
			for i := range rhs {
				if rng.Intn(3) == 0 && doms[i].Nullable {
					rhs[i] = Value{Null: true}
				} else {
					d := doms[i]
					rhs[i] = Value{Int: d.Lo + rng.Int63n(d.Hi-d.Lo+2) - 1}
				}
			}
			return &RowCmp{Op: allOps[rng.Intn(6)], Rhs: rhs}
		default:
			return &IsNull{Col: rng.Intn(3), Negated: rng.Intn(2) == 0}
		}
	}
	switch rng.Intn(3) {
	case 0:
		n := 1 + rng.Intn(3)
		kids := make([]Predicate, n)
		for i := range kids {
			kids[i] = randomPredicate(rng, doms, depth-1)
		}
		return &And{Children: kids}
	case 1:
		n := 1 + rng.Intn(3)
		kids := make([]Predicate, n)
		for i := range kids {
			kids[i] = randomPredicate(rng, doms, depth-1)
		}
		return &Or{Children: kids}
	default:
		return &Not{Child: randomPredicate(rng, doms, depth-1)}
	}
}

func TestRandomMatchesBruteForce(t *testing.T) {
	rng := rand.New(rand.NewSource(20261207))
	for trial := 0; trial < 800; trial++ {
		var doms [3]Domain
		for i := range doms {
			doms[i] = randomDomain(rng, i)
		}
		pred := randomPredicate(rng, doms, 3)
		parts := dedupPartitions(randomPartitions(rng, doms))
		got := Prune(parts, doms, pred)
		want := refPrune(parts, doms, pred)

		gotMap := map[int]Key{}
		for _, w := range got {
			matched := -1
			for i, pt := range parts {
				if pt == w.Partition {
					if matched != -1 {
						t.Fatalf("trial %d: duplicate partition in input", trial)
					}
					matched = i
				}
			}
			if matched == -1 {
				t.Fatalf("trial %d: returned partition not in input", trial)
			}
			gotMap[matched] = w.Key
			// every reported witness must really satisfy the predicate
			if refEval(pred, w.Key) != isTrue {
				t.Fatalf("trial %d: witness %v is not TRUE", trial, w.Key)
			}
			if compareKey(w.Key, w.Partition.Lo) < 0 || compareKey(w.Key, w.Partition.Hi) >= 0 {
				t.Fatalf("trial %d: witness %v outside partition", trial, w.Key)
			}
		}
		if len(gotMap) != len(want) {
			t.Fatalf("trial %d: retained %d partitions, want %d\npred=%#v", trial, len(gotMap), len(want), pred)
		}
		for i, wk := range want {
			gk, ok := gotMap[i]
			if !ok {
				t.Fatalf("trial %d: partition %d missing, want witness %v", trial, i, wk)
			}
			if compareKey(gk, wk) != 0 {
				t.Fatalf("trial %d: partition %d witness %v, want %v", trial, i, gk, wk)
			}
		}
	}
}

// ---------- hand-built scenarios ----------

func iv(x int64) Value      { return Value{Int: x} }
func nv() Value             { return Value{Null: true} }
func key(a, b, c Value) Key { return Key{a, b, c} }

func checkWitnesses(t *testing.T, got []Witness, want map[int]Key, parts []Partition) {
	t.Helper()
	if len(got) != len(want) {
		t.Fatalf("retained %d partitions, want %d: %+v", len(got), len(want), got)
	}
	for i, wk := range want {
		found := false
		for _, w := range got {
			if w.Partition == parts[i] {
				found = true
				if compareKey(w.Key, wk) != 0 {
					t.Fatalf("partition %d witness %v, want %v", i, w.Key, wk)
				}
			}
		}
		if !found {
			t.Fatalf("partition %d not retained, want witness %v", i, wk)
		}
	}
}

func TestScalarPruningAndWitness(t *testing.T) {
	doms := [3]Domain{
		{Lo: 0, Hi: 9, Nullable: true},
		{Lo: 0, Hi: 4, Nullable: false},
		{Lo: 1, Hi: 3, Nullable: false},
	}
	parts := []Partition{
		{Lo: key(nv(), iv(0), iv(1)), Hi: key(iv(2), iv(0), iv(1))},
		{Lo: key(iv(2), iv(0), iv(1)), Hi: key(iv(5), iv(0), iv(1))},
		{Lo: key(iv(5), iv(0), iv(1)), Hi: key(iv(9), iv(4), iv(4))},
	}
	// col0 >= 5; NULL rows are UNKNOWN and must not be retained.
	pred := &ScalarCmp{Col: 0, Op: OpGE, Rhs: 5}
	got := Prune(parts, doms, pred)
	checkWitnesses(t, got, map[int]Key{
		2: key(iv(5), iv(0), iv(1)),
	}, parts)
}

func TestLessThanNullsUnknownAndExclusiveHi(t *testing.T) {
	doms := [3]Domain{
		{Lo: 0, Hi: 3, Nullable: true},
		{Lo: 0, Hi: 1, Nullable: true},
		{Lo: 0, Hi: 1, Nullable: false},
	}
	parts := []Partition{
		// everything up to but excluding (1,0,0)
		{Lo: key(nv(), nv(), iv(0)), Hi: key(iv(1), iv(0), iv(0))},
	}
	// col0 < 1: NULL rows UNKNOWN, integer row (0,...) TRUE.
	pred := &ScalarCmp{Col: 0, Op: OpLT, Rhs: 1}
	got := Prune(parts, doms, pred)
	checkWitnesses(t, got, map[int]Key{
		0: key(iv(0), nv(), iv(0)),
	}, parts)

	// Partition whose only member would be the excluded hi key.
	empty := []Partition{{Lo: key(iv(1), iv(0), iv(0)), Hi: key(iv(1), iv(0), iv(1))}}
	if len(Prune(empty, doms, pred)) != 0 {
		t.Fatalf("partition should be pruned: no key < (1,0,0) inside it")
	}
}

func TestIsNotNullPrunesNullOnlyPartition(t *testing.T) {
	doms := [3]Domain{
		{Lo: 0, Hi: 2, Nullable: true},
		{Lo: 0, Hi: 2, Nullable: true},
		{Lo: 0, Hi: 2, Nullable: true},
	}
	// Partition 0 holds only NULL-col0 rows (ends right before the first
	// integer col0 key); partition 1 starts at that integer key.
	parts := []Partition{
		{Lo: key(nv(), nv(), nv()), Hi: key(iv(0), nv(), nv())},
		{Lo: key(iv(0), nv(), nv()), Hi: key(iv(0), iv(0), iv(0))},
	}
	pred := &IsNull{Col: 0, Negated: true} // col0 IS NOT NULL
	got := Prune(parts, doms, pred)
	checkWitnesses(t, got, map[int]Key{
		1: key(iv(0), nv(), nv()),
	}, parts)
}

func TestRowCmpDecidedBeforeLaterNull(t *testing.T) {
	doms := [3]Domain{
		{Lo: 0, Hi: 5, Nullable: true},
		{Lo: 0, Hi: 5, Nullable: true},
		{Lo: 0, Hi: 5, Nullable: true},
	}
	// (col0, col1, col2) < (3, NULL, 0): column 1's NULL cannot decide,
	// so a key with col0 < 3 is TRUE regardless of later NULLs.
	rhs := [3]Value{iv(3), nv(), iv(0)}
	pred := &RowCmp{Op: OpLT, Rhs: rhs}
	parts := []Partition{
		{Lo: key(iv(0), nv(), nv()), Hi: key(iv(1), nv(), nv())},
		{Lo: key(iv(3), nv(), nv()), Hi: key(iv(4), iv(0), iv(0))},
	}
	got := Prune(parts, doms, pred)
	checkWitnesses(t, got, map[int]Key{
		0: key(iv(0), nv(), nv()),
	}, parts)

	// col0 == 3 and everything below NULL: nothing decides -> UNKNOWN,
	// so the second partition has no TRUE key.
}

func TestRowCmpEqualityWithNullIsUnknown(t *testing.T) {
	doms := [3]Domain{
		{Lo: 1, Hi: 1, Nullable: true},
		{Lo: 1, Hi: 1, Nullable: true},
		{Lo: 1, Hi: 1, Nullable: true},
	}
	rhs := [3]Value{iv(1), nv(), iv(1)}
	parts := []Partition{
		{Lo: key(nv(), nv(), nv()), Hi: key(iv(1), iv(1), iv(2))},
	}
	// No position can differ: column 1's NULL is never compared, so with a
	// NULL still present when the scan ends, "=" and "<>" are UNKNOWN on
	// every key.
	if got := Prune(parts, doms, &RowCmp{Op: OpEQ, Rhs: rhs}); len(got) != 0 {
		t.Fatalf("EQ with NULL literal must be UNKNOWN everywhere, got %+v", got)
	}
	if got := Prune(parts, doms, &RowCmp{Op: OpNE, Rhs: rhs}); len(got) != 0 {
		t.Fatalf("NE with NULL literal must be UNKNOWN everywhere, got %+v", got)
	}
	// GE with literal (0, NULL, 1): column 0 decides TRUE on every key
	// whose col0 integer is 1 (> 0). The NULL literal at column 1 is
	// incomparable and skipped, so it neither blocks the decision nor
	// constrains the key; the smallest witness keeps NULLs where allowed.
	decided := [3]Value{iv(0), nv(), iv(1)}
	got := Prune(parts, doms, &RowCmp{Op: OpGE, Rhs: decided})
	checkWitnesses(t, got, map[int]Key{
		0: key(iv(1), nv(), nv()),
	}, parts)
}

func TestRowCmpFirstUnequalPosition(t *testing.T) {
	doms := [3]Domain{
		{Lo: 0, Hi: 4, Nullable: true},
		{Lo: 0, Hi: 4, Nullable: true},
		{Lo: 0, Hi: 4, Nullable: true},
	}
	rhs := [3]Value{iv(2), iv(2), iv(2)}
	pred := &RowCmp{Op: OpGT, Rhs: rhs}
	parts := []Partition{
		// key (3, NULL, NULL): decided at col0 -> TRUE, NULLs ignored.
		{Lo: key(iv(3), nv(), nv()), Hi: key(iv(3), iv(0), iv(0))},
		// key (2, 3, NULL): col0 ties, col1 decides -> TRUE.
		{Lo: key(iv(2), iv(3), nv()), Hi: key(iv(2), iv(3), iv(0))},
		// key (2, 2, NULL): nothing decides -> UNKNOWN.
		{Lo: key(iv(2), iv(2), nv()), Hi: key(iv(2), iv(2), iv(0))},
	}
	got := Prune(parts, doms, pred)
	checkWitnesses(t, got, map[int]Key{
		0: key(iv(3), nv(), nv()),
		1: key(iv(2), iv(3), nv()),
	}, parts)
}

func TestNotKeepsFalseRegionOnly(t *testing.T) {
	doms := [3]Domain{
		{Lo: 0, Hi: 2, Nullable: true},
		{Lo: 0, Hi: 2, Nullable: false},
		{Lo: 0, Hi: 2, Nullable: false},
	}
	// NOT (col0 = 1): TRUE only where col0 is a different integer; NULL
	// stays UNKNOWN and must not be retained.
	pred := &Not{Child: &ScalarCmp{Col: 0, Op: OpEQ, Rhs: 1}}
	parts := []Partition{
		{Lo: key(nv(), iv(0), iv(0)), Hi: key(iv(0), iv(0), iv(0))},
		{Lo: key(iv(0), iv(0), iv(0)), Hi: key(iv(1), iv(0), iv(0))},
		{Lo: key(iv(1), iv(0), iv(0)), Hi: key(iv(2), iv(0), iv(0))},
	}
	got := Prune(parts, doms, pred)
	checkWitnesses(t, got, map[int]Key{
		1: key(iv(0), iv(0), iv(0)),
	}, parts)
}

func TestAndOrThreeValuedDominance(t *testing.T) {
	doms := [3]Domain{
		{Lo: 0, Hi: 2, Nullable: true},
		{Lo: 0, Hi: 2, Nullable: false},
		{Lo: 0, Hi: 2, Nullable: false},
	}
	// (col0 = 1) AND (col1 = 1): on NULL col0 the first term is UNKNOWN,
	// so no FALSE dominance -> UNKNOWN; NULL rows excluded.
	pred := &And{Children: []Predicate{
		&ScalarCmp{Col: 0, Op: OpEQ, Rhs: 1},
		&ScalarCmp{Col: 1, Op: OpEQ, Rhs: 1},
	}}
	parts := []Partition{
		{Lo: key(nv(), iv(0), iv(0)), Hi: key(iv(0), iv(0), iv(0))},
		{Lo: key(iv(1), iv(0), iv(0)), Hi: key(iv(1), iv(1), iv(0))},
		{Lo: key(iv(1), iv(1), iv(0)), Hi: key(iv(1), iv(1), iv(1))},
	}
	got := Prune(parts, doms, pred)
	checkWitnesses(t, got, map[int]Key{
		2: key(iv(1), iv(1), iv(0)),
	}, parts)

	// OR: a FALSE term plus an UNKNOWN term stays UNKNOWN (no TRUE).
	orPred := &Or{Children: []Predicate{
		&ScalarCmp{Col: 0, Op: OpEQ, Rhs: 9}, // always FALSE in domain
		&IsNull{Col: 1, Negated: false},      // always FALSE (col1 non-nullable)
	}}
	if got := Prune(parts, doms, orPred); len(got) != 0 {
		t.Fatalf("FALSE OR FALSE must retain nothing, got %+v", got)
	}
}

func TestFull32BitDomainNoEnumeration(t *testing.T) {
	doms := [3]Domain{
		{Lo: math.MinInt32, Hi: math.MaxInt32, Nullable: true},
		{Lo: math.MinInt32, Hi: math.MaxInt32, Nullable: false},
		{Lo: math.MinInt32, Hi: math.MaxInt32, Nullable: false},
	}
	// Partition spanning the entire integer universe beyond NULL rows.
	whole := []Partition{{
		Lo: key(nv(), iv(math.MinInt32), iv(math.MinInt32)),
		Hi: key(iv(math.MaxInt32), iv(math.MaxInt32), iv(math.MaxInt32)),
	}}
	pred := &And{Children: []Predicate{
		&ScalarCmp{Col: 0, Op: OpGE, Rhs: math.MinInt32},
		&ScalarCmp{Col: 1, Op: OpLT, Rhs: 10},
		&IsNull{Col: 2, Negated: true},
	}}
	got := Prune(whole, doms, pred)
	checkWitnesses(t, got, map[int]Key{
		0: key(iv(math.MinInt32), iv(math.MinInt32), iv(math.MinInt32)),
	}, whole)

	// col0 > MaxInt32: no integer can satisfy -> pruned, and no overflow.
	none := &ScalarCmp{Col: 0, Op: OpGT, Rhs: math.MaxInt32}
	if got := Prune(whole, doms, none); len(got) != 0 {
		t.Fatalf("no key above MaxInt32 exists, got %+v", got)
	}

	// col0 <= MinInt32 with NULL first: smallest witness is the boundary
	// integer, never NULL (comparison on NULL is UNKNOWN).
	edge := []Partition{{
		Lo: key(nv(), iv(math.MinInt32), iv(math.MinInt32)),
		Hi: key(iv(0), iv(0), iv(0)),
	}}
	pred2 := &ScalarCmp{Col: 0, Op: OpLE, Rhs: math.MinInt32}
	got2 := Prune(edge, doms, pred2)
	checkWitnesses(t, got2, map[int]Key{
		0: key(iv(math.MinInt32), iv(math.MinInt32), iv(math.MinInt32)),
	}, edge)
}

func TestLargeDomainWitnessWithCarry(t *testing.T) {
	doms := [3]Domain{
		{Lo: math.MinInt32, Hi: math.MaxInt32, Nullable: false},
		{Lo: math.MinInt32, Hi: math.MaxInt32, Nullable: false},
		{Lo: math.MinInt32, Hi: math.MaxInt32, Nullable: false},
	}
	// col2 >= MaxInt32 leaves only col2 = MaxInt32; the partition lower
	// bound (5,7,9) forces the smallest satisfying key to keep the prefix
	// and jump the last column to MaxInt32, exercising endpoint arithmetic
	// without enumerating the 32-bit domain.
	parts := []Partition{{
		Lo: key(iv(5), iv(7), iv(9)),
		Hi: key(iv(5), iv(8), iv(0)),
	}}
	pred := &ScalarCmp{Col: 2, Op: OpGE, Rhs: math.MaxInt32}
	got := Prune(parts, doms, pred)
	checkWitnesses(t, got, map[int]Key{
		0: key(iv(5), iv(7), iv(math.MaxInt32)),
	}, parts)

	// A partition whose entire range sits below the box. col1 is pinned at
	// 6 while the partition starts at col1 = 7: no carry can recover, so it
	// must be pruned.
	lowParts := []Partition{{
		Lo: key(iv(5), iv(7), iv(0)),
		Hi: key(iv(5), iv(8), iv(0)),
	}}
	predLow := &ScalarCmp{Col: 1, Op: OpLE, Rhs: 6}
	if got := Prune(lowParts, doms, predLow); len(got) != 0 {
		t.Fatalf("partition entirely above the box must be pruned, got %+v", got)
	}
}

func TestLexicographicMinimumAcrossBoxes(t *testing.T) {
	doms := [3]Domain{
		{Lo: 0, Hi: 9, Nullable: false},
		{Lo: 0, Hi: 9, Nullable: false},
		{Lo: 0, Hi: 9, Nullable: false},
	}
	// (col0 = 4 AND ...) OR (col0 = 1 AND ...): smallest witness must come
	// from the second branch even though it appears later.
	pred := &Or{Children: []Predicate{
		&ScalarCmp{Col: 0, Op: OpEQ, Rhs: 4},
		&ScalarCmp{Col: 0, Op: OpEQ, Rhs: 1},
	}}
	parts := []Partition{{
		Lo: key(iv(0), iv(0), iv(0)),
		Hi: key(iv(9), iv(9), iv(10)),
	}}
	got := Prune(parts, doms, pred)
	checkWitnesses(t, got, map[int]Key{
		0: key(iv(1), iv(0), iv(0)),
	}, parts)
}

func TestEmptyPartitionsAndInputOrder(t *testing.T) {
	doms := [3]Domain{
		{Lo: 0, Hi: 3, Nullable: false},
		{Lo: 0, Hi: 3, Nullable: false},
		{Lo: 0, Hi: 3, Nullable: false},
	}
	pred := &ScalarCmp{Col: 0, Op: OpEQ, Rhs: 2}
	parts := []Partition{
		{Lo: key(iv(2), iv(3), iv(3)), Hi: key(iv(2), iv(3), iv(3))}, // empty [k,k)
		{Lo: key(iv(2), iv(0), iv(0)), Hi: key(iv(3), iv(0), iv(0))},
	}
	got := Prune(parts, doms, pred)
	checkWitnesses(t, got, map[int]Key{
		1: key(iv(2), iv(0), iv(0)),
	}, parts)
	if len(got) == 1 && got[0].Partition != parts[1] {
		t.Fatalf("partition identity/order not preserved")
	}
}

// TestCarryAcrossNullSuffix fixes a witness that requires carrying an
// earlier integer axis while a later axis can only take NULL: the carried
// axis must advance to an integer and the suffix may legitimately be NULL.
func TestCarryAcrossNullSuffix(t *testing.T) {
	doms := [3]Domain{
		{Lo: 1, Hi: 2, Nullable: true},
		{Lo: -1, Hi: -1, Nullable: false},
		{Lo: 2, Hi: 2, Nullable: true},
	}
	// col2 IS NULL: the only satisfying keys have col2 = NULL. The partition
	// lower bound already uses the integer col2 value, so reaching a witness
	// requires carrying col0 up to its first integer and resetting col2 to
	// the NULL box minimum.
	parts := []Partition{{
		Lo: key(nv(), iv(-1), iv(2)),
		Hi: key(iv(1), iv(-1), iv(2)),
	}}
	pred := &IsNull{Col: 2, Negated: false}
	got := Prune(parts, doms, pred)
	checkWitnesses(t, got, map[int]Key{
		0: key(iv(1), iv(-1), nv()),
	}, parts)
}

// TestNonNullableColumnIsNullPrunesAll ensures an impossible IS NULL on a
// non-nullable column yields an empty (but valid) TRUE region, so NOT around
// it cannot manufacture witnesses from empty boxes.
func TestNonNullableColumnIsNullPrunesAll(t *testing.T) {
	doms := [3]Domain{
		{Lo: 0, Hi: 2, Nullable: true},
		{Lo: 0, Hi: 2, Nullable: false},
		{Lo: 0, Hi: 2, Nullable: true},
	}
	parts := []Partition{{
		Lo: key(iv(0), iv(0), iv(0)),
		Hi: key(iv(2), iv(2), iv(3)),
	}}
	for _, p := range []Predicate{
		&IsNull{Col: 1, Negated: false},             // col1 IS NULL: impossible
		&Not{Child: &IsNull{Col: 1, Negated: true}}, // NOT(col1 IS NOT NULL)
	} {
		if got := Prune(parts, doms, p); len(got) != 0 {
			t.Fatalf("non-nullable IS NULL must prune everything, got %+v", got)
		}
	}
}

// regionOf classifies a key against the explicit three-state region.
func inRegion(r region, k Key) bool {
	for _, b := range r.boxes {
		ok := true
		for i := 0; i < 3; i++ {
			if !b.sets[i].contains(k[i]) {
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

// regionOf classifies a key against the explicit three-state region.
func regionOf(t *testing.T, tr triRegion, k Key) outcome {
	count := 0
	var result outcome
	if inRegion(tr.t, k) {
		count++
		result = isTrue
	}
	if inRegion(tr.f, k) {
		count++
		result = isFalse
	}
	if inRegion(tr.u, k) {
		count++
		result = unknown
	}
	if count != 1 {
		t.Fatalf("key %v falls into %d regions (must be exactly one)", k, count)
	}
	return result
}

// TestThreeStateExhaustive proves over every legal key of small domains that
// the explicit TRUE/FALSE/UNKNOWN regions form an exact partition of the key
// space and match the independent Kleene evaluator, including nested NOT.
func TestThreeStateExhaustive(t *testing.T) {
	rng := rand.New(rand.NewSource(99001))
	for trial := 0; trial < 200; trial++ {
		var doms [3]Domain
		for i := range doms {
			doms[i] = randomDomain(rng, i)
		}
		pred := randomPredicate(rng, doms, 4)
		tr := buildTri(pred, doms)
		for _, k := range enumerateKeys(doms) {
			if got := regionOf(t, tr, k); got != refEval(pred, k) {
				t.Fatalf("trial %d key %v region=%v ref=%v pred=%#v",
					trial, k, got, refEval(pred, k), pred)
			}
		}
	}
}
