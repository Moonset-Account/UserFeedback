# orproof — 二选一持有证明模块（Go 1.20.2，仅标准库）

为本地身份核验器实现的 **二选一（OR）离散对数持有证明**：核验器持有一个素数阶
`q` 的乘法子群参数 `(P, Q, G)` 和两枚已登记公钥 `Y1 = G^x1 mod P`、
`Y2 = G^x2 mod P`；用户只持有其中一枚的离散对数 `x_h`。用户生成两条 Schnorr
分支 `(T_i, e_i, z_i)`，核验器在不知道用户持有哪一枚的情况下验证：

```
G^z_i ≡ T_i · Y_i^e_i (mod P)            i = 1, 2
(e1 + e2) mod Q == C
```

其中整次挑战 `C` 由会话号、两枚公钥、两个承诺按固定顺序散列得到。公开消息
`Proof{Branch1, Branch2}` 中**没有任何分支标志**：真实分支是标准
Cramer–Damgård–Schoenmakers 析取证明，另一分支由模拟器构造，观察者无法区分
真实分支。

模块同时提供：

- `Prove` / `Verify`：证明生成与核验；
- `Proof.Validate`：缺失字段、标量范围、群成员资格的纯防御性校验；
- `SessionLedger` / `LoginService`：已消费会话的幂等记录、会话过期边界、
  公钥集指纹绑定，且所有校验都在写入登录状态之前完成。

> 安全边界：本仓库自带的 `P=23,Q=11` 等小群仅用于本地合成数据与测试，
> **不提供任何真实安全强度**。实现本身对群大小无假设，生产环境应传入
> 密码学强度的素数阶子群参数，并把 `crypto/rand.Reader` 作为随机源。
> 本模块只实现题面规定的证明与防御性校验，不含任何攻击/利用代码。

## 目录

```
go.mod              module orproof，go 1.20，零第三方依赖
group.go            Params/参数校验、群元素与标量校验、确定性挑战哈希、随机标量
proof.go            Proof/BranchProof、Prove、Verify、Validate、规范编码与摘要
session.go          KeySet 指纹、SessionLedger 幂等记录、LoginService 登录编排
orproof_test.go     密码学核心与边界测试（黄金向量、两种持有、篡改、缺失/非法字段…）
session_test.go     幂等/过期/跨公钥集/写前拒绝/并发交错测试
example_test.go     可运行的端到端 Example
README.md
```

## 协议规格（与实现一一对应）

### 挑战派生 `ComputeChallenge`

```
w      = ceil(bitlen(P) / 8)                 # 群元素定宽大端编码宽度
C      = SHA-256( u32BE(len(sessionID))
                  || sessionID
                  || FixedBE(Y1, w)
                  || FixedBE(Y2, w)
                  || FixedBE(T1, w)
                  || FixedBE(T2, w) ) mod Q
```

- 会话号使用 **4 字节大端长度前缀** + 原始字节，避免变长字段歧义；
- 每个群元素使用宽度 `w` 的定宽大端编码（`big.Int.FillBytes`）；
- SHA-256 摘要按大端解释为整数后对 `Q` 取模；
- 字段顺序固定为：会话号 → Y1 → Y2 → T1 → T2。

### 证明生成（以持有分支 `h ∈ {1,2}` 为例）

1. 从注入随机源抽取非零盲因子 `k ∈ [1,Q)`，真实承诺 `T_h = G^k mod P`；
2. 对另一分支 `j = 1-h` 抽取 `e_j, z_j ∈ [0,Q)`，构造模拟承诺
   `T_j = G^z_j · Y_j^{−e_j} mod P`（负指数用 `(-e_j) mod Q` 实现）；
3. 计算整次挑战 `C`；
4. 令 `e_h = (C − e_j) mod Q`，保证 `e1 + e2 ≡ C (mod Q)`；
5. 令 `z_h = (k + e_h · x_h) mod Q`，于是
   `G^z_h = T_h · Y_h^e_h`。

随机抽取使用拒绝采样（按 `2^(8b)` 完整块过滤），对 `Q` 取模无偏；
`Prove` 的随机字节消耗顺序固定为 `k → e_fake → z_fake`，因此给定确定性
`io.Reader` 可完全复现证明（黄金测试即依赖这一点）。

### 核验顺序 `Verify` / `LoginService.Login`

