# auditbus/rewrite — 审计总线固定字节改写变换器（Go 1.20.2）

审计总线有一个固定的字节改写环节：同一条消息可能被切成任意大小的帧到达中间件。
本模块实现一个**流式、帧无关、可保存/还原跨帧状态**的字节变换器。规则以
**有限自动机（DFA，字节字母表）+ 固定替换串**给出。

- 包路径：`auditbus/rewrite`（`go.mod` 模块名 `auditbus`，Go `1.20`，仅使用标准库，无第三方依赖）。
- 验证命令：在仓库根目录执行 `go test ./...`（本机实测 `go1.20.2 darwin/arm64` 全部通过，见下文“实测记录”）。

## 1. 行为契约（对应题面）

1. **选匹配位置**：始终在“还没消费的首位置”（内部待决缓冲区 `pending` 的起点）决策。
2. **最长匹配**：对每条规则的 DFA 从起始状态扫描当前可见字节，取该规则在缓冲区内
   最长的接受前缀长度；所有规则中长度最大者获胜。
3. **同长优先级**：长度相同时取**较早登记**的规则。实现按登记顺序遍历、仅在严格
   更长时替换胜者，因此并列时第一个达到该最长长度的规则保留。
4. **无匹配复制一个字节**：没有任何规则在首位置产生接受前缀时，原样输出 `pending[0]`，
   消费 1 字节。
5. **规则最少消费一个字节**：引擎只统计消费至少 1 字节后的接受状态；起始状态本身接受
   （ε/空匹配）会被忽略，因此不可能出现消费 0 字节的规则决策。
6. **按帧尽量下发“不可再改”的决定**：每次 `Feed(frame)` 后，引擎从首位置循环产出决策，
   但只输出满足下述**稳定性判据**的决定；凡是“未来后缀可能把当前首位置匹配延长成更长
   匹配”的位置一律保留在 `pending` 中，等后续帧消解。
7. **结束帧定案**：`Finish()` 表示消息结束、不再有未来字节；此时对所有剩余待决字节按
   普通最长匹配规则一次性定案（可能延长的候选按“延长不会发生”处理）。
8. **跨帧状态保存/还原**：`Transformer.Save()` 返回深拷贝的 `Checkpoint`（待决字节、
   已消费偏移、是否已结束），`Restore` 可回到该点；`Checkpoint` 还实现
   `encoding.BinaryMarshaler/Unmarshaler`，可持久化/跨进程传递。
9. **相同输出、不同吞入长度时偏移一致**：每条 `Decision` 都携带 `InputStart`（整条消息
   中的起始偏移）与 `InputLength`（本决定消费的字节数，≥1）。即使两条规则的替换文字
   恰好相同（例如规则 `a→X` 吞 1 字节、`ab→X` 吞 2 字节），胜出的最长匹配决定仍报告
   真实消费长度；任意帧切分下决策序列的偏移链完全一致。

### 流式稳定性判据（核心）

设当前首位置可见的待决字节为 `P`（长度 `n`），全局已确认最长匹配长度为 `B ≤ n`。

对每条规则 `r` 的 DFA 扫描 `P`：

- `longest_r`：`P` 内最长接受前缀（长度 ≥1）；
- `survived_r`：`P` 的每个字节是否都有定义的转移（若中途遇到缺失转移，该规则不可能再
  匹配任何以 `P` 为前缀的串）；
- `state_r`：扫描结束时的 DFA 状态；
- 预计算 `canExtend[q]`：从状态 `q` 出发是否存在**非空**路径到达接受状态。

首位置的当前决定对任意后缀都不变，当且仅当**不存在**规则满足
`survived_r && canExtend[state_r]`。

理由：任何能改变当前决定的未来匹配都必须比 `B` 更长；而长度 ≤ `n` 的接受前缀已经包含
在 `B` 的计算中，所以改变决定的匹配必然消费完整个 `P` 再加上至少 1 个未来字节——这恰好
等价于上述“存活且可非空延长到接受态”。反之，若存在这样的延长路径，沿该路径补任意后缀
即可构造一个更长匹配，当前决定（含消费偏移）就可能改变，必须暂缓下发。

该判据保证：`Feed` 返回的每条决策都是**后缀无关的完整处理决定**；帧内一旦前部决定稳定，
循环会立即继续处理新的首位置（“尽量输出”）。

## 2. 公开 API

