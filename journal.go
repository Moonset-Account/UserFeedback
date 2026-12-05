package pagemap

import (
	"encoding/binary"
	"encoding/json"
	"fmt"
	"hash/crc32"
	"os"
	"path/filepath"
	"sync"
)

// journalMagic prefixes every frame.
var journalMagic = [4]byte{'P', 'M', 'A', 'P'}

const (
	frameHeaderSize = 4 + 4 + 4 // magic + payload length + crc32
	journalFileName = "journal.log"
	rootPointerName = "root.json"
)

// ---- durable record DTOs (JSON on disk, stable and inspectable) ----

type journalRecord struct {
	Type  string        `json:"t"` // "root" | "plan" | "freed"
	Root  *journalRoot  `json:"root,omitempty"`
	Plan  *journalPlan  `json:"plan,omitempty"`
	Freed *journalFreed `json:"freed,omitempty"`
}

type journalRoot struct {
	ID       VersionID           `json:"id"`
	Parent   VersionID           `json:"parent"`
	PageSize uint64              `json:"pageSize"`
	Sizes    map[ObjectID]uint64 `json:"sizes"`
	Extents  []Extent            `json:"extents"`
}

type journalEntry struct {
	Page           PageID          `json:"page"`
	DroppedAt      VersionID       `json:"droppedAt"`
	FromVersion    VersionID       `json:"fromVersion"`
	Users          []ObjectID      `json:"users,omitempty"`
	OccupiedRanges []PhysicalRange `json:"ranges,omitempty"`
}

type journalPlan struct {
	Version VersionID      `json:"version"`
	Entries []journalEntry `json:"entries"`
}

type journalFreed struct {
	Page    PageID    `json:"page"`
	Version VersionID `json:"version"`
}

// Journal is an append-only CRC-framed log plus an atomically replaced root
// pointer file. All append methods are serialized by an internal mutex; the
// Store additionally serializes commits.
type Journal struct {
	dir      string
	logPath  string
	rootPath string

	mu sync.Mutex
	f  *os.File
}

// OpenJournal opens (creating if needed) the journal in dir. dir is created.
func OpenJournal(dir string) (*Journal, error) {
	if dir == "" {
		return nil, fmt.Errorf("pagemap: journal directory is required")
	}
	if err := os.MkdirAll(dir, 0o755); err != nil {
		return nil, fmt.Errorf("pagemap: create journal dir: %w", err)
	}
	// Best-effort removal of temp root-pointer files left by a crash during
	// atomic publication; rename is atomic so these are never referenced.
	matches, _ := filepath.Glob(filepath.Join(dir, "root-tmp-*"))
	for _, m := range matches {
		_ = os.Remove(m)
	}
	f, err := os.OpenFile(filepath.Join(dir, journalFileName), os.O_CREATE|os.O_RDWR|os.O_APPEND, 0o644)
	if err != nil {
		return nil, fmt.Errorf("pagemap: open journal: %w", err)
	}
	return &Journal{
		dir:      dir,
		logPath:  filepath.Join(dir, journalFileName),
		rootPath: filepath.Join(dir, rootPointerName),
		f:        f,
	}, nil
}

// Dir returns the metadata directory.
func (j *Journal) Dir() string { return j.dir }

// Close closes the log file.
func (j *Journal) Close() error {
	j.mu.Lock()
	defer j.mu.Unlock()
	if j.f == nil {
		return nil
	}
	err := j.f.Close()
	j.f = nil
	return err
}

// appendRecord encodes, frames, appends and fsyncs one record.
func (j *Journal) appendRecord(rec journalRecord) error {
	payload, err := json.Marshal(rec)
	if err != nil {
		return fmt.Errorf("pagemap: encode journal record: %w", err)
	}
	if uint64(len(payload)) > MaxJournalPayload {
		return fmt.Errorf("pagemap: journal payload too large: %d bytes", len(payload))
	}
	frame := make([]byte, frameHeaderSize+len(payload))
	copy(frame[0:4], journalMagic[:])
	binary.BigEndian.PutUint32(frame[4:8], uint32(len(payload)))
	binary.BigEndian.PutUint32(frame[8:12], crc32.ChecksumIEEE(payload))
	copy(frame[frameHeaderSize:], payload)

	j.mu.Lock()
	defer j.mu.Unlock()
	if j.f == nil {
		return ErrClosed
	}
	if _, err := writeFull(j.f, frame); err != nil {
		return fmt.Errorf("pagemap: append journal frame: %w", err)
	}
	if err := j.f.Sync(); err != nil {
		return fmt.Errorf("pagemap: fsync journal: %w", err)
	}
	return nil
}

func writeFull(f *os.File, b []byte) (int, error) {
	n := 0
	for len(b) > 0 {
		wn, err := f.Write(b)
		n += wn
		if err != nil {
			return n, err
		}
		if wn == 0 {
			return n, ioErrShortWrite
		}
		b = b[wn:]
	}
	return n, nil
}

var ioErrShortWrite = fmt.Errorf("pagemap: short write to journal")

// AppendRoot durably writes a complete root snapshot (the "write new mapping"
// step).
func (j *Journal) AppendRoot(r *Root) error {
	return j.appendRecord(journalRecord{
		Type: "root",
		Root: &journalRoot{
			ID:       r.id,
			Parent:   r.parent,
			PageSize: r.pageSize,
			Sizes:    r.sizes,
			Extents:  r.extents,
		},
	})
}

