package blockarc_test

import (
	"archive/tar"
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"blockarc"
)

func readBytes(t *testing.T, data []byte) *blockarc.Report {
	t.Helper()
	rep, err := blockarc.ReadArchive(bytes.NewReader(data))
	if err != nil {
		t.Fatalf("ReadArchive returned unexpected error: %v", err)
	}
	return rep
}

func readExhibit(t *testing.T, id string, data []byte) *blockarc.Report {
	t.Helper()
	rep, err := blockarc.ReadExhibit(id, bytes.NewReader(data))
	if err != nil {
		t.Fatalf("ReadExhibit returned unexpected error: %v", err)
	}
	return rep
}

func assertRangeEq(t *testing.T, got, want blockarc.Range, what string) {
	t.Helper()
	if got != want {
		t.Fatalf("%s range = %+v, want %+v", what, got, want)
	}
}

// ---------------------------------------------------------------------------
// Normal scenario: one plain member, header fields and physical ranges.
// ---------------------------------------------------------------------------

func TestBasicNormalHeaderRangesAndProvenance(t *testing.T) {
	content := []byte("hello forensic block archive\n") // 29 bytes
	b := newBuilder()
	n := b.addNormal("report.txt", content, 1700000000)
	endOff := b.endMarker(1)
	s := b.build()

	rep := readBytes(t, s.Data)
	if rep.Truncated {
		t.Fatalf("complete sample reported truncated: unbound=%+v", rep.Unbound)
	}
	if !rep.EndMarker {
		t.Fatal("expected end marker")
	}
	if len(rep.Members) != 1 {
		t.Fatalf("members = %d, want 1", len(rep.Members))
	}
	if len(rep.Unbound) != 0 {
		t.Fatalf("unexpected unbound: %+v", rep.Unbound)
	}
	if rep.BytesRead != int64(len(s.Data)) {
		t.Fatalf("BytesRead = %d, want %d", rep.BytesRead, len(s.Data))
	}

	m := rep.Members[0]
	if m.Name != "report.txt" {
		t.Errorf("Name = %q", m.Name)
	}
	if m.HeaderName != "report.txt" {
		t.Errorf("HeaderName = %q", m.HeaderName)
	}
	if m.Size != int64(len(content)) {
		t.Errorf("Size = %d, want %d", m.Size, len(content))
	}
	if !m.ModTime.Equal(time.Unix(1700000000, 0).UTC()) {
		t.Errorf("ModTime = %v", m.ModTime)
	}
	if !m.HeaderChecksumOK {
		t.Error("header checksum should verify")
	}

	assertRangeEq(t, m.HeaderRange, blockarc.Range{Start: 0, End: 512}, "header")
	assertRangeEq(t, m.ContentRange, blockarc.Range{Start: 512, End: 512 + int64(len(content))}, "content")
	if m.RecordRange.End != n.End {
		t.Errorf("RecordRange.End = %d, builder record end %d", m.RecordRange.End, n.End)
	}
	if endOff != m.RecordRange.End {
		t.Errorf("end marker offset %d != record end %d", endOff, m.RecordRange.End)
	}

	// The reported content window must physically contain the synthetic bytes.
	if got := s.Data[m.ContentRange.Start:m.ContentRange.End]; !bytes.Equal(got, content) {
		t.Error("ContentRange does not point at the declared content bytes")
	}
	for _, padByte := range s.Data[m.ContentRange.End:m.RecordRange.End] {
		if padByte != 0 {
			t.Fatal("padding region contains non-zero byte")
		}
	}

	on := m.Fields[blockarc.FieldName]
	if on.Kind != blockarc.OriginNormalHeader || on.HeaderOffset != 0 || on.FieldOffset != 0 {
		t.Errorf("name origin wrong: %+v", on)
	}
	os_ := m.Fields[blockarc.FieldSize]
	if os_.Kind != blockarc.OriginNormalHeader || os_.FieldOffset != n.HeaderOff+124 || os_.Value != "29" {
		t.Errorf("size origin wrong: %+v", os_)
	}
	ot := m.Fields[blockarc.FieldModTime]
	if ot.Kind != blockarc.OriginNormalHeader || ot.FieldOffset != n.HeaderOff+136 || ot.Value != "1700000000" {
		t.Errorf("mtime origin wrong: %+v", ot)
	}
}

// ---------------------------------------------------------------------------
// Real tar/PAX compatibility: archives produced by the standard library.
// ---------------------------------------------------------------------------

func TestCrossCheckWithArchiveTar(t *testing.T) {
	longName := "dir/" + strings.Repeat("长", 60) + "/very-long-name-" + strings.Repeat("x", 80) + ".txt"
	files := []struct {
		name    string
		content []byte
		mtime   int64
	}{
		{"plain.txt", []byte("plain body"), 1700000000},
		{longName, []byte("long name body with 多字节 characters\nsecond line"), 1700000123},
	}

	var buf bytes.Buffer
	tw := tar.NewWriter(&buf)
	for _, f := range files {
		hdr := &tar.Header{
			Name:     f.name,
			Mode:     0o644,
			Size:     int64(len(f.content)),
			ModTime:  time.Unix(f.mtime, 0).UTC(),
			Typeflag: tar.TypeReg,
		}
		if err := tw.WriteHeader(hdr); err != nil {
			t.Fatal(err)
		}
		if _, err := tw.Write(f.content); err != nil {
			t.Fatal(err)
		}
	}
	if err := tw.Close(); err != nil {
		t.Fatal(err)
	}
	data := buf.Bytes()

	rep := readBytes(t, data)
	if len(rep.Members) != len(files) {
		t.Fatalf("blockarc members = %d, want %d (unbound=%+v)", len(rep.Members), len(files), rep.Unbound)
	}

	tr := tar.NewReader(bytes.NewReader(data))
	seen := 0
	for {
		h, err := tr.Next()
		if errors.Is(err, io.EOF) {
			break
		}
		if err != nil {
			t.Fatalf("archive/tar reader: %v", err)
		}
		if h.Typeflag != tar.TypeReg {
			continue
		}
		seen++
		var m *blockarc.Member
		for _, cand := range rep.Members {
			if cand.Name == h.Name {
				m = cand
				break
			}
		}
		if m == nil {
			t.Fatalf("blockarc has no member matching tar name %q; names=%v", h.Name, memberNames(rep))
		}
		if m.Size != h.Size {
			t.Errorf("%q: size blockarc=%d tar=%d", h.Name, m.Size, h.Size)
		}
		if m.ModTime.Unix() != h.ModTime.Unix() {
			t.Errorf("%q: mtime blockarc=%v tar=%v", h.Name, m.ModTime, h.ModTime)
		}
	}
	if seen != len(files) {
		t.Fatalf("tar regular files seen = %d, want %d", seen, len(files))
	}

	// The long name must be provenanced to the PAX local 'path' record.
	longM := rep.Members[1]
	o := longM.Fields[blockarc.FieldName]
	if o.Kind != blockarc.OriginLocalExt || o.OriginalKey != "path" {
		t.Fatalf("long name origin = %+v, want local extension key path", o)
	}
	if o.RecordLength <= 0 || o.FieldOffset < 0 || int(o.FieldOffset)+o.RecordLength > len(data) {
		t.Fatalf("long name origin range out of bounds: %+v", o)
	}
	record := data[o.FieldOffset : o.FieldOffset+int64(o.RecordLength)]
	if !bytes.Contains(record, []byte("path="+longName)) {
		t.Errorf("origin record does not contain path=%q; record=%q", longName, record)
	}
	if len(longM.LocalExtensions) != 1 || longM.LocalExtensions[0].Kind != blockarc.ExtensionLocal {
		t.Fatalf("long member missing its local extension block: %+v", longM.LocalExtensions)
	}
}

