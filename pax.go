package blockarc

import (
	"bytes"
	"fmt"
	"sort"
	"strconv"
	"strings"
	"time"
)

// parsePaxEntries splits an extension payload into self-framed records.
//
// Each record begins with decimal digits giving the record's total byte length
// (including those digits, the separating space, the key, '=', value and the
// trailing newline). Advancing by the declared length — rather than by newline
// scanning — is what allows values to embed newlines.
//
// payloadStart is the absolute offset of payload[0] in the input, used to
// populate absolute provenance offsets.
//
// The second return is false when framing stopped because a declared record
// ran past the available payload (expected for a truncated extension stream);
// entries fully framed before that point are still returned. A malformed
// length/key in otherwise complete data is returned as an error.
func parsePaxEntries(payload []byte, payloadStart int64) ([]ExtensionEntry, bool, error) {
	entries := make([]ExtensionEntry, 0)
	pos := 0
	framingComplete := true

	for pos < len(payload) {
		recStart := pos

		digitStart := pos
		for pos < len(payload) && payload[pos] >= '0' && payload[pos] <= '9' {
			pos++
		}
		if pos == digitStart {
			return entries, false, fmt.Errorf("%w: extension record at payload offset %d has no decimal length",
				ErrInvalidArchive, payloadStart+int64(recStart))
		}
		digits := payload[digitStart:pos]

		if pos >= len(payload) {
			// Input ended in the middle of the length prefix / separator:
			// truncation-shaped, not a framing violation.
			framingComplete = false
			break
		}
		if payload[pos] != ' ' {
			return entries, false, fmt.Errorf("%w: extension record at offset %d is missing the space after its length",
				ErrInvalidArchive, payloadStart+int64(recStart))
		}

		declared, err := strconv.Atoi(string(digits))
		if err != nil || declared <= len(digits)+1 {
			return entries, false, fmt.Errorf("%w: extension record at offset %d declares invalid length %q",
				ErrInvalidArchive, payloadStart+int64(recStart), string(digits))
		}

		recEnd := recStart + declared
		if recEnd > len(payload) {
			// Declared record extends beyond the bytes we have. In a truncated
			// payload this is the expected stop condition.
			framingComplete = false
			break
		}

		kvStart := pos + 1 // first byte after "<length> "
		relEq := bytes.IndexByte(payload[kvStart:recEnd], '=')
		if relEq < 0 {
			return entries, false, fmt.Errorf("%w: extension record at offset %d has no '=' separator",
				ErrInvalidArchive, payloadStart+int64(recStart))
		}
		eqAbs := kvStart + relEq
		keyStart := kvStart
		valueStart := eqAbs + 1
		valueEnd := recEnd
		// The record terminates with a single '\n' which is framing, not part
		// of the value. An embedded or value-terminal newline is preserved
		// because only the final record byte is stripped.
		if valueEnd > valueStart && payload[valueEnd-1] == '\n' {
			valueEnd--
		}

		entry := ExtensionEntry{
			Index:        len(entries),
			Key:          string(payload[keyStart:eqAbs]),
			Value:        string(payload[valueStart:valueEnd]),
			RecordOffset: payloadStart + int64(recStart),
			RecordLength: declared,
			KeyOffset:    payloadStart + int64(keyStart),
			ValueOffset:  payloadStart + int64(valueStart),
			RawRecord:    append([]byte(nil), payload[recStart:recEnd]...),
		}
		entries = append(entries, entry)
		pos = recEnd
	}

	return entries, framingComplete, nil
}

// canonicalKey maps an extension key to the canonical field id it overrides.
// The original key is retained on the FieldOrigin.
func canonicalKey(key string) string {
	switch key {
	case "name", "path":
		return FieldName
	case "size":
		return FieldSize
	case "mtime", "time", "modtime":
		return FieldModTime
	default:
		return key
	}
}

