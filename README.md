# mailreplay — 邮件保全重放库（Go 1.20）

> 律师视角的问题：**某位收件人在某个截止事件当时，实际看到的是哪一版通知？**
>
> 本库读入原始通知（标题、有序正文段、收件人、密送人）与一棵有序投递树，
> 确定性地重放**扩组、转投、分支专属批注、打开/展示、撤回回执**，
> 按“邮箱 × 截止事件”输出两类版本台账：
>
> - **能证明已展示的版本**：每次打开封存的内容快照 + 打开事件依据 + 展示文本；
> - **只证实到达的版本**：每份无有效打开的副本的到达快照 + 到达/扩组/转投依据 + 撤回回执状态。
>
> 产生展示文本时，**仅存在于投递信封中的密送（BCC）地址会被剥离**。

纯 Go 标准库实现，`go.mod` 声明 `go 1.20`，无任何第三方依赖、无网络访问。
开发与实测环境：`go version go1.20.2 darwin/arm64`。

---

## 1. 快速开始

```bash
# 运行全部测试（任务要求的验证命令）
go test ./...

# 详细输出（含每个断言与演示报告全文）
go test ./... -count=1 -v

# 竞态检测（库本身无并发，仍可作为加固证据）
go test ./... -count=1 -race

# 运行本地合成数据演示（同一套场景也由 cmd/mailreplay-demo 的测试断言执行）
go run ./cmd/mailreplay-demo

# 从给定 JSON 投递树文件重放并打印报告（夹具覆盖全部事件类型）
go run ./cmd/mailreplay-demo testdata/synthetic_scenario.json
```

也可以从 JSON 夹具读入场景：

```bash
# 夹具见 testdata/synthetic_scenario.json（覆盖全部事件类型）
go test ./... -run TestLoadScenarioJSONFixture -v
```

最小用法：

```go
package main

import (
	"fmt"

	"mailreplay"
)

func main() {
	notice := mailreplay.Notice{
		Subject:    "通知：材料补正",
		From:       "legal@example.com",
		Paragraphs: []string{"请在三日内补正授权文件。"},
		To:         []string{"team@example.com"},
		BCC:        []string{"counsel-bcc@example.com"}, // 仅信封，展示时剥离
	}
	sc := mailreplay.NewBuilder(notice).
		Deliver("e-group", "group-team", "team@example.com").
		Expand("e-expand", "group-team",
			mailreplay.ExpandMember{Ref: "alice", Mailbox: "alice@example.com"},
			mailreplay.ExpandMember{Ref: "bob", Mailbox: "bob@example.com"},
		).
		Annotate("e-note", "group-team", "note-1", "分支批注：适用补充条款第 3 条。",
			&mailreplay.Header{Key: "X-Branch", Value: "team"}).
		Open("e-open-alice", "alice").
		Recall("e-recall-bob", "bob", "误发").
		Scenario()

	// 截止到 e-recall-bob（含该事件）
	rep, err := mailreplay.ReplayUntilEvent(sc, "e-recall-bob")
	if err != nil {
		panic(err)
	}

	alice := rep.Ledger("alice@example.com") // 邮箱自动规范化（小写/去空格）
	for _, dv := range alice.Displayed {
		fmt.Println(dv.CopyID, dv.Open.EventID)
		fmt.Println(dv.Display) // 已不含 counsel-bcc@example.com
	}
	for _, av := range rep.Ledger("bob@example.com").Arrived {
		fmt.Println(av.CopyID, av.Status, av.Recall.ReceiptID, av.Recall.Effective)
		// COPY-0003 recalled-before-open RECALL-RCPT-005 true
	}
}
```

完整可运行示例见 `example_test.go`（`ExampleReplay_lawyerQuery`，带 `// Output:` 断言）。

---

## 2. 数据模型与公开 API

### 2.1 输入

