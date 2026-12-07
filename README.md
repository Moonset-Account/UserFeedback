# issuanceaccept — 临时身份签发策略验收库（Go 1.20.2）

多家单位共同批准临时身份，**一张签认单在同一轮只能为一个互斥身份声明签字**。
本库是一个纯本地、确定性、离线运行的**签发策略验收库**：输入多套并行生效的加权门限、
成员签认域、同一运营方控制的多个成员、以及允许整组失信的运营方组合，回答两个问题：

1. 是否可能在同一轮为两个互斥声明**各凑出一组合法签名**（冲突是否可实例化）；
2. 若安全，**最弱的交集保证**是什么（哪一个“必然独立且诚实”的运营方是所有冲突路径的共同关口）；
3. 轮换期间旧策略与新策略如何**交叉核对**（旧 / 新 / 新旧合取过渡窗口三套结论互相对账）。

> 合规边界：本库只实现题面规定的**防御性策略判断**。签名以“已认证成员签认记录（MemberID 集合）”
> 表示，不实现密码学签名，不包含任何攻击、利用、入侵或规避载荷；测试与演示全部使用本地合成数据，
> 不访问网络、不读取凭据、不接触真实账户/设备/外部系统，仅使用 Go 标准库，无第三方依赖。

---

## 1. 题面条款 → 实现映射

| 题面要求 | 本库实现 |
| --- | --- |
| 多套并行生效的加权门限 | `Request.Policies []Policy`；“并行生效”按**合取**解释：一个合法签认组必须满足**每一套**门限（权重和 ≥ 阈值，权重可取成员默认值或策略级覆盖表） |
| 成员的签认域 | `Member.Domains []Domain`；枚举某声明的签名组时，只保留 `Claim.Domain ∈ Member.Domains` 的成员；`VerifySignatureSet` 逐人校验域 |
| 同一运营方控制的多个成员 | `Member.Operator`；所有交集分析在**运营方粒度**做位掩码归并：同一 `OperatorID` 下的不同成员视为同一控制根，不互相独立 |
| 允许整组失信的运营方组合 | `Request.Collusions []CollusionGroup`；其并集之外的运营方记为 `H`（必然独立且诚实），并为冲突见证选择覆盖交集的具体失信组 |
| 检查能否为两个互斥声明各凑出合法签名 | `Analyze` 枚举两个声明各自的**包含极小合法签名组**，两两配对按规则判定；输出 `Status` 与全部/首选冲突见证 `AllConflicts`/`Conflict` |
| 交集含至少一个必然独立且诚实的运营方才能排除冲突 | 判定规则：对组对 `(G_A,G_B)`，运营方交集 `I=ops(G_A)∩ops(G_B)`，若 `I∩H≠∅` 则该组对被诚实方的单签纪律挡住；若存在 `I∩H=∅` 的组对则 `Status=conflict-possible` |
| 小规模成员给出两套签名与失信组见证 | 冲突报告含 `ConflictWitness`：两套具体成员签名组（含每策略权重和）、运营方/成员交集、类别（重叠失信 / 运营方不相交 / 分裂组合）、覆盖它的输入失信组；`CollusionChecks` 逐组给出见证；`CheckConflictWitness` 可独立复核 |
| 安全时列出最弱的交集保证 | `Report.Weakest`：在全部极小组对中最小化 `|I∩H|`，给出保证运营方集合 `G`、强度、示例两组签名、完整交集，并做**敏感性复核**（把 `G` 追加为失信组后重分析，验证冲突重新打开） |
| 轮换期间旧策略和新策略交叉核对 | `CrossCheckRotation` 分别分析 `OldPolicies`、`NewPolicies`、`Old+New` 合取的过渡窗口；比对状态/冲突结论/最弱保证，检查旧/新冲突见证在另一代策略下是否仍合法（可移植性），产出中文 `Findings` |

### 关键语义说明（题面抽象处的明确取舍）

- **为什么用极小合法组即可**：加权门限的合法性对加成员单调（权重非负）。任意合法组都包含一个
  包含极小合法组；把一对合法组收缩到极小组只会缩小运营方交集。因此“存在冲突组对”与
  “存在极小组对冲突”等价；最弱保证的最小值也在极小组对上取得。