// applyMerged builds the effective member metadata and final-field provenance
// from the normal header baseline and the ordered extension chain
// (global blocks in physical order, then pending local blocks in order).
// Later records overwrite earlier ones for the same canonical key.
func applyMerged(
	m *Member,
	h *headerInfo,
	globals []*ExtensionBlock,
	locals []*ExtensionBlock,
) error {
	m.Name = h.fullName()
	m.Size = h.size
	m.ModTime = time.Unix(h.mtime, 0).UTC()
	m.Extra = make(map[string]string)
	m.Fields = make(map[string]FieldOrigin)

	// Baseline provenance from the normal header.
	m.Fields[FieldName] = FieldOrigin{
		Field:        FieldName,
		OriginalKey:  FieldName,
		Value:        m.Name,
		Kind:         OriginNormalHeader,
		HeaderOffset: h.offset,
		FieldOffset:  h.offset + offName,
		EntryIndex:   -1,
	}
	m.Fields[FieldSize] = FieldOrigin{
		Field:        FieldSize,
		OriginalKey:  FieldSize,
		Value:        strconv.FormatInt(h.size, 10),
		Kind:         OriginNormalHeader,
		HeaderOffset: h.offset,
		FieldOffset:  h.offset + offSize,
		EntryIndex:   -1,
	}
	m.Fields[FieldModTime] = FieldOrigin{
		Field:        FieldModTime,
		OriginalKey:  FieldModTime,
		Value:        strconv.FormatInt(h.mtime, 10),
		Kind:         OriginNormalHeader,
		HeaderOffset: h.offset,
		FieldOffset:  h.offset + offMtime,
		EntryIndex:   -1,
	}

	applyBlock := func(b *ExtensionBlock) error {
		kind := OriginGlobalExt
		if b.Kind == ExtensionLocal {
			kind = OriginLocalExt
		}
		for i := range b.Entries {
			e := &b.Entries[i]
			canon := canonicalKey(e.Key)
			origin := FieldOrigin{
				Field:        canon,
				OriginalKey:  e.Key,
				Value:        e.Value,
				Kind:         kind,
				HeaderOffset: b.HeaderOffset,
				FieldOffset:  e.RecordOffset,
				RecordLength: e.RecordLength,
				EntryIndex:   e.Index,
				ExtensionSeq: b.Sequence,
			}

			switch canon {
			case FieldName:
				m.Name = e.Value
				m.Fields[FieldName] = origin
			case FieldSize:
				v, err := strconv.ParseInt(strings.TrimSpace(e.Value), 10, 64)
				if err != nil {
					return fmt.Errorf("%w: extension %s entry %d at offset %d has invalid size %q: %v",
						ErrInvalidArchive, b.Kind, e.Index, e.RecordOffset, e.Value, err)
				}
				if v < 0 {
					return fmt.Errorf("%w: negative extension size %d at offset %d",
						ErrInvalidArchive, v, e.RecordOffset)
				}
				m.Size = v
				m.Fields[FieldSize] = origin
			case FieldModTime:
				t, err := parseEpochTime(e.Value)
				if err != nil {
					return fmt.Errorf("%w: extension %s entry %d at offset %d has invalid time %q: %v",
						ErrInvalidArchive, b.Kind, e.Index, e.RecordOffset, e.Value, err)
				}
				m.ModTime = t
				m.Fields[FieldModTime] = origin
			default:
				m.Extra[canon] = e.Value
				m.Fields[canon] = origin
			}
		}
		return nil
	}

	for _, g := range globals {
		if err := applyBlock(g); err != nil {
			return err
		}
	}
	for _, l := range locals {
		if err := applyBlock(l); err != nil {
			return err
		}
	}

	// Stable review order: canonical fields first, then custom keys sorted.
	origins := make([]FieldOrigin, 0, len(m.Fields))
	for _, id := range []string{FieldName, FieldSize, FieldModTime} {
		if o, ok := m.Fields[id]; ok {
			origins = append(origins, o)
		}
	}
	custom := make([]string, 0, len(m.Fields)-3)
	for k := range m.Fields {
		if k != FieldName && k != FieldSize && k != FieldModTime {
			custom = append(custom, k)
		}
	}
	sort.Strings(custom)
	for _, k := range custom {
		origins = append(origins, m.Fields[k])
	}
	m.Origins = origins
	return nil
}

// parseEpochTime decodes a PAX-style decimal epoch, optionally with a fractional
// second part (e.g. "1700000000.123456789").
func parseEpochTime(v string) (time.Time, error) {
	v = strings.TrimSpace(v)
	if v == "" {
		return time.Time{}, fmt.Errorf("empty time")
	}
	whole, frac, hasFrac := strings.Cut(v, ".")
	sec, err := strconv.ParseInt(whole, 10, 64)
	if err != nil {
		return time.Time{}, err
	}
	var nsec int64
	if hasFrac {
		if frac == "" || len(frac) > 9 {
			return time.Time{}, fmt.Errorf("fractional seconds %q out of range", frac)
		}
		nsec, err = strconv.ParseInt(frac, 10, 64)
		if err != nil {
			return time.Time{}, err
		}
		// Pad fractional digits to nanoseconds.
		for i := len(frac); i < 9; i++ {
			nsec *= 10
		}
	}
	return time.Unix(sec, nsec).UTC(), nil
}
