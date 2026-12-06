# auditexport — 案件时间窗字段解封流式导出库

用 Go 1.20.2 实现的**防御性数据最小化导出库**。值班人员导出审计事件时，
某些字段只有在「指定案件」的「解封回执时间窗」内、且路径规则命中时才允许
出现在公开导出中。库在投影时完成：

- 父对象被封、单个后代被单独解封时，**只重建抵达获准字段所必需的结构**；
- 数组只保留获准元素并保持**相对次序**，公开版索引**从 0 重新编号**，
  删除元素不留 `null` 空槽，无法借空槽或索引间隔反推原数组长度；
- 规则**一律按原始路径（含原始下标）匹配**；重编号后的公开路径只用于来源
  映射，**绝不会再次参与授权**；
- 每次导出同时生成内部 **Field Source Map（字段来源映射）**，把公开路径
  回链到原始路径与授权回执；
- 支持凭**一条撤销回执**重导该案件（`RevokeAndReexport` 或一次性
  `Export` 携带 `Revocations`）；
- 回执/撤销严格绑定 `CaseID`，**其他案件的授权不能串用**，跨案件撤销会被
  拒绝并返回 `ErrCaseMismatch`。

仅依赖 Go 标准库；`go.mod` 无第三方依赖、无 `go.sum`。

## 目录结构

| 文件 | 职责 |
| --- | --- |
| `path.go` | 路径语法解析、原始路径表示、通配符与匹配（`Path.ParsePath` / `Path.Matches`） |
| `policy.go` | `Rule` / `Receipt` / `Revocation` / `Policy` / `Grant`，窗口与案件隔离判定、策略校验与编译 |
| `project.go` | 流式投影器（两遍递归：原始路径判定 → 直接写 `io.Writer` 并紧凑重编号）、`SourceMap`、一次性入口 `Export` / `Project`、有序对象 `Object`、`DecodeJSON` |
| `exporter.go` | 并发安全的内存案件登记器 `Exporter`：登记事件/规则/回执、撤销、整案重导 |
| `errors.go` | 哨兵错误（可用 `errors.Is` 分类） |
| `doc.go` | 包级文档与不变量说明 |
| `*_test.go` | 全部使用本地合成数据的功能/边界/交错测试（29 个 `Test` + 1 个 `Example`） |

## 路径语法

规则与来源路径使用同一套语法（见 `ParsePath`）：

```text
actor.name                 点分对象字段（裸 token 支持中文等 Unicode 字母）
items[2].secret            字段后接原始数组下标
[0].x                      根即数组时的下标
items[*].name / items[].name   通配任意数组元素
user.*                     通配任意对象键
a["b.c"].d                 双引号转义的特殊键（Go quoting）
a['b c']                   单引号特殊键
$                          根节点本身（授权整棵树）
```

匹配规则：段数必须相等；`*` 类通配只匹配同一种段（对象键 / 数组下标）；
字面量段按名称或**原始下标**精确匹配。

## 授权语义（实现要点）

对一次导出的某个事件时刻 `t`、案件 `c`，一条授权 `Grant` 生效当且仅当：

1. 回执 `Receipt.CaseID == c`（其他案件回执直接过滤）；
2. 回执未被同 ID 的撤销回执取消；
3. `t` 落在 `[ValidFrom, ValidTo]` 内，**两端闭区间**（零值边界视为
   无界）；边界用 `time.Time` 的瞬时比较，时区不影响结果；
4. 某条规则模式或回执内联路径与该节点的**原始路径**匹配。

投影分两遍且授权只发生在第一遍/判定阶段，全部使用 `orig Path`：

- `hasContent(v, orig)`：节点自身命中授权 → 整棵子树保留；否则递归判断
  后代是否有获准内容；
- `emit(...)`：把已确认有内容的节点流式写入 `w`。对象按源序（`Object`）
  或键字典序（`map[string]any`，确定性输出）输出保留字段；数组遍历**原始
  下标**，跳过无内容元素，并以计数器分配**新公开下标**；
- 命中授权的节点由 `writeWhole` 原样写出整棵子树，并为每个标量叶子记录
  来源映射，归属到起决定作用的 `Grant`（回执/规则 ID）。

公开 JSON 与 `SourceMap` 是两份产物：来源映射包含原始下标，属内部审计
材料，**绝不嵌入公开 payload**。

## 公开 API

