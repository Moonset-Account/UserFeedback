# certassoc —— 邮件投递端的证书关联记录离线判定器

`certassoc` 是一个纯 Go（仅标准库，Go 1.20）离线判定库，用来回答邮件投递端的问题：
**本次投递能否依赖 DNS 验真层给出的、经认证发布的证书关联记录（DANE/TLSA 风格）？**

它不做 DNS 查询、不联网、不验证证书签名链；DNS 验真层负责给出 DNS 结论与关联记录，
握手端负责给出“已经核实”的证书链及其验证元数据。本库只做两件事：

1. 按记录指定的目标（叶证书 / 信任锚）、编码（整证书 DER / 公钥 SPKI DER）、
   匹配方式（原始字节 / SHA-256）把记录与链上证书逐一比对；
2. 按用法资格规则（公共信任用法必须选中完整通过公共验证的链；自带锚用法必须在
   **同一链**上找到匹配锚，且握手端已在该锚下核实投递名字）选出可用的（记录, 链），
   并给出三种投递结论之一。

## 三种结论

| 结论（`Outcome`） | 机器码 | 含义 |
|---|---|---|
| 可用 | `usable` | 存在一条经认证记录与一条满足全部资格规则的已核实链匹配，`Decision.Selected` 保留选中的记录与链 |
| 推迟投递 | `defer` | DNS 状态不确定/明确无效/未知，或**安全且有认证记录但全部匹配失败**；应重试或交投递队列处理，不得降级 |
| 交由普通投递策略 | `ordinary` | DNS 层已证实无记录（认证 NODATA/NXDOMAIN），或安全 RRset 为空；DANE 关联不适用，走常规投递/TLS 策略 |

## 决策表（`Decide` 的完整策略）

| DNS 状态 `DNSStatus` | 记录情况 | 结论 | `Decision.Reason` |
|---|---|---|---|
| `proven-no-records`（已证实无记录） | 任意（状态权威） | `ordinary` | `authenticated-no-records` |
| `secure`（安全） | 记录数为 0 | `ordinary` | `secure-empty-rrset` |
| `indeterminate`（不确定） | 任意 | `defer` | `dns-indeterminate` |
| `invalid`（明确无效） | 任意 | `defer` | `dns-invalid` |
| 未识别状态 | 任意 | `defer` | `dns-status-unknown` |
| `secure` | ≥1 条记录，存在至少一个“字节匹配 + 用法资格满足”的（记录, 链）对 | `usable` | `matched` |
| `secure` | ≥1 条记录，但所有（记录, 链）对都不满足（不匹配 / 资格不足 / 记录畸形） | `defer` | `authenticated-records-no-match` |

关键不变量（由 `TestDecide_AuthenticatedMismatch_IsNotNoRecords` 断言）：

> **安全状态下“已认证记录全部无法匹配”走 `defer` + `authenticated-records-no-match`，
> 并置 `AuthenticatedRecordsPresent=true`、`Selected=nil`；它永远不会被归类为
> “已证实无记录”的 `ordinary` + `authenticated-no-records`。**

这样可以避免把“发布了关联但与本次链不符”（轮转窗口、配置错误或异常）静默降级成
“没有发布记录”。

## 匹配与资格规则

- `AssociationRecord.Target`
  - `TargetLeaf`：只与 `Chain.Certs[0]`（呈递顺序的叶证书）比较。
  - `TargetAnchor`：与同一条链上的**每一张**证书比较，第一个字节匹配的证书即“匹配锚”。
- `AssociationRecord.Selector`
  - `SelectorWholeCert`：使用完整 DER 证书（`Certificate.DER`）。
  - `SelectorPublicKey`：使用 SubjectPublicKeyInfo DER（`Certificate.SPKI`；
    若未提供则由 `crypto/x509` 从 DER 解析 `RawSubjectPublicKeyInfo`）。
