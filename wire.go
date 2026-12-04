// Package identityclaim reads nested identity claims issued by devices in the
// ICL1 binary wire format and verifies them against the issuer-approved
// original digest and canonical-claim digest.
//
// # Wire format (ICL1)
//
// A claim is a single document:
//
//	document = magic "ICL1" | version u8(=1) | value(root)
//	value    = tag u8 | payload
//
// Tags:
//
//	TagInt    0x01  typed integer: kind u8 followed by a fixed-width
//	                big-endian two's-complement payload (see IntKind).
//	TagBytes  0x02  chunked opaque byte string: a sequence of chunk frames.
//	TagText   0x03  chunked UTF-8 text: chunk frames whose concatenation is
//	                valid UTF-8.
//	TagArray  0x04  array: count uvarint followed by count values.
//	TagMap    0x05  unordered map: count uvarint followed by count
//	                (key value, value) pairs; keys are TagText or TagBytes.
//
// A chunk frame is:
//
//	frame = flags u8 | length uvarint | data[length]
//
// flags bit 0 (FlagLastChunk) marks the final frame of a chunked value. The
// payload of a chunked value is the concatenation of every frame's data; the
// final frame must be present for the value (and the document) to be complete.
//
// All multi-byte integers on the wire are big-endian; uvarint is the standard
// minimal LEB128 encoding used for lengths and counts.
//
// # Canonical form
//
// The canonical claim bytes are produced by CanonicalBytes: chunked strings
// are merged into one contiguous payload, typed fixed-width integers become
// shortest signed LEB128 values, and map entries are stably sorted by their
// canonical key bytes (NFC-style canonical composition for text keys, merged
// payload for byte keys). Two map keys whose canonical key bytes are equal
// (including composed/decomposed Unicode and text-vs-byte representations) are
// a duplicate-canonical-key conflict: the whole claim is reported as
// StatusPending and no attributes are published, rather than silently keeping
// one entry.
package identityclaim

import (
	"errors"
	"math/big"
)

// Magic is the four-byte document prefix of every ICL1 claim.
const Magic = "ICL1"

// Version is the only supported wire format version.
const Version byte = 1

// Wire value tags.
const (
	TagInt   byte = 0x01
	TagBytes byte = 0x02
	TagText  byte = 0x03
	TagArray byte = 0x04
	TagMap   byte = 0x05
)

// Chunk frame flags.
const (
	// FlagLastChunk marks the final frame of a chunked byte string or text.
	FlagLastChunk byte = 0x01
)

// Canonical-form value tags (a separate, deterministic representation).
const (
	canonTagInt   byte = 0x10
	canonTagBytes byte = 0x11
	canonTagText  byte = 0x12
	canonTagArray byte = 0x13
	canonTagMap   byte = 0x14
)

// Limits protect the reader from hostile length declarations.
const (
	maxChunkLength    = 64 << 20 // 64 MiB per chunk frame
	maxContainerCount = 1 << 20  // up to ~1M elements/entries
)

// Sentinel errors. Callers can use errors.Is to classify failures.
var (
	// ErrIncomplete means the delivered bytes end before the document (or a
	// final chunk) is complete. No Claim is returned and no attributes are
	// published.
	ErrIncomplete = errors.New("identityclaim: incomplete claim stream")
	// ErrMalformed means the bytes violate the ICL1 format.
	ErrMalformed = errors.New("identityclaim: malformed claim")
	// ErrTrailingData means bytes follow the completed root value.
	ErrTrailingData = errors.New("identityclaim: trailing bytes after claim")
	// ErrRootNotMap means the top-level value is not an unordered map.
	ErrRootNotMap = errors.New("identityclaim: claim root must be a map")
	// ErrFinished means a Decoder was used after Finish.
	ErrFinished = errors.New("identityclaim: decoder already finished")
)

// IntKind is the explicit wire type of a typed integer. Width is the number of
// fixed big-endian payload bytes; the first four kinds are signed two's
// complement and the last four are unsigned.
type IntKind uint8

// Typed integer kinds (the on-wire type descriptor byte).
const (
	Int8   IntKind = 1 // signed, 1 byte
	Int16  IntKind = 2 // signed, 2 bytes
	Int32  IntKind = 3 // signed, 4 bytes
	Int64  IntKind = 4 // signed, 8 bytes
	Uint8  IntKind = 5 // unsigned, 1 byte
	Uint16 IntKind = 6 // unsigned, 2 bytes
	Uint32 IntKind = 7 // unsigned, 4 bytes
	Uint64 IntKind = 8 // unsigned, 8 bytes
)

// Width returns the fixed payload width in bytes.
func (k IntKind) Width() int {
	switch k {
	case Int8, Uint8:
		return 1
	case Int16, Uint16:
		return 2
	case Int32, Uint32:
		return 4
	case Int64, Uint64:
		return 8
	default:
		return 0
	}
}

// Signed reports whether the kind is a signed two's-complement integer.
func (k IntKind) Signed() bool { return k >= Int8 && k <= Int64 }

