package fatdir

// Parse performs read-only name forensics on a raw FAT directory image. It
// splits the image into consecutive 32-byte slots, validates long-name chains
// and attributes residual long names to short-name entries only when slot
// adjacency, checksum, padding and string-termination conditions all hold.
func Parse(image []byte, opts ParseOptions) (*Directory, error) {
	if image == nil {
		return nil, errInvalidImage("directory image is nil")
	}
	for i, mask := range opts.SlotMasks {
		if mask != nil && len(mask) != slotSize {
			return nil, errInvalidImage("read-out mask for slot " + itoa(i) + " must be 32 bytes")
		}
	}

	dir := &Directory{}
	slotCount := len(image) / slotSize
	tail := image[slotCount*slotSize:]
	var partial Slot
	if len(tail) > 0 {
		start := slotCount * slotSize
		dir.PartialTail = append([]byte(nil), tail...)
		dir.PartialRange = ByteRange{Start: start, End: len(image)}
		dir.Notes = append(dir.Notes,
			"directory ends with a partial slot of "+itoa(len(tail))+
				" bytes at "+rangeText(dir.PartialRange)+"; a half entry cannot be parsed or joined")
		partial = Slot{
			Index:  slotCount,
			Offset: start,
			Kind:   SlotPartial,
			Bytes:  append([]byte(nil), tail...),
			Range:  dir.PartialRange,
		}
	}

	slots := make([]Slot, slotCount)
	for i := 0; i < slotCount; i++ {
		off := i * slotSize
		raw := image[off : off+slotSize]
		slots[i] = Slot{
			Index:  i,
			Offset: off,
			Bytes:  append([]byte(nil), raw...),
			Range:  ByteRange{Start: off, End: off + slotSize},
			Kind:   classify(raw),
		}
		mask := maskAt(opts.SlotMasks, i)
		for b := 0; b < slotSize; b++ {
			if !maskReadable(mask, b) {
				slots[i].Unreadable = append(slots[i].Unreadable, off+b)
			}
		}
	}
	dir.Slots = append(dir.Slots, slots...)
	if len(tail) > 0 {
		dir.Slots = append(dir.Slots, partial)
	}

	consumed := make(map[int]bool) // slots already owned by a finding/handler
	sfnNotes := map[int][]string{}

	for i := 0; i < slotCount; {
		slot := slots[i]
		switch slot.Kind {
		case SlotLFN:
			next := handleLiveRun(dir, slots, opts, i, consumed, sfnNotes)
			i = next
		case SlotDeletedLFN:
			next := handleDeletedRun(dir, slots, opts, i, consumed, sfnNotes)
			i = next
		case SlotSFN:
			if !consumed[i] {
				dir.Entries = append(dir.Entries, Entry{Slot: slot, Finding: liveSFNFinding(slot, maskAt(opts.SlotMasks, i))})
			}
			i++
		case SlotDeletedSFN:
			if !consumed[i] {
				dir.Entries = append(dir.Entries, Entry{Slot: slot,
					Finding: deletedSFNFinding(slot, opts, sfnNotes[i])})
			}
			i++
		default: // free slots interrupt every chain
			i++
		}
	}
	return dir, nil
}

type parseError string

func (e parseError) Error() string { return string(e) }

func errInvalidImage(msg string) error { return parseError(msg) }

func maskAt(masks [][]byte, i int) []byte {
	if i < len(masks) {
		return masks[i]
	}
	return nil
}

func classify(raw []byte) SlotKind {
	switch raw[0] {
	case 0x00:
		return SlotFree
	case delMarker:
		if isLFNAttr(raw) {
			return SlotDeletedLFN
		}
		return SlotDeletedSFN
	default:
		if isLFNAttr(raw) {
			return SlotLFN
		}
		return SlotSFN
	}
}

func isLFNAttr(raw []byte) bool {
	return raw[11] == lfnAttr
}

// liveSFNFinding builds a finding for an SFN slot with no LFN chain (ordinary
// 8.3 entry or an entry whose chain is absent).
func liveSFNFinding(slot Slot, mask []byte) *NameFinding {
	field := slot.Bytes[0:sfnNameLen]
	f := &NameFinding{
		SFNSlot:   slot.Index,
		SFNRange:  slot.Range,
		ShortName: renderShortName(field, -1),
		LongName:  renderShortName(field, -1),
		Confirmed: true,
	}
	for b := 0; b < sfnNameLen; b++ {
		if !maskReadable(mask, b) {
			f.Confirmed = false
			f.Evidence = append(f.Evidence,
				"short-name field byte "+itoa(slot.Offset+b)+" is unreadable")
		}
	}
	return f
}

