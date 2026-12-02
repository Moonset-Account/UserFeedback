package merklesigner

import "encoding/base64"

// JSON codec for the sealed record area. Byte slices are carried as standard
// base64 strings so the whole document stays human-inspectable.

type pathNodeEnvelope struct {
	Side    byte   `json:"side"`
	Sibling string `json:"sibling"`
}

type leafSigEnvelope struct {
	Nibbles []string `json:"nibbles"`
	Values  []string `json:"values"`
	Public  []string `json:"public"`
}

type receiptEnvelope struct {
	RequestID  string             `json:"request_id"`
	MsgDigest  string             `json:"msg_digest"`
	LeafIndex  int                `json:"leaf_index"`
	Root       string             `json:"root"`
	LeafPubKey string             `json:"leaf_pub_key"`
	AuthPath   []pathNodeEnvelope `json:"auth_path"`
	Signature  leafSigEnvelope    `json:"signature"`
}

type recordEnvelope struct {
	Version  int               `json:"version"`
	Receipts []receiptEnvelope `json:"receipts"`
	Skipped  []int             `json:"skipped"`
}

const recordEnvelopeVersion = 1

func newRecordEnvelope(data RecordData) recordEnvelope {
	env := recordEnvelope{
		Version:  recordEnvelopeVersion,
		Receipts: make([]receiptEnvelope, len(data.Receipts)),
		Skipped:  append([]int(nil), data.Skipped...),
	}
	for i, r := range data.Receipts {
		env.Receipts[i] = newReceiptEnvelope(r)
	}
	return env
}

func (e recordEnvelope) toData() RecordData {
	data := RecordData{
		Receipts: make([]Receipt, len(e.Receipts)),
		Skipped:  append([]int(nil), e.Skipped...),
	}
	for i, re := range e.Receipts {
		data.Receipts[i] = re.toReceipt()
	}
	return data
}

func newReceiptEnvelope(r Receipt) receiptEnvelope {
	env := receiptEnvelope{
		RequestID:  r.RequestID,
		MsgDigest:  encodeB64(r.MsgDigest),
		LeafIndex:  r.LeafIndex,
		Root:       encodeB64(r.Root),
		LeafPubKey: encodeB64(r.LeafPubKey),
		AuthPath:   make([]pathNodeEnvelope, len(r.AuthPath)),
		Signature: leafSigEnvelope{
			Nibbles: encodeNibbles(r.Signature.Nibbles),
			Values:  encodeB64List(r.Signature.Values),
			Public:  encodeB64List(r.Signature.Public),
		},
	}
	for i, node := range r.AuthPath {
		env.AuthPath[i] = pathNodeEnvelope{Side: node.Side, Sibling: encodeB64(node.Sibling)}
	}
	return env
}

func (e receiptEnvelope) toReceipt() Receipt {
	r := Receipt{
		RequestID:  e.RequestID,
		MsgDigest:  decodeB64(e.MsgDigest),
		LeafIndex:  e.LeafIndex,
		Root:       decodeB64(e.Root),
		LeafPubKey: decodeB64(e.LeafPubKey),
		AuthPath:   make([]PathNode, len(e.AuthPath)),
		Signature: LeafSignature{
			Nibbles: decodeNibbles(e.Signature.Nibbles),
			Values:  decodeB64List(e.Signature.Values),
			Public:  decodeB64List(e.Signature.Public),
		},
	}
	for i, node := range e.AuthPath {
		r.AuthPath[i] = PathNode{Side: node.Side, Sibling: decodeB64(node.Sibling)}
	}
	return r
}

func encodeB64(in []byte) string {
	if in == nil {
		return ""
	}
	return base64.StdEncoding.EncodeToString(in)
}

func decodeB64(in string) []byte {
	if in == "" {
		return nil
	}
	out, err := base64.StdEncoding.DecodeString(in)
	if err != nil {
		return nil
	}
	return out
}

func encodeB64List(in [][]byte) []string {
	out := make([]string, len(in))
	for i, part := range in {
		out[i] = encodeB64(part)
	}
	return out
}

func decodeB64List(in []string) [][]byte {
	out := make([][]byte, len(in))
	for i, part := range in {
		out[i] = decodeB64(part)
	}
	return out
}

// Nibbles are small integers; each one gets its own base64 byte for uniform
// envelope handling.
func encodeNibbles(in []byte) []string {
	out := make([]string, len(in))
	for i, n := range in {
		out[i] = encodeB64([]byte{n})
	}
	return out
}

func decodeNibbles(in []string) []byte {
	out := make([]byte, len(in))
	for i, n := range in {
		raw := decodeB64(n)
		if len(raw) == 1 {
			out[i] = raw[0]
		}
	}
	return out
}