// Valid reports whether k is a known kind.
func (k IntKind) Valid() bool { return k.Width() != 0 }

// String returns the canonical type name (e.g. "int64", "uint8").
func (k IntKind) String() string {
	switch k {
	case Int8:
		return "int8"
	case Int16:
		return "int16"
	case Int32:
		return "int32"
	case Int64:
		return "int64"
	case Uint8:
		return "uint8"
	case Uint16:
		return "uint16"
	case Uint32:
		return "uint32"
	case Uint64:
		return "uint64"
	default:
		return "unknown"
	}
}

// Kind identifies the logical kind of a parsed Node.
type Kind uint8

const (
	KindInt   Kind = 1 // typed integer
	KindBytes Kind = 2 // merged chunked byte string
	KindText  Kind = 3 // UTF-8 text
	KindArray Kind = 4 // ordered array
	KindMap   Kind = 5 // unordered map, wire order retained
)

// String returns the kind name.
func (k Kind) String() string {
	switch k {
	case KindInt:
		return "int"
	case KindBytes:
		return "bytes"
	case KindText:
		return "text"
	case KindArray:
		return "array"
	case KindMap:
		return "map"
	default:
		return "unknown"
	}
}

// Span is a half-open byte interval [Start, End) into the exact original
// received stream.
type Span struct {
	Start int
	End   int
}

// Len returns the interval length.
func (s Span) Len() int { return s.End - s.Start }

// ChunkSpan records the position of one wire chunk frame and of its payload
// inside the original stream.
type ChunkSpan struct {
	// Frame covers flags, length header and data.
	Frame Span
	// Data covers only the chunk payload bytes.
	Data Span
}

// TypedInt is a parsed typed integer. The exact value is retained as a
// big.Int so widths up to uint64 (and beyond on the canonical path) are safe.
type TypedInt struct {
	Kind  IntKind
	Value *big.Int
}

// Int64 returns the value as int64 when it fits.
func (t *TypedInt) Int64() (int64, bool) {
	if t == nil || t.Value == nil {
		return 0, false
	}
	if !t.Value.IsInt64() {
		return 0, false
	}
	return t.Value.Int64(), true
}

// Uint64 returns the value as uint64 when it fits.
func (t *TypedInt) Uint64() (uint64, bool) {
	if t == nil || t.Value == nil {
		return 0, false
	}
	if !t.Value.IsUint64() {
		return 0, false
	}
	return t.Value.Uint64(), true
}

// Node is one parsed value. All positions are absolute offsets into the
// original byte stream fed to the Decoder.
type Node struct {
	Kind Kind

	// Span is the full encoded value (tag through the final byte).
	Span Span

	// Int is set for KindInt.
	Int *TypedInt

	// Bytes is the merged payload of a KindBytes value.
	Bytes []byte

	// Text is the merged, UTF-8-validated payload of a KindText value.
	Text string

	// Items are the elements of a KindArray, in wire order.
	Items []*Node

	// Entries are the key/value pairs of a KindMap, in wire order. The wire
	// map is unordered; order here is only the received order used for
	// diagnostics and stable canonical sorting.
	Entries []MapEntry

	// Chunks records every wire chunk frame of a KindBytes/KindText value.
	Chunks []ChunkSpan
}

// MapEntry is one map pair. Key is a KindText or KindBytes node.
type MapEntry struct {
	Key   *Node
	Value *Node
}

// AsText returns the text value when n is KindText.
func (n *Node) AsText() (string, bool) {
	if n == nil || n.Kind != KindText {
		return "", false
	}
	return n.Text, true
}

// AsBytes returns the merged byte payload when n is KindBytes.
func (n *Node) AsBytes() ([]byte, bool) {
	if n == nil || n.Kind != KindBytes {
		return nil, false
	}
	return n.Bytes, true
}

// AsInt64 returns the integer value as int64 when n is a KindInt that fits.
func (n *Node) AsInt64() (int64, bool) {
	if n == nil || n.Kind != KindInt || n.Int == nil {
		return 0, false
	}
	return n.Int.Int64()
}

// AsArray returns the items when n is KindArray.
func (n *Node) AsArray() ([]*Node, bool) {
	if n == nil || n.Kind != KindArray {
		return nil, false
	}
	return n.Items, true
}

// AsMap returns the entries when n is KindMap.
func (n *Node) AsMap() ([]MapEntry, bool) {
	if n == nil || n.Kind != KindMap {
		return nil, false
	}
	return n.Entries, true
}

// Attribute is a verified top-level claim property ready for the login layer,
// together with its segment position in the original stream.
type Attribute struct {
	// Name is the canonical key name used for lookup and canonical sorting
	// (NFC-style composition for text keys, raw merged bytes for byte keys).
	Name string

	// WireName is the key exactly as received: the original text for text
	// keys, or a lowercase hex rendering of merged bytes for byte keys.
	WireName string

	// KeyKind is KindText or KindBytes.
	KeyKind Kind

	// Key and Value are the full parsed nodes (with their own spans).
	Key   *Node
	Value *Node

	// Span covers the whole entry: from the key's tag to the value's end.
	Span Span
	// KeySpan is the key node's full encoding span.
	KeySpan Span
	// ValueSpan is the value node's full encoding span.
	ValueSpan Span
}

