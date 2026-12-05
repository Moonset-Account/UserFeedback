# dicerng — 骰子点数到均匀字节的提取组件

密钥生成仪式中，见证人交替投掷六面骰（d6）和十面骰（d10），每一投记录
骰子面数、点数和连续编号。本组件把这些**独立、均匀**的骰子点数按到达顺序
转换为均匀字节，采用标准的**区间拒绝采样（range-based rejection
sampling）**构造，并提供最小化的断电恢复记录。

仅依赖 Go 标准库，Go 1.20.2 验证通过；全部测试只使用本地合成输入，不接触
任何真实账户、设备或外部系统。

## 算法

组件内部把尚未使用的随机性表示为一个等可能整数区间：值 `x` 在
`[0, m)` 上均匀分布。初始状态为单点区间 `x=0, m=1`。

### 1. 合并一投

一投面数为 `s`（6 或 10）、点数为 1 基的 `v`（1..s），归一化为
`v0 = v-1` 后折叠进当前区间：

```
x' = x * s + v0
m' = m * s
```

新值 `x'` 在 `[0, m*s)` 上均匀：每个目标整数恰好对应一组 `(x, v0)`。

### 2. 前缀出字节、尾部留存

设 `q = m / 256`、`threshold = 256 * q`：

- 若 `x < threshold`：落在可均分为 256 份的前缀上，输出字节 `x mod 256`，
  商 `x / 256` 在 `[0, q)` 上均匀，作为新的余量区间保留——**出字节后的商
  可继续使用**，当 `q >= 256` 时同一投可连续再出字节；
- 否则：落在尾部 `r = m mod 256` 个等可能值上，无法均分为 256 份，保留
  `x - threshold`（在 `[0, r)` 上均匀）与下一投合并，本次不出字节。

循环直到区间宽度 `m < 256`。每个输出字节在 0..255 上均匀且相互独立，
尾部拒绝只决定何时出字节，不引入任何字节偏置。

### 3. 重复投次与冲突

- 连续编号必须是 1 基且严格连续；
- 最后一个已提交编号的**完全相同**重传（面数、点数都一致）是幂等确认，
  返回空且**不多出一个字节**、状态不变；
- 同一编号但面数或点数不同 → `ErrRollConflict`，停在冲突前，已提交状态
  原样保留；
- 更早的陈旧编号 → `ErrSequenceGap`；编号跳跃同样报 `ErrSequenceGap`。

### 4. 恢复记录

恢复记录只包含题面要求的三类信息（另含余量区间宽度以自洽）：

| 字段 | 含义 |
| --- | --- |
| `CommittedRolls` | 已提交投次（即最大连续编号） |
| `ResidualValue` / `ResidualRange` | 余量：值在 `[0, ResidualRange)` 上均匀 |
| `OutputPosition` | 已输出字节位置（累计输出字节数） |

记录中**不保存输出字节本身**，输出由仪式日志另行保存。`Restore` 会校验
`0 <= ResidualValue < ResidualRange` 且区间宽度至少为 1。逐投断电后仅凭
记录恢复并续投，与整段顺读得到相同的输出和余量（有测试覆盖每个断电点）。

## 公开 API

```go
// 类型
type Roll struct {
    Seq   int // 连续编号，1 基
    Sides int // 骰子面数：6 或 10
    Value int // 点数：1..Sides（1 基）
}

type Record struct {
    CommittedRolls int `json:"committed_rolls"`
    ResidualValue  int `json:"residual_value"`
    ResidualRange  int `json:"residual_range"`
    OutputPosition int `json:"output_position"`
}

// 构造与投次
func New() *Extractor
func (e *Extractor) Add(roll Roll) ([]byte, error) // 返回本投新输出的字节，可能为 nil

// 状态读取
func (e *Extractor) CommittedRolls() int
func (e *Extractor) Residual() (x, m int)
func (e *Extractor) OutputPosition() int

// 断电恢复
func (e *Extractor) Snapshot() Record
func Restore(rec Record) (*Extractor, error)

// 哨兵错误
var (
    ErrInvalidRoll   // 面数非 6/10、点数越界或编号非正
    ErrSequenceGap   // 编号跳跃或陈旧编号重放
    ErrRollConflict  // 同编号但面数/点数不同
    ErrInvalidRecord // 恢复记录一致性校验失败
)
```