- **两组运营方完全不相交**（`I=∅`）时，没有任何运营方需要为两份声明双签——两组由不同的
  独立运营方各自合法签认即可，这本身就是冲突（不需要任何失信组）。该情形归类为
  `WitnessDisjoint`，首选见证不需要失信组。
- **`H` 的定义**：没有出现在**任何**输入失信组合中的运营方，在给定威胁模型下没有“整组失信”
  路径，故视为必然独立且诚实。若某个交集的运营方分属不同失信组合、没有单一输入组覆盖，
  见证归类为 `WitnessSplitCollusion`（仍判冲突，但不虚构单一失信组）。
- **“一张签认单同一轮只签一个声明”**是判定规则背后的行为约束：交集中的诚实运营方若要让
  两份声明都达标，就必须在同一轮为两个互斥声明各出一张签认单，诚实方不会这样做；交集中的
  失信运营方可以违反该约束，因此冲突是否可实例化完全由 `I∩H` 决定。

---

## 2. 目录结构

```
go.mod                          # module issuanceaccept, go 1.20, 无第三方依赖
accept/
  doc.go                        # 包文档与形式化说明
  model.go                      # 全部公开类型与构造函数
  validate.go                   # 输入校验、确定性索引（成员/运营方/失信组位掩码）
  verify.go                     # 公开单组验收 VerifySignatureSet / Engine
  enumerate.go                  # 全子集枚举 -> 合法集 -> 包含极小合法集
  analyze.go                    # 配对扫描、冲突见证排序、最弱保证、敏感性复核
  check.go                      # CheckConflictWitness 独立见证复核
  rotation.go                   # CrossCheckRotation 轮换交叉核对
  *_test.go                     # 17 个测试函数（含独立暴力预言机与规模测试）
cmd/acceptance-demo/
  main.go                       # 三个合成场景的可执行演示
  main_test.go                  # 执行演示并断言关键见证段落
README.md
```

---

## 3. 公开 API（Go 1.20，仅标准库）

导入路径：

```go
import "issuanceaccept/accept"
```

### 输入类型

```go
type Member struct {
    ID       MemberID    // 成员唯一 ID
    Operator OperatorID  // 所属运营方（同一 OperatorID 的多个成员不独立）
    Domains  []Domain    // 签认域；成员签名仅在这些域内计数
    Weight   int         // 默认权重（非负；0 表示零权重成员）
}
func NewMember(id, operator string, weight int, domains ...string) Member

type CollusionGroup struct {
    ID        CollusionID
    Operators []OperatorID // 允许整组失信的运营方组合
}
func NewCollusionGroup(id string, operators ...string) CollusionGroup

type Policy struct {
    ID        PolicyID
    Version   string           // 轮换版本，如 "v1"
    Threshold int              // 加权门限（>=0；0 表示空集也合法）
    Weights   map[MemberID]int // 可选的成员权重覆盖；缺省回落到 Member.Weight
    Note      string
}
func NewPolicy(id, version string, threshold int) Policy // 权重取 Member.Weight

type Claim struct { ID ClaimID; Domain Domain; Label string }
func NewClaim(id, domain, label string) Claim

type Request struct {
    Round      string
    Members    []Member
    Policies   []Policy         // 并行生效的门限集（合取）
    Collusions []CollusionGroup
    ClaimA     Claim            // 与 ClaimB 互斥
    ClaimB     Claim
    MaxMembers int              // 可选枚举上限；0 => DefaultMaxMembers(16)，硬上限 HardMaxMembers(24)
}
```

### 分析入口与结果