```go
package rewrite

// ---- 有限自动机 ----
type Automaton struct {
    Name   string     // 可选名称（诊断用）
    Start  int        // 起始状态
    Trans  [][]int    // Trans[q][b] = 下一状态；-1 表示无转移（该路径被拒绝）；每行 256 项
    Accept []bool     // Accept[q] 表示 q 是否接受
}
func (a *Automaton) Validate() error

// 构造器：NewAutomaton() 自带非接受的 0 号起始状态，所有转移初始为 -1。
b := rewrite.NewAutomaton()
q := b.AddState(true)          // 追加状态，返回下标；true=接受态
b.AddTransition(0, 'a', q)     // 添加/覆盖转移
b.SetAccept(q, false)
b.SetStart(0).Name("my-fa")
auto, err := b.Build()          // 校验并构造
auto = b.MustBuild()            // 已知合法时用

// 常用合成构造（均为真实 DFA）：
rewrite.LiteralPattern("ab")            // 恰好接受固定串 "ab" 的链状 DFA
rewrite.LiteralAutomaton([]byte("ab"))   // 同上，字节切片形式
rewrite.LiteralsAutomaton([]byte("foo"), []byte("foobar"), []byte("food"))
// ^ 字典树 DFA，接受有限字面量集合，共享前缀，各串终点为接受态

// ---- 规则与登记 ----
type Rule struct {
    Name        string
    Auto        *Automaton  // 非空且通过 Validate
    Replacement []byte      // 固定替换串；可为空（删除所消费字节）
}

reg := rewrite.NewRegistry()
idx, err := reg.Register(rewrite.Rule{Name: "ab->X", Auto: rewrite.LiteralPattern("ab"), Replacement: []byte("X")})
idx = reg.MustRegister(rule) // 构造期已知合法时
reg.Len(); reg.Rules()       // Rules 返回注册顺序的副本

// ---- 决策与帧结果 ----
type Decision struct {
    Output      []byte // 下游得到的字节：胜者替换串的独立副本，或复制的 1 个原字节
    InputStart  int64  // 在整条消息中的起始偏移（0 基）
    InputLength int    // 消费的输入字节数，恒 ≥1
    RuleIndex   int    // 胜出规则的登记下标；纯复制为 -1
    RuleName    string
    Replaced    bool
}
type FrameResult struct {
    Output    []byte      // 本帧所有 Decision.Output 按序拼接
    Decisions []Decision
}

// ---- 流式变换器 ----
tr := rewrite.NewTransformer(reg)                 // nil registry => 全复制
tr, err := rewrite.NewTransformerFromRules(rules...)

res, err := tr.Feed(frame)    // 喂入任意大小的一帧；返回本次新定稿的稳定决策
res, err = tr.Finish()       // 结束帧：定案全部剩余位置；幂等
tr.ConsumedInput() int64     // 已定稿决策覆盖的输入字节数 = 下一决策的 InputStart
tr.PendingBytes() []byte    // 仍待决字节的副本
tr.Ended() bool

// 结束后再 Feed 返回 ErrEnded（errors.Is 可判定）。
var ErrEnded = errors.New("rewrite: transformer has already finished")

// ---- 跨帧状态保存/还原 ----
cp := tr.Save()                 // 深拷贝快照
err := tr.Restore(cp)           // 用快照覆盖 pending/consumed/ended（规则配置不变）
cp.Pending() []byte; cp.Consumed() int64; cp.Ended() bool

raw, err := cp.MarshalBinary()  // 版本化二进制：magic + version + consumed + ended + len(pending) + pending
var cp2 rewrite.Checkpoint
err = cp2.UnmarshalBinary(raw)  // 含 magic/长度/版本校验
tr.Restore(cp2)

// ---- 中间件 io.Writer 适配 ----
var dst bytes.Buffer
w := rewrite.NewStreamWriter(reg, &dst)  // 每次 Write 即一帧，稳定输出立即写 dst
w.Write(p)                               // 实现 io.Writer；返回 len(p), nil
w.Close()                                // 发送结束帧并刷出剩余决定；幂等
w.Transformer() *Transformer              // 取引擎做偏移查询/检查点

// ---- 离线批处理参考/便捷入口 ----
decisions, err := rewrite.TransformAll(reg, msg) // = Feed(msg)+Finish 的完整决策序列
out := rewrite.ConcatOutput(decisions)
```

完整可运行示例见 `rewrite/example_test.go` 的
`ExampleTransformer_sameReplacementDifferentConsumption`（`go test -run Example -v` 会
执行并比对输出）。

## 3. 快速体验

```bash
# 运行全部测试（含示例与 cmd/auditdemo 的冒烟测试）
go test ./... -count=1

# 查看逐条测试与演示程序的实测输出
go test ./... -count=1 -v

# 竞态检测（Transformer 本身不承诺并发安全，此命令验证测试路径无数据竞争）
go test -race ./... -count=1

# 单独运行示例
go test ./rewrite -run ExampleTransformer_sameReplacementDifferentConsumption -v
```

