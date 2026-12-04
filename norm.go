package identityclaim

// Key normalization for canonical map keys.
//
// The ICL1 canonical key bytes of a text key are the UTF-8 bytes of its
// canonically composed form; byte-string keys contribute their merged
// payload verbatim. This makes two spellings of the same name collide during
// canonical duplicate detection (for example U+00E9 "é" versus
// U+0065 U+0301 "e" + combining acute).
//
// The pipeline is the Unicode canonical-normalization shape
// (canonical decomposition -> canonical ordering by combining class ->
// canonical composition). The decomposition/composition table below is
// embedded for the Latin/Greek accented letter repertoire used by device
// identity claims; code points without a table entry pass through unchanged
// (CJK, emoji and other scripts are therefore handled byte-faithfully). The
// pipeline itself is generic and table-driven.

// canonDecomp maps a precomposed rune to its canonical decomposition sequence
// for the embedded repertoire.
var canonDecomp = map[rune][]rune{
	// Latin-1 capitals
	0x00C0: {0x0041, 0x0300}, // À -> A + grave
	0x00C1: {0x0041, 0x0301}, // Á -> A + acute
	0x00C2: {0x0041, 0x0302}, // Â -> A + circumflex
	0x00C3: {0x0041, 0x0303}, // Ã -> A + tilde
	0x00C4: {0x0041, 0x0308}, // Ä -> A + diaeresis
	0x00C5: {0x0041, 0x030A}, // Å -> A + ring above
	0x00C7: {0x0043, 0x0327}, // Ç -> C + cedilla
	0x00C8: {0x0045, 0x0300}, // È -> E + grave
	0x00C9: {0x0045, 0x0301}, // É -> E + acute
	0x00CA: {0x0045, 0x0302}, // Ê -> E + circumflex
	0x00CB: {0x0045, 0x0308}, // Ë -> E + diaeresis
	0x00CC: {0x0049, 0x0300}, // Ì -> I + grave
	0x00CD: {0x0049, 0x0301}, // Í -> I + acute
	0x00CE: {0x0049, 0x0302}, // Î -> I + circumflex
	0x00CF: {0x0049, 0x0308}, // Ï -> I + diaeresis
	0x00D1: {0x004E, 0x0303}, // Ñ -> N + tilde
	0x00D2: {0x004F, 0x0300}, // Ò -> O + grave
	0x00D3: {0x004F, 0x0301}, // Ó -> O + acute
	0x00D4: {0x004F, 0x0302}, // Ô -> O + circumflex
	0x00D5: {0x004F, 0x0303}, // Õ -> O + tilde
	0x00D6: {0x004F, 0x0308}, // Ö -> O + diaeresis
	0x00D9: {0x0055, 0x0300}, // Ù -> U + grave
	0x00DA: {0x0055, 0x0301}, // Ú -> U + acute
	0x00DB: {0x0055, 0x0302}, // Û -> U + circumflex
	0x00DC: {0x0055, 0x0308}, // Ü -> U + diaeresis
	0x00DD: {0x0059, 0x0301}, // Ý -> Y + acute
	// Latin-1 small letters
	0x00E0: {0x0061, 0x0300}, // à -> a + grave
	0x00E1: {0x0061, 0x0301}, // á -> a + acute
	0x00E2: {0x0061, 0x0302}, // â -> a + circumflex
	0x00E3: {0x0061, 0x0303}, // ã -> a + tilde
	0x00E4: {0x0061, 0x0308}, // ä -> a + diaeresis
	0x00E5: {0x0061, 0x030A}, // å -> a + ring above
	0x00E7: {0x0063, 0x0327}, // ç -> c + cedilla
	0x00E8: {0x0065, 0x0300}, // è -> e + grave
	0x00E9: {0x0065, 0x0301}, // é -> e + acute
	0x00EA: {0x0065, 0x0302}, // ê -> e + circumflex
	0x00EB: {0x0065, 0x0308}, // ë -> e + diaeresis
	0x00EC: {0x0069, 0x0300}, // ì -> i + grave
	0x00ED: {0x0069, 0x0301}, // í -> i + acute
	0x00EE: {0x0069, 0x0302}, // î -> i + circumflex
	0x00EF: {0x0069, 0x0308}, // ï -> i + diaeresis
	0x00F1: {0x006E, 0x0303}, // ñ -> n + tilde
	0x00F2: {0x006F, 0x0300}, // ò -> o + grave
	0x00F3: {0x006F, 0x0301}, // ó -> o + acute
	0x00F4: {0x006F, 0x0302}, // ô -> o + circumflex
	0x00F5: {0x006F, 0x0303}, // õ -> o + tilde
	0x00F6: {0x006F, 0x0308}, // ö -> o + diaeresis
	0x00F9: {0x0075, 0x0300}, // ù -> u + grave
	0x00FA: {0x0075, 0x0301}, // ú -> u + acute
	0x00FB: {0x0075, 0x0302}, // û -> u + circumflex
	0x00FC: {0x0075, 0x0308}, // ü -> u + diaeresis
	0x00FD: {0x0079, 0x0301}, // ý -> y + acute
	0x00FF: {0x0079, 0x0308}, // ÿ -> y + diaeresis
	// Greek monotonic tonos
	0x0386: {0x0391, 0x0301}, // Ά -> Α + acute
	0x0388: {0x0395, 0x0301}, // Έ -> Ε + acute
	0x0389: {0x0397, 0x0301}, // Ή -> Η + acute
	0x038A: {0x0399, 0x0301}, // Ί -> Ι + acute
	0x038C: {0x039F, 0x0301}, // Ό -> Ο + acute
	0x038E: {0x03A5, 0x0301}, // Ύ -> Υ + acute
	0x038F: {0x03A9, 0x0301}, // Ώ -> Ω + acute
	0x03AC: {0x03B1, 0x0301}, // ά -> α + acute
	0x03AD: {0x03B5, 0x0301}, // έ -> ε + acute
	0x03AE: {0x03B7, 0x0301}, // ή -> η + acute
	0x03AF: {0x03B9, 0x0301}, // ί -> ι + acute
	0x03CC: {0x03BF, 0x0301}, // ό -> ο + acute
	0x03CD: {0x03C5, 0x0301}, // ύ -> υ + acute
	0x03CE: {0x03C9, 0x0301}, // ώ -> ω + acute
}