func memberNames(rep *blockarc.Report) []string {
	names := make([]string, 0, len(rep.Members))
	for _, m := range rep.Members {
		names = append(names, m.Name)
	}
	return names
}

// ---------------------------------------------------------------------------
// Local extension: override name/time, newline + multibyte values, duplicate
// keys with last-wins, exact record framing and provenance offsets.
// ---------------------------------------------------------------------------

func TestLocalExtensionFramingProvenanceAndLastWins(t *testing.T) {
	noteValue := "第一行\n第二行：tab\there\nemoji 😀 尾行"
	longName := "证据目录/2026年12月/法务清单-48798.txt"

	b := newBuilder()
	l := b.addExt('x',
		kv{Key: "name", Value: longName},
		kv{Key: "mtime", Value: "1700000123"},
		kv{Key: "case-id", Value: "CASE-48798"},
		kv{Key: "note", Value: "first-value"},
		kv{Key: "note", Value: noteValue},
	)
	n := b.addNormal("base-name.txt", []byte("member body"), 1700000000)
	b.endMarker(1)
	s := b.build()

	rep := readBytes(t, s.Data)
	if len(rep.Members) != 1 || len(rep.Unbound) != 0 {
		t.Fatalf("unexpected report: members=%d unbound=%+v", len(rep.Members), rep.Unbound)
	}
	m := rep.Members[0]

	if m.Name != longName {
		t.Errorf("effective Name = %q", m.Name)
	}
	if m.HeaderName != "base-name.txt" {
		t.Errorf("header base name should remain raw, got %q", m.HeaderName)
	}
	if m.ModTime.Unix() != 1700000123 {
		t.Errorf("effective ModTime = %v", m.ModTime)
	}
	if m.Extra["case-id"] != "CASE-48798" {
		t.Errorf("case-id = %q", m.Extra["case-id"])
	}
	if m.Extra["note"] != noteValue {
		t.Errorf("note value lost newlines/multibyte:\nwant %q\ngot  %q", noteValue, m.Extra["note"])
	}

	if len(m.LocalExtensions) != 1 {
		t.Fatalf("local extensions = %d", len(m.LocalExtensions))
	}
	lb := m.LocalExtensions[0]
	if lb.Kind != blockarc.ExtensionLocal || lb.BindMemberIndex != 0 || !lb.Complete {
		t.Fatalf("local block state wrong: %+v", lb)
	}
	if len(lb.Entries) != 5 {
		t.Fatalf("entries = %d, want 5 (length framing must not split on embedded newlines)", len(lb.Entries))
	}
	for i, e := range lb.Entries {
		be := l.Entries[i]
		if e.RecordOffset != be.Offset || e.RecordLength != be.Length || e.Key != be.Key || e.Value != be.Value {
			t.Errorf("entry %d mismatch: parsed=%+v built=%+v", i, e, be)
		}
	}
	// Records must be contiguous under declared-length framing.
	for i := 0; i+1 < len(lb.Entries); i++ {
		wantNext := lb.Entries[i].RecordOffset + int64(lb.Entries[i].RecordLength)
		if lb.Entries[i+1].RecordOffset != wantNext {
			t.Errorf("record %d not contiguous: next offset %d want %d", i, lb.Entries[i+1].RecordOffset, wantNext)
		}
	}

	on := m.Fields[blockarc.FieldName]
	if on.Kind != blockarc.OriginLocalExt || on.EntryIndex != 0 || on.ExtensionSeq != 1 {
		t.Errorf("name origin wrong: %+v", on)
	}
	if on.HeaderOffset != l.HeaderOff || on.FieldOffset != l.Entries[0].Offset || on.RecordLength != l.Entries[0].Length {
		t.Errorf("name origin offsets wrong: %+v builder=%+v", on, l.Entries[0])
	}
	ot := m.Fields[blockarc.FieldModTime]
	if ot.Kind != blockarc.OriginLocalExt || ot.EntryIndex != 1 || ot.FieldOffset != l.Entries[1].Offset {
		t.Errorf("mtime origin wrong: %+v", ot)
	}
	// The last duplicate wins and its origin must point at the last record.
	onn := m.Fields["note"]
	if onn.EntryIndex != 4 || onn.FieldOffset != l.Entries[4].Offset || onn.Value != noteValue {
		t.Errorf("duplicate note final origin wrong: %+v", onn)
	}
	// Size was never overridden: its source stays the normal header.
	os_ := m.Fields[blockarc.FieldSize]
	if os_.Kind != blockarc.OriginNormalHeader || os_.FieldOffset != n.HeaderOff+124 {
		t.Errorf("size should originate in normal header: %+v", os_)
	}

	// Origins slice must contain the canonical fields first and the custom
	// keys sorted; every origin must agree with Fields.
	if len(m.Origins) != len(m.Fields) {
		t.Fatalf("Origins len %d != Fields len %d", len(m.Origins), len(m.Fields))
	}
	if m.Origins[0].Field != blockarc.FieldName || m.Origins[1].Field != blockarc.FieldSize || m.Origins[2].Field != blockarc.FieldModTime {
		t.Errorf("canonical origin order wrong: %v", originFields(m.Origins))
	}
}