func deletedSFNFinding(slot Slot, opts ParseOptions, extraNotes []string) *NameFinding {
	field := slot.Bytes[0:sfnNameLen]
	f := &NameFinding{
		SFNSlot:   slot.Index,
		SFNRange:  slot.Range,
		Deleted:   true,
		ShortName: renderShortName(field, '?'),
		Confirmed: false,
	}
	choices := opts.FirstByteChoices[slot.Index]
	if len(choices) == 0 {
		f.Evidence = append(f.Evidence,
			"first byte overwritten by 0xE5 and no original-first-byte allowed set supplied; short name and checksum cannot be recovered")
	} else {
		for _, c := range dedupeBytes(choices) {
			f.ShortNameCandidates = append(f.ShortNameCandidates, renderShortName(field, int(c)))
		}
		f.Evidence = append(f.Evidence,
			"first byte overwritten by 0xE5; short name remains one of "+
				itoa(len(f.ShortNameCandidates))+" candidates derived from the allowed first-byte set")
	}
	for _, off := range slot.Unreadable {
		if off-slot.Offset < sfnNameLen {
			f.Evidence = append(f.Evidence, "short-name field byte "+itoa(off)+" is unreadable")
		}
	}
	f.Evidence = append(f.Evidence, extraNotes...)
	return f
}

// collectRun gathers contiguous slots whose kind matches kind, starting at i.
// Any non-matching slot (free slot, live slot, SFN, ...) ends the run, so a
// later file can never be bridged when joining two residual fragments.
func collectRun(slots []Slot, i int, kind SlotKind) []Slot {
	var run []Slot
	for j := i; j < len(slots) && slots[j].Kind == kind; j++ {
		run = append(run, slots[j])
	}
	return run
}

func handleLiveRun(dir *Directory, slots []Slot, opts ParseOptions, start int,
	consumed map[int]bool, sfnNotes map[int][]string) int {
	run := collectRun(slots, start, SlotLFN)
	end := start + len(run)
	masks := opts.SlotMasks

	// Ordinal/terminal-flag validation against the intact sequence byte.
	// In physical FAT order the terminal LFN slot (sequence 1|0x40) comes
	// first and ordinals increase toward the SFN slot that ends the entry.
	var ordinalNotes []string
	terminalSeen := false
	seqVerified := 0
	for k, slot := range run {
		if !maskReadable(maskAt(masks, slot.Index), 0) {
			ordinalNotes = append(ordinalNotes,
				"sequence byte of LFN slot "+itoa(slot.Index)+" is unreadable; ordinal and terminal flag cannot be verified")
			continue
		}
		seqVerified++
		seq := slot.Bytes[0]
		ord := int(seq & 0x0F)
		wantOrdinal := k + 1
		if seq&0x40 != 0 {
			terminalSeen = true
			if k != 0 {
				ordinalNotes = append(ordinalNotes,
					"terminal flag (0x40) appears on slot "+itoa(slot.Index)+" instead of the first physical slot of the run")
			}
		}
		if ord != wantOrdinal {
			ordinalNotes = append(ordinalNotes,
				"ordinal "+itoa(ord)+" on slot "+itoa(slot.Index)+" does not match expected "+itoa(wantOrdinal))
		}
	}
	if !terminalSeen && seqVerified == len(run) {
		ordinalNotes = append(ordinalNotes, "no slot carries the terminal flag 0x40")
	}

	assembled := assembleName(run, masks, true)
	runRange := ByteRange{Start: run[0].Offset, End: run[len(run)-1].Offset + slotSize}

	// The owner must be the immediately following slot and it must be an SFN.
	if end >= len(slots) || slots[end].Kind != SlotSFN {
		res := Residual{
			LFNSlots:      slotIndices(run),
			LFNRange:      runRange,
			NameFragments: allFragments(run),
			Assembled:     assembled.text,
		}
		res.Evidence = append(res.Evidence, ordinalNotes...)
		res.Evidence = append(res.Evidence, assembled.notes...)
		res.Evidence = append(res.Evidence,
			"the slot immediately following the LFN run is not a live short-name entry; checksum cannot be matched, residual stays unattributed")
		dir.Residuals = append(dir.Residuals, res)
		markConsumed(consumed, run)
		return end
	}

	owner := slots[end]
	consumed[owner.Index] = true
	ownerField := owner.Bytes[0:sfnNameLen]
	wantChecksum := LFNChecksum(ownerField)
	checksumOK := true
	for _, slot := range run {
		if !maskReadable(maskAt(masks, slot.Index), 13) {
			checksumOK = false
			ordinalNotes = append(ordinalNotes,
				"checksum byte of LFN slot "+itoa(slot.Index)+" is unreadable; checksum condition cannot be verified")
			continue
		}
		if slot.Bytes[13] != wantChecksum {
			checksumOK = false
			break
		}
	}

	finding := &NameFinding{
		SFNSlot:       owner.Index,
		SFNRange:      owner.Range,
		ShortName:     renderShortName(ownerField, -1),
		LongName:      assembled.text,
		LFNSlots:      slotIndices(run),
		LFNRange:      runRange,
		NameFragments: assembled.fragments,
		Confirmed:     checksumOK && len(ordinalNotes) == 0 && assembled.confirmed,
	}
	if !checksumOK {
		finding.Evidence = append(finding.Evidence,
			"LFN checksum byte does not equal short-name checksum "+itoa(int(wantChecksum))+"; chain attribution fails the checksum condition")
	}
	finding.Evidence = append(finding.Evidence, ordinalNotes...)
	finding.Evidence = append(finding.Evidence, assembled.notes...)
	if len(owner.Unreadable) > 0 {
		finding.Confirmed = false
		for _, off := range owner.Unreadable {
			if off-owner.Offset < sfnNameLen {
				finding.Evidence = append(finding.Evidence,
					"short-name field byte "+itoa(off)+" is unreadable")
			}
		}
	}
	dir.Entries = append(dir.Entries, Entry{Slot: owner, Finding: finding})
	markConsumed(consumed, run)
	return end + 1
}

