# delegation — 离线签名下放核验器（Go 1.20.2）

一个纯标准库实现的**下放核验器**：离线签名服务把一部分许可下放给工位时，
在给定「最大树深 + 每种类型的合法子节点表 + 终端枚举」的有限结构域内，
判断**工位申请模式集能签的所有请求**是否都落入**父许可模式集**。
若越界，返回**节点数最少**的越界请求（同尺寸按规范化键确定性取最小），
供管理员收紧配置；若通过，同一套匹配语义可直接检查实际的本地签名请求。

- 语言/模块：Go 1.20（本机实测 `go version go1.20.2 darwin/arm64`），模块名 `delegation`
- 依赖：**仅标准库**，`go.mod` 无 require，不需要联网、不需要安装依赖
- 全部数据为本地合成数据；本项目只实现题面规定的防御性判定，不含任何签名密钥、
  利用/入侵/攻击/规避载荷

---

## 1. 领域模型与匹配语义

### 1.1 结构域 `Schema`

```go
type Schema struct {
    MaxDepth        int                 // 根深度为 1，根到叶路径的最大节点数
    RootTypes       []string            // 允许的根节点类型
    AllowedChildren map[string][]string // 父类型 -> 允许直接出现的子类型集合（成员关系）
    TerminalValues  map[string][]string // 带终端字段的类型 -> 有限枚举值
}
```

具体请求是有序小树 `Node`：

```go
type Node struct {
    Type     string  // 节点类型
    Value    string  // 终端枚举值；非终端类型必须为空
    Children []*Node // 有序子节点，顺序参与匹配
}
```

`Schema.ValidateTree` 对真实请求做边界校验：深度 ≤ `MaxDepth`、根类型合法、
每个子节点类型在 `AllowedChildren[父类型]` 中、终端值属于对应枚举、
终端类型必须有值而结构类型不得带值、nil 节点报错。

### 1.2 树模式 `Pattern`

```go
type PNode struct {
    Type     string     // 精确类型；"" 或 "*"（常量 delegation.Wildcard）表示类型通配
    Value    ValueMatch // 终端字段匹配器
    Children []PSlot    // 有序子槽位
}
type PSlot struct {
    Optional bool   // 可选子树：该槽位可以缺席
    Node     *PNode
}
type Pattern struct {
    Name string
    Root *PNode
}
```

终端匹配器四种：

| 构造器 | 含义 |
|---|---|
| `AnyValue()` | 匹配该具体类型枚举域内的任意合法值 |
| `ConstValue("x")` | 精确常量 |
| `VarValue("v")` | 变量绑定；**同一 Pattern 内多处叶节点同名变量必须取同值** |
| `NoValue()` | 匹配无终端字段的结构节点 |

父许可与工位申请都各自是 `[]*Pattern`。模式集采用**并集语义**：
一个请求被某模式集授权/可签，当且仅当它匹配该集合中**至少一个**模式。
变量作用域限定在单个 `Pattern` 内，跨模式不共享绑定。

### 1.3 匹配算法（`PatternMatches`）

对「模式有序槽位」与「请求有序子节点」做带回溯的对齐搜索，语义为
**有序精确覆盖（ordered exact cover）**：

1. 每个请求子节点必须按顺序对齐到恰好一个模式槽位；
2. 每个**必需**槽位必须对齐一个请求子节点；
3. **可选**槽位可以对齐一个子树，也可以跳过（缺席）；
4. 类型按精确/通配匹配；终端按常量/任意/变量合一匹配；
5. 变量绑定带快照与回滚，跨分支、跨层级的同名变量做统一（unification），
   冲突即该对齐失败并尝试其它对齐。

因此可选子树与变量在不同分支交错时，不会因贪心顺序而漏判。
**注意**：模式没有描述到的额外请求子节点会导致不匹配（精确覆盖）；
子节点顺序不同也不匹配。这是本实现明确采用的模板语义
（不是 XPath 式的子序列/后代匹配）。