func originFields(os []blockarc.FieldOrigin) []string {
	out := make([]string, len(os))
	for i, o := range os {
		out[i] = o.Field
	}
	return out
}

// ---------------------------------------------------------------------------
// Global defaults + local override + interleaving across three members and
// two global blocks; last-wins across the physical chain.
// ---------------------------------------------------------------------------

func TestGlobalLocalInterleaving(t *testing.T) {
	b := newBuilder()
	g1 := b.addExt('g',
		kv{Key: "org", Value: "HQ"},
		kv{Key: "time", Value: "1111"},
		kv{Key: "scope", Value: "global1"},
		kv{Key: "dup", Value: "from-g1"},
	)
	n1 := b.addNormal("one.txt", []byte("A"), 2000)
	l1 := b.addExt('x',
		kv{Key: "time", Value: "2222"},
		kv{Key: "scope", Value: "local1"},
		kv{Key: "dup", Value: "from-l1"},
	)
	n2 := b.addNormal("two.txt", []byte("BB"), 2000)
	g2 := b.addExt('g',
		kv{Key: "time", Value: "3333"},
		kv{Key: "scope", Value: "global2"},
		kv{Key: "dup", Value: "from-g2"},
	)
	l2 := b.addExt('x',
		kv{Key: "name", Value: "three-renamed.txt"},
		kv{Key: "case", Value: "local-only-3"},
	)
	n3 := b.addNormal("three.txt", []byte("CCC"), 2000)
	b.endMarker(2)
	s := b.build()

	rep := readBytes(t, s.Data)
	if rep.Truncated || len(rep.Unbound) != 0 {
		t.Fatalf("interleaved sample should be complete: truncated=%v unbound=%+v", rep.Truncated, rep.Unbound)
	}
	if len(rep.Members) != 3 || len(rep.GlobalExtensions) != 2 {
		t.Fatalf("counts members=%d globals=%d", len(rep.Members), len(rep.GlobalExtensions))
	}
	if rep.GlobalExtensions[0] != rep.Members[0].GlobalExtensions[0] {
		t.Error("member global snapshot should reference the same block pointers")
	}

	m1, m2, m3 := rep.Members[0], rep.Members[1], rep.Members[2]
	if m1.HeaderOffset != n1.HeaderOff || m2.HeaderOffset != n2.HeaderOff || m3.HeaderOffset != n3.HeaderOff {
		t.Error("member header offsets do not match builder layout")
	}

	// Member 1: only G1 before it.
	if m1.Name != "one.txt" {
		t.Errorf("m1 name %q", m1.Name)
	}
	if m1.ModTime.Unix() != 1111 {
		t.Errorf("m1 time %d want 1111", m1.ModTime.Unix())
	}
	if m1.Extra["scope"] != "global1" || m1.Extra["dup"] != "from-g1" || m1.Extra["org"] != "HQ" {
		t.Errorf("m1 extras wrong: %+v", m1.Extra)
	}
	o := m1.Fields[blockarc.FieldModTime]
	if o.Kind != blockarc.OriginGlobalExt || o.ExtensionSeq != 1 || o.EntryIndex != 1 ||
		o.FieldOffset != g1.Entries[1].Offset {
		t.Errorf("m1 time origin wrong: %+v (g1 entry1 off %d)", o, g1.Entries[1].Offset)
	}
	if len(m1.LocalExtensions) != 0 {
		t.Errorf("m1 should have no local extension")
	}

	// Member 2: G1 defaults plus L1 which overrides time/scope/dup locally.
	if m2.ModTime.Unix() != 2222 {
		t.Errorf("m2 time %d want 2222", m2.ModTime.Unix())
	}
	if m2.Extra["scope"] != "local1" || m2.Extra["dup"] != "from-l1" || m2.Extra["org"] != "HQ" {
		t.Errorf("m2 extras wrong: %+v", m2.Extra)
	}
	o = m2.Fields[blockarc.FieldModTime]
	if o.Kind != blockarc.OriginLocalExt || o.ExtensionSeq != 2 || o.EntryIndex != 0 ||
		o.FieldOffset != l1.Entries[0].Offset {
		t.Errorf("m2 time origin wrong: %+v", o)
	}
	if len(m2.LocalExtensions) != 1 || m2.LocalExtensions[0].BindMemberIndex != 1 {
		t.Errorf("m2 local binding wrong: %+v", m2.LocalExtensions)
	}

	// Member 3: G1+G2 chain, then L2 overrides name and adds a local-only key;
	// time falls through to the last global G2 because L2 does not set time.
	if m3.Name != "three-renamed.txt" {
		t.Errorf("m3 name %q", m3.Name)
	}
	if m3.ModTime.Unix() != 3333 {
		t.Errorf("m3 time %d want 3333", m3.ModTime.Unix())
	}
	if m3.Extra["scope"] != "global2" || m3.Extra["dup"] != "from-g2" ||
		m3.Extra["org"] != "HQ" || m3.Extra["case"] != "local-only-3" {
		t.Errorf("m3 extras wrong: %+v", m3.Extra)
	}
	on := m3.Fields[blockarc.FieldName]
	if on.Kind != blockarc.OriginLocalExt || on.ExtensionSeq != 4 || on.EntryIndex != 0 ||
		on.FieldOffset != l2.Entries[0].Offset {
		t.Errorf("m3 name origin wrong: %+v", on)
	}
	ot := m3.Fields[blockarc.FieldModTime]
	if ot.Kind != blockarc.OriginGlobalExt || ot.ExtensionSeq != 3 || ot.EntryIndex != 0 ||
		ot.FieldOffset != g2.Entries[0].Offset {
		t.Errorf("m3 time origin should be last global G2: %+v", ot)
	}
	if _, leaked := m2.Extra["case"]; leaked {
		t.Error("L2's local key leaked into earlier member m2")
	}
	if len(m3.GlobalExtensions) != 2 || len(m3.LocalExtensions) != 1 {
		t.Errorf("m3 chain lengths globals=%d locals=%d", len(m3.GlobalExtensions), len(m3.LocalExtensions))
	}
	if m3.LocalExtensions[0].BindMemberIndex != 2 {
		t.Errorf("l2 BindMemberIndex = %d want 2", m3.LocalExtensions[0].BindMemberIndex)
	}

	// Global application counts: G1 precedes all three members; G2 only m3.
	if rep.GlobalExtensions[0].AppliedMemberCount != 3 {
		t.Errorf("g1 applied count = %d want 3", rep.GlobalExtensions[0].AppliedMemberCount)
	}
	if rep.GlobalExtensions[1].AppliedMemberCount != 1 {
		t.Errorf("g2 applied count = %d want 1", rep.GlobalExtensions[1].AppliedMemberCount)
	}
}

