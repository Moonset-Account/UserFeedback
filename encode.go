package identityclaim

import (
	"bytes"
	"math/big"
)

// Node constructors. They build the same value tree the Decoder produces, so
// tests and the registration desk can synthesize claims without hand-writing
// bytes. Encode serializes a tree in the ICL1 wire format.

// NewInt builds a signed typed integer with the given kind. The value must fit
// the kind's width; otherwise Encode returns an error via EncodeE (use
// NewUint for unsigned values).
func NewInt(kind IntKind, value int64) *Node {
	return &Node{Kind: KindInt, Int: &TypedInt{Kind: kind, Value: big.NewInt(value)}}
}

// NewUint builds an unsigned typed integer with the given kind.
func NewUint(kind IntKind, value uint64) *Node {
	return &Node{Kind: KindInt, Int: &TypedInt{Kind: kind, Value: new(big.Int).SetUint64(value)}}
}

// NewBigInt builds a typed integer from an arbitrary big value (width validation
// happens at encode time against the kind).
func NewBigInt(kind IntKind, value *big.Int) *Node {
	return &Node{Kind: KindInt, Int: &TypedInt{Kind: kind, Value: new(big.Int).Set(value)}}
}

// NewBytes builds a chunked byte string from merged payload bytes.
func NewBytes(payload []byte) *Node {
	return &Node{Kind: KindBytes, Bytes: append([]byte(nil), payload...)}
}

// NewText builds a UTF-8 text value.
func NewText(s string) *Node {
	return &Node{Kind: KindText, Text: s}
}

// TextKey builds a map key from text.
func TextKey(s string) *Node { return NewText(s) }

// BytesKey builds a map key from opaque bytes.
func BytesKey(b []byte) *Node { return NewBytes(b) }

// Entry builds a map entry.
func Entry(key, value *Node) MapEntry { return MapEntry{Key: key, Value: value} }

// NewArray builds an array value.
func NewArray(items ...*Node) *Node {
	return &Node{Kind: KindArray, Items: items}
}

// NewMap builds an unordered map from entries in the given (wire) order.
func NewMap(entries ...MapEntry) *Node {
	return &Node{Kind: KindMap, Entries: entries}
}

// EncodeOption configures wire encoding.
type EncodeOption func(*encodeConfig)

type encodeConfig struct {
	chunkSize int // split chunked payloads into frames of at most this many bytes
}

// WithChunkSize makes every chunked byte/text payload be emitted as multiple
// chunk frames of at most n payload bytes each (the last frame carries
// FlagLastChunk). n <= 0 means a single frame per value. This exercises the
// chunked-framing and resume paths.
func WithChunkSize(n int) EncodeOption {
	return func(c *encodeConfig) { c.chunkSize = n }
}

// Encode serializes root as a complete ICL1 document (magic + version + root
// value). It panics on an unsupported/invalid tree; use EncodeE when encoding
// untrusted or externally built trees.
func Encode(root *Node, opts ...EncodeOption) []byte {
	data, err := EncodeE(root, opts...)
	if err != nil {
		panic(err)
	}
	return data
}

// EncodeE serializes root and returns an error if the tree cannot be encoded
// (for example an integer that does not fit its declared type width).
func EncodeE(root *Node, opts ...EncodeOption) ([]byte, error) {
	cfg := encodeConfig{chunkSize: 0}
	for _, o := range opts {
		o(&cfg)
	}
	var buf bytes.Buffer
	buf.WriteString(Magic)
	buf.WriteByte(Version)
	if err := encodeWire(&buf, root, cfg.chunkSize); err != nil {
		return nil, err
	}
	return buf.Bytes(), nil
}