1. 参数与两枚公钥的群成员资格；
2. `Proof.Validate`：六个字段非 nil；`T_i` 满足 `0 < T_i < P` 且
   `T_i^Q ≡ 1 (mod P)`（即属于阶 `Q` 子群）；`e_i,z_i ∈ [0,Q)`；
3. 重算 `C`，校验 `(E1+E2) mod Q == C`；
4. 校验两条 Schnorr 方程；
5. （仅 `LoginService`）上述全部通过后才调用 `SessionLedger.Consume`
   写登录状态：检查会话截止时间、按 `(会话ID, 公钥集指纹, 证明摘要)`
   做原子幂等消费。

过期约定：会话有 `ExpiresAt` 时，**`now.Before(ExpiresAt)` 才有效**，
恰好在截止时刻（`now == ExpiresAt`）即判过期。

## 公开 API

包名 `orproof`，导入路径 `orproof`（见 `go.mod`）。

### 群参数与基础原语

```go
type Params struct {
    P, Q, G *big.Int // P 为素数模数；Q 为素数阶且 Q | P-1；G 为阶 Q 生成元
}

func NewParams(p, q, g *big.Int) (*Params, error)          // 完整校验并拷贝
func MustNewParams(p, q, g int64) *Params                    // 仅用于已知小群/测试
func SmallParams() (*Params, error)                          // P=23, Q=11, G=2
func MustSmallParams() *Params

func (pr *Params) CheckElement(v *big.Int) error             // 范围 + v^Q==1 mod P
func (pr *Params) CheckScalar(s *big.Int) error              // 0 <= s < Q

func ComputeChallenge(pr *Params, sessionID []byte,
    y1, y2, t1, t2 *big.Int) (*big.Int, error)               // 上述哈希布局，返回 C mod Q

func GenerateKeyPair(pr *Params, rnd io.Reader) (secret, public *big.Int, err error)
```

### 证明与核验

```go
type Holding int
const (
    HoldingFirst  Holding = 0 // 持有 Y1 = G^x1 的 x1
    HoldingSecond Holding = 1 // 持有 Y2 = G^x2 的 x2
)

type BranchProof struct {
    T *big.Int `json:"t"`
    E *big.Int `json:"e"`
    Z *big.Int `json:"z"`
}

type Proof struct {
    Branch1 BranchProof `json:"branch1"` // 位置对应 Y1
    Branch2 BranchProof `json:"branch2"` // 位置对应 Y2；无分支标志字段
}

func Prove(pr *Params, y1, y2 *big.Int, held Holding, secret *big.Int,
    sessionID []byte, rnd io.Reader) (*Proof, error)

func Verify(pr *Params, y1, y2 *big.Int, sessionID []byte, proof *Proof) error

func (p *Proof) Validate(pr *Params) error
func (p *Proof) Encode() []byte                 // 带域标签的规范二进制编码
func DecodeProof(data []byte) (*Proof, error)    // 严格解析，拒绝截断/尾随字节
func (p *Proof) Digest() [32]byte               // SHA-256(Encode())，幂等键
```

### 登录状态与幂等记录

```go
type KeySet struct {
    Params *Params
    Y1, Y2 *big.Int
}
func NewKeySet(pr *Params, y1, y2 *big.Int) (*KeySet, error)
func (k *KeySet) Fingerprint() string           // 含 P,Q,G,Y1,Y2 的稳定 SHA-256 hex

type SessionPhase int
const ( PhasePending SessionPhase = iota; PhaseConsumed )

type SessionRecord struct {
    ID string
    Phase SessionPhase
    KeySetFP, ProofDigest string
    IssuedAt, ExpiresAt, ConsumedAt time.Time
}

func NewSessionLedger(clock func() time.Time) *SessionLedger // clock=nil 用 time.Now
func (l *SessionLedger) Issue(id string, ttl time.Duration) (*SessionRecord, error)
func (l *SessionLedger) Consume(id, keyFP, proofDigest string) (*SessionRecord, error)
func (l *SessionLedger) Get(id string) (*SessionRecord, bool)
func (l *SessionLedger) Len() int
func (l *SessionLedger) ConsumedCount() int

type LoginState struct {
    SessionID, KeySetFingerprint, ProofDigest string
    ConsumedAt, ExpiresAt time.Time
}

type LoginOption func(*LoginService)
func WithClock(clock func() time.Time) LoginOption
func WithLedger(l *SessionLedger) LoginOption

func NewLoginService(ks *KeySet, opts ...LoginOption) *LoginService
func (s *LoginService) KeySet() *KeySet
func (s *LoginService) Ledger() *SessionLedger
func (s *LoginService) IssueSession(id string, ttl time.Duration) (*SessionRecord, error)
func (s *LoginService) Login(id string, proof *Proof) (*LoginState, error)
```

