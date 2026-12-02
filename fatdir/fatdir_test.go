package fatdir

import (
	"strings"
	"testing"
	"unicode/utf16"
)

// ---- synthetic FAT directory image builders (local test data only) ----

func sfnField(name, ext string) []byte {
	f := make([]byte, 11)
	for i := range f {
		f[i] = 0x20
	}
	copy(f[0:], name)
	copy(f[8:], ext)
	return f
}

func sfnSlot(field []byte) []byte {
	s := make([]byte, slotSize)
	copy(s[0:11], field)
	s[11] = 0x20 // archive attribute, not LFN
	return s
}

func lfnSlot(seq byte, units []uint16, checksum byte) []byte {
	if len(units) != 13 {
		panic("LFN slot must carry 13 UTF-16 units")
	}
	s := make([]byte, slotSize)
	s[0] = seq
	s[11] = lfnAttr
	s[13] = checksum
	for i, start := range lfnPairStarts {
		s[start] = byte(units[i])
		s[start+1] = byte(units[i] >> 8)
	}
	return s
}

func buildLFNSlots(name string, checksum byte) [][]byte {
	u := utf16.Encode([]rune(name))
	units := append(append([]uint16{}, u...), 0x0000)
	for len(units)%13 != 0 {
		units = append(units, 0xFFFF)
	}
	n := len(units) / 13
	slots := make([][]byte, n)
	for k := 0; k < n; k++ {
		// Logical chunk 0 holds the first 13 characters and is the terminal
		// LFN entry: ordinal 1 with 0x40. Ordinal numbers grow with chunks.
		chunk := units[k*13 : (k+1)*13]
		seq := byte(k + 1)
		if k == 0 {
			seq |= 0x40
		}
		slots[k] = lfnSlot(seq, chunk, checksum)
	}
	// chunks are already in logical FAT order (ordinal 1|0x40 first); the
	// SFN slot follows the last LFN slot.
	return slots
}

func flatten(parts ...[]byte) []byte {
	var out []byte
	for _, p := range parts {
		out = append(out, p...)
	}
	return out
}

func fullMasks(n int) [][]byte {
	m := make([][]byte, n)
	for i := range m {
		// Allocate independently: callers mutate individual mask rows.
		m[i] = make([]byte, slotSize)
		for b := range m[i] {
			m[i][b] = 0xFF
		}
	}
	return m
}

func markDeleted(s []byte) { s[0] = 0xE5 }

func mustParse(t *testing.T, image []byte, opts ParseOptions) *Directory {
	t.Helper()
	dir, err := Parse(image, opts)
	if err != nil {
		t.Fatalf("Parse returned error: %v", err)
	}
	return dir
}

func containsNote(notes []string, sub string) bool {
	for _, n := range notes {
		if strings.Contains(n, sub) {
			return true
		}
	}
	return false
}

func findEntry(dir *Directory, slot int) *Entry {
	for i := range dir.Entries {
		if dir.Entries[i].Slot.Index == slot {
			return &dir.Entries[i]
		}
	}
	return nil
}

// ---- tests ----

func TestNormalLongNameChain(t *testing.T) {
	field := sfnField("REPORT~1", "TXT")
	sum := LFNChecksum(field)
	image := flatten(append(buildLFNSlots("Quarterly Report.txt", sum), sfnSlot(field))...)

	dir := mustParse(t, image, ParseOptions{SlotMasks: fullMasks(len(image) / slotSize)})
	if len(dir.Entries) != 1 {
		t.Fatalf("entries = %d, want 1", len(dir.Entries))
	}
	f := dir.Entries[0].Finding
	if !f.Confirmed {
		t.Fatalf("Confirmed = false, evidence=%v", f.Evidence)
	}
	if f.LongName != "Quarterly Report.txt" {
		t.Fatalf("LongName = %q", f.LongName)
	}
	if f.ShortName != "REPORT~1.TXT" {
		t.Fatalf("ShortName = %q", f.ShortName)
	}
	if len(f.LFNSlots) != 2 {
		t.Fatalf("LFNSlots = %v", f.LFNSlots)
	}
	// Two LFN slots (0..63) plus SFN slot (64..95).
	if f.LFNRange != (ByteRange{Start: 0, End: 64}) {
		t.Fatalf("LFNRange = %+v", f.LFNRange)
	}
	if f.SFNRange != (ByteRange{Start: 64, End: 96}) {
		t.Fatalf("SFNRange = %+v", f.SFNRange)
	}
	if len(f.NameFragments) != 6 {
		t.Fatalf("NameFragments count = %d, want 6 (3 per LFN slot)", len(f.NameFragments))
	}
	if f.NameFragments[0] != (ByteRange{Start: 1, End: 11}) {
		t.Fatalf("first fragment = %+v", f.NameFragments[0])
	}
	if f.NameFragments[5] != (ByteRange{Start: 60, End: 64}) {
		t.Fatalf("last fragment = %+v", f.NameFragments[5])
	}
}

