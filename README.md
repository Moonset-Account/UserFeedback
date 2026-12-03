# securepage

一个仅使用 Go 标准库实现的定长页完整性存储包，面向“本地保存、带 Merkle 完整性证明、整批改页、读证明、掉电恢复、旧根仍可独立验证”的场景。

- 语言版本：Go 1.20.2
- 第三方依赖：无
- 模块名：`securepage`

## 1. 题面约束与实现方式

### 定长页与叶哈希

- 每页长度由 `WithPageSize` 固定；默认 `4096` 字节。
- 页数由 `WithNumPages` 指定，必须是正的二的幂（`1, 2, 4, ...`），默认 `16`。
- 叶哈希绑定页号和内容，并加入领域分离前缀与长度：

```text
LeafHash(index, page) =
    SHA256(0x10 || BigEndianUint64(index) || BigEndianUint64(len(page)) || page)
```

### 区分左右子树的内部哈希

内部节点按有序左右孩子计算：

```text
InternalHash(left, right) = SHA256(0x20 || left || right)
```

交换左右子树会改变父哈希。整棵树是完整二叉 Merkle 树，根为所有叶哈希按层两两聚合的结果；`N=1` 时根就是叶哈希。

### 原子写模型

`Device` 接口把题面中的设备保证显式化：

```go
type Device interface {
    WritePageSlot(slot uint64, page []byte) error
    ReadPageSlot(slot uint64) ([]byte, error)

    WriteRootSlot(slot uint64, record []byte) error
    ReadRootSlot(slot uint64) ([]byte, error)

    Close() error
}
```

- 一次 `WritePageSlot` 对应一次原子页写。
- 一次 `WriteRootSlot` 对应一次原子根槽写。
- `MemoryDevice` 用 map 保存完整槽副本，适合合成故障测试。
- `FileDevice` 在目录中使用 `pages.bin` 与 `roots.bin`，每个槽一次定位全帧 `WriteAt` 后 `Sync`。
- `FaultDevice` 可在指定数量的已完成持久写之后模拟停电；它不会制造半帧写，因为题面保证单次槽写原子。

### 整批改页与“同页最后一次为准”

`ApplyBatch` 接收 `[]PageUpdate`。提交前先完成全部索引和长度校验，然后：

1. 按输入顺序把同一 `Index` 的更新合并到 map，后出现的数据覆盖先出现的数据；
2. 将去重后的页号升序排列；
3. 每个最终页只执行一次原子页槽写；
4. 从最近已提交根记录复制叶哈希和页槽映射，替换本批最终页；
5. 计算新 Merkle 根并编码完整根记录；
6. 执行一次原子根槽写，提交整个版本。

因此同一批中对同一页反复修改时，只有最后一次修改会落页并进入根。

### 掉电恢复与版本可见性

根记录是提交点，包含：

- 版本号；
- 页数、页长；
- Merkle 根；
- 全部叶哈希；
- 每个页号对应的不可变页槽 ID；
- 下一个可分配页槽 ID；
- CRC-32 校验。

提交顺序严格为“若干原子页写 → 一次原子根槽写”。恢复时从根槽 `0` 开始升序扫描，解码并校验 magic、长度、CRC、配置以及由叶哈希重算的 Merkle 根，选择最后一个连续且有效的根记录。

- 停电发生在根槽写之前：新页槽可能已存在，但没有新根引用它们；恢复后只能看到上一个完整版本。
- 停电发生在根槽写完成之后：新根记录完整可见，恢复后看到整个新版本。
- 页槽采用追加分配；失败批次留下的未引用页槽是孤儿。恢复后的下一批仍从最近已确认根记录中的 `NextPageSlot` 分配，可能覆盖这些孤儿槽，但不会影响任何已提交根。
- 根槽按版本保留，不覆盖旧根记录。

### 旧根读证明

每个已提交根记录都保留其完整叶哈希向量和页槽映射，因此即使当前版本已经更新，仍可通过：

- `Store.ProofAtVersion(version, index)`；
- `Store.ProofForRoot(root, index)`；
- `Store.ReadPageAtVersion(version, index)`；
- `Store.ReadPageForRoot(root, index)`

取得旧版本页和证明。

验证方不需要访问终端存储，只需保存此前对外确认的根，并使用读到的定长页：

