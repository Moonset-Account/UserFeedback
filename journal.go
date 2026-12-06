package printercache

import (
	"bufio"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"sync"
	"time"
)

// JournalFileName is the append-only JSONL record inside the cache directory.
const JournalFileName = "printer-cache-events.jsonl"

type eventType string

const (
	evDocRegistered   eventType = "doc_registered"
	evTaskStarted     eventType = "task_started"
	evTaskCancelled   eventType = "task_cancelled"
	evTaskCompleted   eventType = "task_completed"
	evPageFetched     eventType = "page_fetched"
	evStripDispatched eventType = "strip_dispatched"
	evConsumptionAck  eventType = "consumption_ack"
	evPageReleased    eventType = "page_released"
	evBufferErased    eventType = "buffer_erased"
	evSlotReused      eventType = "slot_reused"
)

// Event is one durable record. Seq is the monotonic journal sequence and is
// also embedded in every erasure receipt so maintenance can cross-check the
// receipt against the exact log position.
type Event struct {
	Seq  uint64          `json:"seq"`
	At   time.Time       `json:"at"`
	Type eventType       `json:"type"`
	Data json.RawMessage `json:"data,omitempty"`
}

// --- durable payloads (all plain JSON, stdlib only) ---

type docPageRecord struct {
	Index   int    `json:"index"`
	DataB64 string `json:"data_b64"`
}

type docRegisteredData struct {
	DocID string          `json:"doc_id"`
	Pages []docPageRecord `json:"pages"`
}

type taskStartedData struct {
	TaskID string `json:"task_id"`
	DocID  string `json:"doc_id"`
}

type taskStateData struct {
	TaskID string `json:"task_id"`
}

type pageFetchedData struct {
	TaskID     string `json:"task_id"`
	PageNo     int    `json:"page_no"`
	DocID      string `json:"doc_id"`
	DocPageNo  int    `json:"doc_page_no"`
	SlotID     string `json:"slot_id"`
	Generation uint64 `json:"generation"`
	Size       int    `json:"size"`
}

type stripDispatchedData struct {
	RequestID  string  `json:"request_id"`
	TaskID     string  `json:"task_id"`
	PageNo     int     `json:"page_no"`
	SlotID     string  `json:"slot_id"`
	Generation uint64  `json:"generation"`
	Ranges     []Range `json:"ranges"`
}

type consumptionAckData struct {
	RequestID string  `json:"request_id"`
	Ranges    []Range `json:"ranges"`
}

type pageReleasedData struct {
	TaskID string `json:"task_id"`
	PageNo int    `json:"page_no"`
}

type slotReusedData struct {
	SlotID          string `json:"slot_id"`
	Generation      uint64 `json:"generation"`
	PriorGeneration uint64 `json:"prior_generation"`
	DocID           string `json:"doc_id"`
	DocPageNo       int    `json:"doc_page_no"`
	Size            int    `json:"size"`
}

// Journal is an append-only JSONL event log. Every state transition that matters
// for cache sharing, consumption proof or erasure is fsynced before the
// corresponding operation is reported as done.
type Journal struct {
	path string
	mu   sync.Mutex
	f    *os.File
	seq  uint64
}

// OpenJournal opens (or creates) the journal in dir and returns it.
func OpenJournal(dir string) (*Journal, error) {
	if err := os.MkdirAll(dir, 0o700); err != nil {
		return nil, fmt.Errorf("printercache: create journal dir: %w", err)
	}
	path := filepath.Join(dir, JournalFileName)
	f, err := os.OpenFile(path, os.O_CREATE|os.O_RDWR|os.O_APPEND, 0o600)
	if err != nil {
		return nil, fmt.Errorf("printercache: open journal: %w", err)
	}
	j := &Journal{path: path, f: f}
	events, err := j.readAll()
	if err != nil {
		_ = f.Close()
		return nil, err
	}
	if len(events) > 0 {
		j.seq = events[len(events)-1].Seq
	}
	return j, nil
}

// Path returns the journal file path.
func (j *Journal) Path() string { return j.path }

// NextSeq returns the sequence that the next appended event will carry.
func (j *Journal) NextSeq() uint64 {
	j.mu.Lock()
	defer j.mu.Unlock()
	return j.seq + 1
}

// Append serializes and durably appends one event.
func (j *Journal) Append(typ eventType, payload any) (Event, error) {
	data, err := json.Marshal(payload)
	if err != nil {
		return Event{}, fmt.Errorf("printercache: encode event %s: %w", typ, err)
	}
	j.mu.Lock()
	defer j.mu.Unlock()
	j.seq++
	ev := Event{Seq: j.seq, At: time.Now().UTC(), Type: typ, Data: data}
	line, err := json.Marshal(ev)
	if err != nil {
		j.seq--
		return Event{}, fmt.Errorf("printercache: encode event: %w", err)
	}
	line = append(line, '\n')
	if _, err := j.f.Write(line); err != nil {
		j.seq--
		return Event{}, fmt.Errorf("printercache: append event: %w", err)
	}
	if err := j.f.Sync(); err != nil {
		return Event{}, fmt.Errorf("printercache: fsync journal: %w", err)
	}
	return ev, nil
}

// ReadAll replays the journal from disk. A torn final line (crash mid-write) is
// reported as an error so recovery never silently drops durable records.
func (j *Journal) ReadAll() ([]Event, error) {
	j.mu.Lock()
	defer j.mu.Unlock()
	return j.readAllLocked()
}

func (j *Journal) readAll() ([]Event, error) {
	j.mu.Lock()
	defer j.mu.Unlock()
	return j.readAllLocked()
}

func (j *Journal) readAllLocked() ([]Event, error) {
	f, err := os.Open(j.path)
	if err != nil {
		return nil, fmt.Errorf("printercache: read journal: %w", err)
	}
	defer f.Close()
	var events []Event
	sc := bufio.NewScanner(f)
	sc.Buffer(make([]byte, 0, 64*1024), 16*1024*1024)
	lineNo := 0
	for sc.Scan() {
		lineNo++
		line := sc.Bytes()
		if len(line) == 0 {
			continue
		}
		var ev Event
		if err := json.Unmarshal(line, &ev); err != nil {
			return nil, fmt.Errorf("printercache: corrupt journal line %d: %w", lineNo, err)
		}
		events = append(events, ev)
	}
	if err := sc.Err(); err != nil {
		return nil, fmt.Errorf("printercache: scan journal: %w", err)
	}
	return events, nil
}

// Close closes the underlying file.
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

// decodeData unmarshals an event payload into out.
func decodeData[T any](ev Event, out *T) error {
	if len(ev.Data) == 0 {
		return fmt.Errorf("printercache: event %s#%d has no payload", ev.Type, ev.Seq)
	}
	if err := json.Unmarshal(ev.Data, out); err != nil {
		return fmt.Errorf("printercache: decode event %s#%d: %w", ev.Type, ev.Seq, err)
	}
	return nil
}
