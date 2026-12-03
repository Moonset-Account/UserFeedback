# consentring — 按采样序号授权的预录环形缓存组件（Go 1.20.2）

带预录功能的采集器会持续把输入块写入环形缓存，用户按保存键时才生成可分享片段。
本包实现一个**按采样序号执行授权**的缓存组件：每个输入块记录声道、起始序号、
样本与采集当时的同意版本；保存时对每个采样位置同时检查

1. **采样当时的授权**——块上记录的同意版本是否授予了本次用途；
2. **保存时仍有效的用途**——用途当前是否激活、是否命中按实例/声道/序号区间
   记录的撤回规则。

未通过或缓存中已不存在的位置，一律用**定长零静音**补齐，并返回连续分段标记；
无论跨环形缓存尾部、发生回绕覆盖，还是相邻块授权不同，输出样本数恒等于请求
长度，即原始时间长度不变。

仅使用 Go 标准库，无第三方依赖、无网络访问。

## 目录

| 文件 | 内容 |
| --- | --- |
| `go.mod` | 模块 `consentring`，`go 1.20` |
| `types.go` | 全部公开类型、原因码常量、`Clip`/`Marker` 及辅助方法 |
| `consent.go` | `ConsentGuard`：历史版本授权、当前用途有效性、范围撤回 |
| `cache.go` | 定容序号环形 `ring`、`Cache` 的 `Write`/`Save`/`SaveChannels` 与参数校验 |
| `markers.go` | 逐位置分类结果合并为连续 `Marker` 分区 |
| `cache_test.go` | 合成数据测试：正常路径、回绕/覆盖、相邻授权、双重闸门、撤回作用域、重启隔离、并发等 |
| `example_test.go` | 可运行的端到端示例 `ExampleCache_Save` |

## 运行方法

环境要求 Go 1.20.x（开发与实测版本为 `go1.20.2 darwin/arm64`）。在本目录下：

```bash
go test ./... -count=1          # 运行全部测试（题面要求的命令）
go test ./... -count=1 -v      # 查看每个用例与子测试
go test -race ./... -count=1    # 竞态检测（本机实测通过）
gofmt -l .                      # 格式检查，无输出即干净
```

`go.mod` 不声明任何依赖，因此不需要 `go.sum`，也不需要联网或安装依赖。

## 核心模型

### 标识与输入块

- `InstanceID`：一次设备启动/编号纪元。设备重启后序号从 0 重新编号，
  不同实例的缓存分环存储、按请求中的 `Instance` 路由。
- `ChannelID`：实例内的声道。
- `Purpose`：保存用途，例如 `"share"`。
- `ConsentVersion`：采集当时生效的同意版本，随块记录、按样本解析。

```go
type Block struct {
    Instance InstanceID      // 设备启动纪元（重启隔离用）
    Channel  ChannelID       // 声道
    StartSeq int64           // Samples[0] 的采样序号（>= 0）
    Samples  []int16         // 有符号 16-bit PCM；写入时会被复制
    Consent  ConsentVersion  // 采集当时的同意版本
}
```

序号坐标是 **每 (Instance, Channel) 独立**的非负整数空间。

### 环形存储与回绕/覆盖

每个 `(Instance, Channel)` 对应一个容量为 `capacity` 样本的定容环：

- 槽位下标为 `seq % capacity`；
- 每个槽同时保存 `seqOf`（该槽当前所属序号）、`consent`（来源块版本）、
  `present` 与样本；
- 新写入按序号落槽，超出容量即回绕覆盖旧槽；
- 读取序号 `seq` 时，仅当槽位存在且 `seqOf[idx] == seq` 才返回真实样本，
  否则判定为 `unavailable`（从未写入或已被覆盖淘汰）。

因此“请求跨缓存物理尾部”（序号映射跨过数组末尾）与“部分序号被覆盖”都只是
逐位置判定，输出区间不做任何平移或截断。

### 保存判定顺序（每个输出位置）

`Cache.Save(SaveRequest)` 返回 `*Clip`，`len(Clip.Samples) == SaveRequest.Length`。
位置分类按以下优先级确定（前者命中即停止）：

| 顺序 | 条件 | `Reason` | 样本处理 | `Marker.Detail` |
| --- | --- | --- | --- | --- |
| 1 | 请求实例无任何缓存 | `unknown-instance` | 静音 | `""` |
| 2 | 实例存在但无声道环 | `unknown-channel` | 静音 | `""` |
| 3 | 槽位无匹配序号（未写/被覆盖） | `unavailable` | 静音 | `""` |
| 4 | 块记录的同意版本未授予该用途（含未知版本） | `capture-consent-denied` | 静音 | 同意版本号 |
| 5 | 命中保存时有效的撤回规则 | `revoked` | 静音 | 撤回规则 ID（最新匹配优先） |
| 6 | 用途当前未激活 | `purpose-inactive` | 静音 | `""` |
| 7 | 全部通过 | `allowed` | 保留原始样本 | `""` |