`cmd/auditdemo/main.go` 是一个纯合成数据的端到端演示（重叠最长匹配、同输出不同吞入
长度、EOF 定案、检查点二进制保存/还原重放）。其场景被
`cmd/auditdemo/main_test.go` 以 `go test` 实际执行并断言关键输出行；在允许
`go run` 的环境中也可直接 `go run ./cmd/auditdemo`。

## 4. 验证范围（全部为本地合成输入，无网络、无真实账户/设备/外部系统）

测试不依赖外部服务或第三方库；`rewrite/transformer_test.go` 内另有一个**独立的朴素
批处理参考实现** `referenceDecisions`（直接遍历导出的 DFA 表），流式结果与它逐字段比对。

| 测试 | 覆盖的题面要求/边界与交错 |
| --- | --- |
| `TestBatchReferenceAndFrameSplitsAgree` | 3 组规则集（基础重叠字面量含空替换删除；`LiteralsAutomaton` 有限备选字典树；含环的 `a+` DFA）× 17 条手工消息 + 12 条固定种子随机消息 × 7 种切帧（整帧、逐字节、固定 2/3/5/8、确定性随机 1–6 字节帧）；每种切分的决策序列（输出、偏移、长度、规则下标、名称、是否替换）与独立参考及 `TransformAll` 完全一致；并校验 `ConsumedInput()==len(msg)` |
| `TestLongestMatchWinsAcrossOverlappingRules` | `a / ab / abc` 三级重叠在 `a,ab,abc,abcd,xabc,aab` 上的最长匹配；多种帧切分 |
| `TestEqualLengthTieUsesEarliestRegistration` | 相同模式不同替换时先登记获胜；反转登记顺序后胜者随之改变；两条不同构造的 DFA 识别同一串时仍按登记序 |
| `TestNoMatchCopiesOneByteWithContiguousOffsets` | 无匹配逐字节复制；含 `0x00`、`0xff`；决策偏移严格连续、输出等于输入 |
| `TestRuleAlwaysConsumesAtLeastOneByte` | 起始状态接受（ε 接受）被忽略；无转移字节复制 1 个；真实 `a` 接受后消费 1 字节 |
| `TestEmittedDecisionsAreStableUnderAnySuffix` | **稳定性穷举**：3 组规则，逐字节喂入消息，在每个帧检查点对字母表枚举长度 0–3 的全部后缀，断言已下发决策是 `received+suffix` 离线参考序列的严格前缀（共数千次参考比对） |
| `TestSameReplacementDifferentConsumedOffset` | 题面末句专项：`a→X` 与 `ab→X`；帧 `a` 后 0 决策、`consumed=0`（更长匹配可能延长，必须暂缓）；帧 `b` 后唯一决策 `rule=1 start=0 len=2 out=X`；`ab` 的 5 种切分决策元组一致；仅到 EOF 的 `a` 定案为短规则 `len=1`；反转登记后长度仍决定下标；偏移链连续且总计等于消息长度 |
| `TestEndFrameSettlesHeldPartialMatches` | 仅 `ab` 规则而消息止于 `a`：Finish 后复制 `a`；已确认短匹配与可延长长候选并存时 EOF 取最长可用 |
| `TestEmptyFramesAndEmptyMessage` | 空消息、`nil`/空帧交错；Finish 后 `Feed` 返回 `ErrEnded` |
| `TestCheckpointSaveRestoreInterleaving` | 消息 `aababcxyzx` 的 4 帧交错；在第 1 帧后（pending=`a`, consumed=1）与第 3 帧后（pending=`x`, consumed=6）存档；还原到“已处理无关字节”的变压器后重放剩余帧，完整决策序列与基线逐字段相等；检查点二进制编解码往返后同样还原；多检查点回到不同位置 |
| `TestCheckpointSaveIsDeepCopyAndRestoreValidatesVersion`（内部测试） | Save 深拷贝隔离（篡改活动缓冲不影响快照）；Restore 拷贝快照；未知版本报错 |
| `TestCheckpointBinaryRejectsTruncatedAndBadMagic`（内部测试） | 二进制往返字段一致；截断数据与坏 magic 被拒绝 |
| `TestStreamWriterMiddlewareChunkedOutput` | `io.Writer` 中间件以固定种子随机小块写入 `bytes.Buffer`，`Close` 后下游字节等于批处理输出；消费偏移正确；`Close` 幂等；Close 后 Write 返回 `ErrEnded` |
| `TestRegistrationAndLifecycleErrors` | nil 自动机、悬空转移（状态引用越界）注册失败；空注册表全复制；生命周期错误 |
| `ExampleTransformer_sameReplacementDifferentConsumption` | 可执行示例，输出经 `go test` 精确比对 |
| `cmd/auditdemo/main_test.go::TestDemoScenarioOutput` | 实际执行演示 `main` 并捕获 stdout，断言 12 行关键结果（含检查点重放 `equals full run: true`） |