| 类型 / 函数 | 说明 |
| --- | --- |
| `Notice` | 原始通知：`Subject` 标题、`Paragraphs []string` 有序正文段、`To []string` 收件人、`BCC []string` 密送人（仅信封）、可选 `From` 与 `Headers []Header` 原始信头 |
| `Header{Key, Value}` | 有序信头；键为 `Bcc`/`Blind-Carbon-Copy` 的信头在渲染时丢弃 |
| `Scenario{Name, Notice, Events}` | 完整输入：原始通知 + 有序投递树事件 |
| `Event{ID, Kind, ...}` | 一个树操作；**事件在切片中的顺序即时间顺序**（序号为位置 +1），`ID` 是稳定截止句柄，留空自动生成 `event-001` |
| `ParseScenario([]byte) (*Scenario, error)` | 从 JSON 解析场景（字段带 json tag） |
| `LoadScenarioFile(path)` | 从本地 JSON 文件读入 |
| `MarshalScenario(Scenario) ([]byte, error)` | 序列化为缩进 JSON |
| `NewBuilder(Notice)` + 链式 `Deliver/Expand/Forward/Annotate/Open/Recall/RecallWithReceipt/SeedInitial/Named/Add/Scenario` | 流式构造场景 |
| `InitialDeliveryEvents(Notice) []Event` | 把 `To/BCC` 展开为有序 `deliver` 事件（BCC 同样获得独立副本） |

事件种类与载荷：

| `Kind` | 载荷 | 语义 |
| --- | --- | --- |
| `deliver` | `Deliver{Ref, Mailbox}` | 创建一份原始通知副本；邮箱可以是组别名 |
| `expand` | `Expand{SourceRef, Members[]{Ref,Mailbox}}` | 扩组：组副本展开为多份独立成员副本，快照继承组副本当时可见内容 |
| `forward` | `Forward{SourceRef, Targets[]{Ref,Mailbox}}` | 转投：每个目标一份子副本，**只快照继承父副本在本事件当时可见的信头与正文**，不继承打开/撤回状态 |
| `annotate` | `Annotate{TargetRef, Annotation{ID, Text, Header}}` | 分支专属批注：追加批注正文段（带编号与事件溯源）和/或批注信头 |
| `open` | `Open{Ref, At}` | 打开/展示：封存打开瞬间的 `Content` 快照，形成一条展示证据 |
| `recall` | `Recall{Ref, Reason, ReceiptID, At}` | 撤回 + 回执；效力由与该副本打开事件的先后决定 |

约束：每个副本的树稳定引用 `Ref` 在整个场景中唯一（同一邮箱可对应多个不同 `Ref`）；事件 `ID` 唯一；所有 `SourceRef/TargetRef/Open.Ref/Recall.Ref/Annotate.TargetRef` 必须指向更早事件创建的副本。违例返回带 `EventID/Seq/Op` 的 `*ReplayError`。

### 2.2 重放与截止

```go
rep, err := mailreplay.Replay(sc, mailreplay.AtEvent("e-open-alice")) // 截止到某事件（含）
rep, err := mailreplay.Replay(sc, mailreplay.AtSeq(3))                 // 截止到第 3 个事件（含，1 基）
rep, err := mailreplay.Replay(sc, mailreplay.AtEnd())                 // 全部（零值 Cutoff 同义）
rep, err := mailreplay.ReplayAll(sc)
rep, err := mailreplay.ReplayUntilEvent(sc, "e-open-alice")
```

截止前缀内未发生的事件完全不参与状态与台账，因此同一场景在不同截止点下的 `CopyID` 稳定一致（按创建顺序编号）。

### 2.3 结果台账