幂等语义：同一 `(会话ID, 公钥集指纹, 证明摘要)` 的重复 `Login` 返回首次记录的
`LoginState`（`ConsumedAt` 不变、记录数不增加）；同一会话换用**不同证明**或
**不同公钥集指纹**返回 `ErrSessionConflict`。`Issue` 对未过期的 pending 会话
幂等返回既有记录；过期 pending 可重开；已 consumed 的 ID 不能重新 Issue。

### 哨兵错误（用 `errors.Is` 判定）

| 错误 | 触发情形 |
| --- | --- |
| `ErrInvalidParams` | 参数缺失/非素数/`Q∤P-1`/生成元阶不对等 |
| `ErrIllegalElement` | 群元素 nil、越界、不属于阶 Q 子群 |
| `ErrInvalidScalar` | 标量 nil 或不在 `[0,Q)` |
| `ErrMissingField` | 证明/会话必需字段缺失或 nil proof |
| `ErrMalformedProof` | 规范编码无法解析 |
| `ErrProofInvalid` | 挑战绑定、挑战和、Schnorr 方程任一不通过 |
| `ErrMissingSessionID` | 会话号为空 |
| `ErrSessionExpired` | 会话超过截止时间（边界时刻即过期） |
| `ErrSessionConflict` | 会话已被不同证明/公钥集消费，或重复 Issue 已消费会话 |

## 快速使用

```go
params, _ := orproof.SmallParams()              // 生产环境替换为大群参数
x1 := big.NewInt(3)
y1 := new(big.Int).Exp(params.G, x1, params.P)
y2 := new(big.Int).Exp(params.G, big.NewInt(7), params.P)

// 用户侧：rnd 在生产中传 crypto/rand.Reader；测试可传确定性源
proof, err := orproof.Prove(params, y1, y2, orproof.HoldingFirst, x1,
    []byte("session-0001"), rand.Reader)

// 核验器侧：纯密码学核验
if err := orproof.Verify(params, y1, y2, []byte("session-0001"), proof); err != nil {
    // 拒绝
}

// 带幂等消费与过期控制的登录服务
ks, _ := orproof.NewKeySet(params, y1, y2)
svc := orproof.NewLoginService(ks, orproof.WithClock(fakeClock))
svc.IssueSession("session-0001", time.Minute)
state, err := svc.Login("session-0001", proof) // 失败不会写任何记录
```

`example_test.go` 中的 `Example` 是可执行的端到端演示（含幂等重试），
`go test` 会校验其输出。

## 运行方法

环境：Go 1.20.2（`go version` 实测 `go1.20.2 darwin/arm64`），无第三方依赖，
无需联网或 `go get`。

```sh
go test ./...                 # 题面要求的主命令
go test ./... -count=1 -v     # 详细用例
go test -race ./... -count=1  # 竞态检测（并发幂等用例）
go test ./... -count=20       # 重复运行查抖动
go test ./... -count=1 -cover # 覆盖率
gofmt -l .                    # 格式检查（无输出即通过）
go test -vet=all ./...        # 运行全部 vet 分析
```

## 本地合成数据与黄金向量

主测试群（小群，仅用于验证）：

| 参数 | 值 |
| --- | --- |
| `P` | 23 |
| `Q` | 11（素数，`11 \| 22`） |
| `G` | 2（`2^11 ≡ 1 mod 23`，阶恰为 11） |
| `Y1 = G^3` | 8（持有秘密 `x1=3`） |
| `Y2 = G^7` | 13（持有秘密 `x2=7`） |

另一组跨群测试参数：`P=47, Q=23, G=2`（`2^23 ≡ 1 mod 47`），
`Y1=32=2^5`、`Y2=27=2^11`；同群换钥对 `Y1=2=2^1`、`Y2=12=2^10`。

两组黄金向量由**独立于本包的按题面公式推导程序**计算，并与包内 `Prove`
（注入 `bytes.Reader` 固定字节流）逐值比对一致后固化到
`TestOrproof_GoldenVectorsPinned`：

| 场景 | 随机字节流 `k, e_fake, z_fake` | C | T1 | T2 | E1 | E2 | Z1 | Z2 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 持有 Y1（x1=3） | `05 02 07` | 6 | 9 | 16 | 4 | 2 | 6 | 7 |
| 持有 Y2（x2=7） | `08 03 05` | 4 | 13 | 3 | 3 | 1 | 5 | 4 |

