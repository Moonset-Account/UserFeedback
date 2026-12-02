// Package fatdir performs read-only name forensics on a raw FAT directory
// image. A FAT directory is a sequence of contiguous 32-byte slots; long file
// name (LFN) slots are chained by an 8-bit checksum of the following short
// file name (SFN) slot.
//
// The parser never writes to the image and never fabricates bytes. A name is
// only reported as confirmed when slot adjacency, checksum, padding and
// string-termination conditions all hold. Every finding carries the original
// byte ranges its evidence came from.
package fatdir

// ByteRange is a half-open range [Start, End) of byte offsets inside the
// original directory image.
type ByteRange struct {
	Start int
	End   int
}

// SlotKind describes how a 32-byte slot was interpreted.
type SlotKind int

const (
	// SlotSFN is a live (not deleted) 8.3 short-name directory entry.
	SlotSFN SlotKind = iota
	// SlotLFN is a live long-name directory entry (attribute byte == 0x0F).
	SlotLFN
	// SlotDeletedLFN is an LFN slot whose first byte has been overwritten
	// with the 0xE5 deletion marker, destroying its ordinal/terminal flag.
	SlotDeletedLFN
	// SlotDeletedSFN is an SFN slot whose first byte has been overwritten
	// with the 0xE5, destroying the first character of the short name.
	SlotDeletedSFN
	// SlotFree is an unused slot (first byte 0x00).
	SlotFree
	// SlotPartial is a trailing sequence shorter than 32 bytes. A valid FAT
	// directory never ends this way; the parser reports the boundary instead
	// of inventing the missing bytes.
	SlotPartial
)

// Slot is one parsed directory slot.
type Slot struct {
	// Index is the zero-based slot index inside the directory image.
	Index int
	// Offset is the absolute byte offset of the slot start.
	Offset int
	// Kind is the interpretation of the slot.
	Kind SlotKind
	// Bytes is the raw 32-byte content. For SlotPartial it is the short
	// trailing sequence (fewer than 32 bytes).
	Bytes []byte
	// Range covers the raw bytes of the slot.
	Range ByteRange
	// Unreadable holds the byte offsets (absolute) masked as unreadable by
	// ParseOptions.SlotMasks.
	Unreadable []int
}

// ParseOptions carries the side evidence supplied with a forensic image.
//
// SlotMasks mirrors Parse: one byte per slot (in slot order). A set bit means
// the corresponding byte of that slot is present in the read-out; a clear bit
// means the byte could not be read and must not be treated as evidence. A nil
// entry or a nil slice means every byte of that slot is readable.
//
// FirstByteChoices records, for a deleted SFN slot index, the allowed set of
// original first bytes before the file was deleted. Each distinct choice that
// reproduces an LFN checksum becomes a separately reported candidate.
type ParseOptions struct {
	SlotMasks        [][]byte
	FirstByteChoices map[int][]byte
}

// OwnerCandidate is one short-name slot that could own a long-name residual.
type OwnerCandidate struct {
	// SlotIndex is the candidate SFN slot index.
	SlotIndex int
	// Range is the raw byte range of the candidate SFN slot.
	Range ByteRange
	// Checksum is the 8-bit short-name checksum that matched the LFN chain.
	Checksum byte
	// FirstByte is the original first byte choice that produced Checksum.
	FirstByte byte
	// ShortName is the rendered 8.3 candidate (e.g. "FOO.TXT").
	ShortName string
	// Adjacent is true when the SFN slot is the slot immediately following
	// the LFN run, as required for an intact FAT entry layout.
	Adjacent bool
}

// NameFinding is the forensic conclusion for one short-name directory entry
// and any long-name evidence attributed to it.
type NameFinding struct {
	// SFNSlot is the index of the short-name slot the finding belongs to.
	SFNSlot int
	// SFNRange is the raw byte range of the short-name slot.
	SFNRange ByteRange
	// Deleted is true when the SFN slot begins with the 0xE5 marker.
	Deleted bool
	// ShortName is the rendered short name. For a deleted slot the first
	// character is unknown and rendered as '?'; use ShortNameCandidates.
	ShortName string
	// ShortNameCandidates lists the short names produced from each allowed
	// original first byte. It is empty for live SFNs.
	ShortNameCandidates []string
	// Confirmed is true only when all evidence conditions hold and no byte
	// depended on an unreadable mask, a guessed first byte, a checksum
	// collision, a malformed terminator/padding or an isolated surrogate.
	Confirmed bool
	// LongName is the reconstructed UTF-16 name. For candidate findings it is
	// still reported, but the Evidence notes state why it is not confirmed.
	LongName string
	// LFNSlots are the LFN slot indices, in physical (image) order.
	LFNSlots []int
	// LFNRange covers every byte of every LFN slot in the run.
	LFNRange ByteRange
	// NameFragments are the per-slot UTF-16 name byte ranges (in image
	// order). Each is a range inside the raw image.
	NameFragments []ByteRange
	// OwnerCandidates lists every SFN slot whose checksum matches the LFN
	// run. More than one entry means the residual cannot be uniquely owned.
	OwnerCandidates []OwnerCandidate
	// Evidence are human-readable evidence and evidence-boundary statements.
	Evidence []string
}

// Residual is an LFN run that could not be attributed to a short-name entry
// (orphan chain, interrupted chain, padding/terminator failure, etc.).
type Residual struct {
	// LFNSlots are the physical slot indices of the residual run.
	LFNSlots []int
	// LFNRange covers every byte of every slot in the run.
	LFNRange ByteRange
	// NameFragments are the per-slot UTF-16 name byte ranges.
	NameFragments []ByteRange
	// Assembled is the best-effort decoded text; unreadable or invalid units
	// are replaced with the Unicode replacement character.
	Assembled string
	// Evidence explains why attribution failed or remains only possible.
	Evidence []string
}

// Entry is one directory entry (an SFN slot and whatever was attributed to it).
type Entry struct {
	// Finding is present when the entry has a name conclusion.
	Finding *NameFinding
	// Slot is the underlying parsed SFN slot.
	Slot Slot
}

// Directory is the complete forensic result of one directory image.
type Directory struct {
	// Entries are SFN-based directory entries in physical slot order.
	Entries []Entry
	// Residuals are unattributed LFN runs in physical slot order.
	Residuals []Residual
	// Slots are all parsed slots, including free slots and any partial tail.
	Slots []Slot
	// PartialTail is the raw trailing bytes when the image length is not a
	// whole number of 32-byte slots. Nil when the image ends on a slot edge.
	PartialTail []byte
	// PartialRange is the byte range of PartialTail when present.
	PartialRange ByteRange
	// Notes describe directory-wide evidence boundaries.
	Notes []string
}
