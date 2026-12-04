# shufflecred — 洗牌凭证验收库（Go 1.20.2）

匿名复核场景下，一批密封件经过两次换序与重随机化后，需要证实“内容没有被调换”，
同时公开记录里不能留下收发件对应名单。本库实现题面规定的**洗牌凭证验收**协议：

```
输入清单 C0  ──(排列 πL + 同次幂重随机 tL)──▶  中间清单 C1（先登记摘要）
中间清单 C1  ──(排列 πR + 同次幂重随机 tR)──▶  输出清单 C2
```

- 群参数（小素数 `P`、生成元 `G`、公钥 `Y = G^X mod P`）由调用方输入，库负责校验；
- 合成二元密文为 ElGamal 形式 `(A, B) = (G^r mod P, M·Y^r mod P)`；
- 重随机化严格按题面：两项分别乘**同一个**指数幂 `G^t`、`Y^t` 后取模；
- 每轮先登记中间密文清单的 SHA-256 摘要（承诺），再接收 **Ed25519 认证挑战**；
  挑战只指定一侧：`input_to_middle`（输入→中间）或 `middle_to_output`（中间→输出）；
- 开封见证是按位置定义的排列 `Perm[j] = i`（输出位置 `j` 来自输入位置 `i`）加每个
  输出位置的重随机指数；排列必须是索引双射，**同值密文也逐位置核算**；
- 同一轮（同一中间承诺 + 同一认证挑战）的跨重试只能揭示被挑战的同一侧；
  同一中间承诺可被不同轮的不同认证挑战分别审计两侧；
- 批次内容（中间清单）被替换后，原承诺摘要改变，原挑战在绑定校验/代际失效下被拒绝；
- 只有所有必需侧（默认两侧）都收到有效见证，`Confirm` 才确认全批并签发公开回执；
- 公开回执与逐轮结论**类型上就不含排列与随机量**，只含清单摘要、轮次结论码与
  见证摘要（开封内容的 SHA-256 承诺），回执自身带可复验的 `receipt_digest`。

本库只实现题面规定的防御性验收判断与本地合成数据验证；纯 Go 标准库，无第三方依赖、
不联网、不读取任何凭据。

## 运行方法

环境：Go 1.20.2（`go version` 实测 `go1.20.2 darwin/arm64`）。模块名 `shufflecred`，
仅使用标准库，离线即可测试。

```bash
# 运行全部测试（含 Example，go test 会附带运行默认 vet 检查）
go test -count=1 ./...

# 查看每个测试与表驱动子测试
go test -v -count=1 ./...

# 竞态检测（Acceptor 带互斥锁，支持并发轮次）
go test -race -count=1 ./...

# 格式检查（无输出即全部合规）
gofmt -l .

# 推荐的独立 vet（本沙箱权限策略拦截了 go vet，故未取得其独立输出；
# go test 内置 vet 子集已随测试通过）
go vet ./...
```

最近一次实测结果（本工作区实际执行）：

- `go test -count=1 ./...` → `ok shufflecred 0.283s`，18 个测试函数 + 1 个 Example
  全部 PASS，另有 16 个表驱动子测试；
- `go test -race -count=1 ./...` → `ok shufflecred 0.465s`；
- `gofmt -l .` → 无输出。

## 快速开始

完整可运行示例见 `example_test.go`（`go test -run ExampleAcceptor_flow -v`）。
最小流程：

```go
params := sc.GroupParams{P: big.NewInt(101), G: big.NewInt(2), Y: big.NewInt(27)} // 输入给定
// input/middle/output []sc.Ciphertext 由合成洗牌产生（见 helpers_test.go 的 buildChain）

priv, pub, _ := ed25519.GenerateKey(rand.Reader) // 挑战者密钥；验收方只配置公钥
acc, err := sc.NewAcceptor(sc.Config{
    BatchID: "batch-001", Params: params,
    Input: input, Middle: middle, Output: output,
    ChallengerKey: pub, // 挑战必须由对应私钥签名
})

// 每一轮：先登记中间摘要 -> 收认证挑战 -> 交开封
reg, _ := acc.RegisterRound()
ch := &sc.Challenge{BatchID: "batch-001", RoundID: reg.RoundID,
    Commitment: reg.Commitment, Side: sc.SideInputMiddle, Nonce: nonce}
_ = sc.SignChallenge(priv, ch)
_, _ = acc.AcceptChallenge(ch)
concl, _ := acc.SubmitOpening(reg.RoundID, sc.Opening{
    Side: sc.SideInputMiddle, Perm: permL, Rands: randL,
})
// concl.Accepted == true；concl.Code == "ok"

// 第二轮换 SideMiddleOutput 再走一遍；然后：
receipt, err := acc.Confirm() // 两侧见证齐全才成功
_ = receipt.Verify()          // 复验回执摘要与覆盖一致性
raw, _ := receipt.JSON()      // 可公开的回执 JSON（无排列/随机量）
```