```go
err := securepage.VerifyProof(oldConfirmedRoot, pageIndex, page, proof)
```

`Proof.Verify(trustedRoot, page)` 是等价的方法形式。验证会重算叶哈希、按自叶向根的步骤重算内部哈希，并核对证明根是否等于验证方持有的可信根。

## 2. 公开 API 摘要

```go
// 配置
func WithPageSize(size int) Option
func WithNumPages(count int) Option

// 打开内存设备或目录设备；Open/Recover 会自动恢复/初始化 genesis 版本
func Open(device Device, options ...Option) (*Store, error)
func Recover(device Device, options ...Option) (*Store, error)
func OpenFile(dir string, options ...Option) (*Store, error)
func NewFileDevice(dir string, pageSize, numPages int) (*FileDevice, error)
func NewMemoryDevice() *MemoryDevice
func NewFaultDevice(base Device, crashAfter int) *FaultDevice

// 读写与提交
func (s *Store) ReadPage(index uint64) ([]byte, error)
func (s *Store) ApplyBatch(updates []PageUpdate) (*Commit, error)
func (s *Store) CurrentVersion() uint64
func (s *Store) CurrentRoot() Hash
func (s *Store) CommittedVersions() []uint64
func (s *Store) Close() error

// 证明与历史版本
func (s *Store) Proof(index uint64) (*Proof, error)
func (s *Store) ProofAtVersion(version uint64, index uint64) (*Proof, error)
func (s *Store) ProofForRoot(root Hash, index uint64) (*Proof, error)
func (s *Store) ReadPageAtVersion(version uint64, index uint64) ([]byte, error)
func (s *Store) ReadPageForRoot(root Hash, index uint64) ([]byte, error)
func VerifyProof(trustedRoot Hash, pageIndex uint64, page []byte, proof *Proof) error

// 底层哈希，也可用于独立构造或核对
func LeafHash(pageIndex uint64, page []byte) Hash
func InternalHash(left, right Hash) Hash
func MerkleRoot(leaves []Hash) Hash
```

主要数据类型：

```go
type PageUpdate struct {
    Index uint64
    Data  []byte // 长度必须等于 WithPageSize
}

type Commit struct {
    Version uint64
    Root    Hash
    Changes []Change
}

type Proof struct {
    Version  uint64
    Root     Hash
    Index    uint64
    NumPages uint64
    PageSize int
    Depth    int
    Steps    []ProofStep
}

type ProofStep struct {
    Side Side // SideLeft / SideRight，表示兄弟节点位于哪一侧
    Node Hash
}
```

常用哨兵错误可用 `errors.Is` 判断，包括 `ErrInvalidPageSize`、`ErrInvalidTreeSize`、`ErrPageIndexOutOfRange`、`ErrSlotNotFound`、`ErrPowerLost`、`ErrProofInvalid`、`ErrRootNotFound`、`ErrCorruptRootRecord` 和 `ErrStoreClosed`。

## 3. 快速使用

### 内存合成数据

```go
package main

import (
    "fmt"

    "securepage"
)

func main() {
    device := securepage.NewMemoryDevice()
    store, err := securepage.Open(device,
        securepage.WithPageSize(64),
        securepage.WithNumPages(4),
    )
    if err != nil {
        panic(err)
    }
    defer store.Close()

    page := make([]byte, 64)
    page[0] = 0x42
    last := append([]byte(nil), page...)
    last[1] = 0x43 // 同一批中对页 0 的最后一次修改

    commit, err := store.ApplyBatch([]securepage.PageUpdate{
        {Index: 0, Data: page},
        {Index: 0, Data: last},
    })
    if err != nil {
        panic(err)
    }

    got, err := store.ReadPage(0)
    if err != nil {
        panic(err)
    }
    proof, err := store.Proof(0)
    if err != nil {
        panic(err)
    }
    if err := proof.Verify(commit.Root, got); err != nil {
        panic(err)
    }

    fmt.Printf("version=%d root=%x\n", commit.Version, commit.Root)
}
```

### 本地目录持久化

```go
store, err := securepage.OpenFile("./securepage-data",
    securepage.WithPageSize(4096),
    securepage.WithNumPages(16),
)
if err != nil {
    panic(err)
}
defer store.Close()
```

目录下会创建：

- `securepage-data/pages.bin`：定长原子页槽；
- `securepage-data/roots.bin`：定长根记录槽。

