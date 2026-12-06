package tapearchive

import (
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"sync"
)

// 分区名称与文件名。
const (
	DataPartitionName    = "data"
	CatalogPartitionName = "catalog"

	dataFileName    = "data.tape"
	catalogFileName = "catalog.tape"
)

// Partition 是虚拟带上一个只追加的字节分区。
//
// 实现约定：
//   - Append 把 p 作为一条完整写入追加到分区真实末端，返回该写入的起始
//     偏移；成功返回时字节必须已对后续读取可见；
//   - 任何实现都不得修改或覆盖既有字节；
//   - ReadAt 遵循 io.ReaderAt 语义；
//   - Len 返回分区当前物理长度（包含残缺前缀与孤立记录），即下一次
//     Append 的物理写入点。
type Partition interface {
	Name() string
	Len() int64
	Append(p []byte) (offset int64, err error)
	ReadAt(p []byte, off int64) (n int, err error)
}

// Tape 是本地虚拟归档带：数据分区与目录分区相互独立、只能分别追加。
type Tape struct {
	Data    Partition
	Catalog Partition
}

// Close 关闭两个分区底层持有的资源（如文件句柄）。
func (t *Tape) Close() error {
	if t == nil {
		return nil
	}
	var firstErr error
	for _, p := range []Partition{t.Data, t.Catalog} {
		if c, ok := p.(io.Closer); ok && c != nil {
			if err := c.Close(); err != nil && firstErr == nil {
				firstErr = err
			}
		}
	}
	return firstErr
}

// NewMemPartition 创建一个进程内内存分区（合成测试与默认本地虚拟带）。
func NewMemPartition(name string) *MemPartition {
	return &MemPartition{name: name}
}

// NewMemTape 创建两个内存分区组成的虚拟带。
func NewMemTape() *Tape {
	return &Tape{
		Data:    NewMemPartition(DataPartitionName),
		Catalog: NewMemPartition(CatalogPartitionName),
	}
}

// MemPartition 是基于字节切片的只追加分区，带互斥保护。
type MemPartition struct {
	mu   sync.Mutex
	name string
	buf  []byte
}

func (m *MemPartition) Name() string { return m.name }

func (m *MemPartition) Len() int64 {
	m.mu.Lock()
	defer m.mu.Unlock()
	return int64(len(m.buf))
}

// Append 追加完整记录并返回起始偏移。
func (m *MemPartition) Append(p []byte) (int64, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	off := int64(len(m.buf))
	m.buf = append(m.buf, p...)
	return off, nil
}

func (m *MemPartition) ReadAt(p []byte, off int64) (int, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	if off < 0 {
		return 0, errors.New("tapearchive: negative read offset")
	}
	if off >= int64(len(m.buf)) {
		return 0, io.EOF
	}
	n := copy(p, m.buf[off:])
	if n < len(p) {
		return n, io.EOF
	}
	return n, nil
}

// Bytes 返回分区当前全部字节的副本，供测试做落带快照与前缀不变断言。
func (m *MemPartition) Bytes() []byte {
	m.mu.Lock()
	defer m.mu.Unlock()
	return append([]byte(nil), m.buf...)
}

// FilePartition 是落盘的只追加分区：每个分区对应目录下一个 .tape 文件，
// 每次 Append 后 fsync，模拟“已落带”的本地虚拟带。
type FilePartition struct {
	mu   sync.Mutex
	name string
	path string
	f    *os.File
}

// NewFilePartition 在 dir 下创建/打开名为 name 的分区文件（name 为
// DataPartitionName 或 CatalogPartitionName）。
func NewFilePartition(dir, name string) (*FilePartition, error) {
	if name != DataPartitionName && name != CatalogPartitionName {
		return nil, fmt.Errorf("tapearchive: unknown partition name %q", name)
	}
	if err := os.MkdirAll(dir, 0o755); err != nil {
		return nil, fmt.Errorf("create tape directory %q: %w", dir, err)
	}
	fileName := dataFileName
	if name == CatalogPartitionName {
		fileName = catalogFileName
	}
	path := filepath.Join(dir, fileName)
	f, err := os.OpenFile(path, os.O_RDWR|os.O_CREATE|os.O_APPEND, 0o600)
	if err != nil {
		return nil, fmt.Errorf("open partition %q (%s): %w", name, path, err)
	}
	return &FilePartition{name: name, path: path, f: f}, nil
}

// OpenFileTape 在 dir 下打开（不存在则创建）数据与目录两个分区文件，
// 返回可跨进程/跨挂载持久化的虚拟带。
func OpenFileTape(dir string) (*Tape, error) {
	data, err := NewFilePartition(dir, DataPartitionName)
	if err != nil {
		return nil, err
	}
	catalog, err := NewFilePartition(dir, CatalogPartitionName)
	if err != nil {
		_ = data.Close()
		return nil, err
	}
	return &Tape{Data: data, Catalog: catalog}, nil
}

func (p *FilePartition) Name() string { return p.name }

func (p *FilePartition) Len() int64 {
	p.mu.Lock()
	defer p.mu.Unlock()
	st, err := p.f.Stat()
	if err != nil {
		return 0
	}
	return st.Size()
}

func (p *FilePartition) Append(rec []byte) (int64, error) {
	p.mu.Lock()
	defer p.mu.Unlock()
	st, err := p.f.Stat()
	if err != nil {
		return 0, fmt.Errorf("stat partition %q: %w", p.name, err)
	}
	off := st.Size()
	if len(rec) == 0 {
		return off, nil
	}
	n, err := p.f.Write(rec)
	if err != nil {
		return off, fmt.Errorf("append to partition %q at %d: %w", p.name, off, err)
	}
	if n != len(rec) {
		return off, io.ErrShortWrite
	}
	// 让“前缀已落带”在重新打开句柄后即可见，并贴近掉电语义。
	if err := p.f.Sync(); err != nil {
		return off, fmt.Errorf("sync partition %q: %w", p.name, err)
	}
	return off, nil
}

func (p *FilePartition) ReadAt(buf []byte, off int64) (int, error) {
	return p.f.ReadAt(buf, off)
}

// Close 关闭分区文件句柄。
func (p *FilePartition) Close() error {
	p.mu.Lock()
	defer p.mu.Unlock()
	if p.f == nil {
		return nil
	}
	err := p.f.Close()
	p.f = nil
	return err
}