```go
func Analyze(req Request) (*Report, error)                 // 默认引擎
func NewEngine(maxMembers int) *Engine
func (e *Engine) Analyze(req Request) (*Report, error)

type Status string
const (
    StatusConflictPossible Status = "conflict-possible" // 存在双签冲突路径
    StatusSafe             Status = "safe"                // 所有组对都越过诚实运营方
    StatusNoLegalSet       Status = "no-legal-signature-set" // 至少一个声明凑不出合法组
)

type Report struct {
    Status              Status
    Decision            string             // 中文验收结论
    NecessarilyHonest   []OperatorID       // H：不在任何失信组中的运营方
    Stats               Stats              // 成员/运营方/门限/极小组数/配对数等
    MinimalSetsA, B     []SignatureSet     // 两个声明的包含极小合法组（确定性排序）
    Conflict            *ConflictWitness   // 首选冲突见证（AllConflicts[0]）
    AllConflicts        []ConflictWitness  // 全部冲突组对见证（按确定性评分排序）
    Weakest             *Guarantee         // StatusSafe 时的最弱交集保证
    CollusionChecks     []CollusionCheck   // 每个输入失信组的单独核对与见证
    Warnings            []string
}
```

见证与保证：

```go
type ConflictWitness struct {
    Kind                            WitnessKind // overlap-collusion | disjoint-operator-groups | split-collusion
    ClaimA, ClaimB                  Claim
    SignatureA, SignatureB           SignatureSet // Members(排序去重)、OperatorIDs、PolicySums(逐门限权重和)
    IntersectionOperators           []OperatorID // I
    NecessarilyHonestInIntersection []OperatorID // I∩H（冲突见证中必为空）
    BetrayalGroup                   *CollusionGroup // 覆盖 I 的最佳输入失信组（不相交时为 nil）
    CoveringGroupIDs                []CollusionID
}

type Guarantee struct {
    Operators             []OperatorID // G = I∩H，最弱保证集合
    Count                 int
    IntersectionOperators []OperatorID // 示例组对的完整 I
    ExampleA, ExampleB    SignatureSet
    Sensitivity           *Sensitivity // 追加 G 为失信组后的复分析结果
}

// 独立复核一份见证：重算两组合法性、交集、H 规则与失信组覆盖。
func CheckConflictWitness(req Request, w ConflictWitness) error

// 细粒度单组验收（不依赖全量枚举，任意规模可线性执行）。
func VerifySignatureSet(members []Member, policies []Policy, claim Claim, signers []MemberID) (*Verification, error)
```

### 轮换交叉核对

```go
type RotationRequest struct {
    Round      string
    Members    []Member
    Collusions []CollusionGroup
    ClaimA, ClaimB Claim
    OldPolicies []Policy
    NewPolicies []Policy
    MaxMembers  int
}
func CrossCheckRotation(req RotationRequest) (*RotationReport, error)

type RotationReport struct {
    Old, New, Combined *Report          // 旧 / 新 / 新旧合取过渡窗口
    StatusConsistent          bool       // 三态 Status 是否一致（Old vs New）
    ConflictVerdictConsistent bool       // “是否冲突”结论是否一致
    GuaranteeComparison       GuaranteeComparison
    Portability               []PortabilityItem // 旧见证在新策略下、新见证在旧策略下是否仍合法
    Findings                  []string          // 中文交叉核对发现
}
```

错误：`ErrInvalidRequest`（含 `*ValidationError`，汇总全部配置问题）、`ErrTooManyMembers`。

### 最小调用示例

```go
req := accept.Request{
    Round: "round-1",
    Members: []accept.Member{
        accept.NewMember("m-c", "op-c", 2, "temporary-identity"),
        accept.NewMember("m-a", "op-a", 1, "temporary-identity"),
        accept.NewMember("m-b", "op-b", 1, "temporary-identity"),
    },
    Policies:   []accept.Policy{accept.NewPolicy("p3", "v1", 3)},
    Collusions: []accept.CollusionGroup{accept.NewCollusionGroup("ab", "op-a", "op-b")},
    ClaimA:     accept.NewClaim("A", "temporary-identity", "声明A"),
    ClaimB:     accept.NewClaim("B", "temporary-identity", "声明B"),
}
rep, err := accept.Analyze(req)
// rep.Status == "safe"；rep.Weakest.Operators == ["op-c"]；
// rep.Weakest.Sensitivity.ReopensConflict == true。
```

---

## 4. 运行方法

环境：本机实际工具链 `go version go1.20.2 darwin/arm64`（与题面要求的 Go 1.20.2 一致）。
模块无第三方依赖，离线即可；如环境强制代理，可加 `GOPROXY=off`。

