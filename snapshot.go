package secretlink

import (
	"encoding/json"
	"fmt"
)

// SnapshotVersion is the only supported snapshot format version.
const SnapshotVersion = 1

// Snapshot is the exportable, power-loss-safe state of a Receiver. It contains
// the confirmed sequence set (the dedup authority), verified skips, the
// ordering cursor, and every batch assembly including sealed batches and
// verified messages waiting behind the gate.
type Snapshot struct {
	Version int                        `json:"version"`
	Streams map[string]*StreamSnapshot `json:"streams"`
}

// StreamSnapshot is the serialized state of one stream.
type StreamSnapshot struct {
	NextSeq   uint64                        `json:"next_seq"`
	Confirmed map[uint64]*ConfirmedSnapshot `json:"confirmed"`
	Skipped   map[uint64]*SkipRecord        `json:"skipped"`
	Sequences map[uint64]*SeqSnapshot       `json:"sequences"`
}

// ConfirmedSnapshot is a published sequence record.
type ConfirmedSnapshot struct {
	Seq     uint64 `json:"seq"`
	BatchID string `json:"batch_id"`
	Data    []byte `json:"data"`
	Auth    []byte `json:"auth"`
}

// SeqSnapshot is the serialized state of one (stream, seq).
type SeqSnapshot struct {
	ReadyBatch string                    `json:"ready_batch,omitempty"`
	Batches    map[string]*BatchSnapshot `json:"batches"`
}

// BatchSnapshot is the serialized state of one batch assembly.
type BatchSnapshot struct {
	BatchID      string           `json:"batch_id"`
	Parts        [2]*PartSnapshot `json:"parts"`
	Auth         []byte           `json:"auth"`
	Sealed       bool             `json:"sealed"`
	SealPosition Position         `json:"seal_position"`
	SealReason   string           `json:"seal_reason,omitempty"`
	Verified     bool             `json:"verified"`
	VerifyFailed bool             `json:"verify_failed"`
	Plaintext    []byte           `json:"plaintext,omitempty"`
}

// PartSnapshot is one share slot.
type PartSnapshot struct {
	Data []byte `json:"data"`
	Auth []byte `json:"auth"`
}

// ExportSnapshot returns a deep copy of the Receiver state suitable for
// writing to stable storage before a power loss. The returned value does not
// alias Receiver buffers.
func (r *Receiver) ExportSnapshot() *Snapshot {
	r.mu.Lock()
	defer r.mu.Unlock()

	snap := &Snapshot{Version: SnapshotVersion, Streams: make(map[string]*StreamSnapshot, len(r.streams))}
	for sid, s := range r.streams {
		ss := &StreamSnapshot{
			NextSeq:   s.nextSeq,
			Confirmed: make(map[uint64]*ConfirmedSnapshot, len(s.confirmed)),
			Skipped:   make(map[uint64]*SkipRecord, len(s.skipped)),
			Sequences: make(map[uint64]*SeqSnapshot, len(s.seqs)),
		}
		for seq, rec := range s.confirmed {
			ss.Confirmed[seq] = &ConfirmedSnapshot{
				Seq:     rec.Seq,
				BatchID: rec.BatchID,
				Data:    cloneBytes(rec.Data),
				Auth:    cloneBytes(rec.Auth),
			}
		}
		for seq, rec := range s.skipped {
			ss.Skipped[seq] = &SkipRecord{Seq: rec.Seq, Proof: cloneBytes(rec.Proof)}
		}
		for seq, sq := range s.seqs {
			qs := &SeqSnapshot{ReadyBatch: sq.readyBatch, Batches: make(map[string]*BatchSnapshot, len(sq.batches))}
			for bid, asm := range sq.batches {
				bs := &BatchSnapshot{
					BatchID:      asm.batchID,
					Auth:         cloneBytes(asm.auth),
					Sealed:       asm.sealed,
					SealPosition: asm.sealPosition,
					SealReason:   asm.sealReason,
					Verified:     asm.verified,
					VerifyFailed: asm.verifyFailed,
					Plaintext:    cloneBytes(asm.plaintext),
				}
				for i, p := range asm.parts {
					if p != nil {
						bs.Parts[i] = &PartSnapshot{Data: cloneBytes(p.data), Auth: cloneBytes(p.auth)}
					}
				}
				qs.Batches[bid] = bs
			}
			ss.Sequences[seq] = qs
		}
		snap.Streams[sid] = ss
	}
	return snap
}