### 1.4 核验与最小反例

由于结构域有限（深度有界、类型表有限、枚举有限），且精确覆盖下任何匹配某模式的
请求，其节点数不超过该模式的 `PNode` 数，因此申请语言 `L(app)` 是**有限集**。
`Verifier.Verify` 做穷尽枚举：

- 对每个申请模式递归生成全部「骨架」：通配类型按所在位置的 `RootTypes` /
  `AllowedChildren` 选取具体类型；可选槽位枚举在场/缺席；
- 常量直接取值；`Any` 叶枚举其类型枚举域；
- 共享变量先对所有出现位置的枚举域取**交集**，再对每个变量赋同一值
  （交为空则该骨架无解，例如两个叶的枚举域不相交）；
- 每个物化树再经 `Schema.ValidateTree` 过滤、用 `CanonicalKey` 去重；
- 对每棵申请树用同一匹配器检查是否命中任一父模式；
- 在所有越界树中取 `CountNodes` 最小者；同节点数取 `CanonicalKey`
  字典序最小者，保证结果确定、可复现。

枚举完备性：任何 schema-valid 且匹配某申请模式的请求，其类型选择、
可选在场选择与变量赋值都落在枚举空间内，必被生成；故「通过」是全称结论，
返回的反例在节点数上是全局最小。枚举数量受 `WithMaxAppTrees` 安全上限保护
（默认 200000 棵去重树），超限返回 `ErrEnumerationLimit` 而非给出错误结论。

复杂度（小树/小枚举前提下）：设申请侧去重树数为 `T`、父模式数为 `P`、
单模式匹配代价为 `M`（与模式规模和对齐回溯指数相关，但树很小），
核验约为 `O(T · P · M)`，空间 `O(T)`。

---

## 2. 目录结构

```
go.mod                              模块声明（go 1.20，无第三方依赖）
schema.go                           Schema/Node、结构校验、节点计数、规范化键、深拷贝
pattern.go                          Pattern/PNode/PSlot/ValueMatch、构造器、模式校验
match.go                            带回溯的有序精确覆盖匹配器与变量合一
enumerate.go                        申请模式语言的有限穷尽枚举（含共享变量交域）
verify.go                           Verifier/Report/RequestCheck、核验与本地请求检查
schema_test.go                      结构域边界测试
match_test.go                       匹配语义与交错/回溯测试
verify_test.go                      端到端下放核验场景测试（外部测试包）
enumerate_internal_test.go          枚举精确性/完备性内部测试
helpers_test.go                     合成 schema 与树构造辅助
cmd/delegation-demo/main.go         可运行的合成场景演示
cmd/delegation-demo/main_test.go   演示冒烟测试（在 go test 中实际执行演示）
README.md                           本文件
```

---

## 3. 公开 API（摘要）

