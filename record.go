// Package cenet implements a compare-exchange (comparator) network compiler
// for data-oblivious selection of the k smallest records carried on a fixed
// number n of wires.
//
// Every read and compare position is fixed at compile time: the returned
// Schedule depends only on (n, k, candidate network), never on record
// contents. Replaying two inputs of equal length through the same schedule
// therefore touches exactly the same wire-number sequence.
package cenet

// Record is the payload carried on one wire.
//
// Key is a secret integer comparison key. Index is the public original order
// (the input wire the record started on) and is used to break ties on equal
// keys. Padding marks a filler record: filler records sort after every valid
// record regardless of their key.
type Record struct {
	Key     int
	Index   int
	Padding bool
}

// Less reports whether a must be ordered before b.
//
// Ordering rule, highest priority first:
//  1. valid records before padding records;
//  2. smaller Key first;
//  3. on equal keys, smaller original Index first.
//
// The rule is a strict total order because Index values are unique, so it
// never returns true for two distinct records in both directions.
func Less(a, b Record) bool {
	if a.Padding != b.Padding {
		return !a.Padding // the valid (non-padding) record is smaller
	}
	if a.Key != b.Key {
		return a.Key < b.Key
	}
	return a.Index < b.Index
}