`Clip.Markers` 把相邻且 `(Reason, Detail)` 相同的位置合并为
`Marker{Offset, Length, Reason, Detail}`，所有标记从偏移 0 开始**严格无缝
分区**整个输出；测试中的 `assertPartition` 对每个保存结果断言这一不变量。

### 撤回作用域

```go
type Revocation struct {
    ID       string        // 可选，回显到 Marker.Detail；为空时自动生成 rev-N
    Instance InstanceID    // 空 = 所有实例
    Channel  ChannelID     // 空 = 所有声道
    Range    *SeqRange     // nil = 全部序号；否则为半开区间 [Start, End)
    Purpose  Purpose       // 空 = 所有用途
}
```

- **只撤一条声道**：`Revocation{Instance: "boot-1", Channel: "right"}`
  （`Range` 为 nil）——该声道全部序号被拒，其他声道不受影响。
- **只撤一个序号区间**：`Revocation{Instance: "boot-1", Range: &SeqRange{Start: 2, End: 6}}`
  （`Channel` 为空）——`[2,6)` 在该实例的所有声道上生效，边界精确到采样序号，
  即使区间跨过相邻块边界也按序号切分标记。
- 还可叠加 `Purpose` 做单用途撤回；`Instance` 为空表示跨纪元规则。
- 授权为**默认拒绝**：未注册的同意版本、未激活的用途一律拒绝。

### 重启与实例隔离

`SaveRequest.Instance` 为必填（空值返回错误）。`Cache` 内部按实例分图路由：

- 同一组件内可同时保留 `boot-1` 与重启后的 `boot-2`（两者序号都从 0 开始），
  `boot-2` 的保存请求只能读到 `boot-2` 的环，即使容量很小、序号在槽位上
  发生碰撞也不会串读旧实例样本；
- 实例级撤回同样按 `Instance` 匹配，不影响新实例；
- 可用 `Cache.DropInstance(id)` 在确认旧纪元废弃后清除其全部环；
- 真实进程重启通常会新建 `Cache`（内存环自然清空），本组件的多实例路由
  使“旧实例缓存不得被新实例保存请求读出”这一要求可在同一进程内被直接验证。

## 公开 API 速览

```go
// 构造
func NewCache(capacity int, guard *ConsentGuard) (*Cache, error)
func NewConsentGuard() *ConsentGuard

// 采集写入（Samples 会被复制；参数非法返回 error）
func (c *Cache) Write(b Block) error

// 单声道保存：核心序号授权入口
func (c *Cache) Save(req SaveRequest) (*Clip, error)

// 多声道同区间保存（返回按请求顺序排列的 []Track，每轨长度均为 Length）
func (c *Cache) SaveChannels(req MultiSaveRequest) (*MultiClip, error)

// 实例管理/观测
func (c *Cache) DropInstance(id InstanceID)
func (c *Cache) InstanceExists(id InstanceID) bool
func (c *Cache) Capacity() int

// 授权状态维护
func (g *ConsentGuard) RegisterVersion(v ConsentVersion, purposes ...Purpose)
func (g *ConsentGuard) VersionGrants(v ConsentVersion, p Purpose) bool
func (g *ConsentGuard) CaptureAllowed(version ConsentVersion, p Purpose) bool
func (g *ConsentGuard) SetPurposeActive(p Purpose, active bool)
func (g *ConsentGuard) PurposeActive(p Purpose) bool
func (g *ConsentGuard) Revoke(r Revocation) string
func (g *ConsentGuard) Revocations() []Revocation
func (g *ConsentGuard) MatchingRevocation(t Target) (Revocation, bool)

// 结果查询
func (c *Clip) MarkerAt(offset int) (Marker, bool)
func (c *Clip) ReasonAt(offset int) Reason
func (c *Clip) DeniedMarkers() []Marker
```

所有导出类型、常量与字段的语义见 `types.go` 顶部及各声明处注释；
`example_test.go` 中的 `ExampleCache_Save` 是可运行的端到端用法示例。

## 快速示例

```go
guard := consentring.NewConsentGuard()
guard.RegisterVersion("consent-v1", "share") // 采集当时的版本授予 share
guard.SetPurposeActive("share", true)         // 保存时用途仍有效

cache, _ := consentring.NewCache(16, guard)
_ = cache.Write(consentring.Block{
    Instance: "boot-1", Channel: "mic", StartSeq: 0,
    Samples: []int16{100, 101, 102, 103}, Consent: "consent-v1",
})

// 用户撤回 [2, 4) 序号区间
guard.Revoke(consentring.Revocation{
    ID: "user-withdraw-1", Instance: "boot-1", Channel: "mic",
    Range: &consentring.SeqRange{Start: 2, End: 4},
})

clip, _ := cache.Save(consentring.SaveRequest{
    Instance: "boot-1", Channel: "mic", StartSeq: 0, Length: 4, Purpose: "share",
})
// clip.Samples == [100 101 0 0]
// clip.Markers == [{0 2 allowed} {2 2 revoked detail=user-withdraw-1}]
```

## 验证范围（本地合成数据，均为实际执行结果）

测试全部使用构造的合成 PCM 序列与内存授权状态，不读取任何凭据、不访问网络、
不安装依赖。覆盖的题面要求与对应用例：