```go
// 构造与校验
delegation.NewSchema? // 直接使用 &delegation.Schema{...} 字面量
(*delegation.Schema).Validate() error
(*delegation.Schema).ValidateTree(n *delegation.Node) error
(*delegation.Schema).ChildAllowed(parentType, childType string) bool
(*delegation.Schema).KnownType(t string) bool

// 树工具
delegation.CountNodes(n *delegation.Node) int
delegation.CloneNode(n *delegation.Node) *delegation.Node
delegation.CanonicalKey(n *delegation.Node) string // 确定性、单射编码

// 模式构造
delegation.Wildcard                                   // "*"，空 Type 也视为通配
delegation.AnyValue() / ConstValue(v) / VarValue(name) / NoValue()
delegation.Leaf(typ string, vm delegation.ValueMatch) *delegation.PNode
delegation.NewPNode(typ string, vm delegation.ValueMatch, slots ...delegation.PSlot) *delegation.PNode
delegation.Required(n *delegation.PNode) delegation.PSlot
delegation.Optional(n *delegation.PNode) delegation.PSlot
delegation.NewPattern(name string, root *delegation.PNode) *delegation.Pattern
(*delegation.Pattern).Validate(sch *delegation.Schema) error
(*delegation.Pattern).NodeCount() int
delegation.PatternMatches(sch *delegation.Schema, p *delegation.Pattern, n *delegation.Node) bool

// 核验器
delegation.NewVerifier(sch *delegation.Schema, parent, app []*delegation.Pattern,
    opts ...delegation.Option) (*delegation.Verifier, error)
delegation.WithMaxAppTrees(n int) delegation.Option
(*delegation.Verifier).Verify() (*delegation.Report, error)
(*delegation.Verifier).AppSigns(n *delegation.Node) bool
(*delegation.Verifier).ParentAllows(n *delegation.Node) bool
(*delegation.Verifier).CheckRequest(n *delegation.Node) *delegation.RequestCheck
delegation.VerifyDelegation(sch, parent, app, opts...) (*delegation.Report, error)

// 结果
type Report struct {
    OK                  bool
    AppPatternCount     int
    ParentPatternCount  int
    AppTreeCount        int   // 穷尽检查的申请语言去重树数
    ViolatingCount      int   // 未被父许可覆盖的树数
    Counterexample      *Node // 节点数最少的越界请求；OK 时为 nil
    CounterexampleNodes int
    CounterexampleKey   string
}
type RequestCheck struct {
    Valid                bool
    ValidationError      error
    AppSigns             bool
    ParentAllows         bool
    MatchedAppPattern    string
    MatchedParentPattern string
}

// 可用 errors.Is 判定的哨兵错误
delegation.ErrInvalidSchema
delegation.ErrInvalidTree
delegation.ErrInvalidPattern
delegation.ErrEnumerationLimit
```

最小使用示例（节选自演示）：

```go
sch := &delegation.Schema{
    MaxDepth: 3, RootTypes: []string{"R"},
    AllowedChildren: map[string][]string{
        "R": {"G1", "G2"}, "G1": {"LA"}, "G2": {"LB"},
    },
    TerminalValues: map[string][]string{"LA": {"a1", "a2"}, "LB": {"b1", "b2"}},
}
app := []*delegation.Pattern{delegation.NewPattern("ws",
    delegation.NewPNode("R", delegation.NoValue(),
        delegation.Required(delegation.NewPNode(delegation.Wildcard, delegation.NoValue(),
            delegation.Required(delegation.Leaf(delegation.Wildcard, delegation.AnyValue()))))))}
parent := []*delegation.Pattern{
    delegation.NewPattern("p1", delegation.NewPNode("R", delegation.NoValue(),
        delegation.Required(delegation.NewPNode("G1", delegation.NoValue(),
            delegation.Required(delegation.Leaf("LA", delegation.AnyValue()))))),
    delegation.NewPattern("p2", delegation.NewPNode("R", delegation.NoValue(),
        delegation.Required(delegation.NewPNode("G2", delegation.NoValue(),
            delegation.Required(delegation.Leaf("LB", delegation.AnyValue()))))),
}
rep, err := delegation.VerifyDelegation(sch, parent, app)
// rep.OK == true：两个父模式各自覆盖一个分支，联合恰好覆盖申请语言。
// 若父集缺少 G2 分支，则 rep.OK == false，rep.Counterexample 即最少节点反例。

v, _ := delegation.NewVerifier(sch, parent, app)
rc := v.CheckRequest(someLocalRequest) // 同一套匹配语义检查实际签名请求
```

---

## 4. 运行方法

在本工作区根目录（含 `go.mod`）执行：

```bash
go version              # 预期 go1.20.2（或兼容的 Go 1.20+）
go test ./...           # 运行全部测试（含内置 vet 子集）
go test -v -count=1 ./...   # 详细、禁用缓存的完整运行
gofmt -l .              # 无输出表示全部已格式化
go run ./cmd/delegation-demo   # 运行三个合成场景的演示
```

无第三方依赖、无网络访问；`go test` 与 `go run` 都只使用本机 Go 工具链。