// StringValue returns the attribute value as text when it is a text node.
func (a *Attribute) StringValue() (string, bool) {
	if a == nil {
		return "", false
	}
	return a.Value.AsText()
}

// Int64Value returns the attribute value as int64 when it is an integer.
func (a *Attribute) Int64Value() (int64, bool) {
	if a == nil {
		return 0, false
	}
	return a.Value.AsInt64()
}

// BytesValue returns the attribute value as merged bytes when it is a byte
// string.
func (a *Attribute) BytesValue() ([]byte, bool) {
	if a == nil {
		return nil, false
	}
	return a.Value.AsBytes()
}

// ArrayValue returns the attribute value as an array.
func (a *Attribute) ArrayValue() ([]*Node, bool) {
	if a == nil {
		return nil, false
	}
	return a.Value.AsArray()
}

// MapValue returns the attribute value as a nested map.
func (a *Attribute) MapValue() ([]MapEntry, bool) {
	if a == nil {
		return nil, false
	}
	return a.Value.AsMap()
}

// Status is the verification state of a completed claim.
type Status string

const (
	// StatusVerified means the stream was complete, both digests matched and
	// no canonical-key conflict exists. Attributes are published.
	StatusVerified Status = "verified"
	// StatusPending means the claim is structurally readable but must be held
	// for manual/issuer review (currently: duplicate canonical keys). No
	// attributes are published.
	StatusPending Status = "pending"
	// StatusRejected means the received bytes failed an integrity check
	// (digest mismatch). No attributes are published.
	StatusRejected Status = "rejected"
)

// Reason classifies a verification finding.
type Reason string

const (
	ReasonNone               Reason = ""
	ReasonDuplicateCanonical Reason = "duplicate-canonical-key"
	ReasonOriginalDigest     Reason = "original-digest-mismatch"
	ReasonCanonicalDigest    Reason = "canonical-digest-mismatch"
)

// ConflictEntry describes one wire entry participating in a canonical-key
// collision.
type ConflictEntry struct {
	// WireKey is the key as received (text verbatim or hex bytes).
	WireKey string
	// KeySpan is the key encoding position in the original.
	KeySpan Span
	// EntrySpan is the whole key/value entry position.
	EntrySpan Span
}

// KeyConflict describes one canonical key name shared by multiple map entries.
type KeyConflict struct {
	// Path is the canonical key path from the root map to the conflicting
	// map (empty for the root map).
	Path []string
	// CanonicalKey is the colliding canonical key bytes rendered as string.
	CanonicalKey string
	// Entries lists every wire entry that normalized to CanonicalKey; none is
	// discarded.
	Entries []ConflictEntry
}

// Expectations carries the digests supplied alongside the claim: the
// issuer-approved SHA-256 of the exact original received bytes and of the
// canonical claim bytes. Each must be exactly 32 bytes.
type Expectations struct {
	OriginalSHA256  []byte
	CanonicalSHA256 []byte
}

// Claim is the result of a complete parse and verification run.
type Claim struct {
	// Status is verified, pending or rejected.
	Status Status
	// Reason is the primary finding (empty when verified).
	Reason Reason
	// Reasons lists every finding (conflict and/or digest mismatches).
	Reasons []Reason

	// Original is the exact byte stream received (retained for span slicing).
	Original []byte
	// ReceivedBytes is the number of original bytes accounted for.
	ReceivedBytes int

	// OriginalDigest is the computed SHA-256 of Original.
	OriginalDigest [32]byte
	// Canonical is the deterministic canonical encoding (stable even with
	// duplicate keys, which are retained in wire order).
	Canonical []byte
	// CanonicalDigest is SHA-256 of Canonical.
	CanonicalDigest [32]byte

	// Root is the parsed root map.
	Root *Node

	// Attributes are the verified root properties, in received map order.
	// They are populated only when Status == StatusVerified.
	Attributes []Attribute

	// Conflicts lists all duplicate-canonical-key collisions, across every
	// nested map. Populated when such a collision exists.
	Conflicts []KeyConflict
}

// Verified reports whether attributes are safe for the login layer.
func (c *Claim) Verified() bool { return c != nil && c.Status == StatusVerified }

// Attr returns the verified top-level attribute with the given canonical
// name. It returns false for pending/rejected claims or unknown names.
func (c *Claim) Attr(name string) (*Attribute, bool) {
	if c == nil || c.Status != StatusVerified {
		return nil, false
	}
	for i := range c.Attributes {
		if c.Attributes[i].Name == name {
			return &c.Attributes[i], true
		}
	}
	return nil, false
}

// OriginalSegment returns the exact original bytes covered by s.
func (c *Claim) OriginalSegment(s Span) []byte {
	if c == nil || s.Start < 0 || s.End > len(c.Original) || s.Start > s.End {
		return nil
	}
	return c.Original[s.Start:s.End]
}
