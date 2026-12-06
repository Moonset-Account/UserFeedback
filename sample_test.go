package blockarc_test

import (
	"bytes"
	"fmt"
	"strconv"
)

// kv is one extension key/value pair in a synthetic archive.
type kv struct {
	Key   string
	Value string
}

// builtEntry records the physical layout of one encoded PAX record so tests
// can assert exact provenance offsets.
type builtEntry struct {
	Key    string
	Value  string
	Offset int64
	Length int
}

// builtRecord is one physical 512-block-framed record in a synthetic sample.
type builtRecord struct {
	Typeflag   byte
	Name       string
	HeaderOff  int64
	PayloadOff int64
	Size       int64
	Payload    []byte
	Pad        int
	End        int64 // offset immediately after payload + padding
	Entries    []builtEntry
}

// sample is a fully built synthetic archive with its physical layout.
type sample struct {
	Data         []byte
	Records      []*builtRecord
	EndMarkerOff int64
}

// builder emits tar/PAX-compatible 512-byte-block archives entirely from local
// synthetic data. It is test infrastructure only.
type builder struct {
	buf  bytes.Buffer
	recs []*builtRecord
}

func newBuilder() *builder { return &builder{} }

// encodePaxRecord encodes one self-length-framed extension record
// ("<len> <key>=<value>\n"), solving the fixed point where the decimal length
// counts the length prefix itself, exactly as real PAX encoders do.
func encodePaxRecord(key, value string) []byte {
	body := key + "=" + value + "\n"
	for digits := 1; digits < 12; digits++ {
		total := digits + 1 + len(body)
		if len(strconv.Itoa(total)) == digits {
			out := make([]byte, 0, total)
			out = append(out, strconv.Itoa(total)...)
			out = append(out, ' ')
			out = append(out, body...)
			return out
		}
	}
	panic("encodePaxRecord: length fixed point not found")
}

// putOctal writes a zero-padded octal tar field of the given width with a
// trailing NUL (width includes the NUL).
func putOctal(field []byte, v int64) {
	digits := len(field) - 1
	s := fmt.Sprintf("%0*o", digits, v)
	if len(s) > digits {
		// Extremely large values: fall back to the field width without padding.
		s = fmt.Sprintf("%o", v)
	}
	copy(field, s)
	field[len(field)-1] = 0
}

func (b *builder) writeHeader(typeflag byte, name string, size, mtime int64) int64 {
	off := int64(b.buf.Len())
	hdr := make([]byte, 512)
	copy(hdr[0:100], name)
	putOctal(hdr[124:136], size)
	putOctal(hdr[136:148], mtime)
	hdr[156] = typeflag
	copy(hdr[257:263], "ustar\x00")
	copy(hdr[263:265], "00")
	for i := 148; i < 156; i++ {
		hdr[i] = ' '
	}
	var sum int64
	for _, c := range hdr {
		sum += int64(c)
	}
	copy(hdr[148:156], fmt.Sprintf("%06o\x00 ", sum))
	b.buf.Write(hdr)
	return off
}

func (b *builder) addRecord(typeflag byte, name string, mtime int64, payload []byte, parseEntries bool) *builtRecord {
	hOff := b.writeHeader(typeflag, name, int64(len(payload)), mtime)
	pOff := int64(b.buf.Len())
	b.buf.Write(payload)
	pad := int((512 - len(payload)%512) % 512)
	if pad > 0 {
		b.buf.Write(make([]byte, pad))
	}
	rec := &builtRecord{
		Typeflag:   typeflag,
		Name:       name,
		HeaderOff:  hOff,
		PayloadOff: pOff,
		Size:       int64(len(payload)),
		Payload:    append([]byte(nil), payload...),
		Pad:        pad,
		End:        int64(b.buf.Len()),
	}
	if parseEntries {
		pos := 0
		for pos < len(payload) {
			digitStart := pos
			for pos < len(payload) && payload[pos] >= '0' && payload[pos] <= '9' {
				pos++
			}
			declared, err := strconv.Atoi(string(payload[digitStart:pos]))
			if err != nil {
				panic(err)
			}
			kvStart := pos + 1
			recEnd := digitStart + declared
			eq := bytes.IndexByte(payload[kvStart:recEnd], '=')
			key := string(payload[kvStart : kvStart+eq])
			valueStart := kvStart + eq + 1
			valueEnd := recEnd
			if payload[valueEnd-1] == '\n' {
				valueEnd--
			}
			rec.Entries = append(rec.Entries, builtEntry{
				Key:    key,
				Value:  string(payload[valueStart:valueEnd]),
				Offset: pOff + int64(digitStart),
				Length: declared,
			})
			pos = recEnd
		}
	}
	b.recs = append(b.recs, rec)
	return rec
}

// addNormal appends a normal regular-member header with raw content.
func (b *builder) addNormal(name string, content []byte, mtime int64) *builtRecord {
	return b.addRecord('0', name, mtime, content, false)
}

// addExt appends a 'g' (global) or 'x' (local) extension block.
func (b *builder) addExt(kind byte, entries ...kv) *builtRecord {
	var payload bytes.Buffer
	for _, e := range entries {
		payload.Write(encodePaxRecord(e.Key, e.Value))
	}
	label := "pax-global"
	if kind == 'x' {
		label = "pax-local"
	}
	return b.addRecord(kind, label, 0, payload.Bytes(), true)
}

// endMarker appends n all-zero 512-byte blocks and returns the first offset.
func (b *builder) endMarker(n int) int64 {
	off := int64(b.buf.Len())
	for i := 0; i < n; i++ {
		b.buf.Write(make([]byte, 512))
	}
	return off
}

func (b *builder) build() *sample {
	return &sample{
		Data:         append([]byte(nil), b.buf.Bytes()...),
		Records:      append([]*builtRecord(nil), b.recs...),
		EndMarkerOff: -1,
	}
}

// truncateSample returns a copy of s.Data cut to length n (n may exceed length).
func truncateSample(s *sample, n int) []byte {
	if n > len(s.Data) {
		n = len(s.Data)
	}
	return append([]byte(nil), s.Data[:n]...)
}