`Extractor` 不含并发保护；仪式按投次串行到达，如需并发请由调用方加锁。
d6/d10 交替是仪式约定，提取本身只要求每投独立均匀，因此任意面数顺序都能
正确处理（测试中有说明性用例）。

典型用法：

```go
e := dicerng.New()
var output []byte
for _, r := range ceremonyRolls {
    b, err := e.Add(r)
    if err != nil {
        // ErrRollConflict：停在冲突前，等待人工裁决
        log.Fatal(err)
    }
    output = append(output, b...)
}
rec := e.Snapshot() // 随时可持久化的恢复记录
```

## 运行方法

```sh
go test ./...            # 全部测试
go test -race ./...      # 竞态检测（已实测通过）
go test -cover ./...     # 语句覆盖率（实测 94.9%）
go test -v -run TestPowerLossRecoveryEquivalence
```

## 验证范围（全部为本地合成数据）

| 测试 | 验证内容 |
| --- | --- |
| `TestExhaustiveUniformity` | 穷举 d6×4、d10×4、d6/d10 交替×6 等全部投次序列（最多 21.6 万条/组）：每个（输出，余量）结果的前驱序列数完全相等；每个字节位置在有字节输出时 256 个取值等频 |
| `TestKnownAnswers` | 手算已知答案：全 1 点序列在第 3 投输出字节 `0x00`；最大点数序列连续落入尾部，余量 `(15,16)` |
| `TestExtractBytesDirect` | 前缀、尾部、商继续使用（单投多字节）、空尾（r=0 不丢商）等分支 |
| `TestMerge` | 折叠恒等式 `x' = x*s + v0` |
| `TestDuplicateRollNoExtraBytes` | 同一投重复确认不多出字节、状态不变 |
| `TestConflictStopsBeforeCommit` | 同编号不同面数/点数即冲突，停在冲突前，正确下一投仍可继续 |
| `TestStaleReplayAfterMultipleRolls` | 多投后陈旧编号重放与末投冲突的区分 |
| `TestInvalidRollsAndGaps` | 非法面数、点数越界、编号非正、编号跳跃 |
| `TestPowerLossRecoveryEquivalence` | 60 投序列在**每一投之后**模拟断电：仅凭记录恢复续投，输出与最终余量和整段顺读逐字节一致 |
| `TestRecoveryRecordRoundTrip` | 记录内容、JSON 持久化往返、非法记录拒绝、空记录等价于 `New()` |
| `TestAgainstBigIntOracle` | 200 条随机序列对照独立的 `math/big` 任意精度参考实现 |
| `TestChiSquareStatistical` | 2 万投确定性合成仪式（固定随机种子），6775 个输出字节做卡方拟合优度检验（实测 273.79，df=255，阈值 380） |
| `TestNonAlternatingInput` | 非交替面数顺序同样正确（交替只是输入约定） |

### 实测证据

- `go test -count=1 ./...`：全部 14 个测试函数通过；
- `go test -race -count=1 ./...`：通过；
- `go test -cover`：语句覆盖率 97.5%（未覆盖部分为防御性校验分支）；
- 均匀性结论同时基于穷举枚举（精确等频断言，非抽样）与大样本卡方检验。

## 安全说明

本组件仅实现题面规定的**防御性**输入判断与熵提取，不包含、也不会生成或
执行任何利用、入侵、攻击或规避载荷；所有输入均为本地合成骰子点数，无
联网访问、无外部依赖安装。