- `AssociationRecord.Match`
  - `MatchRaw`：`Record.Value` 必须与所选编码**逐字节相等**。
  - `MatchSHA256`：`Record.Value` 必须是所选编码 SHA-256 的 **32 字节原始摘要**
    （不是十六进制文本；十六进制表示应由调用方解码后传入）。
- `AssociationRecord.Usage` 的资格条件：
  - `UsagePublicPKIX`（需公共信任，对应 PKIX-TA/PKIX-EE 类用法）：
    只有 `Chain.PublicTrusted == true`（握手端已完成含链签名、有效期、名字的完整
    公共 PKIX 验证）的链才可被选中；字节匹配但 `PublicTrusted=false` 的链记为
    `ineligible`。
  - `UsageSelfAnchor`（自带锚，对应 DANE-TA 类用法）：
    字节匹配到的证书必须能在 `Chain.AnchorChecks` 中按 DER 的 SHA-256 指纹找到
    对应的 `AnchorVerification`（锚必须在同一链上），且
    `NameVerified(check.VerifiedNames, ServiceName)` 成立。
- 名字核对：ASCII、大小写不敏感、容忍末尾根点；`*.example.com` 形式的最左通配符
  只匹配恰好一个非空、不含点的标签（匹配 `mx.example.com`，不匹配
  `example.com` 与 `a.b.example.com`）。
- 选择确定性：按**记录输入顺序**外层、**链输入顺序**内层、锚候选按证书顺序，
  取第一个同时满足字节匹配与资格的对；`Decision.Selected` 保留
  `RecordIndex/Record` 与 `ChainIndex/ChainID/Chain/CertIndex/MatchedFingerprint`。
  全部记录与链的逐项诊断保留在 `Decision.Evaluations`
  （`matched / no-match / ineligible / malformed` 及每条 `ChainEvaluation.Reasons`）。
- 纯函数、无副作用、不修改输入、可并发调用（有并发测试与 `-race` 验证）。

## 公开 API 概览

```go
package certassoc

// 入口
func Decide(in DecideInput) Decision

// 匹配原语与校验
func MatchAssociation(rec AssociationRecord, cert *Certificate) (bool, error)
func ValidateRecord(rec AssociationRecord) error
func AssociationEncoding(cert *Certificate, selector Selector) ([]byte, error)
func NameVerified(verifiedNames []string, serviceName string) bool
func MatchingVerifiedName(verifiedNames []string, serviceName string) string

// 证书与记录构造（合成/集成方使用）
func NewCertificate(der []byte) (*Certificate, error)
func MustNewCertificate(der []byte) *Certificate
func NewRawRecord(usage Usage, target TargetKind, selector Selector, encoding []byte) AssociationRecord
func NewSHA256Record(usage Usage, target TargetKind, selector Selector, encoding []byte) AssociationRecord
func RecordFromCertificate(usage Usage, target TargetKind, selector Selector, match MatchMode, cert *Certificate) (AssociationRecord, error)

// 主要类型
type DNSStatus string          // DNSStatusSecure / ProvenNoRecords / Indeterminate / Invalid
type Outcome string            // OutcomeUsable / OutcomeDefer / OutcomeOrdinary
type Reason string             // ReasonMatched / ReasonAuthenticatedNoRecords / ...
type Usage int                 // UsagePublicPKIX / UsageSelfAnchor
type TargetKind int            // TargetLeaf / TargetAnchor
type Selector int              // SelectorWholeCert / SelectorPublicKey
type MatchMode int             // MatchRaw / MatchSHA256
type Certificate struct{ DER, SPKI []byte }
type AssociationRecord struct{ Usage Usage; Target TargetKind; Selector Selector; Match MatchMode; Value []byte; Tag string }
type DNSResult struct{ Status DNSStatus; Records []AssociationRecord }
type AnchorVerification struct{ Anchor *Certificate; VerifiedNames []string }
type Chain struct{ ID string; Certs []*Certificate; PublicTrusted bool; AnchorChecks []AnchorVerification }
type DecideInput struct{ DNS DNSResult; ServiceName string; Chains []Chain }
type Decision struct {
    Outcome Outcome; Reason Reason; Selected *Selection
    Evaluations []RecordEvaluation; AuthenticatedRecordsPresent bool
}
```