func TestPlainShortNameEntry(t *testing.T) {
	field := sfnField("README", "TXT")
	image := sfnSlot(field)
	dir := mustParse(t, image, ParseOptions{SlotMasks: fullMasks(1)})
	f := dir.Entries[0].Finding
	if !f.Confirmed || f.ShortName != "README.TXT" || f.LongName != "README.TXT" {
		t.Fatalf("unexpected finding %+v", f)
	}
}

func TestSurrogatePairCrossesFragmentBoundary(t *testing.T) {
	// 12 BMP units fill the first slot; unit 13 is a high surrogate and
	// unit 14 is its low surrogate, straddling the two LFN slots.
	units := make([]uint16, 0, 14)
	for i := 0; i < 12; i++ {
		units = append(units, uint16('A'+i))
	}
	units = append(units, 0xD83D, 0xDE00) // 😀
	field := sfnField("EMOJI~1", "TXT")
	sum := LFNChecksum(field)

	raw := append([]uint16{}, units...)
	raw = append(raw, 0x0000)
	for len(raw)%13 != 0 {
		raw = append(raw, 0xFFFF)
	}
	slots := make([][]byte, len(raw)/13)
	n := len(slots)
	for k := 0; k < n; k++ {
		seq := byte(k + 1)
		if k == 0 {
			seq |= 0x40
		}
		slots[k] = lfnSlot(seq, raw[k*13:(k+1)*13], sum)
	}
	image := flatten(append(slots, sfnSlot(field))...)
	dir := mustParse(t, image, ParseOptions{SlotMasks: fullMasks(n + 1)})
	f := dir.Entries[0].Finding
	if !f.Confirmed {
		t.Fatalf("Confirmed = false, evidence=%v", f.Evidence)
	}
	want := string(rune('A')) // build expected string from runes
	want = "ABCDEFGHIJKL" + string([]rune{0x1F600})
	if f.LongName != want {
		t.Fatalf("LongName = %q, want %q", f.LongName, want)
	}
	if !containsNote(f.Evidence, "surrogate pair crosses the LFN fragment boundary") {
		t.Fatalf("missing cross-fragment surrogate evidence: %v", f.Evidence)
	}
}

func TestDeletedChainRecoveredWithFirstByteSet(t *testing.T) {
	field := sfnField("NOTES~1", "TXT")
	sum := LFNChecksum(field)
	lfn := buildLFNSlots("meeting notes.txt", sum)
	sfn := sfnSlot(field)
	for _, s := range lfn {
		markDeleted(s)
	}
	markDeleted(sfn)
	image := flatten(append(lfn, sfn)...)
	n := len(image) / slotSize

	dir := mustParse(t, image, ParseOptions{
		SlotMasks:        fullMasks(n),
		FirstByteChoices: map[int][]byte{n - 1: {'N', 'X', 'Z'}},
	})
	if len(dir.Residuals) != 0 {
		t.Fatalf("unexpected residuals: %+v", dir.Residuals)
	}
	f := dir.Entries[0].Finding
	if !f.Confirmed {
		t.Fatalf("Confirmed = false, evidence=%v", f.Evidence)
	}
	if f.LongName != "meeting notes.txt" {
		t.Fatalf("LongName = %q", f.LongName)
	}
	if f.ShortName != "?OTES~1.TXT" {
		t.Fatalf("ShortName = %q", f.ShortName)
	}
	if len(f.ShortNameCandidates) != 1 || f.ShortNameCandidates[0] != "NOTES~1.TXT" {
		t.Fatalf("ShortNameCandidates = %v", f.ShortNameCandidates)
	}
	if !containsNote(f.Evidence, "ordinal sequence and terminal flag were destroyed") {
		t.Fatalf("missing deletion evidence note: %v", f.Evidence)
	}
}

