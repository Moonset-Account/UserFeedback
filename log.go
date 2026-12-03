package stripejournal

import (
	"encoding/binary"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"sync"
)

// ErrCorruptLog is returned when a persisted log cannot be decoded.
var ErrCorruptLog = errors.New("stripejournal: corrupt or truncated log record")

// Slot is one persisted log slot: the final full image of one data block or
// the recomputed parity block of one stripe.
type Slot struct {
	BatchID uint64
	Kind    SlotKind
	Stripe  int
	Block   int // data block index; -1 for parity slots
	Image   []byte
}

// CommitMarker is the durable batch commit record. Presence of the marker is
// the single commit decision point for recovery.
type CommitMarker struct {
	BatchID   uint64
	SlotCount int
}

// LogRecord is one ordered entry in the log: either a Slot or a CommitMarker.
type LogRecord struct {
	Slot   *Slot
	Commit *CommitMarker
}

// LogStore is the durability boundary used by Engine. Implementations must
// make each appended record durable before Append returns (the engine models
// "slot-by-slot landing" this way).
type LogStore interface {
	AppendSlot(slot Slot) error
	AppendCommit(marker CommitMarker) error
	// Load returns all records in append order.
	Load() ([]LogRecord, error)
}

// LogTailTruncator is an optional capability implemented by stores that can
// drop a prefix-independent trailing suffix of records after recovery.
type LogTailTruncator interface {
	// TruncateRecords keeps the first keep records and discards the rest.
	TruncateRecords(keep int) error
}

// MemoryLog is an in-memory LogStore used for unit tests and synthetic runs.
// It is safe for concurrent use.
type MemoryLog struct {
	mu      sync.Mutex
	records []LogRecord
}

// NewMemoryLog creates an empty in-memory log.
func NewMemoryLog() *MemoryLog { return &MemoryLog{} }

// AppendSlot implements LogStore.
func (m *MemoryLog) AppendSlot(slot Slot) error {
	m.mu.Lock()
	defer m.mu.Unlock()
	cp := slot
	cp.Image = append([]byte(nil), slot.Image...)
	m.records = append(m.records, LogRecord{Slot: &cp})
	return nil
}

// AppendCommit implements LogStore.
func (m *MemoryLog) AppendCommit(marker CommitMarker) error {
	m.mu.Lock()
	defer m.mu.Unlock()
	cp := marker
	m.records = append(m.records, LogRecord{Commit: &cp})
	return nil
}

// Load implements LogStore and returns deep copies.
func (m *MemoryLog) Load() ([]LogRecord, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	out := make([]LogRecord, 0, len(m.records))
	for _, r := range m.records {
		switch {
		case r.Slot != nil:
			s := *r.Slot
			s.Image = append([]byte(nil), r.Slot.Image...)
			out = append(out, LogRecord{Slot: &s})
		case r.Commit != nil:
			c := *r.Commit
			out = append(out, LogRecord{Commit: &c})
		}
	}
	return out, nil
}

// TruncateRecords implements LogTailTruncator.
func (m *MemoryLog) TruncateRecords(keep int) error {
	m.mu.Lock()
	defer m.mu.Unlock()
	if keep < 0 {
		keep = 0
	}
	if keep > len(m.records) {
		keep = len(m.records)
	}
	m.records = m.records[:keep]
	return nil
}

// Close is a no-op for MemoryLog; it exists so both store implementations
// share a common closer shape in tests.
func (m *MemoryLog) Close() error { return nil }

// wireRecord is the JSON payload framed by a 4-byte big-endian length.
type wireRecord struct {
	Version   int    `json:"v"`
	Type      int    `json:"t"` // 1 = slot, 2 = commit
	BatchID   uint64 `json:"b"`
	Kind      int    `json:"k"`
	Stripe    int    `json:"s"`
	Block     int    `json:"d"`
	Image     []byte `json:"i"`
	SlotCount int    `json:"n"`
}

const wireVersion = 1

// FileLog is an append-only, fsynced, length-framed file-backed LogStore.
// Each Append call writes one frame and syncs the file, so a returned nil
// error means the record has landed on disk.
type FileLog struct {
	path string
	mu   sync.Mutex
	f    *os.File
}

// OpenFileLog opens (creating if needed) the log file at path for append.
func OpenFileLog(path string) (*FileLog, error) {
	f, err := os.OpenFile(path, os.O_CREATE|os.O_RDWR|os.O_APPEND, 0o644)
	if err != nil {
		return nil, fmt.Errorf("stripejournal: open log %q: %w", path, err)
	}
	return &FileLog{path: path, f: f}, nil
}

// Path returns the backing file path.
func (l *FileLog) Path() string { return l.path }

// Close closes the backing file.
func (l *FileLog) Close() error {
	l.mu.Lock()
	defer l.mu.Unlock()
	if l.f == nil {
		return nil
	}
	err := l.f.Close()
	l.f = nil
	return err
}

func encodeFrame(wr wireRecord) ([]byte, error) {
	payload, err := json.Marshal(wr)
	if err != nil {
		return nil, fmt.Errorf("stripejournal: encode log record: %w", err)
	}
	frame := make([]byte, 4+len(payload))
	binary.BigEndian.PutUint32(frame[:4], uint32(len(payload)))
	copy(frame[4:], payload)
	return frame, nil
}