最小示例：

```go
rec, _ := certassoc.RecordFromCertificate(
    certassoc.UsagePublicPKIX, certassoc.TargetLeaf,
    certassoc.SelectorWholeCert, certassoc.MatchSHA256, leafCert)

d := certassoc.Decide(certassoc.DecideInput{
    DNS:         certassoc.DNSResult{Status: certassoc.DNSStatusSecure, Records: []certassoc.AssociationRecord{rec}},
    ServiceName: "mx.example.com",
    Chains:      []certassoc.Chain{publicValidatedChain},
})
switch d.Outcome {
case certassoc.OutcomeUsable:
    _ = d.Selected // 保留选中的记录与链
case certassoc.OutcomeDefer:
    // 重试 / 队列延后；d.Reason 区分 DNS 不确定、DNS 无效、认证记录全不匹配
case certassoc.OutcomeOrdinary:
    // 认证无记录（或安全空 RRset），走普通投递策略
}
```

## 目录结构

```
go.mod                      # module certassoc, go 1.20，无任何第三方依赖
types.go                    # 全部枚举、输入/输出类型与常量
certificate.go              # Certificate 包装、编码提取、字节/SHA-256 匹配、记录校验与构造器
names.go                    # 已核实名字匹配（大小写/尾点/单标签通配）
decide.go                   # Decide 决策表、资格规则与确定性选择、诊断评估
fixture_test.go             # 本地合成 PKI 夹具（crypto/x509 生成真实 ECDSA P-256 证书）
decide_test.go              # 正常/边界/交错场景测试
cmd/demo/main.go            # 离线演示：六类场景打印结论与选中对
cmd/demo/main_test.go       # 演示冒烟测试（go test -v ./cmd/demo 可查看报告）
README.md
```

## 运行方法

环境：Go 1.20.2（本机实测 `go version go1.20.2 darwin/arm64`），无需联网、无需下载依赖
（`go.mod` 无 `require`，全部导入为标准库）。

```bash
# 题目要求的主验证命令
go test ./...

# 查看全部用例与子用例
go test ./... -count=1 -v

# 更强的静态检查（go test 内置 vet 子集之外的全量分析器）
go test -vet=all ./...

# 竞态检测
go test -race ./...

# 格式检查（无输出即干净）
gofmt -l .

# 运行离线演示（也可用 go test -v ./cmd/demo 查看同样的场景报告）
go run ./cmd/demo
```

## 验证范围与实测证据

以下结果均为本工作区实际执行所得（2026-12-07，Go 1.20.2 darwin/arm64）：

- `go test ./... -count=1` → 两个包均 `ok`：`certassoc` 与 `certassoc/cmd/demo`，退出码 0。
- `go test ./... -count=1 -v` → **15 个顶层测试函数全部 PASS、0 FAIL**；
  其中含 30 个 `t.Run` 子用例，外加 `TestNameVerified_Table` 的 12 组名字表驱动断言。
- `go test -vet=all ./... -count=1` → 两个包均 `ok`（全量 vet 分析器无告警）。
- `go test -race ./... -count=1` → 两个包均 `ok`（并发判定测试无数据竞争）。
- `gofmt -l .` → 无输出。
- `go run ./cmd/demo`（经 `go test -v ./cmd/demo` 实测执行同一 `main()`）六个场景输出符合决策表：
  1. 安全 + 公共信任叶证书整证 SHA-256 匹配 → `usable / matched`，选中 record#0、chain#0、cert#0；
  2. 安全 + 自带锚 SPKI 原始字节匹配且锚下核实 `mx.example.com` → `usable / matched`，选中 cert#1（锚）；
  3. 已证实无记录 → `ordinary / authenticated-no-records`；
  4. DNS 不确定（即使携带可匹配记录）→ `defer / dns-indeterminate`；
  5. DNS 明确无效 → `defer / dns-invalid`；
  6. 安全但两条认证记录对所给链全部不匹配 → `defer / authenticated-records-no-match`，
     每条记录评估为 `no-match`、`Selected` 为空，与场景 3 的 `ordinary` 明确区分。

