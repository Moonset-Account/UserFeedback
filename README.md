# tscompress — 64 位原始位形时序值的最省位编码

Go 1.20.2 实现的 Gorilla 风格位级时序压缩器。每个采样值被当作**不透明的
64 位原始位形**（`uint64`）处理，不施加任何浮点语义，因此 `+0.0`/`-0.0`
以及不同载荷的 NaN 都按原始位精确往返。

## 位级编码格式

位流按 MSB-first 写入字节。从一个重启点开始：

| 情形 | 码字 | 代价（位） |
| --- | --- | --- |
| 重启点 | 原始 64 位值，并清除前一异或窗口 | 64 |
| 相邻值相同 | `0` | 1 |
| 相邻值不同，复用旧窗口 | `10` + 旧窗口的全部有效位 | 2 + S |
| 相邻值不同，重开窗口 | `11` + 6 位前导零数 L + 6 位(有效位数 S−1) + S 位有效位 | 14 + S |

窗口 `(L, S)` 能容纳异或值 `x` 当且仅当 `x` 的所有置位都落在中间 S 位内
（前导零 ≥ L，尾零 ≥ 64−L−S）。复用必须写满整个窗口的 S 位；重开窗时
S 取自本次异或值本身的有效位数（1..64）。

重启点索引记录每个重启点的采样号与位偏移。读取任一采样时，从最近的前序
重启点开始，最多回放 **K = MaxReplay** 个相邻差分。每个重启点收取固定的
**F = IndexBits** 位索引费，目标是最小化

```
TotalBits = 压缩流位数 + 重启点数 × F
```

## 最优性：两层动态规划

1. **段内窗口 DP**：状态为当前异或窗口（键 `L*65+S`，另有"无窗口"态）。
   对每个异或值，枚举合法的复用（窗口能容纳时）与重开窗转移，保留各窗口
   态的最小代价。
2. **重启点选址 DP**：`dp[i]` = 前 i 个采样的最小总位数，枚举最后一个
   段的起点 s（受段长 ≤ K+1 约束），段费为 `64 + F + 段内DP结果`。

短视贪心（本次复用便宜就复用）可能留下一个大窗口，让后续差分更贵；DP
对窗口状态做全局比较，测试 `TestDPBeatsGreedyLargeWindow` 用合成数据
断言 DP 严格优于贪心，并与独立的递归暴力最优实现逐位对齐。

## 公开 API（包 `tscompress`）

```go
type Options struct {
    MaxReplay int // K：随机读最多回放的相邻差分数
    IndexBits int // F：每个重启点的固定索引费（位），0..64
}

type IndexEntry struct {
    SampleNumber int // 重启点采样号（0 基）
    BitOffset    int // 重启点在压缩流中的位偏移
}

type Archive struct{ ... }

func Encode(vals []uint64, opts Options) (*Archive, error)
func DecodeAll(a *Archive) ([]uint64, error)
func ReadAt(a *Archive, i int) (uint64, error)

// Archive 访问器
func (a *Archive) Data() []byte          // 打包后的位流
func (a *Archive) Index() []IndexEntry   // 重启点索引（按采样号有序）
func (a *Archive) Count() int            // 采样数
func (a *Archive) DataBits() int         // 压缩流位数
func (a *Archive) IndexBits() int        // 索引费总位数
func (a *Archive) TotalBits() int        // 最小化目标 = DataBits + IndexBits
func (a *Archive) MaxReplay() int
```

错误哨兵：`ErrInvalidOption`、`ErrOutOfRange`、`ErrTruncatedStream`、
`ErrCorruptStream`。

## 运行方法

```sh
go test ./...            # 全部验收测试
go test -race ./...      # 带竞争检测
go test -cover ./...     # 覆盖率（当前 93.5% 语句）
gofmt -l .               # 格式检查（无输出即通过）
```

无外部依赖，标准库外零引用，离线可复现。

## 验证范围（均基于本地合成数据的实际执行与断言）

- **原始位往返**：`+0`/`−0`（`0x000…0` 与 `0x800…0`）、规范 NaN 与带不同
  载荷的 NaN 位形、全 0/全 1 等位模式，多组 K/F 组合逐位比较。
- **随机访问**：每个采样号经 `ReadAt` 解码正确；越界（-1、n）返回
  `ErrOutOfRange`；断言每段距重启点的回放数 ≤ K。
- **边界**：空序列、单采样、全相同序列（每个差异仅 1 位）、K=0（每个采样
  都是重启点，数据恰为 n×64 位）、K 大于序列长度、F=0 与高索引费。
- **交错/最优性**：40 组随机小实例 + 手工序列与独立递归暴力实现比对总位数；
  大窗口"眼下省头部、下一段更贵"的贪心反例（DP 40 位差异 vs 贪心 42 位）；
  索引费升高时重启点数单调不增。
- **精确位布局**：重开窗黄金字节序列（`… FF 02`）与复用标记 `10` 的位偏移
  逐位核对。
- **压力**：200 点伪随机序列（含强制相等相邻值）在 6 个 K × 3 个 F 下全量
  顺序解码与逐点随机读。
- **健壮性**：截断流返回错误而非 panic；非法选项返回 `ErrInvalidOption`；
  损坏的窗口描述符返回 `ErrCorruptStream`。

所有结论均来自 `go test` 的实际断言；未做任何联网访问或外部依赖安装。