// ExportJSON serializes the snapshot as JSON (byte slices are base64 encoded
// by encoding/json).
func (r *Receiver) ExportJSON() ([]byte, error) {
	return json.Marshal(r.ExportSnapshot())
}

// LoadJSON parses a JSON snapshot and loads it into the Receiver.
func (r *Receiver) LoadJSON(data []byte) error {
	var snap Snapshot
	if err := json.Unmarshal(data, &snap); err != nil {
		return fmt.Errorf("secretlink: invalid snapshot JSON: %w", err)
	}
	return r.LoadSnapshot(&snap)
}

// LoadSnapshot replaces the Receiver state with the given snapshot and then
// runs the ordering gate. Already-confirmed sequences are restored as
// confirmed and are never emitted again; verified messages that were waiting
// behind unresolved predecessors remain waiting until those predecessors
// resolve. Any messages newly releasable by the restored state are delivered
// to current subscribers.
func (r *Receiver) LoadSnapshot(snap *Snapshot) error {
	if snap == nil {
		return ErrNilSnapshot
	}
	if snap.Version != SnapshotVersion {
		return fmt.Errorf("%w: got version %d want %d", ErrSnapshotVersion, snap.Version, SnapshotVersion)
	}

	r.mu.Lock()
	streams := make(map[string]*streamState, len(snap.Streams))
	var emitted []Message
	for sid, ss := range snap.Streams {
		s := &streamState{
			id:        sid,
			nextSeq:   ss.NextSeq,
			confirmed: make(map[uint64]*PublishedRecord, len(ss.Confirmed)),
			skipped:   make(map[uint64]*SkipRecord, len(ss.Skipped)),
			seqs:      make(map[uint64]*seqState, len(ss.Sequences)),
		}
		for seq, cs := range ss.Confirmed {
			if cs == nil {
				continue
			}
			s.confirmed[seq] = &PublishedRecord{
				Seq:     cs.Seq,
				BatchID: cs.BatchID,
				Data:    cloneBytes(cs.Data),
				Auth:    cloneBytes(cs.Auth),
			}
		}
		for seq, sk := range ss.Skipped {
			if sk == nil {
				continue
			}
			s.skipped[seq] = &SkipRecord{Seq: sk.Seq, Proof: cloneBytes(sk.Proof)}
		}
		for seq, qs := range ss.Sequences {
			if qs == nil {
				continue
			}
			sq := &seqState{seq: seq, batches: make(map[string]*batchAssembly, len(qs.Batches))}
			for bid, bs := range qs.Batches {
				if bs == nil {
					continue
				}
				asm := &batchAssembly{
					batchID:      bs.BatchID,
					auth:         cloneBytes(bs.Auth),
					sealed:       bs.Sealed,
					sealPosition: bs.SealPosition,
					sealReason:   bs.SealReason,
					verified:     bs.Verified,
					verifyFailed: bs.VerifyFailed,
					plaintext:    cloneBytes(bs.Plaintext),
				}
				for i, p := range bs.Parts {
					if p != nil {
						asm.parts[i] = &sharePart{data: cloneBytes(p.Data), auth: cloneBytes(p.Auth)}
					}
				}
				sq.batches[bid] = asm
			}
			if qs.ReadyBatch != "" {
				if asm, ok := sq.batches[qs.ReadyBatch]; ok && asm.verified && len(asm.plaintext) > 0 {
					sq.readyBatch = qs.ReadyBatch
					sq.ready = &Message{
						StreamID: sid,
						Seq:      seq,
						BatchID:  qs.ReadyBatch,
						Data:     cloneBytes(asm.plaintext),
						Auth:     cloneBytes(asm.auth),
					}
				}
			}
			s.seqs[seq] = sq
		}
		streams[sid] = s
		emitted = append(emitted, r.advanceLocked(s)...)
	}
	r.streams = streams
	r.mu.Unlock()

	r.emit(emitted)
	return nil
}