// canonCombiningClass gives the canonical combining class of the marks used
// by the decomposition table. Unlisted runes are treated as class 0
// (starters / non-reordering).
var canonCombiningClass = map[rune]uint8{
	0x0300: 230, // combining grave
	0x0301: 230, // combining acute
	0x0302: 230, // combining circumflex
	0x0303: 230, // combining tilde
	0x0308: 230, // combining diaeresis
	0x030A: 230, // combining ring above
	0x0327: 202, // combining cedilla
}

// canonCompose is the inverse composition table built from the length-two
// canonical decompositions above.
var canonCompose = func() map[[2]rune]rune {
	m := make(map[[2]rune]rune, len(canonDecomp))
	for pre, dec := range canonDecomp {
		if len(dec) == 2 {
			m[[2]rune{dec[0], dec[1]}] = pre
		}
	}
	return m
}()

// NormalizeKey returns the canonical form of a text map key. Distinct wire
// spellings that share a canonical form (e.g. composed vs decomposed accented
// letters) return the same string; untableed scripts pass through unchanged.
// The result is stable and idempotent.
func NormalizeKey(s string) string {
	if s == "" {
		return ""
	}
	rs := []rune(s)
	rs = canonDecompose(rs, 0)
	rs = canonOrder(rs)
	rs = canonComposeRun(rs)
	return string(rs)
}

func canonDecompose(rs []rune, depth int) []rune {
	if depth > 8 {
		return rs
	}
	out := make([]rune, 0, len(rs))
	for _, r := range rs {
		if dec, ok := canonDecomp[r]; ok {
			out = append(out, canonDecompose(append([]rune(nil), dec...), depth+1)...)
		} else {
			out = append(out, r)
		}
	}
	return out
}

// canonOrder performs canonical ordering: within each block anchored by a
// class-0 rune, combining marks are stably sorted by combining class.
func canonOrder(rs []rune) []rune {
	out := make([]rune, 0, len(rs))
	for i := 0; i < len(rs); {
		anchor := rs[i]
		out = append(out, anchor)
		i++
		// Gather the following combining marks until the next class-0 rune.
		start := i
		for i < len(rs) && canonCombiningClass[rs[i]] != 0 {
			i++
		}
		marks := append([]rune(nil), rs[start:i]...)
		// Stable insertion sort by class (mark counts are tiny).
		for a := 1; a < len(marks); a++ {
			for b := a; b > 0 && canonCombiningClass[marks[b-1]] > canonCombiningClass[marks[b]]; b-- {
				marks[b-1], marks[b] = marks[b], marks[b-1]
			}
		}
		out = append(out, marks...)
	}
	return out
}

func canonComposeRun(rs []rune) []rune {
	out := make([]rune, 0, len(rs))
	lastStarter := -1
	for _, r := range rs {
		cc := canonCombiningClass[r]
		if cc == 0 {
			out = append(out, r)
			lastStarter = len(out) - 1
			continue
		}
		if lastStarter >= 0 {
			if pre, ok := canonCompose[[2]rune{out[lastStarter], r}]; ok {
				out[lastStarter] = pre
				continue
			}
		}
		out = append(out, r)
	}
	return out
}

// CanonicalKeyBytes returns the canonical key bytes used for sorting and
// duplicate detection for a map key node.
func CanonicalKeyBytes(key *Node) []byte {
	if key == nil {
		return nil
	}
	switch key.Kind {
	case KindText:
		return []byte(NormalizeKey(key.Text))
	case KindBytes:
		return append([]byte(nil), key.Bytes...)
	default:
		// Keys are validated by the decoder to be text or bytes; keep a
		// defensive deterministic fallback.
		return []byte(key.Kind.String())
	}
}

// CanonicalKeyString renders canonical key bytes as a string for attributes,
// paths and conflict reports.
func CanonicalKeyString(key *Node) string {
	return string(CanonicalKeyBytes(key))
}

// WireKeyName renders the key exactly as received for diagnostics.
func WireKeyName(key *Node) string {
	if key == nil {
		return ""
	}
	switch key.Kind {
	case KindText:
		return key.Text
	case KindBytes:
		return hexEncode(key.Bytes)
	default:
		return key.Kind.String()
	}
}

func hexEncode(b []byte) string {
	const hexdigits = "0123456789abcdef"
	out := make([]byte, len(b)*2)
	for i, x := range b {
		out[i*2] = hexdigits[x>>4]
		out[i*2+1] = hexdigits[x&0x0f]
	}
	return string(out)
}
