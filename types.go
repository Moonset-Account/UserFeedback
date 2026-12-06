// Package pruner implements a precise partition pruner for a table keyed by
// three integer columns with nullable markers.
//
// Storage order is lexicographic on (col0, col1, col2) with NULLs sorting
// before every integer. Query predicates follow SQL three-valued logic
// (TRUE / FALSE / UNKNOWN). A partition is retained iff at least one key
// inside it makes the whole predicate TRUE, and the retained partition is
// reported together with the lexicographically smallest such witness key.
//
// The integer domains may span the full 32-bit range, so the implementation
// never enumerates keys: every sub-predicate is summarized as a union of
// axis-aligned "boxes" (per-column allowed sets), and witness search uses
// lexicographic successor arithmetic on interval endpoints.
package pruner

// Op identifies a comparison operator shared by scalar and row comparisons.
type Op int

const (
	OpEQ Op = iota // =
	OpNE           // <>
	OpLT           // <
	OpLE           // <=
	OpGT           // >
	OpGE           // >=
)

// Value is one cell of a key. Null reports whether the value is NULL; when
// Null is false, Int is the integer value.
type Value struct {
	Null bool
	Int  int64
}

// Key is a three-column key in column order.
type Key [3]Value

// Domain describes the non-NULL integer range of one column together with
// the column's nullable marker. Lo and Hi are an inclusive range and must
// satisfy Lo <= Hi; both fit within signed 32-bit range by contract.
type Domain struct {
	Lo       int64
	Hi       int64
	Nullable bool
}

// Partition is a half-open [Lo, Hi) slice of the lexicographic key order.
// Both bounds are full three-column keys; bounds may reference values that
// lie outside the column domains, in which case they are simply clipped by
// the domain during evaluation.
type Partition struct {
	Lo Key
	Hi Key
}

// Witness pairs a retained partition with the smallest key that satisfies
// the predicate inside it.
type Witness struct {
	Partition Partition
	Key       Key
}

// Predicate is a boolean predicate node. The concrete types are *And, *Or,
// *Not, *ScalarCmp, *RowCmp and *IsNull.
type Predicate interface {
	isPredicate()
}

// And is a conjunction using Kleene three-valued logic: FALSE dominates,
// otherwise any UNKNOWN makes the result UNKNOWN. An empty And is TRUE.
type And struct {
	Children []Predicate
}

// Or is a disjunction using Kleene three-valued logic: TRUE dominates,
// otherwise any UNKNOWN makes the result UNKNOWN. An empty Or is FALSE.
type Or struct {
	Children []Predicate
}

// Not negates under three-valued logic: TRUE<->FALSE, UNKNOWN stays
// UNKNOWN.
type Not struct {
	Child Predicate
}

// ScalarCmp compares column Col against a non-NULL integer literal RHS.
// A NULL column value always yields UNKNOWN, never TRUE or FALSE.
type ScalarCmp struct {
	Col int
	Op  Op
	Rhs int64
}

// RowCmp compares the full row against a row of literals. At each column
// the first position whose two non-NULL values differ decides the result;
// equality on NULL does not decide the position. If no position decides,
// the comparison is UNKNOWN when at least one side carries NULL, and
// equality (for OpEQ) otherwise.
type RowCmp struct {
	Op  Op
	Rhs [3]Value
}

// IsNull tests Col IS NULL when Negated is false, and Col IS NOT NULL
// otherwise. Both variants have no UNKNOWN outcomes.
type IsNull struct {
	Col     int
	Negated bool
}

func (*And) isPredicate()       {}
func (*Or) isPredicate()        {}
func (*Not) isPredicate()       {}
func (*ScalarCmp) isPredicate() {}
func (*RowCmp) isPredicate()    {}
func (*IsNull) isPredicate()    {}