测试覆盖的题面要求点：

- **正常场景**：四种 目标×编码×匹配 组合（叶/锚 × 整证/SPKI × 原始/SHA-256）共 6 个矩阵用例；
  公共链 `PublicTrusted=true` 全链路（叶/中间 CA/根锚）命中；自带锚成功路径。
- **DNS 四状态边界**：安全、已证实无记录、不确定、明确无效，外加安全空 RRset 与未知状态的保守处理；
  不确定/无效状态下即使记录“看起来能匹配”也不得进入匹配。
- **关键不变量**：认证记录全部不匹配时为 `defer + authenticated-records-no-match`，
  且与认证无记录的 `ordinary` 形成断言对照。
- **用法资格边界**：公共用法遇到 `PublicTrusted=false` 的同材料链 → `ineligible`；
  自带锚缺少锚验证结果、`AnchorChecks` 引用链外另一锚（指纹不同）、锚下名字不覆盖
  三种失败均有独立子测试；通配符/大小写/尾点/多标签边界。
- **交错与顺序**：同一记录在“未通过公共验证的链 + 完整公共验证链”上都字节匹配时选中后者；
  多记录（坏/自带锚/公共）× 多链的排列中按记录优先、链次优先选出正确对并保留索引；
  同一记录匹配两条合格链时选第一条；畸形记录与有效记录混排时畸形被诊断、有效记录仍获胜。
- **编码边界**：选择器与发布编码不一致（SPKI 字节配整证选择器、DER 摘要配 SPKI 选择器）不匹配；
  摘要翻转 1 字节不匹配；SHA-256 值长度不是 32 字节、未知枚举、nil 证书返回错误。
- **输入鲁棒性**：安全+有记录但无链、零值 `DecideInput`、空名字、32 路并发只读调用。
- **保留性**：`Selected` 的记录值与输入 `reflect.DeepEqual`/字节一致，链中匹配证书指针与
  输入相同，`RecordIndex/ChainIndex` 可回查调用方切片。

## 合成数据与安全说明

- 所有测试与 demo 的证书均由 `crypto/x509` + 临时 ECDSA P-256 密钥在进程内即时生成，
  使用 `mx.example.com`、`*.example.com`、`other.example.net` 等保留示例域名；
  不接触真实账户、设备、DNS、邮件服务器或外部系统，不产生任何网络流量。
- 本仓库只实现题面规定的**防御性判定逻辑**（记录-链匹配与资格判定），
  不包含、也不生成任何攻击、漏洞利用、入侵或绕过载荷；判定器本身不执行证书链验证，
  链的验证结论由握手端作为可信输入提供。
- `Record.Value` 的 SHA-256 形态约定为原始 32 字节；若 DNS 层提供十六进制表示，
  由适配层解码后再传入（本库不隐式猜测编码，避免歧义）。

## 已知设计取舍

- 题面只给三种结论而未显式规定“安全但认证记录全不匹配”的落点。依据“不得当作没有发布记录”
  的强制要求，该情形不能落入 `ordinary`（本库中 `ordinary` 只表示认证缺席/空集），
  也不可能是 `usable`，故归入 `defer` 并以独立 `Reason` 与完整评估明细保留，
  便于投递队列重试（例如证书/记录轮转窗口）与运维告警区分。
- `invalid`（DNSSEC 明确失败）与 `indeterminate` 同样在匹配前拦截并 `defer`，
  但使用不同 reason 以便观测；是否对 DNS 失效采用更宽松的普通策略属于投递端上层策略，
  不在本判定器的三结论之内。