// ---------------------------------------------------------------------------
// Consecutive local blocks both target the same next normal member and merge
// in physical order (last write wins); if the target never arrives both are
// unbound together.
// ---------------------------------------------------------------------------

func TestConsecutiveLocalBlocksChain(t *testing.T) {
	b := newBuilder()
	lA := b.addExt('x', kv{Key: "k", Value: "from-A"}, kv{Key: "only-a", Value: "yes"})
	lB := b.addExt('x', kv{Key: "k", Value: "from-B"}, kv{Key: "name", Value: "chained.txt"})
	b.addNormal("header.txt", []byte("chain"), 1)
	b.endMarker(1)
	s := b.build()

	rep := readBytes(t, s.Data)
	if len(rep.Members) != 1 || len(rep.Unbound) != 0 {
		t.Fatalf("members=%d unbound=%+v", len(rep.Members), rep.Unbound)
	}
	m := rep.Members[0]
	if m.Name != "chained.txt" {
		t.Errorf("chained name = %q", m.Name)
	}
	if m.Extra["k"] != "from-B" || m.Extra["only-a"] != "yes" {
		t.Errorf("chain merge wrong: %+v", m.Extra)
	}
	if len(m.LocalExtensions) != 2 {
		t.Fatalf("member should carry both local blocks, got %d", len(m.LocalExtensions))
	}
	if m.LocalExtensions[0] != nil && m.LocalExtensions[0].HeaderOffset != lA.HeaderOff {
		t.Error("first local block reference wrong")
	}
	if m.LocalExtensions[1].HeaderOffset != lB.HeaderOff {
		t.Error("second local block reference wrong")
	}
	if o := m.Fields["k"]; o.EntryIndex != 0 || o.HeaderOffset != lB.HeaderOff || o.Value != "from-B" {
		t.Errorf("final k must originate from last record of lB: %+v", o)
	}

	// Cut after lB: neither local ever reaches a member.
	cut := int(lB.End)
	rep2 := readTruncLike(t, s.Data, cut)
	if len(rep2.Members) != 0 {
		t.Fatalf("no member should be confirmed, got %d", len(rep2.Members))
	}
	var missing int
	for _, u := range rep2.Unbound {
		if u.Reason == blockarc.ReasonMissingTarget && u.Kind == blockarc.ExtensionLocal {
			missing++
		}
	}
	if missing != 2 {
		t.Fatalf("expected both consecutive locals unbound, got %d (%+v)", missing, rep2.Unbound)
	}
}

// readTruncLike reads a prefix of data without the truncation-fixture helper.
func readTruncLike(t *testing.T, full []byte, cut int) *blockarc.Report {
	t.Helper()
	if cut > len(full) {
		cut = len(full)
	}
	rep, err := blockarc.ReadArchive(bytes.NewReader(append([]byte(nil), full[:cut]...)))
	if err != nil {
		t.Fatalf("prefix read at %d: %v", cut, err)
	}
	return rep
}

// ---------------------------------------------------------------------------
// Physical padding boundaries across content sizes.
// ---------------------------------------------------------------------------

func TestContentSizePaddingBoundaries(t *testing.T) {
	for _, sz := range []int{0, 1, 13, 511, 512, 513, 1024, 1025, 4096} {
		t.Run(fmt.Sprintf("size-%d", sz), func(t *testing.T) {
			content := make([]byte, sz)
			for i := range content {
				content[i] = byte(i*7 + 1)
			}
			b := newBuilder()
			n := b.addNormal("f.bin", content, 1)
			endOff := b.endMarker(1)
			s := b.build()

			rep := readBytes(t, s.Data)
			if len(rep.Members) != 1 || rep.Truncated {
				t.Fatalf("sz=%d report members=%d trunc=%v unbound=%+v", sz, len(rep.Members), rep.Truncated, rep.Unbound)
			}
			m := rep.Members[0]
			if m.ContentRange.Length() != int64(sz) {
				t.Fatalf("content range length %d want %d", m.ContentRange.Length(), sz)
			}
			wantEnd := n.HeaderOff + blockarc.BlockSize + int64(sz) + int64((blockarc.BlockSize-sz%blockarc.BlockSize)%blockarc.BlockSize)
			if m.RecordRange.End != wantEnd || endOff != wantEnd {
				t.Fatalf("record end=%d want %d (endOff=%d)", m.RecordRange.End, wantEnd, endOff)
			}
			got := s.Data[m.ContentRange.Start:m.ContentRange.End]
			if !bytes.Equal(got, content) {
				t.Fatalf("content window mismatch for size %d", sz)
			}
		})
	}
}

// ---------------------------------------------------------------------------
// Truncation matrix on one rich fixture.
// ---------------------------------------------------------------------------

type truncFixture struct {
	s        *sample
	g0       *builtRecord
	n0       *builtRecord
	l1       *builtRecord
	n1       *builtRecord
	endOff   int64
	content1 []byte
}