// AppendPlan durably writes the reclaim list for a newly published head.
func (j *Journal) AppendPlan(head VersionID, entries []ReclaimEntry) error {
	je := make([]journalEntry, 0, len(entries))
	for _, e := range entries {
		je = append(je, journalEntry{
			Page:           e.Page,
			DroppedAt:      e.DroppedAt,
			FromVersion:    e.FromVersion,
			Users:          e.Users,
			OccupiedRanges: e.OccupiedRanges,
		})
	}
	return j.appendRecord(journalRecord{
		Type: "plan",
		Plan: &journalPlan{Version: head, Entries: je},
	})
}

// AppendFreed durably records that one page was returned to the allocator.
func (j *Journal) AppendFreed(page PageID, head VersionID) error {
	return j.appendRecord(journalRecord{
		Type:  "freed",
		Freed: &journalFreed{Page: page, Version: head},
	})
}

// rootPointerFile is the on-disk publication marker.
type rootPointerFile struct {
	Version VersionID `json:"version"`
}

// WriteRootPointer atomically publishes id by writing a temp file, fsyncing it,
// renaming over root.json and fsyncing the directory. The rename is the commit
// point for publication.
func (j *Journal) WriteRootPointer(id VersionID) error {
	data, err := json.Marshal(rootPointerFile{Version: id})
	if err != nil {
		return err
	}
	data = append(data, '\n')

	tmp, err := os.CreateTemp(j.dir, "root-tmp-*")
	if err != nil {
		return fmt.Errorf("pagemap: create root pointer temp: %w", err)
	}
	tmpName := tmp.Name()
	cleanup := true
	defer func() {
		if cleanup {
			_ = os.Remove(tmpName)
		}
	}()
	if _, err := tmp.Write(data); err != nil {
		_ = tmp.Close()
		return fmt.Errorf("pagemap: write root pointer: %w", err)
	}
	if err := tmp.Sync(); err != nil {
		_ = tmp.Close()
		return fmt.Errorf("pagemap: fsync root pointer: %w", err)
	}
	if err := tmp.Close(); err != nil {
		return fmt.Errorf("pagemap: close root pointer: %w", err)
	}
	if err := os.Rename(tmpName, j.rootPath); err != nil {
		return fmt.Errorf("pagemap: publish root pointer: %w", err)
	}
	cleanup = false
	if err := syncDir(j.dir); err != nil {
		return fmt.Errorf("pagemap: fsync directory: %w", err)
	}
	return nil
}

// ReadRootPointer returns the published version id. The boolean is false when
// no root pointer file exists yet (fresh directory).
func (j *Journal) ReadRootPointer() (VersionID, bool, error) {
	data, err := os.ReadFile(j.rootPath)
	if os.IsNotExist(err) {
		return 0, false, nil
	}
	if err != nil {
		return 0, false, fmt.Errorf("pagemap: read root pointer: %w", err)
	}
	var rp rootPointerFile
	if err := json.Unmarshal(data, &rp); err != nil || rp.Version == 0 {
		return 0, false, fmt.Errorf("%w: %v", ErrRootPointer, err)
	}
	return rp.Version, true, nil
}

func syncDir(dir string) error {
	d, err := os.Open(dir)
	if err != nil {
		return err
	}
	defer d.Close()
	return d.Sync()
}

// Replay reads and validates the whole log. A partial or corrupt trailing frame
// stops replay at the last good frame and sets TornTail on the report; earlier
// frames are all intact because appends are the only write path.
func (j *Journal) Replay() ([]journalRecord, RecoveryReport, error) {
	data, err := os.ReadFile(j.logPath)
	if err != nil {
		if os.IsNotExist(err) {
			return nil, RecoveryReport{}, nil
		}
		return nil, RecoveryReport{}, fmt.Errorf("pagemap: read journal: %w", err)
	}
	var recs []journalRecord
	rep := RecoveryReport{}
	pos := 0
	for pos < len(data) {
		remaining := data[pos:]
		if len(remaining) < frameHeaderSize {
			rep.TornTail = true
			break
		}
		if string(remaining[0:4]) != string(journalMagic[:]) {
			rep.TornTail = true
			break
		}
		payloadLen := int(binary.BigEndian.Uint32(remaining[4:8]))
		wantCRC := binary.BigEndian.Uint32(remaining[8:12])
		if payloadLen <= 0 || uint64(payloadLen) > MaxJournalPayload ||
			frameHeaderSize+payloadLen > len(remaining) {
			rep.TornTail = true
			break
		}
		payload := remaining[frameHeaderSize : frameHeaderSize+payloadLen]
		if crc32.ChecksumIEEE(payload) != wantCRC {
			rep.TornTail = true
			break
		}
		var rec journalRecord
		if err := json.Unmarshal(payload, &rec); err != nil {
			rep.TornTail = true
			break
		}
		recs = append(recs, rec)
		switch rec.Type {
		case "root":
			rep.RootRecords++
		case "plan":
			rep.PlanRecords++
		case "freed":
			rep.FreedRecords++
		}
		pos += frameHeaderSize + payloadLen
	}
	return recs, rep, nil
}