### 模拟两次持久写之间的停电

`FaultDevice.CrashAfter` 的语义：

- `0`：在第一次被包装的写之前断电；
- `k > 0`：让前 `k` 次写完整完成，然后在后续写之前或第 `k` 次写之后模拟断电；
- 所有已完成写都已透传给底层 `Device`。

```go
base := securepage.NewMemoryDevice()
fault := securepage.NewFaultDevice(base, crashAfter)

crashed, _ := securepage.Open(fault, securepage.WithPageSize(64), securepage.WithNumPages(4))
_, err := crashed.ApplyBatch(batch)
// errors.Is(err, securepage.ErrPowerLost)

recovered, err := securepage.Open(base, securepage.WithPageSize(64), securepage.WithNumPages(4))
// recovered 只呈现上一完整版本或已完成根槽提交的新版本
```

## 4. 运行方法

在本工作区根目录执行：

```bash
go test ./...
```

查看全部用例：

```bash
go test -v ./...
```

额外复核：

```bash
go test -race ./...
go test -count=20 ./...
gofmt -l *.go
```

本环境实际使用 `go version go1.20.2 darwin/arm64`。已执行并通过：

- `go test ./...`：`ok securepage`；
- `go test -v ./...`：全部顶层测试及子测试 `PASS`；
- `go test -race ./...`：`ok securepage`；
- `go test -count=20 ./...`：`ok securepage`；
- `gofmt -l *.go`：无输出。

## 5. 合成数据验证范围

测试全部使用本地构造的确定性页模式，不访问网络、不安装依赖、不读取工作区外凭据。

已覆盖的正常场景：

1. 叶哈希绑定页号、内容和长度；
2. 内部哈希对左右顺序敏感；
3. 页数 `1/2/4/8/16` 时，每页证明均可由对应根和页内容验证；
4. 篡改页内容或使用错误可信根时证明失败；
5. genesis 全零页的读取与证明；
6. 正常整批提交、当前页读取、当前根证明；
7. 文件设备创建、关闭、重新打开和提交后持久化。

已覆盖的题面边界与交错：

1. 同一批中同一页多次修改，最后一次生效；
2. 合并后每个不同页只产生一次页写，整批只产生一次根槽写；
3. 非法页长、越界页号在任何持久写之前被拒绝；
4. 空批为 no-op；
5. 旧根在后续多批之后仍可通过 `ProofForRoot` / `ProofAtVersion` 生成证明，并由保存旧根和旧页的验证方独立核对；
6. 对一个含 3 个不同页、1 个根写的批次，枚举 `CrashAfter=0..4` 的全部边界：
   - `0..3` 后恢复到旧版本；
   - `4`（根写完成后）恢复到新版本；
   - 每个边界后都校验全部当前页、当前证明、旧根历史证明；
7. 从空设备开始枚举全局写边界 `0..6`，覆盖 genesis 根写、4 个初始页写和首个提交根写；
8. 多轮崩溃交错：第一批崩溃留下孤儿槽 → 恢复并提交不同小批，复用孤儿槽 → 第二批在根写后崩溃 → 恢复看到完整 v3 → 继续提交 v4 → 再次打开设备并校验 v1..v4 全部历史根；
9. `FileDevice` 上的中途停电、关闭故障设备、重新打开目录、恢复到 v1、继续提交并再次重开校验。

## 6. 设计边界与如实说明

- 本实现提供完整性证明和崩溃一致性，不包含加密、访问控制或密钥管理；这些不是题面要求。
- 停电测试通过 `FaultDevice` 在“已完成的原子槽写之间”注入错误并重新打开同一底层设备来验证恢复逻辑；它不是操作系统级强制断电。单次槽写的原子性按题面设备保证和 `Device` 契约处理。
- `FileDevice` 对每次帧写执行 `WriteAt` 和 `Sync`，但具体文件系统/硬件对大于物理扇区的根槽帧是否提供掉电原子性，仍依赖题面声明的根槽原子写保证；测试没有、也不应构造半槽写。
- 当前保留所有根版本和页槽，不做历史压缩或垃圾回收；这是为了满足旧根证明可长期独立核对。
- 包内 `Store` 用互斥锁保护实例状态；跨进程并发写同一目录不在本次题面范围内。