func buildTruncFixture(t *testing.T) *truncFixture {
	t.Helper()
	b := newBuilder()
	g0 := b.addExt('g', kv{Key: "case", Value: "EXHIBIT-A"}, kv{Key: "gkey", Value: "g0-value"})
	n0 := b.addNormal("first.txt", []byte("FIRST-CONTENT"), 1000)
	l1 := b.addExt('x',
		kv{Key: "name", Value: "second-renamed.txt"},
		kv{Key: "lkey", Value: "local1-value"},
	)
	content1 := bytes.Repeat([]byte("SECOND-CONTENT-DATA-"), 20) // 400 bytes
	n1 := b.addNormal("second.txt", content1, 2000)
	endOff := b.endMarker(1)
	s := b.build()
	return &truncFixture{s: s, g0: g0, n0: n0, l1: l1, n1: n1, endOff: endOff, content1: content1}
}

func readTrunc(t *testing.T, f *truncFixture, cut int) *blockarc.Report {
	t.Helper()
	data := truncateSample(f.s, cut)
	rep, err := blockarc.ReadArchive(bytes.NewReader(data))
	if err != nil {
		t.Fatalf("truncated read at cut %d returned hard error: %v", cut, err)
	}
	return rep
}

func findUnboundReason(rep *blockarc.Report, reason string) *blockarc.UnboundExtension {
	for _, u := range rep.Unbound {
		if u.Reason == reason {
			return u
		}
	}
	return nil
}

