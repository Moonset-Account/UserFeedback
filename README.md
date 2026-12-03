# edgeimager — 离线镜像裁剪库

`edgeimager` 是一个纯 Go（仅依赖标准库，Go 1.20.2）的离线容器镜像裁剪库，
面向只能保存指定平台内容的边缘镜像库。它实现了一套简化但自洽的、
按摘要（SHA-256）内容寻址的 OCI 子集模型，并提供"选择 → 裁剪 → 重编码 →
再拉取核对"的完整离线流水线。

## 内容模型

- 所有 blob（镜像清单、索引、配置、层、制品附件）都按摘要存储，读取即校验摘要。
- 根是一个 image index，其条目可以是带平台描述符的镜像清单，也可以是
  **可嵌套的子索引**（支持多层嵌套、平台标签指向子索引等交错结构）。
- 镜像清单引用一个 config 和有序的 layer 列表。
- 制品附件是带 `subject` 指针的镜像清单，主题指针只用于把附件关联到
  **实际被保留的目标清单**，不会反向带入任何未选平台。

## 公开 API

### 摘要与错误（`digest.go`）

| 符号 | 说明 |
| --- | --- |
| `type Digest string` | `algorithm:hex` 形式的内容摘要 |
| `func SHA256Digest(data []byte) Digest` | 计算 SHA-256 摘要 |
| `func (d Digest) Validate() error` | 算法/长度/小写 hex 校验 |
| `func (d Digest) Verify(data []byte) bool` | 字节内容与摘要比对 |
| `func (d Digest) VerifyReader(r io.Reader) error` | 流式校验 |
| `var ErrNotFound` | 摘要在库中不存在 |
| `var ErrDigestMismatch` | 存储内容与声称摘要不符（损坏） |

### 类型（`types.go`）

`Platform`、`Descriptor`、`ImageManifest`、`Index`，以及
`DecodeIndex` / `DecodeImageManifest`（互斥解析，类型不符即报错）、
`MarshalIndex` / `MarshalImageManifest`（确定性重编码）。媒体类型常量：
`MediaTypeImageManifest`、`MediaTypeImageIndex`、`MediaTypeEmptyJSON`。

### 存储（`store.go`）

| 符号 | 说明 |
| --- | --- |
| `type Catalog interface` | 只读端：`Root`、`GetBlob`（强制摘要校验）、`EnumerateManifests`、`Referrers` |
| `type WritableCatalog interface` | 写入端：`PutBlob`、`SetRoot` |
| `type MemStore` | 并发安全的内存实现；引用关系在入库时建立，内容后续损坏不会让附件从 `Referrers` 枚举中消失，从而能被报告为损坏 |
| `func NewMemStore() *MemStore` | 构造空库 |

### 选择与损坏报告（`platform.go`、`select.go`）

| 符号 | 说明 |
| --- | --- |
| `type VariantOrder` | 设备支持的 `OS`/`Architecture` 与有序变体（靠前优先级更高） |
| `func Select(catalog, device, order) (*Selection, []Corruption, error)` | 按变体优先级深度优先选择首个完整可运行清单 |
| `type Corruption` | 损坏候选：设备、从根到该描述符的路径 `Path`/`PathString()`、描述符、原因 |
| `type NoMatchError` / `var ErrNoMatch` | 无完整可运行清单；`errors.Is(err, ErrNoMatch)` 成立，并携带全部损坏记录 |

选择规则：

1. 逐设备按变体顺序遍历；同一变体下按索引条目顺序处理，嵌套索引深度优先递归。
2. 高优先级候选**声称匹配但内容损坏**（清单/config/层/嵌套索引缺失或摘要不符）时，
   记录带完整路径的 `Corruption`，然后继续评估后续候选与下一优先级变体。
3. 带平台标签但指向子索引的外层条目按 os/arch 匹配后递归，变体由子条目决定。
4. 所有变体都无完整候选时返回 `*NoMatchError`，内含全部损坏路径。

### 裁剪（`prune.go`）

