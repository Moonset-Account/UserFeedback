package pseudorot

import (
	"bytes"
	"testing"
)

// FuzzEncodeTuple injects random byte pairs and checks that distinct
// tuples can never share an encoding, and that encodings stay
// self-describing (decodable length prefixes).
func FuzzEncodeTuple(f *testing.F) {
	f.Add([]byte("ab"), []byte("c"), []byte("a"), []byte("bc"))
	f.Add([]byte(""), []byte("x"), []byte("x"), []byte(""))
	f.Add([]byte{0, 1, 2}, []byte{}, []byte{0}, []byte{1, 2})

	f.Fuzz(func(t *testing.T, a, b, c, d []byte) {
		e1 := encodeTuple(a, b)
		e2 := encodeTuple(c, d)

		same := bytes.Equal(a, c) && bytes.Equal(b, d)
		if bytes.Equal(e1, e2) != same {
			t.Fatalf("encoding collision: same=%v but encEqual=%v", same, bytes.Equal(e1, e2))
		}

		// Every produced encoding must be structurally decodable:
		// two 8-byte length prefixes whose payloads exactly fill the rest.
		for _, enc := range [][]byte{e1, e2} {
			if len(enc) < 16 {
				t.Fatalf("encoding too short: %x", enc)
			}
			n1 := uint64FromBE(enc[0:8])
			if int(n1) > len(enc)-8 {
				t.Fatalf("first length prefix out of range: %d", n1)
			}
			off := 8 + n1
			if int(off)+8 > len(enc) {
				t.Fatalf("second length prefix truncated")
			}
			n2 := uint64FromBE(enc[off : off+8])
			if int(off)+8+int(n2) != len(enc) {
				t.Fatalf("encoding does not end exactly after the two fields")
			}
		}
	})
}
