// Package blockarc implements a strict sequential reader for the 512-byte-block
// forensic archive profile described by the task.
//
// Physical profile (PAX/tar-compatible layout):
//
//   - The stream is a sequence of 512-byte blocks. Every physical record starts
//     on a block boundary and begins with a 512-byte header block.
//   - A normal member header is a ustar-style header: the base name is in the
//     Name field (offset 0, 100 bytes), the payload byte length is an octal
//     ASCII field at offset 124 (12 bytes), and the modification time is an
//     octal ASCII Unix-seconds field at offset 136 (12 bytes). Typeflag at
//     offset 156 is '0' (or NUL) for a normal regular member.
//   - Typeflag 'g' marks a global extension block: its entries provide default
//     key/values for every normal member that follows it.
//   - Typeflag 'x' marks a local extension block: its entries apply only to the
//     next normal member (a consecutive run of local blocks all target that
//     same next normal member and merge in physical order).
//   - Each extension payload is a concatenation of self-framed records of the
//     form "<decimal-length> <key>=<value>\n". The decimal length is the total
//     byte length of the record including the length prefix and the trailing
//     newline, so values may contain newlines and arbitrary UTF-8/multibyte
//     bytes. Framing always advances by the declared length, never by scanning
//     for newlines.
//   - Every record payload is followed by zero padding up to the next 512-byte
//     boundary. One or more all-zero header blocks mark a clean end of archive.
//
// Merging rule: the normal header supplies the baseline name/size/time.
// Extension records are applied in physical order (global blocks in order,
// then the pending local chain in order, entries within a block in order);
// for any key the last applied record wins. The final FieldOrigin for every
// effective field records the exact physical record and byte range it came
// from.
//
// Truncation rule: a member is reported only when its header, its full declared
// content and its padding are all present. Extension records that cannot be
// bound to a confirmed member (partial header/payload, or a missing/incomplete
// target member) are collected in Report.Unbound. Reader state is per
// ReadArchive/ReadExhibit/ReadFile call, so an unbound extension from one
// exhibit can never be carried into another exhibit.
package blockarc

import (
	"errors"
	"time"
)

// BlockSize is the physical block size of the archive profile.
const BlockSize = 512

// Maximum number of bytes accepted for a single extension payload. Extension
// payloads only carry metadata records; the guard prevents a hostile or
// corrupted decimal/octal length from causing an oversized allocation.
const maxExtensionPayload = 64 << 20

// Canonical effective field identifiers. Extension keys are normalized
// through aliases before merging; the original key text is retained in
// FieldOrigin.OriginalKey.
const (
	FieldName    = "name"    // header Name; extension keys "name" and "path"
	FieldSize    = "size"    // header Size; extension key "size"
	FieldModTime = "modtime" // header Mtime; extension keys "mtime", "time", "modtime"
)

// Sentinel errors. Callers can use errors.Is to classify hard format failures.
var (
	// ErrInvalidArchive is wrapped for a complete physical block whose header
	// violates the profile (bad magic, checksum or numeric field).
	ErrInvalidArchive = errors.New("blockarc: invalid block archive")
)

// OriginKind identifies which kind of physical record supplied a final field.
type OriginKind string

const (
	OriginNormalHeader OriginKind = "normal-header"
	OriginGlobalExt    OriginKind = "global-extension"
	OriginLocalExt     OriginKind = "local-extension"
)

// Unbound reason codes reported in UnboundExtension.Reason.
const (
	// ReasonTruncatedHeader: a 512-byte header block could not be fully read.
	ReasonTruncatedHeader = "truncated-header"
	// ReasonTruncatedPayload: an extension payload (or its padding) is shorter
	// than its header declares.
	ReasonTruncatedPayload = "truncated-payload"
	// ReasonTargetIncomplete: a local extension awaited a normal member whose
	// content/padding was truncated, so the member is not confirmed.
	ReasonTargetIncomplete = "target-member-incomplete"
	// ReasonMissingTarget: a fully read local extension reached EOF/end marker
	// before its next normal member appeared.
	ReasonMissingTarget = "missing-target-member"
	// ReasonGlobalUnapplied: a fully read global extension never preceded a
	// confirmed normal member.
	ReasonGlobalUnapplied = "global-never-applied"
)

// Range is a half-open absolute byte interval [Start, End) within the input.
type Range struct {
	Start int64 `json:"start"`
	End   int64 `json:"end"`
}