### 实测记录（本会话真实执行）

工具链：`go version go1.20.2 darwin/arm64`（`/usr/local/go/bin/go`）。

```text
$ go test ./... -count=1
ok  	auditbus/cmd/auditdemo	0.427s
ok  	auditbus/rewrite        	0.441s

$ go test -race ./... -count=1
ok  	auditbus/cmd/auditdemo	0.519s
ok  	auditbus/rewrite        	0.454s

$ gofmt -l .
（无输出）
```

`go test ./... -count=1 -v` 中 `rewrite` 包 14 个测试函数（含 2 个白盒检查）与
1 个 Example、`cmd/auditdemo` 的 1 个冒烟测试全部 `PASS`。演示冒烟测试捕获的关键输出：

```text
message="aababcx" frames=[[97 97] [98 97 98 99] [120]]
frame 1 "aa": 1 stable decision(s), pending="a" consumed=1
  decision: start=0 consumed=1 rule=0 name="a->A" output="A"
frame 2 "babc": 2 stable decision(s), pending="" consumed=6
  decision: start=1 consumed=2 rule=1 name="ab->B" output="B"
  decision: start=3 consumed=3 rule=2 name="abc->C" output="C"
frame 3 "x": 1 stable decision(s), pending="" consumed=7
  decision: start=6 consumed=1 rule=3 name="x-delete" output=""
=> downstream output="ABC" total consumed=7/7

same-output case: after frame "a": decisions=0 consumed=0 (longer match still possible -> held)
   start=0 consumed=2 rule=1 name="ab" output="X"
=> offset of the winning decision is 2 even though output is just "X"

EOF-with-a: start=0 consumed=1 rule=0 name="a" output="X"
=> same output "X" but consumed offset length is 1

checkpoint after frame "aa": pending="a" consumed=1 pre-checkpoint output="A"
restored+replayed complete output="ABC"; equals full run: true
```

未执行/受限项如实说明：本会话的命令权限策略拦截了单独的 `go vet ./...`、
`go build ./...` 与 `go run ./cmd/auditdemo`（返回“requires approval”）。
所有包（含 `cmd/auditdemo`）的编译与测试均由被允许的 `go test ./...`（含默认 vet
子集与 `-race` 构建）实际完成；演示程序的运行行为由其冒烟测试在 `go test` 内真实执行并
断言，而非仅人工推断。全程仅使用本地合成数据与标准库，未访问网络、未读取凭据、未接触
真实账户/设备或外部系统，也未生成任何攻击/利用载荷。

## 5. 目录结构

```text
.
├── go.mod                         # module auditbus, go 1.20, 无依赖
├── README.md
├── rewrite/
│   ├── automaton.go               # Automaton/Builder、Literal/Literals 构造、Validate
│   ├── rule.go                    # Rule、Registry（登记顺序与校验）
│   ├── transformer.go             # 流式引擎、稳定性判据、Decision/FrameResult、TransformAll
│   ├── checkpoint.go              # Checkpoint 保存/还原与二进制编解码
│   ├── writer.go                  # io.Writer 中间件适配 StreamWriter
│   ├── transformer_test.go        # 行为/边界/交错/稳定性穷举/偏移专项（外部测试包 + 独立参考）
│   ├── checkpoint_internal_test.go# 快照深拷贝与编解码白盒测试
│   └── example_test.go            # 可执行示例
└── cmd/auditdemo/
    ├── main.go                    # 合成数据端到端演示
    └── main_test.go               # 演示冒烟测试（go test 内执行 main 并断言输出）
```

## 6. 设计边界与使用注意

- **帧切分无关性**是可证明且被属性测试覆盖的：同一消息无论怎样切帧（含逐字节、空帧、
  随机大小），`Finish` 后的决策序列与一次性批处理逐字段相同。
- **延迟下发不是缓存输出策略，而是正确性要求**：凡可能被未来后缀延长的首位置都不会提前
  产出决定；因此在规则语言允许任意延长（例如含自环的 `a+`）且后续边界字节始终不到达时，
  该位置会保留到 `Finish`。真实流量中消解字节（如非 `a` 字节）到达后会立即释放并继续，
  测试 `cyclic-automaton` 覆盖了这一交错。
- `Transformer`/`StreamWriter` **不是并发安全的**；中间件若多 goroutine 驱动，需在外部
  加锁，或每连接一个实例。
- 检查点只捕获**处理状态**（待决字节、消费偏移、结束标记）；规则集合属于变压器配置，
  还原时使用当前变压器已注册的规则。二进制检查点带版本号与 magic，格式变更时升级
  `checkpointVersion`。
- 本实现只包含题面规定的防御性改写逻辑与本地功能测试；不涉及任何安全攻击、漏洞利用或
  绕过测试。