func (l *FileLog) writeFrame(wr wireRecord) error {
	frame, err := encodeFrame(wr)
	if err != nil {
		return err
	}
	l.mu.Lock()
	defer l.mu.Unlock()
	if l.f == nil {
		return errors.New("stripejournal: file log is closed")
	}
	if _, err := writeFull(l.f, frame); err != nil {
		return fmt.Errorf("stripejournal: write log frame: %w", err)
	}
	if err := l.f.Sync(); err != nil {
		return fmt.Errorf("stripejournal: sync log: %w", err)
	}
	return nil
}

func writeFull(w io.Writer, p []byte) (int, error) {
	total := 0
	for total < len(p) {
		n, err := w.Write(p[total:])
		total += n
		if err != nil {
			return total, err
		}
		if n == 0 {
			return total, io.ErrShortWrite
		}
	}
	return total, nil
}

// AppendSlot implements LogStore.
func (l *FileLog) AppendSlot(slot Slot) error {
	return l.writeFrame(wireRecord{
		Version: wireVersion,
		Type:    1,
		BatchID: slot.BatchID,
		Kind:    int(slot.Kind),
		Stripe:  slot.Stripe,
		Block:   slot.Block,
		Image:   append([]byte(nil), slot.Image...),
	})
}

// AppendCommit implements LogStore.
func (l *FileLog) AppendCommit(marker CommitMarker) error {
	return l.writeFrame(wireRecord{
		Version:   wireVersion,
		Type:      2,
		BatchID:   marker.BatchID,
		SlotCount: marker.SlotCount,
	})
}

// readFrames decodes every complete frame in data and returns the decoded
// wire records together with the byte offset immediately after each frame.
func readFrames(data []byte) ([]wireRecord, []int64, error) {
	var recs []wireRecord
	var ends []int64
	off := 0
	for off < len(data) {
		if len(data)-off < 4 {
			return nil, nil, fmt.Errorf("%w: truncated length header at offset %d", ErrCorruptLog, off)
		}
		pLen := int(binary.BigEndian.Uint32(data[off : off+4]))
		frameEnd := off + 4 + pLen
		if pLen <= 0 || frameEnd > len(data) {
			return nil, nil, fmt.Errorf("%w: bad payload length %d at offset %d", ErrCorruptLog, pLen, off)
		}
		var wr wireRecord
		if err := json.Unmarshal(data[off+4:frameEnd], &wr); err != nil {
			return nil, nil, fmt.Errorf("%w: json at offset %d: %v", ErrCorruptLog, off, err)
		}
		if wr.Version != wireVersion {
			return nil, nil, fmt.Errorf("%w: unsupported wire version %d", ErrCorruptLog, wr.Version)
		}
		recs = append(recs, wr)
		ends = append(ends, int64(frameEnd))
		off = frameEnd
	}
	return recs, ends, nil
}

func wireToRecord(wr wireRecord) (LogRecord, error) {
	switch wr.Type {
	case 1:
		return LogRecord{Slot: &Slot{
			BatchID: wr.BatchID,
			Kind:    SlotKind(wr.Kind),
			Stripe:  wr.Stripe,
			Block:   wr.Block,
			Image:   append([]byte(nil), wr.Image...),
		}}, nil
	case 2:
		return LogRecord{Commit: &CommitMarker{BatchID: wr.BatchID, SlotCount: wr.SlotCount}}, nil
	default:
		return LogRecord{}, fmt.Errorf("%w: unknown record type %d", ErrCorruptLog, wr.Type)
	}
}

// Load implements LogStore by reading the backing file.
func (l *FileLog) Load() ([]LogRecord, error) {
	l.mu.Lock()
	path := l.path
	l.mu.Unlock()
	data, err := os.ReadFile(path)
	if err != nil {
		return nil, fmt.Errorf("stripejournal: read log %q: %w", path, err)
	}
	wrs, _, err := readFrames(data)
	if err != nil {
		return nil, err
	}
	out := make([]LogRecord, 0, len(wrs))
	for _, wr := range wrs {
		rec, err := wireToRecord(wr)
		if err != nil {
			return nil, err
		}
		out = append(out, rec)
	}
	return out, nil
}

// TruncateRecords implements LogTailTruncator by truncating the file to the
// byte offset after the first keep frames.
func (l *FileLog) TruncateRecords(keep int) error {
	l.mu.Lock()
	defer l.mu.Unlock()
	if l.f == nil {
		return errors.New("stripejournal: file log is closed")
	}
	data, err := os.ReadFile(l.path)
	if err != nil {
		return fmt.Errorf("stripejournal: read log for truncate: %w", err)
	}
	_, ends, err := readFrames(data)
	if err != nil {
		return err
	}
	if keep < 0 {
		keep = 0
	}
	if keep >= len(ends) {
		return nil
	}
	if err := l.f.Truncate(ends[keep-1]); err != nil {
		return fmt.Errorf("stripejournal: truncate log: %w", err)
	}
	if err := l.f.Sync(); err != nil {
		return fmt.Errorf("stripejournal: sync after truncate: %w", err)
	}
	return nil
}