| 题面要求 / 边界交错 | 测试用例 | 断言要点 |
| --- | --- | --- |
| 正常采集→保存，样本与长度一致，单一 allowed 标记 | `TestSaveNormalTwoAdjacentBlocks` | 10 个样本逐值相等；标记 `{0,10,allowed}` |
| 请求跨缓存尾部 + 整圈回绕覆盖，长度不变 | `TestSaveCrossTailWrapAndOverwritePreservesLength` | cap=8 写 16 样本；`[4,12)` 输出 `[0,0,0,0,9,10,11,12]` 与两段标记；`[0,16)` 仍为 16 长度 |
| 跨物理数组末端且窗口全部存活的取数映射 | `TestSaveWrapMappingWithAllPositionsLiveAcrossPhysicalEnd` | seq 5..12 映射槽 5,6,7,0..4，请求 `[5,13)` 原样返回 6..13 |
| 覆盖同一序号、新块同意版本生效 | `TestSaveOverwriteSameSequenceUsesNewBlockConsent` | 被覆盖的 seq1/2 静音，标记 detail 为新版本 `consent-v2`，其余样本保留 |
| 相邻块授权不同，边界精确切分且时长不变 | `TestSaveAdjacentBlocksDifferentAuthorization` | `share` 下前 5 样本保留、后 5 静音并按块边界拆分；`archive`（两版本均授予）全部恢复 |
| 双重闸门：采集时授权 / 保存时用途有效 | `TestSaveTwoGatesCaptureVersionAndCurrentPurpose`（4 子测试） | 版本拒绝、当前用途停用、未知版本拒绝、双通过保留音频 |
| 撤回仅一条声道 | `TestRevocationChannelOnlyLeavesOtherChannelUntouched` | 右声道全静音+`revoked` 标记，左声道原样 |
| 撤回仅一个序号区间，切过块边界并作用于所有声道 | `TestRevocationSeqRangeOnlySplitsInsideAndAcrossBlocks` | `[2,6)` 在左右两声道均产生 `{0,2 allowed}{2,4 revoked}{6,2 allowed}`，样本逐位断言；半开边界 `[0,1)` 精确 |
| 撤回按用途生效 | `TestRevocationPurposeScoped` | 撤 `share` 后 share 被拒，`archive` 仍放行 |
| 重启从零编号 + 旧实例缓存不可被新实例读出 | `TestInstanceRestartSequenceRestartsAndCacheIsolation` | boot-2 seq0..3 读到 `[20..23]` 而非 boot-1 的 `[10..13]`；未知实例整段 `unknown-instance`；越界尾部 `unavailable`；实例级撤回不串纪元；`DropInstance` 后变 unknown |
| 声道不存在 | `TestSaveUnknownChannelMarker` | 整段 `unknown-channel` 静音 |
| 多声道片段与等长 | `TestSaveChannelsMultiTrackPreservesLength` | 两轨顺序、样本、分区断言；空/重复声道报错 |
| 非法参数防御 | `TestValidationErrors` | 容量/守卫构造错误；空实例/声道/版本、负序号、空样本、零/负长度请求均返回 error 且 clip 为 nil |
| 调用方切片突变不影响缓存 | `TestWriteDefensiveCopy` | 写入后修改源切片，保存结果仍为原值 |
| 并发写/存/撤回 | `TestConcurrentWriteSaveAndRevoke` | 4 写 + 4 存 + 1 撤回 goroutine，无 panic，每个片段长度与标记分区成立 |
| 端到端公开 API 示例 | `ExampleCache_Save` | 输出与注释精确匹配（`[100 101 0 0]` 及两行标记） |

实测命令与结果（本工作区、Go 1.20.2）：

```text
$ go test ./... -count=1
ok  	consentring	0.605s

$ go test ./... -count=1 -v
... 15 个 Test 函数（含 4 个子测试）与 ExampleCache_Save 全部 PASS ...
PASS
ok  	consentring	0.186s

$ go test -race ./... -count=1
ok  	consentring	0.409s

$ gofmt -l .
（无输出）
```

诚实说明：当前自动化执行环境的权限策略拦截了单独的 `go vet ./...` 与
`go build ./...` 调用（返回 “This command requires approval”），因此这两条
未留下直接执行输出；但 `go test` 在编译前会运行默认高置信度 vet 检查集，
上述测试全部编译并通过，且 `gofmt -l` 无差异、`-race` 通过。

## 设计边界

- 组件是**内存态**缓存与授权判定器，不包含音频采集、编码、网络上传或持久化；
  题面要求的安全相关内容仅为上述防御性授权/撤回判断，没有任何利用或规避载荷。
- 授权事实（版本授予集、用途当前开关、撤回规则）由调用方通过 `ConsentGuard`
  提供与维护；组件按序号逐位执行判定并如实产出标记，不做隐式放行。
- 输出为 PCM `int16` 定长静音（零样本）；若未来需要浮点或多平面格式，可在
  `Block.Samples`/`Clip.Samples` 层扩展，长度不变量与标记分区逻辑不变。