func TestTruncationMatrix(t *testing.T) {
	f := buildTruncFixture(t)
	fullLen := len(f.s.Data)
	if f.endOff+blockarc.BlockSize != int64(fullLen) {
		t.Fatalf("fixture layout wrong: endOff=%d len=%d", f.endOff, fullLen)
	}

	t.Run("cut-inside-global-header", func(t *testing.T) {
		cut := int(f.g0.HeaderOff + 100)
		rep := readTrunc(t, f, cut)
		if !rep.Truncated || len(rep.Members) != 0 {
			t.Fatalf("trunc=%v members=%d", rep.Truncated, len(rep.Members))
		}
		u := findUnboundReason(rep, blockarc.ReasonTruncatedHeader)
		if u == nil || u.Offset != f.g0.HeaderOff {
			t.Fatalf("missing truncated-header unbound: %+v", rep.Unbound)
		}
		if rep.BytesRead != int64(cut) {
			t.Errorf("BytesRead=%d want %d", rep.BytesRead, cut)
		}
	})

	t.Run("cut-inside-global-payload", func(t *testing.T) {
		cut := int(f.g0.PayloadOff + 5)
		rep := readTrunc(t, f, cut)
		if !rep.Truncated || len(rep.Members) != 0 {
			t.Fatalf("trunc=%v members=%d", rep.Truncated, len(rep.Members))
		}
		u := findUnboundReason(rep, blockarc.ReasonTruncatedPayload)
		if u == nil || u.Kind != blockarc.ExtensionGlobal || u.Block == nil || !u.Block.Truncated {
			t.Fatalf("bad global payload unbound: %+v", rep.Unbound)
		}
	})

	t.Run("cut-after-global-record-no-member", func(t *testing.T) {
		cut := int(f.g0.End)
		rep := readTrunc(t, f, cut)
		if len(rep.Members) != 0 {
			t.Fatalf("expected no confirmed members, got %v", memberNames(rep))
		}
		u := findUnboundReason(rep, blockarc.ReasonGlobalUnapplied)
		if u == nil || u.Block != rep.GlobalExtensions[0] {
			t.Fatalf("expected unapplied g0 block: unbound=%+v globals=%+v", rep.Unbound, rep.GlobalExtensions)
		}
	})

	t.Run("cut-after-first-member-keeps-it-with-global-provenance", func(t *testing.T) {
		cut := int(f.n0.End)
		rep := readTrunc(t, f, cut)
		if rep.Truncated {
			t.Fatalf("boundary cut after complete member should not be reader-detected truncation: unbound=%+v", rep.Unbound)
		}
		if len(rep.Members) != 1 || rep.Members[0].Name != "first.txt" {
			t.Fatalf("members=%+v", rep.Members)
		}
		if len(rep.Unbound) != 0 {
			t.Fatalf("no extension should be unbound: %+v", rep.Unbound)
		}
		m0 := rep.Members[0]
		if m0.Extra["case"] != "EXHIBIT-A" || m0.Extra["gkey"] != "g0-value" {
			t.Errorf("global defaults missing on confirmed member: %+v", m0.Extra)
		}
		if o := m0.Fields["case"]; o.Kind != blockarc.OriginGlobalExt || o.HeaderOffset != f.g0.HeaderOff {
			t.Errorf("case provenance wrong: %+v", o)
		}
		foundWarning := false
		for _, w := range rep.Warnings {
			if strings.Contains(w, "end marker") {
				foundWarning = true
			}
		}
		if !foundWarning {
			t.Errorf("expected no-end-marker warning, got %v", rep.Warnings)
		}
	})

	t.Run("cut-inside-local-header-typeflag-visible", func(t *testing.T) {
		cut := int(f.l1.HeaderOff + 300)
		rep := readTrunc(t, f, cut)
		if len(rep.Members) != 1 || rep.Members[0].Name != "first.txt" {
			t.Fatalf("n0 must remain confirmed: %+v", rep.Members)
		}
		u := findUnboundReason(rep, blockarc.ReasonTruncatedHeader)
		if u == nil || u.Kind != blockarc.ExtensionLocal || u.Offset != f.l1.HeaderOff {
			t.Fatalf("expected identifiable truncated local header: %+v", rep.Unbound)
		}
	})

	t.Run("cut-inside-local-payload-after-one-entry", func(t *testing.T) {
		cut := int(f.l1.PayloadOff + int64(f.l1.Entries[0].Length) + 3)
		rep := readTrunc(t, f, cut)
		if len(rep.Members) != 1 {
			t.Fatalf("n0 must remain confirmed")
		}
		u := findUnboundReason(rep, blockarc.ReasonTruncatedPayload)
		if u == nil || u.Kind != blockarc.ExtensionLocal || u.Block == nil {
			t.Fatalf("expected truncated local payload unbound: %+v", rep.Unbound)
		}
		if len(u.Block.Entries) != 1 || u.Block.Entries[0].Key != "name" ||
			u.Block.Entries[0].Value != "second-renamed.txt" {
			t.Fatalf("best-effort entries wrong: %+v", u.Block.Entries)
		}
	})

	t.Run("cut-after-local-record-missing-target", func(t *testing.T) {
		cut := int(f.l1.End)
		rep := readTrunc(t, f, cut)
		if !rep.Truncated {
			t.Fatal("expected truncated flag for stranded local")
		}
		if len(rep.Members) != 1 || rep.Members[0].Name != "first.txt" {
			t.Fatalf("only n0 confirmed: %+v", rep.Members)
		}
		u := findUnboundReason(rep, blockarc.ReasonMissingTarget)
		if u == nil || u.Block == nil || u.Block.BindMemberIndex != -1 {
			t.Fatalf("expected missing-target local block: %+v", rep.Unbound)
		}
		if len(u.Block.Entries) != 2 || u.Block.Entries[1].Value != "local1-value" {
			t.Fatalf("stranded local entries incomplete: %+v", u.Block.Entries)
		}
		// g0 did bind n0, so it must not appear as unapplied.
		if findUnboundReason(rep, blockarc.ReasonGlobalUnapplied) != nil {
			t.Fatalf("g0 already bound to n0 and must not be unbound: %+v", rep.Unbound)
		}
	})

	t.Run("cut-inside-second-member-header-strands-local", func(t *testing.T) {
		cut := int(f.n1.HeaderOff + 200)
		rep := readTrunc(t, f, cut)
		if len(rep.Members) != 1 {
			t.Fatalf("n1 header incomplete => only n0 confirmed: %+v", memberNames(rep))
		}
		u := findUnboundReason(rep, blockarc.ReasonTargetIncomplete)
		if u == nil || u.Block == nil || u.Block.Kind != blockarc.ExtensionLocal ||
			u.Block.Entries[0].Value != "second-renamed.txt" {
			t.Fatalf("l1 should be listed target-incomplete: %+v", rep.Unbound)
		}
	})

	t.Run("cut-inside-second-member-content", func(t *testing.T) {
		cut := int(f.n1.PayloadOff + 50)
		rep := readTrunc(t, f, cut)
		if len(rep.Members) != 1 || rep.Members[0].Name != "first.txt" {
			t.Fatalf("n1 content truncated => n1 not confirmed: %+v", memberNames(rep))
		}
		u := findUnboundReason(rep, blockarc.ReasonTargetIncomplete)
		if u == nil {
			t.Fatalf("l1 must be unbound target-incomplete: %+v", rep.Unbound)
		}
		for _, m := range rep.Members {
			if m.Name == "second-renamed.txt" {
				t.Fatal("truncated member must not be emitted under extension name")
			}
		}
	})

	t.Run("cut-during-second-member-padding", func(t *testing.T) {
		cut := int(f.n1.PayloadOff + f.n1.Size + 10)
		rep := readTrunc(t, f, cut)
		if len(rep.Members) != 1 {
			t.Fatalf("padding truncation must keep n1 unconfirmed: %+v", memberNames(rep))
		}
		if findUnboundReason(rep, blockarc.ReasonTargetIncomplete) == nil {
			t.Fatalf("expected target-incomplete local: %+v", rep.Unbound)
		}
	})

	t.Run("cut-after-second-member-before-end-marker-both-confirmed", func(t *testing.T) {
		cut := int(f.n1.End)
		rep := readTrunc(t, f, cut)
		if rep.Truncated || rep.EndMarker {
			t.Fatalf("boundary-complete prefix: trunc=%v end=%v", rep.Truncated, rep.EndMarker)
		}
		if len(rep.Members) != 2 {
			t.Fatalf("both fully read members must be confirmed: %+v", memberNames(rep))
		}
		m1 := rep.Members[1]
		if m1.Name != "second-renamed.txt" {
			t.Errorf("n1 effective name = %q", m1.Name)
		}
		if m1.HeaderName != "second.txt" {
			t.Errorf("raw header name = %q", m1.HeaderName)
		}
		if len(m1.LocalExtensions) != 1 || m1.LocalExtensions[0].BindMemberIndex != 1 {
			t.Errorf("l1 should bind confirmed n1 index1: %+v", m1.LocalExtensions)
		}
		if m1.RecordRange.End != f.n1.End || m1.RecordRange.End != int64(cut) {
			t.Errorf("n1 record end %d != cut %d", m1.RecordRange.End, cut)
		}
		if len(rep.Unbound) != 0 {
			t.Errorf("no unbound expected: %+v", rep.Unbound)
		}
	})

	t.Run("cut-inside-zero-end-marker-records-complete", func(t *testing.T) {
		cut := int(f.endOff + 100)
		rep := readTrunc(t, f, cut)
		if rep.Truncated || !rep.EndMarker {
			t.Fatalf("partial all-zero marker is a benign end: trunc=%v end=%v", rep.Truncated, rep.EndMarker)
		}
		if len(rep.Members) != 2 || len(rep.Unbound) != 0 {
			t.Fatalf("both members confirmed, no unbound: members=%d unbound=%+v", len(rep.Members), rep.Unbound)
		}
		if rep.BytesRead != int64(cut) {
			t.Errorf("BytesRead=%d want %d", rep.BytesRead, cut)
		}
	})

	t.Run("full-fixture", func(t *testing.T) {
		rep := readBytes(t, f.s.Data)
		if rep.Truncated || !rep.EndMarker || len(rep.Members) != 2 || len(rep.Unbound) != 0 {
			t.Fatalf("full fixture wrong: %+v", rep)
		}
	})

	// Universal invariants across every cut length used above.
	cuts := []int{
		int(f.g0.HeaderOff + 100), int(f.g0.PayloadOff + 5), int(f.g0.End),
		int(f.n0.End), int(f.l1.HeaderOff + 300),
		int(f.l1.PayloadOff + int64(f.l1.Entries[0].Length) + 3), int(f.l1.End),
		int(f.n1.HeaderOff + 200), int(f.n1.PayloadOff + 50),
		int(f.n1.PayloadOff + f.n1.Size + 10), int(f.n1.End), int(f.endOff + 100),
		fullLen,
	}
	for _, cut := range cuts {
		data := truncateSample(f.s, cut)
		rep, err := blockarc.ReadArchive(bytes.NewReader(data))
		if err != nil {
			t.Fatalf("cut=%d hard error: %v", cut, err)
		}
		if rep.BytesRead > int64(len(data)) {
			t.Errorf("cut=%d BytesRead %d exceeds prefix %d", cut, rep.BytesRead, len(data))
		}
		for _, m := range rep.Members {
			if m.RecordRange.End > int64(len(data)) {
				t.Errorf("cut=%d member %d range end %d beyond prefix", cut, m.Index, m.RecordRange.End)
			}
			for _, o := range m.Origins {
				if o.HeaderOffset >= int64(len(data)) && o.Kind != blockarc.OriginNormalHeader {
					t.Errorf("cut=%d origin header offset beyond prefix: %+v", cut, o)
				}
			}
		}
	}
}