```bash
# 1) 题目要求的验收命令：编译 + 全部测试
go test ./...

# 2) 查看每个用例与合成场景的详细断言输出
go test -count=1 -v ./accept
go test -count=1 -v ./cmd/acceptance-demo

# 3) 完整 vet（go test 默认只跑高置信子集；-vet=all 跑全部分析器）
go test -count=1 -vet=all ./...

# 4) 格式检查（无输出即干净）
gofmt -l .

# 5) 运行三个合成场景的见证演示（普通终端）
go run ./cmd/acceptance-demo
# 受限沙箱中若 go run 被权限策略拦截，等价地执行：
go test -count=1 -v ./cmd/acceptance-demo   # TestRunDemoProducesWitnesses 会运行同一 run() 并打印完整报告
```

---

## 5. 验证范围与实测证据

以下结果均来自本工作区的**实际执行与断言**（2026-12-08，Go 1.20.2），不是设计推断。

### 5.1 命令结果（实测）

```
$ go version
go version go1.20.2 darwin/arm64

$ gofmt -l .            # 格式化后无输出（gofmt -w 已应用）

$ go test -count=1 -vet=all ./accept
ok  	issuanceaccept/accept	0.289s

$ go test -count=1 ./...
ok  	issuanceaccept/accept	0.332s
ok  	issuanceaccept/cmd/acceptance-demo	0.202s
```

测试规模：**18 个测试函数全部通过**；其中 `TestValidationErrors` 含 7 个子用例、
`TestAgainstIndependentBruteForceOracle` 含 48 个矩阵子用例（6 个定制场景 +
n=2..5 × 阈值 1..n × 3 种失信覆盖形态 = 42 个网格），合计 55 个叶子断言组，`-v` 输出中
每个子用例均为 `--- PASS`。

### 5.2 合成场景覆盖的题面要求与边界

