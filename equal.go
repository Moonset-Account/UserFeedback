package prefixbeam

import "math/big"

// RatEqual reports whether two rationals are exactly equal. Nil pointers are
// treated as equal only when both are nil.
func RatEqual(a, b *big.Rat) bool {
	if a == nil || b == nil {
		return a == nil && b == nil
	}
	return a.Cmp(b) == 0
}

// WeightEqual reports whether two split weights are exactly equal.
func WeightEqual(a, b Weight) bool {
	return RatEqual(a.Blank, b.Blank) && RatEqual(a.NonBlank, b.NonBlank)
}

// PrefixEqual reports whether two prefixes have identical id sequences.
func PrefixEqual(a, b Prefix) bool {
	if len(a.IDs) != len(b.IDs) {
		return false
	}
	for i := range a.IDs {
		if a.IDs[i] != b.IDs[i] {
			return false
		}
	}
	return true
}

// BeamEqual reports whether two beams are identical including ranking order:
// same number of entries, same prefixes in the same order and exactly equal
// Blank/NonBlank weights.
func BeamEqual(a, b Beam) bool {
	if len(a.Entries) != len(b.Entries) {
		return false
	}
	for i := range a.Entries {
		ea, eb := a.Entries[i], b.Entries[i]
		if !PrefixEqual(ea.Prefix, eb.Prefix) || !WeightEqual(ea.Weight, eb.Weight) {
			return false
		}
	}
	return true
}

// TraceEqual reports whether two per-frame traces are identical frame by
// frame: same length, same FrameIndex and BeamEqual at every position.
func TraceEqual(a, b []FrameResult) bool {
	if len(a) != len(b) {
		return false
	}
	for i := range a {
		if a[i].FrameIndex != b[i].FrameIndex || !BeamEqual(a[i].Beam, b[i].Beam) {
			return false
		}
	}
	return true
}