// ---------------------------------------------------------------------------
// Exhibit isolation: unbound extensions from one exhibit never leak into
// another, including via ReadFile across two files.
// ---------------------------------------------------------------------------

func TestUnboundExtensionsDoNotCarryBetweenExhibits(t *testing.T) {
	// Exhibit A: a local extension fully present but its target member never
	// arrives (archive cut right after the local record).
	bA := newBuilder()
	lA := bA.addExt('x',
		kv{Key: "secret-key", Value: "A-ONLY-VALUE"},
		kv{Key: "name", Value: "A-target-name.txt"},
	)
	sA := bA.build()
	cutA := int(lA.End)

	repA, err := blockarc.ReadExhibit("exhibit-A", bytes.NewReader(truncateSample(sA, cutA)))
	if err != nil {
		t.Fatal(err)
	}
	if len(repA.Unbound) != 1 || repA.Unbound[0].Reason != blockarc.ReasonMissingTarget {
		t.Fatalf("A should have exactly one missing-target unbound: %+v", repA.Unbound)
	}
	if !strings.Contains(repA.Unbound[0].Block.Entries[0].Value, "A-ONLY-VALUE") {
		t.Fatalf("A unbound entry content wrong: %+v", repA.Unbound[0].Block.Entries)
	}
	jsA, _ := json.Marshal(repA)
	if !bytes.Contains(jsA, []byte("A-ONLY-VALUE")) {
		t.Fatal("A report should contain its own unbound value for review")
	}

	// Exhibit B: complete archive that happens to use the same key name.
	bB := newBuilder()
	bB.addExt('g', kv{Key: "secret-key", Value: "B-VALUE"})
	bB.addNormal("B.txt", []byte("B-body"), 5000)
	bB.endMarker(1)
	sB := bB.build()

	repB := readExhibit(t, "exhibit-B", sB.Data)
	if repB.ExhibitID != "exhibit-B" {
		t.Errorf("ExhibitID = %q", repB.ExhibitID)
	}
	if repB.Truncated || len(repB.Unbound) != 0 || len(repB.Members) != 1 {
		t.Fatalf("B should be clean: trunc=%v unbound=%+v members=%d", repB.Truncated, repB.Unbound, len(repB.Members))
	}
	mB := repB.Members[0]
	if mB.Name != "B.txt" || mB.ExhibitID != "exhibit-B" {
		t.Errorf("B member identity wrong: %+v", mB)
	}
	if mB.Extra["secret-key"] != "B-VALUE" {
		t.Errorf("B secret-key = %q, want B-VALUE (no carry-over from A)", mB.Extra["secret-key"])
	}
	jsB, _ := json.Marshal(repB)
	if bytes.Contains(jsB, []byte("A-ONLY-VALUE")) || bytes.Contains(jsB, []byte("A-target-name")) {
		t.Fatalf("exhibit A material leaked into exhibit B report:\n%s", jsB)
	}

	// Same guarantee through ReadFile on two separate local evidence files.
	dir := t.TempDir()
	pathA := filepath.Join(dir, "exhibit-A.bar")
	pathB := filepath.Join(dir, "exhibit-B.bar")
	if err := os.WriteFile(pathA, truncateSample(sA, cutA), 0o600); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(pathB, sB.Data, 0o600); err != nil {
		t.Fatal(err)
	}
	fileA, err := blockarc.ReadFile(pathA)
	if err != nil {
		t.Fatalf("ReadFile A: %v", err)
	}
	fileB, err := blockarc.ReadFile(pathB)
	if err != nil {
		t.Fatalf("ReadFile B: %v", err)
	}
	if fileA.ExhibitID != pathA || len(fileA.Unbound) != 1 {
		t.Errorf("file A report wrong: id=%q unbound=%+v", fileA.ExhibitID, fileA.Unbound)
	}
	if fileB.ExhibitID != pathB || len(fileB.Unbound) != 0 || len(fileB.Members) != 1 {
		t.Errorf("file B report wrong: id=%q unbound=%+v members=%d", fileB.ExhibitID, fileB.Unbound, len(fileB.Members))
	}
	if fileB.Members[0].Extra["secret-key"] != "B-VALUE" {
		t.Errorf("file B key contaminated: %q", fileB.Members[0].Extra["secret-key"])
	}
	if _, err := blockarc.ReadFile(filepath.Join(dir, "does-not-exist.bar")); err == nil {
		t.Error("ReadFile on missing path should return an error")
	}
}

// ---------------------------------------------------------------------------
// Hard malformed inputs are errors, while empty/zero-block inputs are defined.
// ---------------------------------------------------------------------------