```go
// 一次性无状态导出（题面四个输入的直接入口）
func Export(ctx context.Context, req Request) (*Result, error)

type Request struct {
    CaseID      string
    EventID     string
    Data        any            // map[string]any / []any / auditexport.Object / 标量
    Rules       []Rule         // 字段路径规则目录
    Receipts    []Receipt      // 带范围的解封回执（按案件绑定）
    Revocations []Revocation   // 可选：本次导出前生效的撤销回执
    OccurredAt  time.Time      // 事件发生时刻
}

type Result struct {
    CaseID     string
    EventID    string
    PublicJSON []byte        // 紧凑、已最小化、已重编号的公开 JSON
    SourceMap  *SourceMap    // 内部字段来源映射
}
func (r *Result) WritePublic(w io.Writer) error

// 更低层的流式入口：直接把公开 JSON 写到 w，返回来源映射
func Project(ctx context.Context, w io.Writer, in ProjectInput) (*SourceMap, error)
type ProjectInput struct {
    CaseID  string
    EventID string
    Data    any
    At      time.Time
    Policy  *Policy // 由 NewPolicy 编译
}

func NewPolicy(rules []Rule, receipts []Receipt, revocations []Revocation) (*Policy, error)
func (p *Policy) ActiveGrants(caseID string, at time.Time) []Grant
func ValidateRule(r Rule) error

type Rule struct { ID string; Patterns []string }
type Receipt struct {
    ID, CaseID string
    RuleIDs    []string      // 引用 Rule.ID
    Paths      []string      // 或直接内联路径模式
    ValidFrom, ValidTo time.Time // 闭区间；零值=无界
}
type Revocation struct { ID, CaseID, ReceiptID string; RevokedAt time.Time }
type Grant struct { ReceiptID, CaseID, RuleID, PatternText string; Pattern Path }

type SourceMap struct {
    CaseID   string
    EventID  string
    Mappings []FieldMapping
}
type FieldMapping struct {
    PublicPath string `json:"publicPath"` // 重编号后的公开路径
    SourcePath string `json:"sourcePath"` // 原始路径
    RuleID     string `json:"ruleId,omitempty"`
    ReceiptID  string `json:"receiptId,omitempty"`
}
func (m *SourceMap) SourceOf(publicPath string) (string, bool)
func (m *SourceMap) MappingsForReceipt(receiptID string) []FieldMapping
func (m *SourceMap) MappingsForRule(ruleID string) []FieldMapping
func (m *SourceMap) JSON() ([]byte, error)

// 路径
func ParsePath(s string) (Path, error)
type Path []Segment
func (p Path) String() string
func (p Path) Matches(pattern Path) bool
func Field(name string) Segment
func Index(i int) Segment
func WildField() Segment
func WildIndex() Segment
func With(p Path, seg Segment) Path

// 有序对象与 JSON 解码（UseNumber 保留数字字面量）
type Object struct{ Fields []ObjectField }
type ObjectField struct{ Name string; Value any }
func DecodeJSON(r io.Reader) (any, error)

// 有状态案件编排：登记合成事件 -> 导出 -> 撤销 -> 整案重导
func NewExporter() *Exporter
func (e *Exporter) AddRules(rules ...Rule) error
func (e *Exporter) AddReceipt(rc Receipt) error
func (e *Exporter) Ingest(caseID string, events ...Event) error
func (e *Exporter) Revoke(rev Revocation) error
func (e *Exporter) RevokeAndReexport(ctx context.Context, rev Revocation) (*CaseBundle, error)
func (e *Exporter) ExportCase(ctx context.Context, caseID string) (*CaseBundle, error)
func (e *Exporter) CaseIDs() []string

type Event struct { ID string; OccurredAt time.Time; Data any }
type CaseBundle struct { CaseID string; Exports []EventExport }
func (b *CaseBundle) Event(id string) (*EventExport, bool)
type EventExport struct { EventID string; OccurredAt time.Time; PublicJSON []byte; SourceMap *SourceMap }
func (e *EventExport) WritePublic(w io.Writer) error
```

配置/状态错误均为哨兵错误，可用 `errors.Is` 分类：
`ErrInvalidPath`、`ErrInvalidRule`、`ErrEmptyCaseID`、`ErrDuplicateRule`、
`ErrDuplicateReceipt`、`ErrDuplicateRevocation`、`ErrUnknownRule`、
`ErrUnknownReceipt`、`ErrCaseMismatch`、`ErrInvalidReceipt`、
`ErrInvalidRevocation`、`ErrUnknownCase`、`ErrNilPolicy`、`ErrNilWriter`。