```go
type Report struct {
    Name          string
    NoticeSubject string
    Cutoff        CutoffView        // 截止点回显（mode/eventId/seq/description）
    Events        []AppliedEvent    // 每个事件的处理审计 + 撤回回执
    Copies        []CopyView        // 截止后全部副本的完整状态
    Mailboxes     []string          // 规范化邮箱，字典序
    Ledgers       map[string]*Ledger
}

func (r *Report) Ledger(mailbox string) *Ledger // 邮箱先 NormalizeMailbox

type Ledger struct {
    Mailbox   string
    Displayed []DisplayedVersion // 能证明已展示（每次有效打开一条）
    Arrived   []ArrivedVersion   // 只证实到达（每份无有效打开的副本一条）
}
```

- `DisplayedVersion`：`CopyID/Ref/Mailbox`、`Open OpenRecord`（`Open.Content` 即打开瞬间的精确版本快照）、`Display string`（渲染后文本）、`Recall *RecallOutcome`（若此次打开后存在撤回）、`Basis []Evidence`（到达/继承/批注/打开/撤回依据链）。
- `ArrivedVersion`：`Status` 为 `arrived`（未打开）或 `recalled-before-open`（撤回先生效）；`Arrival Evidence`、`Content`（到达时刻快照）、`Display`、`Recall`、`OpenAttempts`（生效撤回之后的打开，不能证明展示）、`Trail`、`Basis`。
- `CopyView` 暴露每份副本的 `CopyID`（`COPY-0001` 形式，引擎独立编号）、`BirthContent`、截止时 `Content`、全部 `Opens`（含快照）、`Recalls`、`EffectiveRecall`、父副本链。
- `Evidence{Kind, EventID, Seq, Ref, CopyID, Detail}` 是可审计依据单元；`AppliedEvent` 记录每事件 `OK/Message/CopyIDs/Receipt`。
- `FormatReport(rep)` 输出律师可读的中文纯文本报告（演示见 `cmd/mailreplay-demo` 与 `test-output.log`）。

### 2.4 展示渲染与密送剥离

```go
content := mailreplay.OriginalContent(notice) // 标题 + From/To 信头 + 原始信头 + 正文段；不含 BCC
text := mailreplay.Render(content, notice.BCC)
```

`Render` 的剥离规则：

1. `Notice.BCC` 只是信封数据，引擎从不把它写入 `Content`，正常路径渲染结果天然不含密送地址；
2. 内容中混入的 `Bcc`/`Blind-Carbon-Copy` 信头（如原始抓包导入）整行丢弃；
3. 信封 BCC 地址若泄漏到其他信头值，且该地址**没有**同时出现在 `To/Cc` 可见收件人信头中（即确实“仅在投递信封中出现”），替换为 `[密送地址已隐藏]`；
4. 标题与正文逐字保留为展示证据；若某地址本身出现在标题/正文或 `To/Cc`，说明它并非仅存于信封，不予剥离。

注意：台账按邮箱组织时，`Mailbox` 字段与依据文字会包含密送邮箱本身（这是“投递到谁”的元数据）；被剥离的是**展示内容** `Display` 中的信封密送地址。测试同时覆盖了“密送收件人本人查看自己副本”的渲染。

---

## 3. 关键语义裁决（测试锁定）

1. **事件顺序即时间**：不依赖时间戳字段；`At` 标签仅记录。交错判定全部基于事件序号。
2. **副本独立性**：树上每个出现节点需要唯一 `Ref`；引擎按创建顺序颁发全局唯一 `COPY-NNNN`。同一邮箱（含大小写/空格差异，经 `NormalizeMailbox` 归一）可对应任意多份副本，各自有独立内容版本与生命周期。
3. **转投快照边界**：`forward`/`expand` 创建子副本时深拷贝父副本**当前** `Content`（含此前已追加的分支批注与信头）。此后父副本的批注、撤回、再次转投都不影响已生成的子副本；子副本的打开/撤回也不回传父副本。
4. **分支批注传播边界**：`annotate` 作用于目标分支根，并沿**扩组边**覆盖重放时刻已存在的同分支成员（扩组是同一分支内的组扇出）；传播在**转投边**处截断——转投子副本是独立新分支，只认创建时快照。批注之后新建的分支副本通过创建时快照自然继承批注。
   - 这条边界由测试 `TestForwardInheritsOnlyVisibleSnapshot` 与 `TestGroupExpansionSameMailboxDistinctVersions` 双向锁定；开发中该规则曾被实现为“跨所有后代传播”，被 dave 快照泄漏父侧后续批注的断言捕获并修正。