func TestMalformedHeadersReturnInvalidArchive(t *testing.T) {
	b := newBuilder()
	b.addNormal("x.txt", []byte("abc"), 1)
	b.endMarker(1)
	s := b.build()

	badMagic := append([]byte(nil), s.Data...)
	badMagic[257] = 'X'
	if _, err := blockarc.ReadArchive(bytes.NewReader(badMagic)); !errors.Is(err, blockarc.ErrInvalidArchive) {
		t.Fatalf("bad magic err = %v, want errors.Is ErrInvalidArchive", err)
	}

	badChecksum := append([]byte(nil), s.Data...)
	badChecksum[0] = 'Y' // mutates the name field; checksum no longer matches
	if _, err := blockarc.ReadArchive(bytes.NewReader(badChecksum)); !errors.Is(err, blockarc.ErrInvalidArchive) {
		t.Fatalf("bad checksum err = %v, want ErrInvalidArchive", err)
	}

	// A complete extension block whose payload is not length-framed.
	b2 := newBuilder()
	b2.addRecord('x', "pax-local", 0, []byte("this-is-not-a-pax-record\n"), false)
	b2.endMarker(1)
	s2 := b2.build()
	if _, err := blockarc.ReadArchive(bytes.NewReader(s2.Data)); !errors.Is(err, blockarc.ErrInvalidArchive) {
		t.Fatalf("malformed pax err = %v, want ErrInvalidArchive", err)
	}
}

// prefixThenError serves the first limit bytes of data faithfully and then
// returns a non-EOF I/O error, simulating a failing local read.
type prefixThenError struct {
	data  []byte
	off   int
	limit int
	err   error
}

func (r *prefixThenError) Read(p []byte) (int, error) {
	if r.off >= r.limit {
		return 0, r.err
	}
	avail := r.limit - r.off
	if len(p) > avail {
		p = p[:avail]
	}
	n := copy(p, r.data[r.off:])
	r.off += n
	return n, nil
}

var errSimulatedIO = errors.New("simulated local I/O failure")

func TestNonEOFReadFailureIsHardError(t *testing.T) {
	content := bytes.Repeat([]byte("content-bytes-"), 8) // 14*8=112
	b := newBuilder()
	b.addNormal("io.txt", content, 1)
	b.endMarker(1)
	s := b.build()

	// Header (512 bytes) is fully served; the failure lands inside content.
	reader := &prefixThenError{data: s.Data, limit: blockarc.BlockSize + 40, err: errSimulatedIO}
	rep, err := blockarc.ReadArchive(reader)
	if err == nil {
		t.Fatalf("expected hard I/O error, report=%+v", rep)
	}
	if !errors.Is(err, errSimulatedIO) {
		t.Fatalf("error should wrap the underlying I/O failure, got %v", err)
	}
	if errors.Is(err, blockarc.ErrInvalidArchive) {
		t.Fatalf("I/O failure must not be classified as an invalid archive: %v", err)
	}
}

func TestEmptyAndZeroBlockInputs(t *testing.T) {
	rep, err := blockarc.ReadArchive(bytes.NewReader(nil))
	if err != nil {
		t.Fatal(err)
	}
	if rep.Truncated || rep.EndMarker || len(rep.Members) != 0 || rep.BytesRead != 0 {
		t.Fatalf("empty input report wrong: %+v", rep)
	}
	if len(rep.Warnings) != 1 || !strings.Contains(rep.Warnings[0], "end marker") {
		t.Errorf("empty input should warn about missing end marker: %v", rep.Warnings)
	}

	zero := make([]byte, blockarc.BlockSize)
	rep2 := readBytes(t, zero)
	if !rep2.EndMarker || rep2.Truncated || len(rep2.Members) != 0 || len(rep2.Warnings) != 0 {
		t.Fatalf("single zero block should be a clean end marker: %+v", rep2)
	}
}

// ---------------------------------------------------------------------------
// Time fraction and alias keys are accepted and provenanced.
// ---------------------------------------------------------------------------

func TestTimeFractionAndPathAlias(t *testing.T) {
	b := newBuilder()
	b.addExt('x',
		kv{Key: "path", Value: "alias/path-name.txt"},
		kv{Key: "mtime", Value: "1700000000.500000000"},
	)
	b.addNormal("header.txt", []byte("x"), 0)
	b.endMarker(1)
	s := b.build()

	rep := readBytes(t, s.Data)
	m := rep.Members[0]
	if m.Name != "alias/path-name.txt" {
		t.Errorf("path alias name = %q", m.Name)
	}
	if m.ModTime.Unix() != 1700000000 || m.ModTime.Nanosecond() != 500000000 {
		t.Errorf("fractional time = %v", m.ModTime)
	}
	o := m.Fields[blockarc.FieldModTime]
	if o.OriginalKey != "mtime" || o.Kind != blockarc.OriginLocalExt {
		t.Errorf("time origin wrong: %+v", o)
	}
	on := m.Fields[blockarc.FieldName]
	if on.OriginalKey != "path" {
		t.Errorf("name original key should be path: %+v", on)
	}
}

// TestExtensionSizeOverrideProvenance locks the contract that physical ranges
// are framed by the normal header's own Size field, while the effective Size
// metadata can still be overridden by an extension record with its own
// provenance.
func TestExtensionSizeOverrideProvenance(t *testing.T) {
	actualContent := []byte("twelve bytes") // 12 bytes, header-declared physical payload
	b := newBuilder()
	l := b.addExt('x', kv{Key: "size", Value: "77"})
	n := b.addNormal("sized.txt", actualContent, 42)
	b.endMarker(1)
	s := b.build()

	rep := readBytes(t, s.Data)
	m := rep.Members[0]
	if m.Size != 77 {
		t.Errorf("effective Size = %d, want extension override 77", m.Size)
	}
	os_ := m.Fields[blockarc.FieldSize]
	if os_.Kind != blockarc.OriginLocalExt || os_.EntryIndex != 0 ||
		os_.HeaderOffset != l.HeaderOff || os_.FieldOffset != l.Entries[0].Offset ||
		os_.Value != "77" {
		t.Errorf("size override origin wrong: %+v", os_)
	}
	// The physical content window still follows the header Size (12 bytes) and
	// points at the actual on-disk content.
	if m.HeaderSize != int64(len(actualContent)) {
		t.Errorf("header size = %d", m.HeaderSize)
	}
	if m.ContentRange.Length() != int64(len(actualContent)) {
		t.Errorf("physical content length = %d want %d", m.ContentRange.Length(), len(actualContent))
	}
	if got := s.Data[m.ContentRange.Start:m.ContentRange.End]; !bytes.Equal(got, actualContent) {
		t.Errorf("physical content window mismatch: %q", got)
	}
	if m.RecordRange.End != n.End {
		t.Errorf("record range end %d != builder end %d", m.RecordRange.End, n.End)
	}
}