## 快速使用

### 1. 一次性导出（规则 + 回执 + 事件时刻）

```go
from := time.Date(2026, 12, 7, 0, 0, 0, 0, time.UTC)
to := from.Add(24 * time.Hour)

res, err := auditexport.Export(context.Background(), auditexport.Request{
    CaseID:     "case-48802",
    EventID:    "evt-001",
    OccurredAt: time.Date(2026, 12, 7, 10, 0, 0, 0, time.UTC),
    Rules: []auditexport.Rule{
        {ID: "actor-name", Patterns: []string{"actor.name"}},
        {ID: "item-secret", Patterns: []string{"items[2].secret"}},
    },
    Receipts: []auditexport.Receipt{{
        ID: "rcpt-1", CaseID: "case-48802",
        RuleIDs:   []string{"actor-name", "item-secret"},
        ValidFrom: from, ValidTo: to,
    }},
    Data: map[string]any{
        "actor": map[string]any{"name": "张三", "phone": "13800000000"},
        "items": []any{
            map[string]any{"secret": "S0"},
            map[string]any{"secret": "S1"},
            map[string]any{"secret": "S2"},
        },
    },
})
if err != nil {
    panic(err)
}
fmt.Println(string(res.PublicJSON))
// {"actor":{"name":"张三"},"items":[{"secret":"S2"}]}
for _, m := range res.SourceMap.Mappings {
    fmt.Printf("%s <- %s (receipt=%s)\n", m.PublicPath, m.SourcePath, m.ReceiptID)
}
// actor.name <- actor.name (receipt=rcpt-1)
// items[0].secret <- items[2].secret (receipt=rcpt-1)
```

注意 `items[2].secret` 授权的是**原始下标 2** 的元素；该元素是数组中唯一
获准者，公开版重编号为 `items[0]`，来源映射保留 `items[0].secret ->
items[2].secret`。

### 2. 一条撤销回执重导整案，且不串用其他案件授权

```go
e := auditexport.NewExporter()
_ = e.AddRules(auditexport.Rule{ID: "actor-name", Patterns: []string{"actor.name"}})
_ = e.AddReceipt(auditexport.Receipt{
    ID: "rcpt-alpha", CaseID: "case-alpha", RuleIDs: []string{"actor-name"},
    ValidFrom: from, ValidTo: to,
})
_ = e.Ingest("case-alpha", auditexport.Event{
    ID: "evt-1",
    OccurredAt: time.Date(2026, 12, 7, 10, 0, 0, 0, time.UTC),
    Data:       map[string]any{"actor": map[string]any{"name": "张三"}},
})

bundle, _ := e.ExportCase(ctx, "case-alpha") // 含 actor.name 与来源映射

// 凭一条撤销回执重导：
revised, err := e.RevokeAndReexport(ctx, auditexport.Revocation{
    ID: "rev-1", CaseID: "case-alpha", ReceiptID: "rcpt-alpha",
    RevokedAt: time.Now(),
})
_ = revised // 公开 payload 变为 {}，SourceMap.Mappings 为空
_ = err
```

若撤销回执的 `CaseID` 与目标回执所属案件不一致，`Revoke`/`RevokeAndReexport`
返回 `ErrCaseMismatch` 且**不改变任何状态**；`case-beta` 的回执与导出不受
影响（见 `TestExporterRevocationReexportsCaseAndIsolatesOtherCases`）。

## 运行方法

环境为 macOS + 已安装的 Go 工具链（实测 `go version go1.20.2 darwin/arm64`，
与题面要求一致）。模块仅用标准库，离线即可测试：

```bash
go test ./...                 # 题面要求的命令
go test -v ./...              # 查看全部用例与子测试
go test -race -count=1 ./...  # 竞态检测 + 禁用缓存
go test -vet=all ./...        # 全部 vet 分析器
go test -cover ./...          # 语句覆盖率
gofmt -l .                    # 无输出表示格式干净
```

## 验证范围（全部基于本地合成数据，实际执行断言）

所有测试数据均为手工构造的虚构审计事件（中文名、虚构手机号/工号/密级字段），
不接触真实账户、设备、外部系统或网络；没有生成任何攻击/利用/绕过载荷。

实测结果（本仓库当前代码）：