---

## 5. 验证范围与实测证据

所有验证均基于本地合成数据，断言直接写在 `*_test.go` 中，以下结果来自本次
工作区的实际执行（macOS Darwin 27.0.0 / arm64 / `go1.20.2`，日期 2026-12-04）。

### 5.1 实测命令结果

- `gofmt -l .`：**无输出**（全部源码与测试符合 gofmt）。
- `go test -count=1 ./...`：

```
ok  	delegation                    0.379s
ok  	delegation/cmd/delegation-demo 0.378s
```

- 共 **28 个顶层 `Test...` 函数**（根包外部测试 22 个、根包内部枚举测试 5 个、
  演示冒烟测试 1 个），另有 23 个表驱动子测试，`go test -v` 中全部
  `--- PASS`，无 `FAIL`、无跳过。`go test` 默认运行的 vet 子集
  （含 `printf` 格式检查）通过——开发中它曾抓到一处 `Fatalf` 缺参数，已修复。
- 说明：本会话的命令审批策略拦截了独立的 `go run` / `go vet` / `go build`
  调用；因此演示程序的场景输出是通过 `go test -v -count=1 ./cmd/delegation-demo`
  执行其 `TestRunSmoke`（内部直接调用演示的 `run()`）**实际跑出**的，
  且 `go test ./...` 会编译 `cmd/delegation-demo` 主包，证明演示代码可编译。
  在普通终端中 `go run ./cmd/delegation-demo` 即为文档化运行方式。

### 5.2 演示程序实际输出（`TestRunSmoke` 捕获）

```
=== RUN   TestRunSmoke
== Scenario 1: parent patterns jointly cover the application ==
OK=true  app trees examined=5  violations=0

== Scenario 2: G3 branch is missing from the parent permission ==
OK=false  app trees examined=5  violations=1
minimal out-of-bounds request (3 nodes):
R
  G3
    LC = "c1"

== Scenario 3: same matcher checks a live local request ==
request:
R
  G3
    LC = "c1"
schemaValid=true  appSigns=true (pattern "workstation-wild")  parentAllows=false (pattern "")

All demo scenarios completed.
--- PASS: TestRunSmoke (0.00s)
PASS
ok  	delegation/cmd/delegation-demo	0.357s
```

### 5.3 题面要求场景 → 测试对照