func TestDeletedChainNoMatchingChecksumBecomesResidual(t *testing.T) {
	field := sfnField("NOTES~1", "TXT")
	sum := LFNChecksum(field)
	lfn := buildLFNSlots("meeting notes.txt", sum)
	sfn := sfnSlot(field)
	for _, s := range lfn {
		markDeleted(s)
	}
	markDeleted(sfn)
	image := flatten(append(lfn, sfn)...)
	n := len(image) / slotSize

	// None of the allowed first bytes reproduces sum.
	dir := mustParse(t, image, ParseOptions{
		SlotMasks:        fullMasks(n),
		FirstByteChoices: map[int][]byte{n - 1: {'X', 'Y', 'Z'}},
	})
	if len(dir.Residuals) != 1 {
		t.Fatalf("residuals = %d, want 1", len(dir.Residuals))
	}
	if dir.Residuals[0].Assembled != "meeting notes.txt" {
		t.Fatalf("residual text = %q", dir.Residuals[0].Assembled)
	}
	if !containsNote(dir.Residuals[0].Evidence, "checksum condition fails") {
		t.Fatalf("residual evidence = %v", dir.Residuals[0].Evidence)
	}
}

func TestChecksumCollisionTwoShortNameCandidates(t *testing.T) {
	field1 := sfnField("ALPHA~1", "TXT")
	target := LFNChecksum(field1)

	// Build a second, different 11-byte SFN field with the same checksum by
	// varying bytes after position 0; the checksum covers all 11 bytes, so a
	// collision is not generally reachable through the first byte alone.
	field2Base := sfnField("BETA~2", "DAT")
	var field2 []byte
	var second byte
	found := false
search:
	for pos := 1; pos < sfnNameLen; pos++ {
		orig := field2Base[pos]
		for b := byte(0x20); b <= 0x7E; b++ {
			if b == orig {
				continue
			}
			work := append([]byte(nil), field2Base...)
			work[pos] = b
			if LFNChecksum(work) == target {
				field2 = work
				second = work[0]
				found = true
				break search
			}
		}
	}
	if !found {
		t.Fatal("could not synthesize a checksum collision")
	}

	lfn := buildLFNSlots("collided long name.txt", target)
	sfn1 := sfnSlot(field1)
	sfn2 := sfnSlot(field2)
	for _, s := range lfn {
		markDeleted(s)
	}
	markDeleted(sfn1)
	markDeleted(sfn2)
	image := flatten(append(append(lfn, sfn1), sfn2)...)
	n := len(image) / slotSize
	firstSFN, secondSFN := n-2, n-1

	dir := mustParse(t, image, ParseOptions{
		SlotMasks: fullMasks(n),
		FirstByteChoices: map[int][]byte{
			firstSFN:  {'A', 'Q'},
			secondSFN: {second, 'W'},
		},
	})
	e := findEntry(dir, firstSFN)
	if e == nil {
		t.Fatal("adjacent SFN entry missing")
	}
	f := e.Finding
	if f.Confirmed {
		t.Fatal("collision finding must not be confirmed")
	}
	if !containsNote(f.Evidence, "checksum collision") {
		t.Fatalf("collision note missing: %v", f.Evidence)
	}
	if len(f.OwnerCandidates) != 2 {
		t.Fatalf("OwnerCandidates = %d, want 2: %+v", len(f.OwnerCandidates), f.OwnerCandidates)
	}
	adj, nonAdj := 0, 0
	for _, c := range f.OwnerCandidates {
		if c.Adjacent {
			adj++
			if c.SlotIndex != firstSFN {
				t.Fatalf("adjacent candidate slot = %d", c.SlotIndex)
			}
		} else {
			nonAdj++
			if c.SlotIndex != secondSFN {
				t.Fatalf("non-adjacent candidate slot = %d", c.SlotIndex)
			}
		}
		if c.Checksum != target {
			t.Fatalf("candidate checksum = %d", c.Checksum)
		}
	}
	if adj != 1 || nonAdj != 1 {
		t.Fatalf("adjacent=%d nonAdjacent=%d", adj, nonAdj)
	}
	if findEntry(dir, secondSFN) == nil {
		t.Fatal("second SFN should still be reported as its own entry")
	}
}