// Length returns the number of bytes in the range.
func (r Range) Length() int64 { return r.End - r.Start }

// Contains reports whether off lies within [Start, End).
func (r Range) Contains(off int64) bool { return off >= r.Start && off < r.End }

// FieldOrigin is the provenance of one final effective field.
type FieldOrigin struct {
	// Field is the canonical field id ("name", "size", "modtime") or the
	// custom extension key as written.
	Field string `json:"field"`
	// OriginalKey is the key text in the originating record. Equal to Field
	// for normal-header fields and non-aliased custom keys.
	OriginalKey string `json:"original_key,omitempty"`
	// Value is the final effective string value of the field. For ModTime the
	// canonical scalar is carried separately on Member.ModTime; this value is
	// the decimal epoch text that won (or the header octal decoded decimal).
	Value string `json:"value"`
	// Kind is the physical record kind that supplied the winning value.
	Kind OriginKind `json:"kind"`
	// HeaderOffset is the absolute start offset of the owning 512-byte header
	// block (the normal member header or the extension header block).
	HeaderOffset int64 `json:"header_offset"`
	// FieldOffset is the absolute start of the originating bytes: the field
	// offset inside a normal header, or the start of the PAX record for an
	// extension entry.
	FieldOffset int64 `json:"field_offset"`
	// RecordLength is the self-declared byte length of the PAX record for
	// extension origins; zero for normal-header origins.
	RecordLength int `json:"record_length,omitempty"`
	// EntryIndex is the zero-based index of the winning entry inside its
	// extension block; -1 for normal-header origins.
	EntryIndex int `json:"entry_index,omitempty"`
	// ExtensionSeq is the one-based sequence number of the owning extension
	// block in physical order among all extension blocks; zero for header
	// origins.
	ExtensionSeq int `json:"extension_seq,omitempty"`
}

// ExtensionEntry is one length-framed key/value record inside an extension
// payload.
type ExtensionEntry struct {
	// Index is the zero-based position of the entry within its block.
	Index int `json:"index"`
	// Key is the raw key text (UTF-8 bytes decoded as a Go string; invalid
	// UTF-8 is preserved byte-for-byte).
	Key string `json:"key"`
	// Value is the raw value with only the record's single terminating newline
	// removed; embedded newlines and multibyte characters are preserved.
	Value string `json:"value"`
	// RecordOffset is the absolute offset of the record's first byte (the
	// first digit of its decimal length).
	RecordOffset int64 `json:"record_offset"`
	// RecordLength is the decimal length declared by the record itself.
	RecordLength int `json:"record_length"`
	// KeyOffset is the absolute offset of the key's first byte.
	KeyOffset int64 `json:"key_offset"`
	// ValueOffset is the absolute offset of the value's first byte.
	ValueOffset int64 `json:"value_offset"`
	// RawRecord is the exact declared record bytes (including length prefix
	// and terminating newline). Used by callers doing byte-level review.
	RawRecord []byte `json:"-"`
}

// ExtensionKind distinguishes global ('g') and local ('x') extension blocks.
type ExtensionKind string

const (
	ExtensionGlobal ExtensionKind = "global"
	ExtensionLocal  ExtensionKind = "local"
)

// ExtensionBlock describes one fully or partially read extension header record.
type ExtensionBlock struct {
	// Kind is ExtensionGlobal or ExtensionLocal.
	Kind ExtensionKind `json:"kind"`
	// Sequence is the one-based ordinal of this extension block among all
	// extension blocks encountered (global and local together).
	Sequence int `json:"sequence"`
	// HeaderOffset is the absolute start of the 512-byte header block.
	HeaderOffset int64 `json:"header_offset"`
	// HeaderRange is the 512-byte header interval.
	HeaderRange Range `json:"header_range"`
	// PayloadOffset is the absolute start of the extension entry stream
	// (HeaderOffset + BlockSize).
	PayloadOffset int64 `json:"payload_offset"`
	// PayloadSize is the byte length declared in the header Size field.
	PayloadSize int64 `json:"payload_size"`
	// PayloadRange is the declared payload interval (excluding padding).
	PayloadRange Range `json:"payload_range"`
	// PaddedEnd is the offset immediately after payload plus block padding.
	PaddedEnd int64 `json:"padded_end"`
	// Entries are the fully framed entries parsed from the payload (best
	// effort for a truncated payload).
	Entries []ExtensionEntry `json:"entries"`
	// Complete is true when header, declared payload and padding were all
	// fully read and every record framed cleanly.
	Complete bool `json:"complete"`
	// Truncated is true when the block is incomplete due to end of input.
	Truncated bool `json:"truncated"`
	// BindMemberIndex is the confirmed Member.Index this local block bound
	// to; -1 when the block is unbound. Global blocks use AppliedMemberCount
	// instead.
	BindMemberIndex int `json:"bind_member_index"`
	// AppliedMemberCount is the number of confirmed members whose effective
	// metadata merged this global block's entries.
	AppliedMemberCount int `json:"applied_member_count"`
}