| 测试 | 合成数据要点 | 断言的题面/边界 |
| --- | --- | --- |
| `TestSafeLinchpinWeakestGuarantee` | 3 运营方；权重 c=2（H 中唯一诚实）、a=b=1；门限 3；失信组 `{op-a,op-b}` | 判定 `safe`；极小组恰为 `{m-a,m-c}`、`{m-b,m-c}`；最弱保证 `G=[op-c]`、强度 1、示例对 `AC<>BC`、`I=[op-c]`；敏感性把 `op-c` 追加为失信组后复分析变 `conflict-possible` |
| `TestUnsafeOverlapProducesTwoSignaturesAndBetrayalGroup` | 5 成员/4 运营方；`op-a` 控制 `m-a1(权2)` 与 `m-a2(权1)`；门限 6；失信组 `{op-a,op-b}` | `conflict-possible`；首选见证 A=`[m-a1,m-b,m-c]`(和6，恰好过门限)、B=`[m-a1,m-b,m-d]`(和7)；`I=[op-a,op-b]` 恰等于失信组；H=`[op-c,op-d]`；枚举 6 个冲突组对；在 `AllConflicts` 中实际找到经 **不同成员 m-a1/m-a2** 交叉 `op-a` 的见证（测试日志打印 4 条） |
| `TestDisjointOperatorGroupsConflictWithoutCollusion` | 两个独立运营方各 1 成员，门限 1，**不提供失信组** | 两组 `{m-x}`/`{m-y}` 运营方交集为空 → 仍判冲突（空交集无法被诚实运营方排除）；见证类别 `disjoint-operator-groups`、无失信组；输出“全部运营方按必然诚实处理”提示 |
| `TestSigningDomainRestrictionAndNoLegalSet` | 成员分属 `dom-a`/`dom-b`；另有成员域为 `other` | 域内签名合法、域外签名被拒（`DomainViolations`）、混合集非法；声明域无任何合格成员时 `no-legal-signature-set` 且合格数=0 |
| `TestCrossDomainMemberSameOperatorOverlap` | `m-z` 同时有两个签认域；门限 1；失信组 `{op-z}` | 跨域成员 `m-z` 在两声明中各出一签，交集 `[op-z]` 被失信组覆盖 → 冲突见证为 `m-z <> m-z` |
| `TestWeightThresholdExactBoundaryAndOverrides` | 权重 2+2；门限 4/5；策略级权重覆盖 | 和恰好等于门限合法（`>=` 边界）；差 1 拒绝；覆盖表优先于成员权重；全局最大权重不足时 `no-legal-signature-set` |
| `TestParallelPoliciesAreConjunctive` | 门限 p-count=2（人数）与 p-weight=4（覆盖权重 2/2/1）并行 | 只有同时满足两套门限的 `{ma,mb}` 成为极小组；`{ma,mc}` 过人数门限但权重 3<4 被拒；见证逐策略权重和被断言 |
| `TestZeroThresholdVacuousBoundary` | 门限 0 | 空集成为唯一极小组；产生空交集的不相交冲突见证；复核函数接受“零门限空签名组” |
| `TestValidationErrors`（7 子用例） | 重复成员 ID、空声明域、权重表引用未知成员、重复失信组 ID、失信组引用未知运营方、负阈值、成员数超 cap | 全部返回包装 `ErrInvalidRequest` 的错误；单组验收拒绝未知/重复签名者 |
| `TestWitnessReviewRejectsTamperedWitness` | 篡改交集为诚实运营方 `op-c`；篡改失信组为 `{op-c}` | `CheckConflictWitness` 对两类篡改均返回错误——复核基于重算而非信任报告 |
| `TestAnalysisIsDeterministic` | 同一请求两次分析 | `reflect.DeepEqual` 两份报告完全一致（无 map 迭代/时间/随机因素） |
| `TestAgainstIndependentBruteForceOracle`（48 子用例） | 见上矩阵 | 测试内独立预言机：用公开 `VerifySignatureSet` 枚举**全部子集**（非极小）、独立求 H 与全部组对；逐用例比对引擎状态；安全时比对最弱保证集合；并直接从引擎暴露的极小组复核“每对都有诚实交集”不变量；所有见证通过 `CheckConflictWitness` |
| `TestScaleTwelveExhaustivePairScan` | 12 个独立运营方、单位权重、7-of-12 门限、无失信组 | 极小组恰为 C(12,7)=792 个/侧，配对 627,264 次，实测耗时约 0.10s；7-of-12 任意两组交集≥2 → `safe`，最弱保证强度=2；测试独立重算最小交集=2；敏感性复核重新打开冲突 |
| `TestRotationOpenedByNewPolicyCrossCheck` | 旧门限 3（安全，linchpin `op-c`）→ 新门限 2（`{op-a,op-b}` 权重和即可） | 旧 `safe`/新 `conflict-possible`/合取窗口 `safe`；两个一致性标志为 false；发现 `[轮换风险]` 与“新见证在旧策略下不合法”；可移植性项 `new`=`m-a,m-b <> m-a,m-b` 复核为旧策略下非法；三代报告的全部见证过审 |
| `TestRotationClosedByNewPolicy` | 反向：旧门限 2（冲突）→ 新门限 3（安全） | 旧冲突/新安全/合取安全；出现 `[轮换收敛]`；旧见证在新策略下不可移植 |
| `TestRotationConsistentSafeGuaranteeUnchanged` | 权重 c=2,a=2,b=1；旧门限 4（仅 `{c,a}` 极小）→ 新门限 5（仅全员） | 三代均 `safe`；状态/冲突结论/最弱保证 `[op-c]` 全部一致；结论含 `[轮换一致]`；无可移植性项 |
| `TestRotationInvalidClaimsReturnError` | 轮换请求声明域为空 | `CrossCheckRotation` 返回错误 |
| `cmd/acceptance-demo/TestRunDemoProducesWitnesses` | 三个演示场景端到端运行 | 断言输出含场景 1 安全与 `G=[op-c]`、敏感性重开；场景 2 冲突、`coalition-ab = [op-a, op-b]` 见证；场景 3 旧 safe/新 conflict/合取 safe 与 `[轮换风险]`；输出不含任何 http(s) 端点；`-v` 打印完整报告 |

### 5.3 演示实测见证摘录（`go test -v ./cmd/acceptance-demo` 真实输出）

安全场景（节选）：

