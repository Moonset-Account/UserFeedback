package fatdir

import "unicode/utf16"

const (
	sfnNameLen = 11 // 8 name bytes + 3 extension bytes
	slotSize   = 32
	lfnAttr    = 0x0F
	delMarker  = 0xE5
)

// lfnPairStarts gives the low byte offset of each of the 13 UTF-16 code units
// stored in an LFN slot. The unit at offsets 26-27 is a cluster field, not a
// name character, and is deliberately absent.
var lfnPairStarts = [...]int{1, 3, 5, 7, 9, 14, 16, 18, 20, 22, 24, 28, 30}

// LFNChecksum computes the 8-bit checksum stored in LFN slots from the 11
// bytes of the short-name field (offsets 0..10 of an SFN slot).
func LFNChecksum(shortNameField []byte) byte {
	if len(shortNameField) < sfnNameLen {
		return 0
	}
	sum := byte(0)
	for i := 0; i < sfnNameLen; i++ {
		sum = (sum >> 1) | ((sum & 1) << 7)
		sum += shortNameField[i]
	}
	return sum
}

// maskReadable reports whether byte byteIdx of a slot is present according to
// its read-out mask. A missing mask means the whole slot was read out.
func maskReadable(mask []byte, byteIdx int) bool {
	if len(mask) == 0 || byteIdx >= len(mask) {
		return true
	}
	return mask[byteIdx]&0x01 != 0
}

// renderShortName renders the 8.3 short name from an 11-byte SFN name field.
// firstOverride (>= 0) replaces the first byte, which is needed because a
// deleted slot stores 0xE5 there instead of the original character.
func renderShortName(field []byte, firstOverride int) string {
	buf := make([]byte, sfnNameLen)
	copy(buf, field)
	if firstOverride >= 0 {
		buf[0] = byte(firstOverride)
	} else if buf[0] == 0x05 {
		// FAT convention: 0x05 in the first position stands for 0xE5.
		buf[0] = 0xE5
	}
	name := trimTrailingSpaces(buf[0:8])
	ext := trimTrailingSpaces(buf[8:11])
	if len(ext) > 0 {
		return string(name) + "." + string(ext)
	}
	return string(name)
}

func trimTrailingSpaces(b []byte) []byte {
	end := len(b)
	for end > 0 && b[end-1] == 0x20 {
		end--
	}
	return b[:end]
}

type lfnUnit struct {
	value     uint16
	known     bool
	byteRange ByteRange
	slotIndex int
}

// extractUnits reads the 13 UTF-16 units of one LFN slot, honouring its
// read-out mask. Both bytes of a unit must be readable for the unit to count
// as evidence.
func extractUnits(slot Slot, mask []byte) []lfnUnit {
	units := make([]lfnUnit, len(lfnPairStarts))
	for i, start := range lfnPairStarts {
		readable := maskReadable(mask, start) && maskReadable(mask, start+1)
		u := lfnUnit{
			known:     readable,
			slotIndex: slot.Index,
			byteRange: ByteRange{Start: slot.Offset + start, End: slot.Offset + start + 2},
		}
		if readable {
			u.value = uint16(slot.Bytes[start]) | uint16(slot.Bytes[start+1])<<8
		}
		units[i] = u
	}
	return units
}

// nameFragmentRanges returns the precise byte ranges holding UTF-16 name
// characters in one LFN slot: offsets 1..10, 14..25 and 28..31.
func nameFragmentRanges(slot Slot) []ByteRange {
	off := slot.Offset
	return []ByteRange{
		{Start: off + 1, End: off + 11},
		{Start: off + 14, End: off + 26},
		{Start: off + 28, End: off + 32},
	}
}

type assembledName struct {
	text      string
	confirmed bool
	notes     []string
	fragments []ByteRange
	units     []lfnUnit // ordinal order
}