协议状态机的关键语义：密码学核验失败**不是** Go error，而是返回
`RoundConclusion{Accepted:false, Code:...}`；协议级违规（签名错、承诺不符、
跨侧重试、轮次过期、未齐侧 Confirm 等）返回带 `Err*` 哨兵的 error，可用
`errors.Is` 判定。

## 公开 API

### 群参数与密文（`params.go` / `cipher.go`）

| API | 说明 |
| --- | --- |
| `type GroupParams struct{ P, G, Y *big.Int }` | 输入给定的小素数群：模数、生成元、公钥 |
| `(p GroupParams) Validate() error` | 校验 `P` 为素数（`ProbablyPrime`）、`G` 是模 `P` 本原根（对 `P-1` 的不同素因子逐个验证 `G^((P-1)/q)≠1`）、`Y` 为合法非零剩余 |
| `(p GroupParams) Order() *big.Int` | 返回群阶 `P-1` |
| `(p GroupParams) ParamsDigest() string` | 群参数的稳定 SHA-256 摘要 |
| `type Ciphertext struct{ A, B *big.Int }` | 二元密文 `(G^r, M·Y^r mod P)` |
| `EncryptCiphertext(p, message, r)` | 合成加密 |
| `ReRandomize(p, c, t)` | 题面重随机化：`(A·G^t mod P, B·Y^t mod P)`，两项同幂 |
| `DecryptCiphertext(p, x, c)` | 用私钥 `X` 解出明文；**仅测试/合成验证使用**，验收库主流程不需要私钥 |
| `GenerateKeypair(p, rng)` | 合成 `(X, Y=G^X mod P)` |
| `BuildShuffle(p, src, perm, rands)` | 按位置排列与逐位指数构造一条腿的目标清单（先校验双射/长度） |
| `IsBijection(perm []int, n int) bool` | 纯索引双射判定，不比较密文值 |
| `RandomPermutation(n, rng)` / `RandomExponents(n, modulus, rng)` | 合成辅助 |
| `DigestCiphertexts(list) [32]byte` / `DigestCiphertextsHex(list) string` | 长度分帧、位置保持的规范摘要；`nil` 与空切片等价 |

### 挑战与认证（`challenge.go`）

| API | 说明 |
| --- | --- |
| `type Side uint8`，`SideInputMiddle=1`、`SideMiddleOutput=2` | 两条被审计的腿；`Side.Code()` 输出 `input_to_middle` / `middle_to_output`，并支持 JSON 编解码 |
| `type Challenge struct{ BatchID, RoundID, Commitment string; Side Side; Nonce []byte; Signature []byte }` | 已认证挑战；签名覆盖规范编码的全部绑定字段（不含签名自身） |
| `SignChallenge(priv ed25519.PrivateKey, ch *Challenge) error` | Ed25519 签名（nonce 至少 16 字节、side 合法） |
| `VerifyChallengeSignature(pub ed25519.PublicKey, ch *Challenge) bool` | 验签 |
| `ErrBadChallengeSignature` | 认证失败哨兵 |

### 开封核验（`opening.go`）

| API | 说明 |
| --- | --- |
| `type Opening struct{ Side Side; Perm []int; Rands []*big.Int }` | 开封见证；`Perm[j]` 为输出位 `j` 的来源位，`Rands[j]` 为该位同幂指数 |
| `CheckLeg(p, src, dst, op) LegReport` | 无状态核心验收：长度→密文合法性→索引双射→逐位置两条模方程；返回 `Valid/Bijection/PositionsChecked/Failures` |
| `type PositionFailure struct{ Position int; Code, Detail string }` | 位置级失败（`Position=-1` 表示清单级） |
| 失败码常量 | `CodePermLength`、`CodePermOutOfRange`、`CodePermDuplicate`、`CodeNotBijection`、`CodeRandInvalid`、`CodeComponentAMismatch`、`CodeComponentBMismatch` 等 |
| `(o Opening) CanonicalBytes()` / `WitnessDigest()` | 见证的规范编码与 SHA-256 承诺（回执只记录 digest） |

