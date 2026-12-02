package merklesigner

import (
	"encoding/json"
	"errors"
	"os"
	"path/filepath"
	"sync"
)

// File-backed media. These are small reference implementations demonstrating
// the durability ordering required by the state machine:
//
//   - the counter file is fsynced and atomically renamed before any leaf key
//     is used;
//   - the record file is written with the same temp-file + rename + fsync
//     sequence so a torn write can never replace the previous sealed set.
//
// JSON is used as the on-disk envelope (see codec.go).

// FileCounter stores the reservation counter in a single text file.
type FileCounter struct {
	mu   sync.Mutex
	path string
}

// NewFileCounter opens (or creates) the counter file at path.
func NewFileCounter(path string) (*FileCounter, error) {
	c := &FileCounter{path: path}
	if _, err := os.Stat(path); errors.Is(err, os.ErrNotExist) {
		if err := c.write(0); err != nil {
			return nil, err
		}
	} else if err != nil {
		return nil, err
	}
	if _, err := c.Get(); err != nil {
		return nil, err
	}
	return c, nil
}

// Get implements CounterStore.
func (c *FileCounter) Get() (int, error) {
	c.mu.Lock()
	defer c.mu.Unlock()
	raw, err := os.ReadFile(c.path)
	if err != nil {
		return 0, err
	}
	var value int
	if err := json.Unmarshal(raw, &value); err != nil {
		return 0, err
	}
	if value < 0 {
		return 0, errors.New("merklesigner: negative counter on disk")
	}
	return value, nil
}

// Add implements CounterStore.
func (c *FileCounter) Add(delta int) (int, error) {
	if delta <= 0 {
		return 0, errors.New("merklesigner: counter delta must be positive")
	}
	c.mu.Lock()
	defer c.mu.Unlock()
	raw, err := os.ReadFile(c.path)
	if err != nil {
		return 0, err
	}
	var value int
	if err := json.Unmarshal(raw, &value); err != nil {
		return 0, err
	}
	value += delta
	if err := c.write(value); err != nil {
		return 0, err
	}
	return value, nil
}

func (c *FileCounter) write(value int) error {
	return atomicWriteJSON(c.path, value, 0o600)
}

// FileRecordStore keeps the sealed record set in one JSON document.
type FileRecordStore struct {
	mu   sync.Mutex
	path string
}

// NewFileRecordStore opens (or creates) the record file at path.
func NewFileRecordStore(path string) (*FileRecordStore, error) {
	r := &FileRecordStore{path: path}
	if _, err := os.Stat(path); errors.Is(err, os.ErrNotExist) {
		if err := r.Save(RecordData{}); err != nil {
			return nil, err
		}
	} else if err != nil {
		return nil, err
	}
	return r, nil
}

// Load implements RecordStore.
func (r *FileRecordStore) Load() (RecordData, error) {
	r.mu.Lock()
	defer r.mu.Unlock()
	raw, err := os.ReadFile(r.path)
	if err != nil {
		return RecordData{}, err
	}
	var envelope recordEnvelope
	if err := json.Unmarshal(raw, &envelope); err != nil {
		return RecordData{}, err
	}
	return envelope.toData(), nil
}

// Save implements RecordStore.
func (r *FileRecordStore) Save(data RecordData) error {
	r.mu.Lock()
	defer r.mu.Unlock()
	return atomicWriteJSON(r.path, newRecordEnvelope(data), 0o600)
}

func atomicWriteJSON(path string, value any, perm os.FileMode) error {
	dir := filepath.Dir(path)
	tmp, err := os.CreateTemp(dir, ".tmp-"+filepath.Base(path)+"-*")
	if err != nil {
		return err
	}
	tmpName := tmp.Name()
	encoded, err := json.MarshalIndent(value, "", "  ")
	if err != nil {
		_ = tmp.Close()
		_ = os.Remove(tmpName)
		return err
	}
	if _, err := tmp.Write(encoded); err != nil {
		_ = tmp.Close()
		_ = os.Remove(tmpName)
		return err
	}
	if err := tmp.Sync(); err != nil {
		_ = tmp.Close()
		_ = os.Remove(tmpName)
		return err
	}
	if err := tmp.Close(); err != nil {
		_ = os.Remove(tmpName)
		return err
	}
	if err := os.Chmod(tmpName, perm); err != nil {
		_ = os.Remove(tmpName)
		return err
	}
	if err := os.Rename(tmpName, path); err != nil {
		_ = os.Remove(tmpName)
		return err
	}
	// Sync the directory so the rename itself is durable.
	dirHandle, err := os.Open(dir)
	if err != nil {
		return err
	}
	defer dirHandle.Close()
	return dirHandle.Sync()
}