func TestOccupiedSlotForbidsBridgingTwoResiduals(t *testing.T) {
	fieldA := sfnField("OLDFILE", "TXT")
	sumA := LFNChecksum(fieldA)
	lfnA := buildLFNSlots("old residual fragment", sumA)
	for _, s := range lfnA {
		markDeleted(s)
	}
	liveField := sfnField("NEWFILE", "TXT")
	live := sfnSlot(liveField)

	fieldB := sfnField("LATER~1", "TXT")
	sumB := LFNChecksum(fieldB)
	lfnB := buildLFNSlots("later orphan fragment", sumB)
	for _, s := range lfnB {
		markDeleted(s)
	}

	image := flatten(lfnA...)
	image = append(image, live...)
	image = append(image, flatten(lfnB...)...)
	n := len(image) / slotSize
	dir := mustParse(t, image, ParseOptions{SlotMasks: fullMasks(n)})

	// No residual run may span the live SFN slot, and the two residual texts
	// must remain separate findings rather than one joined name.
	for _, r := range dir.Residuals {
		for _, idx := range r.LFNSlots {
			if idx == len(lfnA) {
				t.Fatalf("residual %v bridged into occupied slot", r.LFNSlots)
			}
		}
		if strings.Contains(r.Assembled, "old residual fragmentlater orphan") {
			t.Fatal("two residual fragments were illegally concatenated")
		}
		if strings.Contains(r.Assembled, "orphan fragment") &&
			strings.Contains(r.Assembled, "old residual") {
			t.Fatal("one residual contains text from both sides of the occupied slot")
		}
	}
	liveEntry := findEntry(dir, len(lfnA))
	if liveEntry == nil || liveEntry.Finding.ShortName != "NEWFILE.TXT" {
		t.Fatalf("live occupying entry not preserved: %+v", liveEntry)
	}
	if len(dir.Residuals) != 2 {
		t.Fatalf("residuals = %d, want 2 separated runs", len(dir.Residuals))
	}
}

func TestFreeSlotAlsoInterruptsDeletedChain(t *testing.T) {
	field := sfnField("FREETST", "TXT")
	sum := LFNChecksum(field)
	lfn := buildLFNSlots("blocked by free slot", sum)
	for _, s := range lfn {
		markDeleted(s)
	}
	free := make([]byte, slotSize) // first byte 0x00
	sfn := sfnSlot(field)
	markDeleted(sfn)
	image := flatten(append(append(lfn, free), sfn)...)
	n := len(image) / slotSize
	dir := mustParse(t, image, ParseOptions{
		SlotMasks:        fullMasks(n),
		FirstByteChoices: map[int][]byte{n - 1: {'F'}},
	})
	if len(dir.Residuals) != 1 {
		t.Fatalf("residuals = %d, want 1", len(dir.Residuals))
	}
	if !containsNote(dir.Residuals[0].Evidence, "adjacency condition fails") {
		t.Fatalf("evidence = %v", dir.Residuals[0].Evidence)
	}
	if len(dir.Residuals[0].LFNSlots) != len(lfn) {
		t.Fatal("residual must contain only the pre-free-slot run")
	}
}