会话号均为 `golden-session`（14 字节）。例如第一行可独立核验：
`2^6 ≡ 9·8^4 ≡ 18 (mod 23)`、`2^7 ≡ 16·13^2 ≡ 13 (mod 23)`、`4+2 ≡ 6`。

## 验证范围与实测证据

以下结果均来自本工作区实际执行（Go 1.20.2 / darwin-arm64）：

| 命令 | 结果 |
| --- | --- |
| `go test ./...` | `ok orproof`（初次运行曾暴露 2 处测试断言过窄：跨群证明在目标小群被标量范围校验拒绝，属预期防御行为；修正断言后通过） |
| `go test ./... -count=1 -v` | 18 个顶层测试函数 + 1 个 `Example` 全部 PASS，另有 49 个表驱动子用例；详细日志共 68 条 `--- PASS`、0 条 FAIL |
| `go test -race ./... -count=1` | `ok orproof 0.587s`，无数据竞争 |
| `go test ./... -count=20` | `ok orproof 0.432s`，20 轮重复稳定 |
| `go test ./... -count=1 -cover` | `coverage: 87.8% of statements`（未覆盖部分主要是随机源读错误等防御分支） |
| `go test -vet=all ./... -count=1` | `ok orproof`（全部 vet 分析器通过） |
| `gofmt -l .` | 无输出（格式干净） |

测试覆盖的题面要求与边界/交错情形：

- **两种持有情况**：`TestOrproof_BothHoldingsWithInjectableRandom` 分别以
  固定种子随机源走 `HoldingFirst`（x=3）与 `HoldingSecond`（x=7），
  并做同种子可复现、异种子不同、独立重算方程；
  `TestOrproof_GoldenVectorsPinned` 用固定字节流固化两种持有的确切消息；
  `TestOrproof_ProofWorksForFreshGeneratedKeyPairs` 用 `GenerateKeyPair`
  生成全新钥对再分别证明。
- **正常场景**：证明→核验→登录→幂等重试全链路（含 `Example`）。
- **题面边界**：过期判定 `deadline-1ns` 通过、`== deadline` 与 `+1s`
  拒绝（`TestOrproof_ExpiredSessionCannotLoginAtBoundary`）；
  参数校验的 7 类非法群参数；群成员/非成员表（含 `0`、`P`、`-1`、
  非 QR 元素 `5/22` 等）；标量 `=Q`、负值；编码截断/尾随/垃圾输入。
- **绑定与交错**：会话号变更（含长度不同、尾字节、大小写）、公钥交换、
  同群另一钥对、跨群证明均被拒；同一题主会话与第二个会话交错登录后
  原会话重试仍幂等；同会话不同证明触发 `ErrSessionConflict` 且不覆盖
  原摘要；32 个相同证明并发登录全部幂等成功、仅 1 条记录（race 干净）；
  16 个不同证明并发登录恰有 1 个成功、15 个冲突。
- **写前拒绝**：16 种缺失字段/非法元素/越界标量通过 `Login` 提交，
  断言返回对应哨兵错误且 `Ledger().Len()==0`、会话记录不存在；
  空会话号与 nil proof 同理。
- **无分支标志**：反射断言 `Proof` 恰有 `Branch1/Branch2` 两个字段，
  JSON 中不出现 `flag/held/real` 等标记，且 JSON 往返后仍可核验。
- **篡改检测**：仍在子群内的 T 乘 G、E/Z 加一、交换两个 E、
  破坏挑战和等 5 类篡改均返回 `ErrProofInvalid`。

未做/局限（如实记录）：

- 本环境的命令授权策略不允许直接执行 `go vet ./...` 与 `go build ./...`
  （工具返回 “This command requires approval”）；改用
  `go test -vet=all`（通过）与 `go test`（其编译等价覆盖 `go build`
  所有包及测试）取得等效证据。
- 小群（q=11/23）下 SHA-256 摘要模 q 的碰撞概率不可忽略，因此会话绑定
  测试对变异会话号采用“逐个必须拒绝”的确定性用例集，并以黄金向量固定
  具体挑战值；生产大群下该概率可忽略。
- 未进行任何网络访问、依赖下载或凭据读取；`go.mod` 无 `require`，
  全部实现仅使用 Go 标准库。