5. **撤回状态机**：撤回事件处理时，若该副本已有更早的打开记录 → 回执 `Effective=false, Reason=already-opened`，已展示版本继续有效；否则 `Effective=true, Reason=recalled-before-open`，副本归入“只证实到达”。撤回只作用于目标 `Ref` 的那一份副本，兄弟副本（含同邮箱的其他副本）台账不变。撤回生效之后的打开记录保留为 `OpenAttempts`，但不产生展示版本。
6. **多版本粒度**：同一副本每次有效打开产生一条 `DisplayedVersion`，其内容为该打开瞬间快照；两次打开之间的批注会让两条版本内容不同（`TestMultipleOpensProveDistinctVersions`）。
7. **快照隔离**：报告中的内容均为深拷贝；调用方篡改返回对象不影响再次重放（`TestReportSnapshotsAreIndependent`）。

---

## 4. 目录结构

```
go.mod                         模块 mailreplay，go 1.20，零依赖
model.go                       公开类型：Notice/Event/Spec/Cutoff/Report/台账/Evidence/ReplayError
render.go                      邮箱规范化、Content 构造、Render 与 BCC 剥离
replay.go                      事件重放引擎、副本状态机、截止前缀、台账与依据链
builder.go                     流式 Builder 与 InitialDeliveryEvents
jsonio.go                      JSON 场景读入/写出
format.go                      FormatReport 中文文本报告
mailreplay_test.go            主体测试（正常/边界/交错/错误/隔离）
jsonio_test.go                 JSON 夹具与往返测试
example_test.go                带 Output 断言的公开 API 示例
testdata/synthetic_scenario.json  覆盖全部事件类型的本地合成夹具
cmd/mailreplay-demo/main.go    CLI：无参数跑内置合成场景（runDemo），带 JSON 路径读入给定投递树（runFile）
cmd/mailreplay-demo/main_test.go  演示与文件模式的执行、不变量断言（-v 打印完整报告）
test-output.log                最近一次 go test -v 原始输出（实测证据）
VERIFICATION.md                验证范围、命令与实测结果记录
```

---

## 5. 验证范围（摘要，详见 VERIFICATION.md）

- 20 个顶层测试函数/示例（根包 18 个，含 1 个带 Output 断言的 Example；cmd 包 2 个）与 8 个表驱动子测试全部 `PASS`；`go test ./... -race` 两个包均通过；`go test -vet=all ./...` 通过；`gofmt` 无差异。
- 覆盖：BCC 剥离的三条路径与“同址也是 To”边界；基础台账分类；截止事件/序号前缀与未知截止错误；扩组 + 同邮箱两份版本差异 + 分支批注 + 撤回/打开交错与截止切片；转投快照精确继承（含转投后父侧批注不得流入、子分支批注不得回流）；撤回先于/晚于打开、撤回后再打开；同邮箱三次出现三个独立编号；Builder/种子事件；JSON 读入与往返；8 类输入错误定位；返回快照隔离；演示程序端到端断言。
- 全部数据均为工作区内的本地合成数据（含 `testdata/` 夹具），不接触真实账户、设备或外部系统；库不发起网络请求，未安装任何依赖。
- 未覆盖/限制：事件时间顺序以切片顺序为唯一权威（不解析时间戳排序）；未实现真实 MIME 邮件解析（输入为结构化通知与树事件）；并发写入场景不在库设计内（重放为纯函数式单线程过程，race 测试仅证明无数据竞争）。