// assembleName reconstructs the UTF-16 name in LFN logical order. On disk the
// terminal LFN slot (ordinal 1, flag 0x40) is physically first and later
// ordinals follow, so physical slot order already equals character order.
// When ordinalsKnown is false (deleted chain) the sequence byte itself was
// destroyed by 0xE5, so the order is an inference from physical adjacency
// rather than a verified sequence; the caller records that evidence boundary.
func assembleName(run []Slot, masks [][]byte, ordinalsKnown bool) assembledName {
	// ordinalsKnown is carried in the call sites to make the evidence
	// distinction explicit; the ordering itself is physical order in both
	// cases, and the deleted-chain boundary note is emitted by the caller.
	_ = ordinalsKnown

	var units []lfnUnit
	var fragments []ByteRange
	for _, slot := range run {
		var mask []byte
		if slot.Index < len(masks) {
			mask = masks[slot.Index]
		}
		units = append(units, extractUnits(slot, mask)...)
	}
	// Fragments are reported in physical (image) order regardless of chain
	// order used for decoding.
	for _, slot := range run {
		fragments = append(fragments, nameFragmentRanges(slot)...)
	}

	res := assembledName{units: units, fragments: fragments, confirmed: true}

	// Locate the 0x0000 terminator.
	nullAt := -1
	for i, u := range units {
		if u.known && u.value == 0x0000 {
			nullAt = i
			break
		}
	}
	if nullAt < 0 {
		res.confirmed = false
		hasUnknown := false
		for _, u := range units {
			if !u.known {
				hasUnknown = true
				break
			}
		}
		if hasUnknown {
			res.notes = append(res.notes,
				"string terminator 0x0000 not found in readable units; terminator byte is unreadable, so name length is not provable")
		} else {
			res.notes = append(res.notes,
				"string terminator 0x0000 absent; using all readable units as the maximum candidate name")
		}
	}

	nameEnd := len(units)
	if nullAt >= 0 {
		nameEnd = nullAt
		// Padding rule: every unit after the terminator must be 0xFFFF.
		for i := nullAt + 1; i < len(units); i++ {
			u := units[i]
			if !u.known {
				res.confirmed = false
				res.notes = append(res.notes, "padding after terminator is unreadable and cannot be verified as 0xFFFF")
				continue
			}
			if u.value != 0xFFFF {
				res.confirmed = false
				res.notes = append(res.notes, "padding after terminator is not 0xFFFF; LFN padding condition failed")
			}
		}
	}

	// Name units before the terminator must be readable; record the boundary
	// of the evidence instead of guessing hidden characters.
	var runes []rune
	for i := 0; i < nameEnd; {
		u := units[i]
		if !u.known {
			res.confirmed = false
			res.notes = append(res.notes, "unreadable UTF-16 unit inside the name; character replaced with U+FFFD")
			runes = append(runes, '�')
			i++
			continue
		}
		v := u.value
		switch {
		case v >= 0xD800 && v <= 0xDBFF: // high surrogate
			if i+1 < nameEnd && units[i+1].known && units[i+1].value >= 0xDC00 && units[i+1].value <= 0xDFFF {
				r := utf16.DecodeRune(rune(v), rune(units[i+1].value))
				runes = append(runes, r)
				if i%len(lfnPairStarts) == len(lfnPairStarts)-1 {
					res.notes = append(res.notes,
						"surrogate pair crosses the LFN fragment boundary: high surrogate at "+
							rangeText(u.byteRange)+" and low surrogate at "+
							rangeText(units[i+1].byteRange)+
							"; both halves are present, so the code point is decodable but spans two slots")
				}
				i += 2
			} else {
				res.confirmed = false
				res.notes = append(res.notes, "high surrogate without a readable low surrogate; evidence ends inside a surrogate pair")
				runes = append(runes, '�')
				i++
			}
		case v >= 0xDC00 && v <= 0xDFFF: // lone low surrogate
			res.confirmed = false
			res.notes = append(res.notes, "lone low surrogate at "+rangeText(u.byteRange)+"; invalid UTF-16 boundary")
			runes = append(runes, '�')
			i++
		default:
			runes = append(runes, rune(v))
			i++
		}
	}
	res.text = string(runes)
	return res
}

func rangeText(r ByteRange) string {
	return "bytes [" + itoa(r.Start) + "," + itoa(r.End) + ")"
}

func itoa(n int) string {
	if n == 0 {
		return "0"
	}
	neg := n < 0
	if neg {
		n = -n
	}
	var b [24]byte
	i := len(b)
	for n > 0 {
		i--
		b[i] = byte('0' + n%10)
		n /= 10
	}
	if neg {
		i--
		b[i] = '-'
	}
	return string(b[i:])
}