// UnboundExtension describes an extension record that could not be attached
// to a confirmed member, or a partial extension header.
type UnboundExtension struct {
	// Reason is one of the Reason* constants.
	Reason string `json:"reason"`
	// Offset is the absolute offset at which the unbound/partial record starts
	// (its header offset when known).
	Offset int64 `json:"offset"`
	// Kind is the extension kind when the typeflag could be read; empty for a
	// header too partial to identify.
	Kind ExtensionKind `json:"kind,omitempty"`
	// Detail is a human-readable explanation with byte counts.
	Detail string `json:"detail"`
	// Block is the best-effort parsed extension block; nil when the header
	// itself was not fully available.
	Block *ExtensionBlock `json:"block,omitempty"`
}

// Member is one completely read normal member with its effective metadata and
// full provenance.
type Member struct {
	// Index is the zero-based ordinal among confirmed normal members in the
	// archive (not counting extension records).
	Index int `json:"index"`
	// ExhibitID echoes Report.ExhibitID.
	ExhibitID string `json:"exhibit_id,omitempty"`

	// Raw values read directly from the normal 512-byte header.
	HeaderOffset     int64     `json:"header_offset"`
	HeaderRange      Range     `json:"header_range"`
	HeaderName       string    `json:"header_name"`
	HeaderSize       int64     `json:"header_size"`
	HeaderModTime    time.Time `json:"header_modtime"`
	HeaderChecksumOK bool      `json:"header_checksum_ok"`

	// Physical intervals derived from the header declaration.
	ContentRange Range `json:"content_range"` // declared content bytes only
	RecordRange  Range `json:"record_range"`  // header + content + padding

	// Effective merged metadata (last write wins across header/extensions).
	Name    string            `json:"name"`
	Size    int64             `json:"size"`
	ModTime time.Time         `json:"modtime"`
	Extra   map[string]string `json:"extra,omitempty"`

	// Fields maps canonical field id / custom key to the winning origin.
	Fields map[string]FieldOrigin `json:"fields"`
	// Origins is Fields in a stable review order: name, size, modtime, then
	// custom keys sorted lexicographically.
	Origins []FieldOrigin `json:"origins"`

	// Extension chains that supplied this member's effective values.
	GlobalExtensions []*ExtensionBlock `json:"global_extensions,omitempty"`
	LocalExtensions  []*ExtensionBlock `json:"local_extensions,omitempty"`
}

// Report is the result of one sequential read of one exhibit.
type Report struct {
	// ExhibitID identifies the evidence item this report belongs to. Each
	// Read call has independent state; unbound extensions never leak across
	// calls.
	ExhibitID string `json:"exhibit_id"`
	// Members are exactly the normal members fully read out of the stream.
	Members []*Member `json:"members"`
	// GlobalExtensions are all fully parsed global extension blocks in
	// physical order.
	GlobalExtensions []*ExtensionBlock `json:"global_extensions,omitempty"`
	// Unbound lists extension records not bound to a confirmed member.
	Unbound []*UnboundExtension `json:"unbound_extensions,omitempty"`
	// Truncated is true when the input ended before a complete structure
	// could be read (short header/payload or a stranded extension target).
	Truncated bool `json:"truncated"`
	// EndMarker is true when an all-zero end marker block was encountered
	// (or a partial marker whose available bytes were all zero).
	EndMarker bool `json:"end_marker"`
	// BytesRead is the number of input bytes consumed.
	BytesRead int64 `json:"bytes_read"`
	// Warnings contains non-fatal observations (e.g. skipped typeflags).
	Warnings []string `json:"warnings,omitempty"`
}
