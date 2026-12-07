// Package idxscan implements a reentrant index skip-scan operator.
//
// The index is physically ordered by the composite key (C1, C2, C3, RowID).
// Each of the three key columns may independently be ascending or descending
// and may place NULLs first or last; RowID is always the final tie-breaker in
// ascending order so that the physical order is a total order.
//
// A query only constrains the two trailing columns C2 and C3 (never C1). One
// of the constrained columns may carry several mutually overlapping ranges,
// which the operator merges before scanning. Because C1 is unconstrained, the
// operator performs a skip scan: it visits each distinct C1 prefix in physical
// order, seeks to the first key that can satisfy the predicates inside that
// prefix, and seeks over the prefix tail (including long non-matching gaps)
// instead of reading it entry by entry.
package idxscan

// Direction is the sort direction of one index column.
type Direction int

const (
	Asc  Direction = 1
	Desc Direction = -1
)

// SortSpec describes the physical ordering of one key column.
type SortSpec struct {
	Dir        Direction
	NullsFirst bool
}

// SortSpecs holds the ordering of the three key columns. RowID always acts as
// the ascending final tie-breaker.
type SortSpecs struct {
	C1 SortSpec
	C2 SortSpec
	C3 SortSpec
}

// Value is a nullable key-column value.
//
// The zero value is a present zero (Int == 0). Use NullValue for SQL NULL and
// NegInfValue / PlusInfValue to build boundary keys.
type Value struct {
	Int       int64
	IsNull    bool
	IsNegInf  bool
	IsPlusInf bool
}

// NullValue returns the NULL value.
func NullValue() Value { return Value{IsNull: true} }

// IntValue returns a present value.
func IntValue(v int64) Value { return Value{Int: v} }

// NegInfValue returns the synthetic value smaller than everything (incl. NULL).
func NegInfValue() Value { return Value{IsNegInf: true} }

// PlusInfValue returns the synthetic value larger than everything (incl. NULL).
func PlusInfValue() Value { return Value{IsPlusInf: true} }

// Key is one composite index key. The physical index order is the total order
// induced by SortSpecs over (C1, C2, C3) with RowID as ascending tie-breaker.
type Key struct {
	C1    Value
	C2    Value
	C3    Value
	RowID int64
}

// Entry is one stored index item: a composite key carrying its table row id.
type Entry struct {
	Key Key
}

// prefixEqual reports whether two keys share the same C1 prefix value.
// Synthetic infinities are only used in boundary keys, never as stored C1
// values, so plain equality is sufficient.
func prefixEqual(a, b Value) bool {
	return a == b
}

// nullRank is returned by compareBase when exactly one operand is NULL.
const nullRank = 2

// compareColumn orders two column values according to spec.
//
// Conventions:
//   - negative infinity sorts below every value including NULL;
//   - positive infinity sorts above every value including NULL;
//   - two NULLs are equal;
//   - non-null values use their integer order.
//
// The result is then reversed for descending columns, while NULL placement is
// controlled independently by NullsFirst.
func compareColumn(a, b Value, spec SortSpec) int {
	base := compareBase(a, b)
	if base != 0 {
		if base == nullRank {
			// Only one side is NULL: its position depends on NullsFirst, not
			// on the direction flag.
			if a.IsNull {
				return boolToMinusOne(spec.NullsFirst)
			}
			return boolToMinusOne(!spec.NullsFirst)
		}
		if spec.Dir == Desc {
			return -base
		}
		return base
	}
	return 0
}

// compareBase compares values ignoring direction and null placement.
// Returns -1/0/1, or nullRank when exactly one operand is NULL.
func compareBase(a, b Value) int {
	if a.IsNull || b.IsNull {
		if a.IsNull && b.IsNull {
			return 0
		}
		return nullRank
	}
	ra := valueRank(a)
	rb := valueRank(b)
	if ra < rb {
		return -1
	}
	if ra > rb {
		return 1
	}
	if a.Int < b.Int {
		return -1
	}
	if a.Int > b.Int {
		return 1
	}
	return 0
}

func valueRank(v Value) int {
	switch {
	case v.IsNegInf:
		return -1
	case v.IsPlusInf:
		return 1
	default:
		return 0
	}
}

func boolToMinusOne(b bool) int {
	if b {
		return -1
	}
	return 1
}

// compareKeys is the physical total order of the index.
func compareKeys(a, b Key, specs SortSpecs) int {
	if c := compareColumn(a.C1, b.C1, specs.C1); c != 0 {
		return c
	}
	if c := compareColumn(a.C2, b.C2, specs.C2); c != 0 {
		return c
	}
	if c := compareColumn(a.C3, b.C3, specs.C3); c != 0 {
		return c
	}
	// RowID is always the ascending final tie-breaker.
	if a.RowID < b.RowID {
		return -1
	}
	if a.RowID > b.RowID {
		return 1
	}
	return 0
}

// Boundary is a seek position expressed as a full composite key.
//
// Inclusive=true means "the first entry with key >= Key"; Inclusive=false means
// "the first entry with key > Key". Comparison always follows the physical
// index order, so the same convention works for every direction/null layout.
type Boundary struct {
	Key       Key
	Inclusive bool
}