| 题面要求 / 关注点 | 覆盖测试 | 断言要点 |
|---|---|---|
| 正常下放通过 | `TestJointCoverageUnionPass`、`TestCheckRequestUsesSameMatchingSemantics`（前 3 子例）、`TestCheckRequestVariableEqualityLive` | 宽父许可覆盖窄申请；`Verify.OK=true`；本地请求 `CheckRequest` 同时给出 App/Parent 判定与命中模式名 |
| **多个模式各自只覆盖部分输入、合起来刚好覆盖申请**（父侧联合覆盖） | `TestJointCoverageUnionPass` | 通配申请语言 5 棵树（G1/LA×2、G2/LB×2、G3/LC×1）；三个父分支模式联合后 0 越界；并断言任一父模式单独都不匹配其它分支（证明不能用「单模式包含」捷径） |
| 同一情形的申请侧版本（多个申请模式联合被一个宽父模式覆盖） | `TestAppPatternsJointlyCoveredByBroadParent` | 三个窄申请模式共 5 棵树被一个通配父模式全部覆盖，`OK=true` |
| 越界并返回**节点数最少**请求 | `TestJointCoverageMissedBranchReturnsMinimalWitness`、`TestMinimalCounterexampleAcrossPatterns` | 缺 G3 父分支时唯一反例为 3 节点 `R(G3(LC=c1))`；跨两个申请模式时选中 2 节点直连反例而非 3/4 节点的 Mid 分支；去掉小模式后最小反例自动剪掉可选 E（3 节点） |
| 同尺寸反例的确定性与模式顺序无关 | `TestTieBreakDeterministicAndOrderIndependent` | `bad`/`worse` 同 2 节点，两次颠倒模式顺序均选规范化键最小的 `bad`，键一致 |
| 模式三特性：类型通配 | `TestMatchWildcardTypeAndAnyValue`、`TestEnumerateSplitWildExact` | 通配类型按位置表解析到 G1/G2/G3 与 LA/LB/LC，5 棵树逐一匹配且键集合精确 |
| 模式三特性：可选子树 | `TestMatchOptionalSubtree`、`TestEnumerateOptionalPresenceCounts`、`TestMinimalCounterexampleAcrossPatterns` | 缺席/在场/常量不符；枚举恰好 3 棵（缺席 + 2 枚举值）；最小反例优先缺席 |
| 模式三特性：同模式多叶变量同值 | `TestMatchSharedVariableAcrossLeaves`、`TestMatchVariableInterleavedWithOptionalSlot`、`TestEnumerateSharedVariableIntersection`、`TestEnumerateDisjointVariableDomainsYieldsNothing` | 同值匹配、异值拒绝；变量与可选槽交错（在场/缺席 × 相等/冲突）；枚举只生成域交集内的 3 个等账号树；不相交域生成 0 棵 |
| 有序性与精确覆盖边界 | `TestMatchOrderedExactCover` | 乱序拒绝、多余子节点拒绝、缺子节点拒绝、nil 安全 |
| 对齐回溯/交错 | `TestMatchOptionalAlignmentBacktracking`（5 子例） | 可选槽与共享变量交错时回溯找到正确对齐；`r→q` 等无解情形正确拒绝 |
| 最大树深边界 | `TestValidateTreeBoundaries`、`TestEnumerateDepthBoundPrunesTooDeepPattern` | 恰好 `MaxDepth` 合法、超一层 `ErrInvalidTree`；超过深度的模式枚举为 0，降到边界后为 1 |
| 子节点表 / 枚举边界 | `TestValidateTreeChildAndEnumBoundaries` | 表首尾类型与枚举首尾值合法；非法子类型、越界枚举、终端缺值、结构类型带值、错根、nil 均报 `ErrInvalidTree` |
| Schema/Pattern 配置校验 | `TestSchemaValidateRejectsMalformed`（7 子例）、`TestConstructorValidation` | 零/负深度、空根、空类型、空枚举域/值；未知类型、常量越界、nil schema 分别返回 `ErrInvalidSchema`/`ErrInvalidPattern`（`errors.Is` 可判） |
| 空集合边界 | `TestEmptyPatternSets` | 空申请集（空语言） vacuous 通过、`AppTreeCount=0`；空父集（全拒）返回申请树作为反例 |
| 枚举安全上限 | `TestEnumerationLimitIsAnErrorNotAWrongVerdict` | 上限 1 时返回 `ErrEnumerationLimit`，不产生错误通过结论 |
| 树工具 | `TestCountNodesAndCanonicalKey` | 节点计数、键确定性/区分性/顺序敏感、深拷贝独立 |
| 演示端到端冒烟 | `cmd/delegation-demo/main_test.go::TestRunSmoke` | 三个场景实际执行成功并产出上文输出 |

### 5.4 验证范围的边界（如实声明）

- 测试使用的是**题面风格的本地合成小树与小枚举**（最大 5 层、单域 ≤4 值、
  模式节点数 ≤ 约 10），未进行大规模性能/模糊压测；枚举器设有上限保护。
- 未实现也未测试任何真实签名、密钥管理或网络交互；本仓库不含对真实目标的访问。
- 匹配语义采用上文声明的「有序精确覆盖 + 可选槽缺席」模板语义；
  若业务需要「模式可匹配子序列并允许额外子节点」，那是另一种语义，
  需要另行定义有限化约束（否则宽度可能无界）。
- 本说明中的测试结论仅对上述实际执行的命令与断言负责；未运行的命令
  （独立 `go run`/`go vet`/`go build`）不以其结果作为证据。
