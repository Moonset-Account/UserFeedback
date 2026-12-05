package rewrite

import (
	"encoding/binary"
	"errors"
	"fmt"
)

// checkpointMagic prefixes every binary checkpoint and is 8 bytes long.
var checkpointMagic = [8]byte{'A', 'U', 'D', 'I', 'T', 'R', 'W', '1'}

const checkpointVersion byte = 1

// Checkpoint is a saved snapshot of a Transformer's cross-frame state: the
// undecided pending bytes, the consumed input offset and the finished flag.
//
// A Checkpoint created by Transformer.Save owns an independent copy of the
// pending bytes. Restore copies the checkpoint contents into the transformer
// again, so a checkpoint may be reused and serialized freely.
type Checkpoint struct {
	version  byte
	pending  []byte
	consumed int64
	ended    bool
}

// Save returns a deep-copied checkpoint of t's current state.
func (t *Transformer) Save() Checkpoint {
	return Checkpoint{
		version:  checkpointVersion,
		pending:  append([]byte(nil), t.pending...),
		consumed: t.consumed,
		ended:    t.ended,
	}
}

// Restore replaces t's state with the checkpoint. Rules remain those of t;
// checkpoints only capture frame-processing state, not rule configuration.
func (t *Transformer) Restore(cp Checkpoint) error {
	if cp.version != checkpointVersion {
		return fmt.Errorf("rewrite: unsupported checkpoint version %d", cp.version)
	}
	t.pending = append([]byte(nil), cp.pending...)
	t.consumed = cp.consumed
	t.ended = cp.ended
	return nil
}

// Pending returns a copy of the checkpoint's pending bytes.
func (cp Checkpoint) Pending() []byte {
	return append([]byte(nil), cp.pending...)
}

// Consumed returns the consumed input offset stored in the checkpoint.
func (cp Checkpoint) Consumed() int64 {
	return cp.consumed
}

// Ended reports whether the checkpoint was taken after Finish.
func (cp Checkpoint) Ended() bool {
	return cp.ended
}

// MarshalBinary implements encoding.BinaryMarshaler. The format is a fixed
// magic, version byte, big-endian consumed offset (8 bytes), ended flag
// (1 byte), big-endian pending length (8 bytes) and the pending bytes.
func (cp Checkpoint) MarshalBinary() ([]byte, error) {
	buf := make([]byte, 0, len(checkpointMagic)+1+8+1+8+len(cp.pending))
	buf = append(buf, checkpointMagic[:]...)
	buf = append(buf, cp.version)

	var fixed [8]byte
	binary.BigEndian.PutUint64(fixed[:], uint64(cp.consumed))
	buf = append(buf, fixed[:]...)

	if cp.ended {
		buf = append(buf, 1)
	} else {
		buf = append(buf, 0)
	}

	binary.BigEndian.PutUint64(fixed[:], uint64(len(cp.pending)))
	buf = append(buf, fixed[:]...)
	buf = append(buf, cp.pending...)
	return buf, nil
}

// UnmarshalBinary implements encoding.BinaryUnmarshaler.
func (cp *Checkpoint) UnmarshalBinary(data []byte) error {
	minLen := len(checkpointMagic) + 1 + 8 + 1 + 8
	if len(data) < minLen {
		return errors.New("rewrite: checkpoint data too short")
	}
	pos := 0
	if string(data[pos:pos+len(checkpointMagic)]) != string(checkpointMagic[:]) {
		return errors.New("rewrite: bad checkpoint magic")
	}
	pos += len(checkpointMagic)

	cp.version = data[pos]
	pos++
	if cp.version != checkpointVersion {
		return fmt.Errorf("rewrite: unsupported checkpoint version %d", cp.version)
	}

	cp.consumed = int64(binary.BigEndian.Uint64(data[pos : pos+8]))
	pos += 8

	cp.ended = data[pos] == 1
	pos++

	pendingLen := int(binary.BigEndian.Uint64(data[pos : pos+8]))
	pos += 8
	if pendingLen < 0 || pos+pendingLen > len(data) {
		return errors.New("rewrite: checkpoint pending length out of range")
	}
	cp.pending = append([]byte(nil), data[pos:pos+pendingLen]...)
	return nil
}