```
【场景 1】安全：加权门限 3（权重 c=2, a=1, b=1），允许失信组 {op-a,op-b}
  结论状态: safe
  必然诚实运营方 H = [op-c]
  极小合法组 A=2 B=2 | 配对评估=4
  最弱交集保证 G = [op-c]（强度 1 个必然诚实运营方）
  示例两组签名 A: members=[m-a, m-c] operators=[op-a, op-c] | policy p-weighted-3@v1 sum=3 threshold=3 satisfied=true
  示例两组签名 B: members=[m-b, m-c] operators=[op-b, op-c] | policy p-weighted-3@v1 sum=3 threshold=3 satisfied=true
  两组运营方交集 I = [op-c]
  敏感性复核：把 G 追加为失信组后结论 = conflict-possible（重新打开冲突=true）
```

冲突 + 失信组见证（节选）：

```
【场景 2】冲突：加权门限 6，op-a 控制 m-a1/m-a2 两个成员，允许失信组 {op-a,op-b}
  结论状态: conflict-possible
  必然诚实运营方 H = [op-c, op-d]
  极小合法组 A=7 B=7 | 配对评估=49（共枚举 6 个冲突见证对）
  见证类型: overlap-collusion
  签名组 A（claim-red）:  members=[m-a1, m-b, m-c] operators=[op-a, op-b, op-c] | sum=6 threshold=6 satisfied=true
  签名组 B（claim-blue）: members=[m-a1, m-b, m-d] operators=[op-a, op-b, op-d] | sum=7 threshold=6 satisfied=true
  运营方交集 I = [op-a, op-b]
  交集中必然诚实运营方 = []
  失信组见证: coalition-ab = [op-a, op-b]（覆盖交集=true）
  失信组核对 coalition-ab [op-a, op-b] -> conflict=true
```

轮换交叉核对（节选）：

```
【场景 3】轮换交叉核对：旧门限 3（安全，linchpin=op-c） -> 新门限 2（{op-a,op-b} 可自凑）
  旧策略状态: safe
  新策略状态: conflict-possible
  新旧合取（过渡窗口）状态: safe
  状态一致=false 冲突结论一致=false 最弱保证一致=false
  - [轮换风险] 旧策略安全（最弱交集保证 [op-c]），但新策略出现冲突路径（m-a,m-b <> m-a,m-b）……
  - 新策略的首选冲突见证在旧策略下不合法：这是轮换引入的新风险路径。
  - [过渡窗口] 新旧门限同时生效的合取分析判定安全，最弱保证 [op-c]……
  见证可移植性[new]: 新/旧策略下仍合法=false (m-a,m-b <> m-a,m-b)
```

### 5.4 未覆盖 / 如实说明的限制

- 本库是**策略逻辑验收**，不做密码学签名/证书验证；“签名”指已认证成员签认记录。接入真实系统时，
  需由外层把验签后的成员身份映射为 `MemberID`。
- 穷举算法面向**小规模成员**：默认枚举上限 16 人（`Request.MaxMembers` 可调，硬上限 24，
  子集用 `uint64` 位掩码）；配对复杂度为 `O(M_A·M_B)`，`M` 为极小合法组数。12 人/7 门限
  （每侧 792 个极小组、627,264 配对）实测约 0.10s；更大规模应改用 SAT/整数规划或门限结构
  分解，本库不声称支持。
- 权重约定为非负整数；`Policy.Weights` 为部分覆盖表，未列出的成员回落 `Member.Weight`。
- 所有验证均为本地合成数据与普通功能测试；未运行、也不可能运行任何针对真实系统的攻击或
  绕过测试。沙箱中 `go build`/`go run`/`go vet` 曾被权限策略要求审批，故构建与 vet 证据通过
  `go test`（编译全部包）与 `go test -vet=all` 取得；`gofmt` 已实际执行。

---

## 6. 安全与使用声明

本仓库仅实现题面要求的防御性验收判断（策略枚举、冲突判定、保证度量、轮换对账），
不包含、也不会生成或执行利用、入侵、攻击或规避载荷。所有数据均为内置/测试构造的合成输入，
全程离线，不发起任何网络请求，不读取任何凭据或用户私有材料。