func handleDeletedRun(dir *Directory, slots []Slot, opts ParseOptions, start int,
	consumed map[int]bool, sfnNotes map[int][]string) int {
	run := collectRun(slots, start, SlotDeletedLFN)
	end := start + len(run)
	runRange := ByteRange{Start: run[0].Offset, End: run[len(run)-1].Offset + slotSize}
	assembled := assembleName(run, opts.SlotMasks, false)

	// Control fields that survive deletion: attribute, checksum, cluster word.
	for _, slot := range run {
		mask := maskAt(opts.SlotMasks, slot.Index)
		if !maskReadable(mask, 11) {
			assembled.notes = append(assembled.notes,
				"slot "+itoa(slot.Index)+" attribute byte is unreadable")
		} else if slot.Bytes[11] != lfnAttr {
			assembled.notes = append(assembled.notes, "slot "+itoa(slot.Index)+" attribute is not 0x0F")
		}
		if !maskReadable(mask, 26) || !maskReadable(mask, 27) {
			assembled.notes = append(assembled.notes,
				"slot "+itoa(slot.Index)+" first-cluster low word is partly unreadable")
		} else {
			lo := uint16(slot.Bytes[26]) | uint16(slot.Bytes[27])<<8
			if lo != 0 {
				assembled.notes = append(assembled.notes,
					"slot "+itoa(slot.Index)+" first-cluster low word is "+itoa(int(lo))+" instead of zero")
			}
		}
	}

	checksums, checksumNotes := runChecksums(run, opts.SlotMasks)
	assembled.notes = append(assembled.notes, checksumNotes...)
	var candidates []OwnerCandidate
	var adjacentOwner *Slot

	// Only deleted SFN slots inside the same contiguous deleted region can be
	// owners; a live/free slot terminates the region and blocks bridging.
	for j := end; j < len(slots); j++ {
		k := slots[j].Kind
		if k != SlotDeletedSFN && k != SlotDeletedLFN {
			break
		}
		if k != SlotDeletedSFN {
			continue
		}
		cand := buildOwnerCandidates(slots[j], opts, checksums, j == end)
		if len(cand) > 0 {
			candidates = append(candidates, cand...)
			if j == end {
				s := slots[j]
				adjacentOwner = &s
			}
		}
	}

	// A run is only attached to an adjacent SFN. A matching checksum on a
	// non-adjacent slot is reported as a candidate with the boundary stated.
	var adjacentCandidates []OwnerCandidate
	for _, c := range candidates {
		if c.Adjacent {
			adjacentCandidates = append(adjacentCandidates, c)
		}
	}

	baseNotes := []string{
		"every LFN slot begins with 0xE5: ordinal sequence and terminal flag were destroyed, so chain order is inferred from physical adjacency",
	}
	baseNotes = append(baseNotes, assembled.notes...)

	if adjacentOwner == nil || len(adjacentCandidates) == 0 {
		res := Residual{
			LFNSlots:      slotIndices(run),
			LFNRange:      runRange,
			NameFragments: allFragments(run),
			Assembled:     assembled.text,
		}
		res.Evidence = append(res.Evidence, baseNotes...)
		if end >= len(slots) || slots[end].Kind != SlotDeletedSFN {
			res.Evidence = append(res.Evidence,
				"no deleted short-name slot is adjacent to the LFN run; adjacency condition fails and the residual is unattributed")
		} else if len(checksums) == 0 {
			res.Evidence = append(res.Evidence,
				"no readable LFN checksum byte remains, so the checksum condition cannot be evaluated against any first-byte choice")
		} else {
			res.Evidence = append(res.Evidence,
				"adjacent short-name slot "+itoa(end)+" reproduces no matching checksum with the allowed first-byte set; checksum condition fails")
		}
		if len(candidates) > 0 {
			res.Evidence = append(res.Evidence,
				"non-adjacent short-name slots share the checksum but cannot own this run without crossing intervening slots")
		}
		dir.Residuals = append(dir.Residuals, res)
		if adjacentOwner != nil {
			idx := adjacentOwner.Index
			consumed[idx] = true
			sfnNotes[idx] = append(sfnNotes[idx],
				"adjacent LFN run at slots "+itoa(run[0].Index)+".."+itoa(run[len(run)-1].Index)+
					" failed checksum attribution and is reported as an unattributed residual")
		}
		markConsumed(consumed, run)
		return end
	}

	idx := adjacentOwner.Index
	consumed[idx] = true
	owner := slots[idx]
	finding := &NameFinding{
		SFNSlot:         idx,
		SFNRange:        owner.Range,
		Deleted:         true,
		ShortName:       renderShortName(owner.Bytes[0:sfnNameLen], '?'),
		LongName:        assembled.text,
		LFNSlots:        slotIndices(run),
		LFNRange:        runRange,
		NameFragments:   assembled.fragments,
		OwnerCandidates: candidates,
	}
	for _, c := range adjacentCandidates {
		finding.ShortNameCandidates = append(finding.ShortNameCandidates, c.ShortName)
	}
	finding.Evidence = append(finding.Evidence, baseNotes...)
	switch {
	case len(adjacentCandidates) > 1 || len(candidates) > 1:
		finding.Confirmed = false
		finding.Evidence = append(finding.Evidence,
			"checksum collision: "+itoa(len(candidates))+
				" short-name candidate(s) reproduce the same LFN checksum; the residual long name cannot be uniquely owned")
	case len(adjacentCandidates) == 1 && len(candidates) == 1:
		finding.Confirmed = assembled.confirmed
		if !assembled.confirmed {
			finding.Evidence = append(finding.Evidence,
				"adjacency and checksum hold, but padding/termination or mask evidence above keeps this at candidate strength")
		}
	}
	for _, c := range candidates {
		if !c.Adjacent {
			finding.Evidence = append(finding.Evidence,
				"short-name slot "+itoa(c.SlotIndex)+" also matches checksum "+
					itoa(int(c.Checksum))+" but is not adjacent; it remains a non-owning candidate")
		}
	}
	if len(owner.Unreadable) > 0 {
		finding.Confirmed = false
	}
	dir.Entries = append(dir.Entries, Entry{Slot: owner, Finding: finding})
	markConsumed(consumed, run)
	return end + 1
}