### 验收状态机（`acceptor.go`）

| API | 说明 |
| --- | --- |
| `type Config struct{ BatchID string; Params GroupParams; Input, Middle, Output []Ciphertext; ChallengerKey ed25519.PublicKey; RequiredSides []Side }` | 批次配置；`RequiredSides` 为空时默认两侧全要 |
| `NewAcceptor(cfg) (*Acceptor, error)` | 校验配置/参数/三清单等长/密文合法/挑战公钥长度/必需侧去重，并复制清单 |
| `(*Acceptor) RegisterRound() (Registration, error)` | 每轮第一步：登记当前中间清单摘要，返回 `RoundID/Seq/Commitment` |
| `(*Acceptor) AcceptChallenge(ch) (RoundInfo, error)` | 校验批次、轮次、代际、状态、Ed25519 签名、承诺一致、nonce 不重放；通过后把该轮**钉死在挑战指定侧** |
| `(*Acceptor) SubmitOpening(roundID, op) (RoundConclusion, error)` | 校验侧一致（含重试）后执行 `CheckLeg`；失败返回 `Accepted=false` 结论，协议违规返回哨兵 error；每次提交都入逐轮结论日志 |
| `(*Acceptor) RetryRound(roundID) (RoundInfo, error)` | 失败轮重新武装，仍绑定同一挑战/同一侧 |
| `(*Acceptor) ReplaceMiddle(middle) (string, error)` | 批次内容替换：换代际、所有旧轮置 `stale`、清空覆盖与回执，返回新承诺 |
| `(*Acceptor) Reports() []RoundConclusion` | 全部尝试的逐轮结论（无排列/随机量） |
| `(*Acceptor) Status() BatchStatus` | 轮数、代际、已见证侧、缺失侧、是否可确认 |
| `(*Acceptor) Confirm() (*PublicReceipt, error)` | 所有必需侧均有当前代际的有效见证才签发回执，否则包装 `ErrIncomplete` |
| `(*Acceptor) Receipt() *PublicReceipt` | 最近签发的回执 |

协议哨兵错误：`ErrInvalidConfig`、`ErrInvalidChallenge`、`ErrInvalidOpening`、
`ErrBatchMismatch`、`ErrRoundNotFound`、`ErrChallengeAlreadyAccepted`、
`ErrChallengeReplay`、`ErrBadChallengeSignature`、`ErrCommitmentMismatch`、
`ErrChallengeNotAccepted`、`ErrSideMismatch`、`ErrRoundCompleted`、
`ErrRoundStale`、`ErrIncomplete`。

### 公开回执（`receipt.go`）

`PublicReceipt` 字段只有：schema、`batch_id`、公开群参数（含参数摘要）、`n`、
三个清单摘要（`input_digest/middle_digest/output_digest`）、`required_sides`、
`sides[]`（每侧是否验证、对应轮次、`witness_digest`）、`rounds[]`（轮次号、序号、
侧码、尝试次数、是否接受、结论码、见证摘要）、`confirmed`、`receipt_digest`。

| API | 说明 |
| --- | --- |
| `(r *PublicReceipt) Digest() string` | 除 `receipt_digest` 外全部字段的规范 JSON SHA-256 |
| `(r *PublicReceipt) Verify() error` | 复验回执摘要并检查“确认⇒所有必需侧有见证”等内部不变量 |
| `(r *PublicReceipt) JSON() ([]byte, error)` | 缩进 JSON 公开回执 |
| `ParseReceiptJSON(b) (*PublicReceipt, error)` | 解析并自动 `Verify` |
| `ErrReceiptInvalid` | 回执被篡改/结构不一致 |

## 题面条款 → 实现与测试对照