func TestReadMaskHidingNameAndPadding(t *testing.T) {
	field := sfnField("MASKED~1", "TXT")
	sum := LFNChecksum(field)
	lfn := buildLFNSlots("masked name", sum)
	image := flatten(append(lfn, sfnSlot(field))...)
	n := len(image) / slotSize
	masks := fullMasks(n)

	// Locate the first 0xFFFF padding unit in the assembled image so the mask
	// targets a real padding byte, not a guessed offset.
	padSlot, padUnit := -1, -1
	for si, raw := range lfn {
		for _, start := range lfnPairStarts {
			v := uint16(raw[start]) | uint16(raw[start+1])<<8
			if v == 0xFFFF && padSlot < 0 {
				padSlot, padUnit = si, start
			}
		}
	}
	if padSlot < 0 {
		t.Fatal("synthetic image missing a 0xFFFF padding unit")
	}
	// Hide both bytes of one name unit (the first name character in slot 0)
	// and both bytes of one padding unit, clearing whole mask bytes.
	masks[0][1] = 0x00
	masks[0][2] = 0x00
	masks[padSlot][padUnit] = 0x00
	masks[padSlot][padUnit+1] = 0x00

	dir := mustParse(t, image, ParseOptions{SlotMasks: masks})
	f := dir.Entries[0].Finding
	if f.Confirmed {
		t.Fatal("finding with unreadable evidence bytes must stay a candidate")
	}
	if !strings.Contains(f.LongName, "�") {
		t.Fatalf("unreadable unit should decode to U+FFFD: %q", f.LongName)
	}
	if !containsNote(f.Evidence, "unreadable UTF-16 unit") {
		t.Fatalf("missing unreadable-unit note: %v", f.Evidence)
	}
	if !containsNote(f.Evidence, "padding after terminator is unreadable") {
		t.Fatalf("missing padding note: %v", f.Evidence)
	}
	var unreadable []int
	for _, s := range dir.Slots {
		if s.Kind == SlotLFN {
			unreadable = append(unreadable, s.Unreadable...)
		}
	}
	want := []int{1, 2, padSlot*slotSize + padUnit, padSlot*slotSize + padUnit + 1}
	if len(unreadable) != len(want) {
		t.Fatalf("Unreadable = %v, want %v", unreadable, want)
	}
	for i := range want {
		if unreadable[i] != want[i] {
			t.Fatalf("Unreadable = %v, want %v", unreadable, want)
		}
	}
}

func TestLiveChecksumMismatchIsCandidate(t *testing.T) {
	field := sfnField("GOODNAME", "TXT")
	badField := sfnField("BADNAME", "TXT")
	badSum := LFNChecksum(badField)
	lfn := buildLFNSlots("good long name.txt", badSum)
	image := flatten(append(lfn, sfnSlot(field))...)
	dir := mustParse(t, image, ParseOptions{SlotMasks: fullMasks(len(image) / slotSize)})
	f := dir.Entries[0].Finding
	if f.Confirmed {
		t.Fatal("checksum mismatch must not confirm")
	}
	if !containsNote(f.Evidence, "checksum condition") {
		t.Fatalf("evidence = %v", f.Evidence)
	}
}

func TestLiveOrdinalSequenceBroken(t *testing.T) {
	field := sfnField("SEQTEST", "TXT")
	sum := LFNChecksum(field)
	lfn := buildLFNSlots("sequence broken name", sum)
	// Corrupt the sequence byte of the physically first slot while keeping it
	// a live LFN slot (attribute 0x0F intact).
	lfn[0][0] = 0x07
	image := flatten(append(lfn, sfnSlot(field))...)
	dir := mustParse(t, image, ParseOptions{SlotMasks: fullMasks(len(image) / slotSize)})
	f := dir.Entries[0].Finding
	if f.Confirmed {
		t.Fatal("broken ordinals must not confirm")
	}
	if !containsNote(f.Evidence, "does not match expected") {
		t.Fatalf("evidence = %v", f.Evidence)
	}
}

func TestBadPaddingFailsPaddingCondition(t *testing.T) {
	field := sfnField("PADTEST", "TXT")
	sum := LFNChecksum(field)
	lfn := buildLFNSlots("pad", sum)
	// Name is 3 units + null = 4 units; slot units 4..12 must be 0xFFFF.
	// Corrupt one padding unit (offset 14 holds unit index 5 in terminal slot).
	terminal := len(lfn) - 1
	lfn[terminal][15] = 0x41 // high byte -> unit != 0xFFFF
	image := flatten(append(lfn, sfnSlot(field))...)
	dir := mustParse(t, image, ParseOptions{SlotMasks: fullMasks(len(image) / slotSize)})
	f := dir.Entries[0].Finding
	if f.Confirmed {
		t.Fatal("bad padding must not confirm")
	}
	if !containsNote(f.Evidence, "padding after terminator is not 0xFFFF") {
		t.Fatalf("evidence = %v", f.Evidence)
	}
}