func runChecksums(run []Slot, masks [][]byte) (map[byte]bool, []string) {
	m := map[byte]bool{}
	var notes []string
	for _, s := range run {
		if !maskReadable(maskAt(masks, s.Index), 13) {
			notes = append(notes,
				"checksum byte of LFN slot "+itoa(s.Index)+" is unreadable; that slot cannot contribute checksum evidence")
			continue
		}
		m[s.Bytes[13]] = true
	}
	return m, notes
}

func buildOwnerCandidates(slot Slot, opts ParseOptions, want map[byte]bool, adjacent bool) []OwnerCandidate {
	field := slot.Bytes[0:sfnNameLen]
	choices := dedupeBytes(opts.FirstByteChoices[slot.Index])
	var out []OwnerCandidate
	seen := map[byte]bool{}
	for _, first := range choices {
		work := make([]byte, sfnNameLen)
		copy(work, field)
		work[0] = first
		sum := LFNChecksum(work)
		if !want[sum] || seen[sum] {
			continue
		}
		seen[sum] = true
		out = append(out, OwnerCandidate{
			SlotIndex: slot.Index,
			Range:     slot.Range,
			Checksum:  sum,
			FirstByte: first,
			ShortName: renderShortName(work, -1),
			Adjacent:  adjacent,
		})
	}
	return out
}

func slotIndices(run []Slot) []int {
	out := make([]int, len(run))
	for i, s := range run {
		out[i] = s.Index
	}
	return out
}

func allFragments(run []Slot) []ByteRange {
	var out []ByteRange
	for _, s := range run {
		out = append(out, nameFragmentRanges(s)...)
	}
	return out
}

func markConsumed(consumed map[int]bool, run []Slot) {
	for _, s := range run {
		consumed[s.Index] = true
	}
}

func dedupeBytes(in []byte) []byte {
	seen := map[byte]bool{}
	var out []byte
	for _, b := range in {
		if !seen[b] {
			seen[b] = true
			out = append(out, b)
		}
	}
	return out
}
