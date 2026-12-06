package cabinet

import (
	"io"
	"os"
	"sync"
)

// Store is the random-access byte storage behind a Cabinet. Both reads and
// writes use absolute offsets; implementations must be safe for concurrent
// use. *MemoryStore and *FileStore are provided for tests and local use.
type Store interface {
	io.ReaderAt
	io.WriterAt
	// Size returns the current total size of the stored container in bytes.
	Size() (int64, error)
}

// MemoryStore is an in-memory Store used by tests and embeddable applications.
// It grows as needed and is safe for concurrent use. All data is synthetic
// and never leaves the process.
type MemoryStore struct {
	mu  sync.RWMutex
	buf []byte
}

// NewMemoryStore returns an empty in-memory store.
func NewMemoryStore() *MemoryStore {
	return &MemoryStore{}
}

// ReadAt implements io.ReaderAt.
func (m *MemoryStore) ReadAt(p []byte, off int64) (int, error) {
	if off < 0 {
		return 0, ErrStore
	}
	m.mu.RLock()
	defer m.mu.RUnlock()
	if off >= int64(len(m.buf)) {
		return 0, io.EOF
	}
	n := copy(p, m.buf[off:])
	if n < len(p) {
		return n, io.ErrUnexpectedEOF
	}
	return n, nil
}

// WriteAt implements io.WriterAt, growing the backing buffer when necessary.
func (m *MemoryStore) WriteAt(p []byte, off int64) (int, error) {
	if off < 0 {
		return 0, ErrStore
	}
	m.mu.Lock()
	defer m.mu.Unlock()
	end := off + int64(len(p))
	if end < off { // overflow guard
		return 0, ErrStore
	}
	if int64(len(m.buf)) < end {
		grown := make([]byte, end)
		copy(grown, m.buf)
		m.buf = grown
	}
	copy(m.buf[off:], p)
	return len(p), nil
}

// Size implements Store.
func (m *MemoryStore) Size() (int64, error) {
	m.mu.RLock()
	defer m.mu.RUnlock()
	return int64(len(m.buf)), nil
}

// Bytes returns a defensive copy of the complete stored bytes. It is intended
// for tests that inspect the serialized container (for example to prove that
// plaintext markers never appear on disk).
func (m *MemoryStore) Bytes() []byte {
	m.mu.RLock()
	defer m.mu.RUnlock()
	return append([]byte(nil), m.buf...)
}

// FileStore is a local-file-backed Store. The file is opened read-write and
// created with mode 0o600 when it does not exist. It performs no network or
// credential access.
type FileStore struct {
	f *os.File
}

// CreateFileStore creates (or truncates? no — opens/creates without truncate)
// a FileStore at path. Use Create on the Cabinet to initialize a container.
func CreateFileStore(path string) (*FileStore, error) {
	f, err := os.OpenFile(path, os.O_RDWR|os.O_CREATE, 0o600)
	if err != nil {
		return nil, err
	}
	return &FileStore{f: f}, nil
}

// OpenFileStore opens an existing local file read-write.
func OpenFileStore(path string) (*FileStore, error) {
	f, err := os.OpenFile(path, os.O_RDWR, 0o600)
	if err != nil {
		return nil, err
	}
	return &FileStore{f: f}, nil
}

// ReadAt implements io.ReaderAt on the underlying file.
func (s *FileStore) ReadAt(p []byte, off int64) (int, error) {
	return s.f.ReadAt(p, off)
}

// WriteAt implements io.WriterAt on the underlying file.
func (s *FileStore) WriteAt(p []byte, off int64) (int, error) {
	return s.f.WriteAt(p, off)
}

// Size returns the file size.
func (s *FileStore) Size() (int64, error) {
	info, err := s.f.Stat()
	if err != nil {
		return 0, err
	}
	return info.Size(), nil
}

// Sync flushes written data to stable storage.
func (s *FileStore) Sync() error { return s.f.Sync() }

// Close closes the underlying file.
func (s *FileStore) Close() error { return s.f.Close() }

// Path returns the backing file path.
func (s *FileStore) Path() string { return s.f.Name() }