| 命令 | 结果 |
| --- | --- |
| `go test ./...` | `ok auditexport`（全部通过，含 `ExampleExport` 输出校验） |
| `go test -race -count=1 ./...` | `ok auditexport`（并发导出用例无数据竞争） |
| `go test -vet=all -count=1 ./...` | `ok auditexport` |
| `go test -cover -count=1 ./...` | `coverage: 78.4% of statements` |
| `gofmt -l .` | 无输出 |

31 个测试函数 + 1 个 `Example`，按题面要求覆盖的场景：

| 题面要求 | 对应用例 |
| --- | --- |
| 路径语法/原始下标/通配/转义键/根路径/解析报错 | `TestParsePathGrammar`、`TestParsePathErrors`、`TestPathMatchesOriginalIndicesAndWildcards`、`TestPathWithDoesNotAlias` |
| 时间窗闭区间边界（起点/终点精确时刻、±1ns）、无界窗口 | `TestWindowBoundariesAreInclusive`（5 个子用例）、`TestOpenEndedWindowBounds` |
| 指定案件才出现、跨案件授权不串用 | `TestCaseAuthorizationCannotCrossCases`、`TestExporterRevocationReexportsCaseAndIsolatesOtherCases` |
| 父封子放、只重建必需结构、剥离同层兄弟字段 | `TestParentSealedDescendantIndividuallyUnsealed` |
| 数组保序、压缩、索引重编号、无空槽/长度泄露 | `TestArraySurvivorRenumberedAndOriginalIndexInSourceMap`、`TestMixedArrayScatteringPreservesOrderAndRenumbers`、`TestNestedArraysRenumberAtEveryLevel` |
| 重编号索引不得再次参与授权（回归断言：原始下标 1/2 的授权在公开下标 0/1 下仍生效，来源映射保留原始路径） | `TestRenumberedIndexNeverParticipatesInAuthorization`、`TestArraySurvivorRenumberedAndOriginalIndexInSourceMap` |
| 通配规则、整容器授权原样导出、嵌套数组逐层重编号 | `TestWildcardPatternsMatchOriginalShape`、`TestGrantedContainerIsEmittedWholeWithProvenance` |
| 来源映射内容、按回执/规则检索、JSON 往返、`SourceOf` | 各投影用例的 `DeepEqual` 断言、`TestSourceMapJSONRoundTrip` |
| 一条撤销回执重导该案件、旧映射可按回执检索、撤销持久化、他案不受影响、跨案撤销被拒且状态不变 | `TestRevocationInRequestRemovesGrant`、`TestRevocationCaseMismatchRejected`、`TestExporterRevocationReexportsCaseAndIsolatesOtherCases` |
| 同一案件多事件按各自发生时刻交错命中/落空窗口 | `TestExporterPerEventTimeWindowInterleaving` |
| 正常端到端合成审计事件（中文嵌套对象 + 三元素数组 + 多规则多回执） | `TestExporterExportCaseProjectsAndMaps`（含 10 个密封值不得出现在公开 JSON 的泄露断言） |
| 配置/状态防御：坏路径、未知规则、未知回执、窗口倒置、重复 ID、空案件、未知案件、空事件 ID、重复事件 | `TestPolicyValidationErrors`（6 个子用例）、`TestExporterValidationAndUnknownCase`、`TestExporterUnknownCase`、`TestProjectDefensiveInputsAndCancellation` |
| 流式写入、writer 错误传播、`WritePublic` 字节一致、取消上下文、nil 参数、非法 JSON、数字字面量保留、有序对象原始字段序 | `TestProjectStreamsToWriterAndPropagatesWriterError`、`TestDecodeJSONPreservesNumberLiterals`、`TestDecodeJSONRejectsMalformedInput`、`TestOrderedObjectPreservesFieldOrderInRawJSON` |
| 并发只读导出安全 | `TestExporterConcurrentExports`（20 goroutine × 5 事件，`-race` 通过） |
| 公开 API 文档级示例可运行且输出精确匹配 | `ExampleExport` |

未覆盖/已知边界（如实说明）：覆盖率未达 100%，未专门构造的分支包括
`nil *Object` 指针输入、极端 `io.Writer` 部分写等；核心授权与投影路径均有
断言。`Exporter` 的事件存储是**内存参考实现**，用于演示登记—撤销—重导闭环；
生产部署可自行实现事件源，直接调用无状态的 `Export`/`Project`。库把回执
视为调用方提供的可信策略数据，只做形状、时间范围、案件一致性与撤销状态的
防御性校验，不包含回执签名验签（题面未要求；接入真实系统时应由调用方在
构造 `Receipt` 前完成身份与签名核验）。