| 符号 | 说明 |
| --- | --- |
| `type DeviceRequest` | 设备名 + 变体顺序 |
| `type Options` | 设备列表与 `AllowedAttachmentKinds`（允许带入的附件种类） |
| `type Report` | 选择结果、保留清单/配置/层/附件/索引摘要、共享层、附件处置、索引删项、损坏记录 |
| `func Prune(source Catalog, target WritableCatalog, opts Options) (*Report, error)` | 执行裁剪 |

裁剪保证：

- 保留每个设备所选清单的**原始逐字节清单**及其 config 和全部层；
- 附件仅当 ① `subject` 指向被保留目标，② 种类在 `AllowedAttachmentKinds`
  内时才带入（同时带入附件自身的 config/负载层，保持自洽）；
- 附件损坏/缺失时跳过并在 `Report.AttachmentCorruption` 报告，不影响主清单；
- 索引删项后**重新编码**，自子索引向父索引逐级更新描述符的 size/摘要，
  产生与旧根不同的新根摘要；删空的嵌套索引整体移除；
- 共享层在目标库只保存一份（内容寻址 map 天然去重，`Report.SharedLayers` 记账）。

### 再拉取核对（`pull.go`）

| 符号 | 说明 |
| --- | --- |
| `func Pull(catalog, device, order)` | 在（裁剪后的）库上重新执行选择 |
| `func VerifyPull(pruned, originalSelections, requests) ([]PullResult, error)` | 逐设备重拉，断言清单与原库所选**逐字节一致**，并重验 config/层摘要 |

## 运行方法

```bash
go test ./...                 # 全部测试
go test ./... -race           # 竞态检测
go test -run TestPrune ./...  # 仅跑裁剪相关用例
go test -v ./...              # 列出全部用例
```

无外部依赖、无需网络、无 `go.sum`；不需要 `go get` 或安装任何模块。

## 验证范围（本地合成数据）

测试全部基于 `helpers_test.go` 中的内存合成数据，覆盖题面要求的正常、
边界与交错场景：

**正常路径**
- 变体优先级选择（`v8` 先于 `v7`，嵌套索引深度优先胜出）；
- 多设备端到端裁剪 → 新根重编码 → 再拉取清单逐字节一致；
- 多设备共享层在目标库只存一份（断言物理 blob 总数与 `SharedLayers`）；
- 允许种类附件随保留目标带入，附件自身 config/负载一并保留。

**损坏与边界**
- 高优先级清单损坏后回退到低优先级变体，损坏路径完整报告；
- 层损坏、config 缺失（`ErrNotFound`）、嵌套索引损坏的路径记录；
- 全部候选损坏时返回 `NoMatchError`，`errors.Is(..., ErrNoMatch)` 成立；
- 附件内容损坏被跳过并单独报告，健康附件不受影响；
- 附件 config/负载层损坏时**先整组校验再写入**，附件清单不会作为孤儿 blob 残留；
- 裁剪失败时目标库保持为空；输入校验（nil 库、空设备、空附件种类）。

**附件隔离**
- `Referrers` 只按 `subject` 指针枚举；未选平台（如 windows）上的附件
  绝不进入裁剪库；种类不在允许列表的附件被拒绝并给出处置原因。

**交错/嵌套**
- 平台标签描述符指向嵌套索引时按 os/arch 递归、变体由子条目决定；
- 三层嵌套索引删项后子→父逐级更新摘要，最深层仅保留所选变体，
  并通过新根完成再拉取逐字节核对；
- 删空的嵌套索引被整体移除并有 `Dropped` 记录。

**工程性**
- JSON 类型互斥解析与往返、重编码后摘要必然变化；
- 16 goroutine × 200 轮混合读写的并发测试，在 `-race` 下通过。

## 安全说明

本库只实现题面规定的**防御性判断**：摘要校验、类型互斥解析、损坏/缺失
检测与报告、附件主题与种类白名单。不包含、也不会生成任何利用、入侵、
攻击或规避载荷；不进行任何网络访问。