func encodeWire(buf *bytes.Buffer, n *Node, chunkSize int) error {
	if n == nil {
		return errEncode("nil node")
	}
	switch n.Kind {
	case KindInt:
		if n.Int == nil || !n.Int.Kind.Valid() {
			return errEncode("integer has missing/invalid kind")
		}
		w := n.Int.Kind.Width()
		payload, err := fixedIntBytes(n.Int.Value, w, n.Int.Kind.Signed())
		if err != nil {
			return err
		}
		buf.WriteByte(TagInt)
		buf.WriteByte(byte(n.Int.Kind))
		buf.Write(payload)
	case KindBytes:
		buf.WriteByte(TagBytes)
		writeChunked(buf, n.Bytes, chunkSize)
	case KindText:
		buf.WriteByte(TagText)
		writeChunked(buf, []byte(n.Text), chunkSize)
	case KindArray:
		buf.WriteByte(TagArray)
		writeUvarintWire(buf, uint64(len(n.Items)))
		for _, it := range n.Items {
			if err := encodeWire(buf, it, chunkSize); err != nil {
				return err
			}
		}
	case KindMap:
		buf.WriteByte(TagMap)
		writeUvarintWire(buf, uint64(len(n.Entries)))
		for _, e := range n.Entries {
			if err := encodeWire(buf, e.Key, chunkSize); err != nil {
				return err
			}
			if err := encodeWire(buf, e.Value, chunkSize); err != nil {
				return err
			}
		}
	default:
		return errEncode("unknown node kind")
	}
	return nil
}

func writeChunked(buf *bytes.Buffer, payload []byte, chunkSize int) {
	if chunkSize <= 0 || len(payload) <= chunkSize {
		buf.WriteByte(FlagLastChunk)
		writeUvarintWire(buf, uint64(len(payload)))
		buf.Write(payload)
		return
	}
	for off := 0; off < len(payload); off += chunkSize {
		end := off + chunkSize
		if end > len(payload) {
			end = len(payload)
		}
		last := end >= len(payload)
		frame := payload[off:end]
		if last {
			buf.WriteByte(FlagLastChunk)
		} else {
			buf.WriteByte(0)
		}
		writeUvarintWire(buf, uint64(len(frame)))
		buf.Write(frame)
	}
}

func writeUvarintWire(buf *bytes.Buffer, v uint64) {
	for v >= 0x80 {
		buf.WriteByte(byte(v) | 0x80)
		v >>= 7
	}
	buf.WriteByte(byte(v))
}

// fixedIntBytes encodes x as a fixed-width big-endian two's-complement
// payload of width w, checking the value fits the signedness.
func fixedIntBytes(x *big.Int, w int, signed bool) ([]byte, error) {
	if x == nil {
		return nil, errEncode("nil integer value")
	}
	out := make([]byte, w)
	if signed {
		// Range: [-2^(8w-1), 2^(8w-1)-1].
		lo := new(big.Int).Lsh(big.NewInt(1), uint(8*w-1))
		lo.Neg(lo)
		hi := new(big.Int).Lsh(big.NewInt(1), uint(8*w-1))
		hi.Sub(hi, big.NewInt(1))
		if x.Cmp(lo) < 0 || x.Cmp(hi) > 0 {
			return nil, errEncode("signed integer out of range for width")
		}
		// Two's complement: add 2^(8w) for negatives, then take low w bytes.
		tc := new(big.Int).Set(x)
		if x.Sign() < 0 {
			tc.Add(tc, new(big.Int).Lsh(big.NewInt(1), uint(8*w)))
		}
		b := tc.Bytes()
		if len(b) > w {
			return nil, errEncode("integer encoding overflow")
		}
		copy(out[w-len(b):], b)
		return out, nil
	}
	// Unsigned: [0, 2^(8w)-1].
	hi := new(big.Int).Lsh(big.NewInt(1), uint(8*w))
	hi.Sub(hi, big.NewInt(1))
	if x.Sign() < 0 || x.Cmp(hi) > 0 {
		return nil, errEncode("unsigned integer out of range for width")
	}
	b := x.Bytes()
	if len(b) > w {
		return nil, errEncode("integer encoding overflow")
	}
	copy(out[w-len(b):], b)
	return out, nil
}

type encodeError string

func (e encodeError) Error() string { return "identityclaim encode: " + string(e) }

func errEncode(msg string) error { return encodeError(msg) }