func TestPartialTailReportsHalfEntryBoundary(t *testing.T) {
	field := sfnField("HALFTEST", "TXT")
	image := sfnSlot(field)
	image = append(image, 0x4C, 0x00, 0x46, 0x00, 0x4E, 0x00) // 6 bytes only
	dir := mustParse(t, image, ParseOptions{SlotMasks: fullMasks(1)})
	if dir.PartialTail == nil || len(dir.PartialTail) != 6 {
		t.Fatalf("PartialTail = %v", dir.PartialTail)
	}
	if dir.PartialRange != (ByteRange{Start: 32, End: 38}) {
		t.Fatalf("PartialRange = %+v", dir.PartialRange)
	}
	last := dir.Slots[len(dir.Slots)-1]
	if last.Kind != SlotPartial {
		t.Fatalf("last slot kind = %v", last.Kind)
	}
	if !containsNote(dir.Notes, "partial slot") {
		t.Fatalf("notes = %v", dir.Notes)
	}
}

func TestInvalidMaskLengthRejected(t *testing.T) {
	if _, err := Parse(make([]byte, slotSize), ParseOptions{SlotMasks: [][]byte{make([]byte, 7)}}); err == nil {
		t.Fatal("expected error for malformed read-out mask")
	}
	if _, err := Parse(nil, ParseOptions{}); err == nil {
		t.Fatal("expected error for nil image")
	}
}

func TestDeletedSFNWithoutChoicesStaysUnrecovered(t *testing.T) {
	field := sfnField("NOCHOICE", "TXT")
	s := sfnSlot(field)
	markDeleted(s)
	dir := mustParse(t, s, ParseOptions{SlotMasks: fullMasks(1)})
	f := dir.Entries[0].Finding
	if f.Confirmed {
		t.Fatal("deleted SFN without first-byte set cannot be confirmed")
	}
	if !containsNote(f.Evidence, "cannot be recovered") {
		t.Fatalf("evidence = %v", f.Evidence)
	}
	if len(f.ShortNameCandidates) != 0 {
		t.Fatalf("candidates = %v", f.ShortNameCandidates)
	}
}

func TestMaskedChecksumAndSequenceBytesAreNotEvidence(t *testing.T) {
	field := sfnField("HIDDEN~1", "TXT")
	sum := LFNChecksum(field)
	lfn := buildLFNSlots("hidden checksum name", sum)
	image := flatten(append(lfn, sfnSlot(field))...)
	n := len(image) / slotSize
	masks := fullMasks(n)
	// Hide the checksum byte (13) of the first LFN slot and its sequence
	// byte (0). Even though the underlying image is valid, neither condition
	// can be verified, so the name stays at candidate strength.
	masks[0][13] = 0x00
	masks[0][0] = 0x00
	dir := mustParse(t, image, ParseOptions{SlotMasks: masks})
	f := dir.Entries[0].Finding
	if f.Confirmed {
		t.Fatal("masked checksum/sequence bytes must prevent confirmation")
	}
	if !containsNote(f.Evidence, "checksum byte of LFN slot 0 is unreadable") {
		t.Fatalf("missing checksum-mask note: %v", f.Evidence)
	}
	if !containsNote(f.Evidence, "sequence byte of LFN slot 0 is unreadable") {
		t.Fatalf("missing sequence-mask note: %v", f.Evidence)
	}
}

func TestDeletedRunWithAllChecksumBytesMasked(t *testing.T) {
	field := sfnField("BLIND~1", "TXT")
	sum := LFNChecksum(field)
	lfn := buildLFNSlots("blinded residual name", sum)
	sfn := sfnSlot(field)
	for _, s := range lfn {
		markDeleted(s)
	}
	markDeleted(sfn)
	image := flatten(append(lfn, sfn)...)
	n := len(image) / slotSize
	masks := fullMasks(n)
	for i := 0; i < len(lfn); i++ {
		masks[i][13] = 0x00
	}
	dir := mustParse(t, image, ParseOptions{
		SlotMasks:        masks,
		FirstByteChoices: map[int][]byte{n - 1: {'B', 'Z'}},
	})
	if len(dir.Residuals) != 1 {
		t.Fatalf("residuals = %d, want 1 unattributed run", len(dir.Residuals))
	}
	if !containsNote(dir.Residuals[0].Evidence, "no readable LFN checksum byte remains") {
		t.Fatalf("evidence = %v", dir.Residuals[0].Evidence)
	}
}

