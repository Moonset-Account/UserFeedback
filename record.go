package pagecodec

import (
	"errors"
	"strconv"
)

// Record is one archived logical record. Addr is the monotonically increasing
// logical address (uint64); Value is the signed numeric payload (int64).
type Record struct {
	Addr  uint64
	Value int64
}

// ErrRecord is returned when record encoding/decoding encounters bad input.
var ErrRecord = errors.New("pagecodec: invalid record")

// absLen is the wire length of a restart record: both fields are stored as
// absolute values (address as uvarint, value as zigzag varint).
func absLen(r Record) int {
	return uvarintLen(r.Addr) + svarintLen(r.Value)
}

// deltaAddr returns the unsigned address delta cur-prev. The encoder only
// accepts strictly increasing addresses, so the subtraction is exact.
func deltaAddr(cur, prev Record) uint64 {
	return cur.Addr - prev.Addr
}

// deltaValueBits returns the two's-complement modular difference of the
// signed values as a uint64 bit pattern. Encoding that pattern through the
// zigzag varint makes the stream round-trip for the full int64 range:
// decoding applies the same modular addition. For values whose ordinary
// difference stays in int64 range this is exactly the usual difference.
func deltaValueBits(cur, prev Record) uint64 {
	return uint64(cur.Value) - uint64(prev.Value)
}

// deltaLen is the wire length of a normal record encoded relative to prev.
func deltaLen(cur, prev Record) int {
	return uvarintLen(deltaAddr(cur, prev)) + svarintLen(int64(deltaValueBits(cur, prev)))
}

// appendAbsRecord appends an absolute (restart) record.
func appendAbsRecord(buf []byte, r Record) []byte {
	buf = appendUvarint(buf, r.Addr)
	buf = appendSvarint(buf, r.Value)
	return buf
}

// appendDeltaRecord appends a normal record encoded relative to prev.
func appendDeltaRecord(buf []byte, cur, prev Record) []byte {
	buf = appendUvarint(buf, deltaAddr(cur, prev))
	buf = appendSvarint(buf, int64(deltaValueBits(cur, prev)))
	return buf
}

// readAbsRecord decodes an absolute record from the start of buf.
func readAbsRecord(buf []byte) (Record, int, error) {
	addr, n1, err := readUvarint(buf)
	if err != nil {
		return Record{}, 0, err
	}
	value, n2, err := readSvarint(buf[n1:])
	if err != nil {
		return Record{}, 0, err
	}
	return Record{Addr: addr, Value: value}, n1 + n2, nil
}

// readDeltaRecord decodes a normal record relative to prev.
func readDeltaRecord(buf []byte, prev Record) (Record, int, error) {
	da, n1, err := readUvarint(buf)
	if err != nil {
		return Record{}, 0, err
	}
	dv, n2, err := readSvarint(buf[n1:])
	if err != nil {
		return Record{}, 0, err
	}
	addr := prev.Addr + da // modular; exact for the increasing-address domain
	value := int64(uint64(prev.Value) + uint64(dv))
	return Record{Addr: addr, Value: value}, n1 + n2, nil
}

// validateSequence checks the input preconditions of the format: non-empty
// handled by callers, addresses strictly increasing.
func validateSequence(recs []Record) error {
	for i := 1; i < len(recs); i++ {
		if recs[i].Addr <= recs[i-1].Addr {
			return &InvalidInputError{
				Index:  i,
				Reason: "logical addresses must be strictly increasing",
			}
		}
	}
	return nil
}

// InvalidInputError describes a rejected encoding/optimization input.
type InvalidInputError struct {
	Index  int
	Reason string
}

func (e *InvalidInputError) Error() string {
	return "pagecodec: invalid input at record " + strconv.Itoa(e.Index) + ": " + e.Reason
}