| 题面要求 | 实现位置 | 实测测试 |
| --- | --- | --- |
| 输入给定小素数群、生成元、公钥并验算合成二元密文 | `GroupParams.Validate`、`EncryptCiphertext`、`CheckLeg` | `TestFixedGroupsAndKeyRelations`、`TestParamsValidationRejectsBadInputs` |
| 重随机化两项分别乘 G、Y 的同次幂后取模 | `ReRandomize` / `CheckLeg` 同指数 `t` | `TestTwoLegChainPreservesPlaintext`（含公式逐项断言与解密保持明文） |
| 每轮先登记中间清单摘要，再收已认证挑战 | `RegisterRound`→`AcceptChallenge`；签名 `SignChallenge/VerifyChallengeSignature` | `TestHonestTwoLegFlowConfirmsAndIssuesReceipt`、`TestChallengeAuthentication`、`TestChallengeBindingAndReplay` |
| 挑战只核对输入→中间或中间→输出一侧 | `Side` 二值枚举；`SubmitOpening` 按侧选清单且 `op.Side` 必须等于挑战侧 | 全流程测试、`TestRetryPinsSameSide` |
| 开封排列必须为双射 | `IsBijection` + `CheckLeg` 索引检查（越界/重复/长度） | `TestBijectionRequirement`（8 个坏排列子测试） |
| 同值密文也按位置核算 | 双射与方程均按索引逐位进行，不做值去重 | `TestEqualValuedCiphertextsPositionAccounting` |
| 收齐所有指定侧见证才确认全批 | `Confirm` + `RequiredSides`（默认两侧）+ `Status.MissingSides` | `TestConfirmCoverageRules`、`TestHonest...` |
| 同一中间承诺跨重试只能揭示同侧 | 轮次钉侧；重试/再提交校验 `ErrSideMismatch`；`RetryRound` 不换挑战 | `TestRetryPinsSameSide` |
| 同一中间承诺跨轮可分别揭示两侧 | 每轮独立登记（同清单→同摘要、不同 RoundID/nonce/签名） | `TestSameCommitmentAcrossRoundsAllowsBothSides` |
| 批次内容替换须使原挑战失效 | 承诺绑定 + `ReplaceMiddle` 代际 stale；跨验收方重放得 `ErrCommitmentMismatch` | `TestContentReplacementInvalidatesOriginalChallenge` |
| 返回逐轮结论与可公开摘要 | `RoundConclusion`/`Reports`、`PublicReceipt`+`receipt_digest` | `TestHonest...`、`TestSentinelErrorsAreUsableWithErrorsIs` |
| 公开回执不能含位置排列或随机量 | 回执/结论结构体无 `Perm/Rands` 字段，仅存见证哈希；JSON 叶子扫描断言标记指数不出现 | `TestPublicReceiptAndReportsContainNoSecrets`、`ExampleAcceptor_flow` |
| 边界与交错 | n=0 空批、n=1 单项；两轮挑战先收齐再乱序完成；12  goroutine 并发轮次 | `TestEmptyAndSingleItemBatches`、`TestInterleavedRounds`、`TestConcurrentRounds`（`-race` 通过） |

## 验证范围与安全边界

已用**本地合成数据**验证：两组固定小群（`P=101,G=2,Y=27,x=7` 与
`P=23,G=5,Y=10,x=3`，均实测通过本原根校验）、固定种子 `math/rand` 生成的
密文/排列/指数、本地 `crypto/ed25519` 生成的挑战者密钥；覆盖正常双轮全流程、
错误签名/篡改/重放、8 类非法排列、同值密文位置核算、重试换侧拒绝、内容替换
失效、缺侧拒绝确认、空/单元素边界、消息级交错与并发交错。

本库是题面所定义协议的**验收库**，不是完整的零知识洗牌证明：按题面设计，开封
会向验收方揭示排列与随机量，从而验收方在内存中可算出两跳的位置对应；隐私目标
通过“公开回执/逐轮记录不落排列与随机量、不持久化收发对应名单”来满足。
小素数群与小指数仅用于合成验证，不具备生产安全强度；`DecryptCiphertext` 仅用于
测试中证明内容保持，验收路径不使用私钥。库本身不包含任何网络/持久化代码，
也未实现或运行任何攻击、利用或规避载荷。

## 文件清单

- `go.mod` — 模块 `shufflecred`，`go 1.20`，无外部依赖；
- `params.go` — 群参数校验、规范编码与清单摘要；
- `cipher.go` — 二元密文、重随机化、合成加密/解密/洗牌构造与随机辅助；
- `challenge.go` — 侧枚举、认证挑战与 Ed25519 签名；
- `opening.go` — 双射与逐位置方程核验、见证摘要；
- `acceptor.go` — 轮次/挑战/重试/代际/覆盖/确认状态机；
- `receipt.go` — 脱敏公开回执及其摘要复验；
- `helpers_test.go` / `shufflecred_test.go` / `protocol_edge_test.go` /
  `example_test.go` — 合成数据与全部断言。