func TestEndToEndConfirmedNameWithPartialTail(t *testing.T) {
	field := sfnField("DEMO~1", "TXT")
	sum := LFNChecksum(field)
	chunk1 := []uint16{'H', 'e', 'l', 'l', 'o', ',', ' ', 'W', 'o', 'r', 'l', 'd', '!'}
	chunk2 := []uint16{0, 0xFFFF, 0xFFFF, 0xFFFF, 0xFFFF, 0xFFFF, 0xFFFF, 0xFFFF, 0xFFFF, 0xFFFF, 0xFFFF, 0xFFFF, 0xFFFF}
	image := lfnSlot(0x41, chunk1, sum)
	image = append(image, lfnSlot(0x02, chunk2, sum)...)
	image = append(image, sfnSlot(field)...)
	image = append(image, 1, 2, 3) // trailing half entry

	dir := mustParse(t, image, ParseOptions{SlotMasks: fullMasks(3)})
	if len(dir.Entries) != 1 {
		t.Fatalf("entries = %d", len(dir.Entries))
	}
	f := dir.Entries[0].Finding
	if !f.Confirmed {
		t.Fatalf("expected confirmed finding, evidence=%v", f.Evidence)
	}
	if f.LongName != "Hello, World!" || f.ShortName != "DEMO~1.TXT" {
		t.Fatalf("long=%q short=%q", f.LongName, f.ShortName)
	}
	if f.LFNRange != (ByteRange{Start: 0, End: 64}) || f.SFNRange != (ByteRange{Start: 64, End: 96}) {
		t.Fatalf("ranges lfn=%+v sfn=%+v", f.LFNRange, f.SFNRange)
	}
	if len(f.Evidence) != 0 {
		t.Fatalf("clean entry should carry no evidence warnings, got %v", f.Evidence)
	}
	if dir.PartialRange != (ByteRange{Start: 96, End: 99}) || string(dir.PartialTail) != "\x01\x02\x03" {
		t.Fatalf("partial tail = %v range=%+v", dir.PartialTail, dir.PartialRange)
	}
}

func TestMultiSlotNameByteRanges(t *testing.T) {
	// A name long enough to require three LFN slots (more than 26 UTF-16
	// units), checking fragment ranges against absolute image offsets.
	field := sfnField("LONGNM~1", "TXT")
	sum := LFNChecksum(field)
	name := "abcdefghijklmnopqrstuvwxyz0123456789.txt"
	lfn := buildLFNSlots(name, sum)
	image := flatten(append(lfn, sfnSlot(field))...)
	n := len(image) / slotSize
	dir := mustParse(t, image, ParseOptions{SlotMasks: fullMasks(n)})
	f := dir.Entries[0].Finding
	if !f.Confirmed || f.LongName != name {
		t.Fatalf("finding confirmed=%v name=%q evidence=%v", f.Confirmed, f.LongName, f.Evidence)
	}
	if len(lfn) != 4 {
		t.Fatalf("expected 4 LFN slots (47 UTF-16 units incl. terminator), got %d", len(lfn))
	}
	// Each LFN slot contributes exactly three name-fragment ranges.
	if len(f.NameFragments) != 3*len(lfn) {
		t.Fatalf("NameFragments = %d", len(f.NameFragments))
	}
	// First fragment of slot 0 and last fragment of the final LFN slot.
	if f.NameFragments[0] != (ByteRange{Start: 1, End: 11}) {
		t.Fatalf("first fragment = %+v", f.NameFragments[0])
	}
	lastLFNIndex := len(lfn) - 1
	wantLast := ByteRange{Start: lastLFNIndex*slotSize + 28, End: lastLFNIndex*slotSize + 32}
	if f.NameFragments[len(f.NameFragments)-1] != wantLast {
		t.Fatalf("last fragment = %+v, want %+v", f.NameFragments[len(f.NameFragments)-1], wantLast)
	}
	if f.LFNRange != (ByteRange{Start: 0, End: len(lfn) * slotSize}) {
		t.Fatalf("LFNRange = %+v", f.LFNRange)
	}
}
