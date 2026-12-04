package identityclaim

import (
	"bytes"
	"math/big"
	"sort"
)

// CanonicalBytes renders root in the deterministic canonical claim form and
// returns every duplicate-canonical-key conflict found in any map of the
// tree.
//
// Canonical rules implemented:
//   - chunked byte strings/text are represented by their merged payload;
//   - typed fixed-width integers are represented by their shortest signed
//     LEB128 value (wire width/type does not survive);
//   - map entries are stably sorted by canonical key bytes;
//   - keys that normalize to equal bytes are reported as conflicts; the
//     canonical stream still contains every entry (duplicates retained in
//     received order as the stable tie-break), so callers never silently
//     lose one side.
func CanonicalBytes(root *Node) ([]byte, []KeyConflict) {
	var buf bytes.Buffer
	var conflicts []KeyConflict
	canonEncodeNode(&buf, root, nil, &conflicts)
	return buf.Bytes(), conflicts
}

// canonEncodeNode writes the canonical encoding of n. path is the canonical
// key path from the root map to the map containing n (nil at root).
func canonEncodeNode(buf *bytes.Buffer, n *Node, path []string, conflicts *[]KeyConflict) {
	if n == nil {
		return
	}
	switch n.Kind {
	case KindInt:
		buf.WriteByte(canonTagInt)
		appendSignedLEB128(buf, n.Int.Value)
	case KindBytes:
		buf.WriteByte(canonTagBytes)
		appendUvarint(buf, uint64(len(n.Bytes)))
		buf.Write(n.Bytes)
	case KindText:
		buf.WriteByte(canonTagText)
		b := []byte(n.Text)
		appendUvarint(buf, uint64(len(b)))
		buf.Write(b)
	case KindArray:
		buf.WriteByte(canonTagArray)
		appendUvarint(buf, uint64(len(n.Items)))
		for _, it := range n.Items {
			canonEncodeNode(buf, it, path, conflicts)
		}
	case KindMap:
		canonEncodeMap(buf, n, path, conflicts)
	}
}

type canonEntry struct {
	keyBytes []byte
	key      *Node
	value    *Node
	order    int // received order, stable tie-break
}

func canonEncodeMap(buf *bytes.Buffer, m *Node, path []string, conflicts *[]KeyConflict) {
	entries := make([]canonEntry, 0, len(m.Entries))
	groups := make(map[string][]int) // canonical key string -> entry indices
	for i, e := range m.Entries {
		kb := CanonicalKeyBytes(e.Key)
		entries = append(entries, canonEntry{keyBytes: kb, key: e.Key, value: e.Value, order: i})
		k := string(kb)
		groups[k] = append(groups[k], i)
	}

	// Report collisions for every canonical key with >1 wire entry.
	for keyStr, idx := range groups {
		if len(idx) < 2 {
			continue
		}
		cf := KeyConflict{Path: append([]string(nil), path...), CanonicalKey: keyStr}
		for _, i := range idx {
			e := m.Entries[i]
			ce := ConflictEntry{
				WireKey:   WireKeyName(e.Key),
				KeySpan:   e.Key.Span,
				EntrySpan: Span{Start: e.Key.Span.Start, End: e.Value.Span.End},
			}
			cf.Entries = append(cf.Entries, ce)
		}
		*conflicts = append(*conflicts, cf)
	}

	// Sort by canonical key bytes; equal keys keep received order (stable).
	sort.SliceStable(entries, func(i, j int) bool {
		return bytes.Compare(entries[i].keyBytes, entries[j].keyBytes) < 0
	})

	buf.WriteByte(canonTagMap)
	appendUvarint(buf, uint64(len(entries)))
	for _, en := range entries {
		// Canonical key encoding uses the normalized key bytes: text keys are
		// emitted as canonical text; byte keys as merged byte strings.
		if en.key.Kind == KindText {
			buf.WriteByte(canonTagText)
			kb := en.keyBytes // already NormalizeKey UTF-8
			appendUvarint(buf, uint64(len(kb)))
			buf.Write(kb)
		} else {
			buf.WriteByte(canonTagBytes)
			appendUvarint(buf, uint64(len(en.keyBytes)))
			buf.Write(en.keyBytes)
		}
		// Child maps extend the canonical path.
		childPath := append(append([]string(nil), path...), string(en.keyBytes))
		canonEncodeNode(buf, en.value, childPath, conflicts)
	}
}

// appendUvarint appends the minimal unsigned LEB128 encoding of v.
func appendUvarint(buf *bytes.Buffer, v uint64) {
	for v >= 0x80 {
		buf.WriteByte(byte(v) | 0x80)
		v >>= 7
	}
	buf.WriteByte(byte(v))
}

// appendSignedLEB128 appends the shortest signed LEB128 (DWARF-style)
// encoding of x. It works for arbitrary *big.Int values by taking the
// non-negative remainder modulo 128 (the low seven two's-complement bits)
// and the Euclidean floor quotient by 128 (the sign-extended shift).
func appendSignedLEB128(buf *bytes.Buffer, x *big.Int) {
	if x == nil {
		buf.WriteByte(0)
		return
	}
	v := new(big.Int).Set(x)
	mod128 := big.NewInt(128)
	negOne := big.NewInt(-1)
	for {
		rem := new(big.Int).Mod(v, mod128) // 0..127, low 7 bits
		b := byte(rem.Uint64())
		q := new(big.Int).Div(v, mod128) // floor(v/128)
		signBit := b & 0x40
		if (q.Sign() == 0 && signBit == 0) || (q.Cmp(negOne) == 0 && signBit != 0) {
			buf.WriteByte(b)
			return
		}
		buf.WriteByte(b | 0x80)
		v = q
	}
}

// readUvarint decodes a minimal uvarint from b starting at offset 0. It
// returns the value, the number of bytes consumed and ok=false if the
// encoding is truncated, overlong/non-minimal or exceeds the limit.
func readUvarint(b []byte, maxVal uint64) (uint64, int, bool) {
	var v uint64
	var shift uint
	for i := 0; i < len(b); i++ {
		c := b[i]
		if i >= 10 {
			return 0, 0, false // uvarint fits in at most 10 bytes for uint64
		}
		if shift >= 64 {
			return 0, 0, false
		}
		if c < 0x80 {
			// Terminal byte. Reject non-minimal encodings: a terminal zero
			// group after more than one byte is redundant.
			if i > 0 && c == 0 {
				return 0, 0, false
			}
			part := uint64(c)
			if shift == 63 && part > 1 {
				return 0, 0, false // overflow
			}
			v |= part << shift
			if v > maxVal {
				return 0, 0, false
			}
			return v, i + 1, true
		}
		v |= uint64(c&0x7f) << shift
		shift += 7
	}
	return 0, 0, false // truncated
}

// decodeSignedLEB128 decodes a signed LEB128 value from b (used by tests and
// helpers that inspect canonical bytes).
func decodeSignedLEB128(b []byte) (*big.Int, int, bool) {
	var result big.Int
	var shift uint
	for i := 0; i < len(b); i++ {
		c := b[i]
		part := new(big.Int).SetUint64(uint64(c & 0x7f))
		part.Lsh(part, shift)
		result.Or(&result, part)
		shift += 7
		if c&0x80 == 0 {
			if c&0x40 != 0 {
				// Sign-extend from the end of the used bit range.
				signExt := new(big.Int).Lsh(big.NewInt(1), shift)
				result.Sub(&result, signExt)
			}
			return &result, i + 1, true
		}
	}
	return nil, 0, false
}
