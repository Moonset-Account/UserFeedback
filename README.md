# 录音摘录同源核验模块（sourceverify）

在两路原始封存采样与只剩“自动增益 + 数字限幅后整数样点”的混音录音之间，
枚举有限个候选混音权重与起始增益档，找出所有能解释完整摘录的组合，
并逐帧标出**必定限幅**的位置；若所有候选都无法解释，给出**第一次全部候选
均被排除的采样位置**及每个候选在该位置的预测值。

仅使用 Go 1.20.2 标准库，无外部依赖。

## 处理模型（每帧严格按此顺序）

1. **线性混合**：`mix = Weight.A * chA[i] + Weight.B * chB[i]`
2. **施加共用增益**：两路声道共用同一个增益档，`pre = mix * Gears[gear].Gain`
3. **换档判断（在数字限幅之前）**：对连续域幅值 `|pre|` 判定
   - `|pre| > Threshold` 为严格超阈值（恰好等于阈值不计数），连续超阈值
     帧数达到 `FramesOver` 才允许降一档；
   - 每次降档后进入最短保持期 `MinHoldFrames`，期内禁止再次降档；
   - 已在最低档时不再下降；
   - 换档在当前帧判断之后生效，因此**降档帧的输出仍按换档前增益量化**。
4. **数字限幅与量化**：`pre` 四舍五入（半数远离零，`math.Round` 语义）
   后饱和到整数闭区间 `[MinSample, MaxSample]`。
   - 连续值 `pre` **严格**落在区间外（`pre < MinSample` 或
     `pre > MaxSample`）时标记 `CertainClip = true`；恰好等于端点不算。

缺失样点（`Missing` 哨兵，或 `observed` 短于原始采样的尾部帧）不参与观测
值比较，但换档状态机照常推进，且该帧若越限仍会记入必定限幅列表。

## 公开 API

包路径：`recordingverify/sourceverify`

| 名称 | 说明 |
| --- | --- |
| `const Missing` | 观测样点缺失哨兵（`math.MinInt64`） |
| `type Weight{A, B float64}` | 一路候选混音权重 |
| `func ScalarWeights(ws ...float64) []Weight` | 生成 `A=B=w` 的等权候选 |
| `type GearSpec{Index int; Gain float64}` | 增益档（编号 + 线性增益） |
| `type ShiftRule` | `Gears`（严格高到低）、`Threshold`、`FramesOver`、`MinHoldFrames` |
| `type DeviceSpec` | `MinSample`、`MaxSample`、`Rule` |
| `type FrameTrace` | 逐帧轨迹：档位、增益、混合值、限幅前值、预测整数、必定限幅、是否降档、超阈计数、保持计数、观测与缺失标记 |
| `type Explanation` | 存活候选：`WeightIndex`、`StartGearIndex`、`CertainClipAt`、完整 `Trace` |
| `type RejectedCandidate` | 候选**首次失配帧**、预测值、观测值、限幅前连续值 |
| `type RejectionFrame` | 首次全排除帧号、观测值、全部候选的失配记录 |
| `type Report` | `Explained` + `Explanations`，或 `Rejection` |
| `func Verify(...) (*Report, error)` | 主入口：全候选逐帧核验 |
| `func Simulate(...) ([]FrameTrace, error)` | 单候选纯推演，不与观测比较 |

`Verify(chA, chB []float64, observed []int64, weights []Weight, startGearIndexes []int, device DeviceSpec)`

- `chA`、`chB` 等长且为有限值；`observed` 可短于或等于原始采样长度；
- 起始档编号取自 `ShiftRule.Gears[*].Index`；
- 输入非法时返回错误（空采样、长度不一致、非正/非递减增益、编号重复或
  不存在、阈值为负/NaN/-Inf、计数参数 < 1 等）。`Threshold = +Inf` 合法，
  表示该设备不启用自动换档。

## 运行方法

```sh
go test ./...            # 全部测试
go test -race -cover ./...   # 竞态检测 + 覆盖率
gofmt -l .               # 格式检查（无输出即合格）
```

## 验证范围（全部基于本地合成数据，无网络、无外部依赖）

测试文件 `sourceverify/sourceverify_test.go` 共 13 个测试函数，覆盖：

1. **正常解释**：多权重候选中仅正确组合存活，轨迹与预测逐帧断言；
2. **无法解释**：首个所有候选均被排除的帧号、观测值与各候选预测值；
3. **必定限幅边界**：严格越过端点才标记；恰好等于端点不标记；限幅后
   饱和值仍可与观测匹配；
4. **换档交错**：连续超阈计数、降档后最短保持期内禁止再降、保持期满后
   二次降档、最低档不再降、降档帧按旧增益量化；
5. **阈值严格性**：`|pre| == Threshold` 不计数，`>` 才计数；
6. **缺失样点**：帧内缺失与观测切片过短两种形式，状态机照常推进、
   越限仍标记、不参与比较；缺失帧同时越限的组合场景；
7. **起始档区分**：不同起始增益档只有与观测相符者存活；
8. **取整规则**：半数远离零，正负对称（±0.5、±2.5）；
9. **多解并存**：等价的多个（权重, 起始档）组合同时进入解释列表；
10. **交错排除**：候选在不同帧先后死亡时，各候选保留各自首次失配帧与
    预测值，最终帧取最后一个候选死亡的位置；
11. **端到端链路**：限幅 + 降档 + 缺失 + 多候选排除在同一数据链上，
    全部轨迹与手工推演逐帧一致；同数据改成不可解释观测后定位全排除帧；
12. **输入校验**：13 个非法参数子用例均返回错误。

最近一次实测：`go test -race -cover ./...` 通过，语句覆盖率 96.2%，
`gofmt -l .` 无输出。

## 设计边界与未覆盖项（如实说明）

- 题面只规定“降档”，未规定升档，故本实现不建模升档；
- 取整约定取常见的半数远离零（`math.Round`）。若目标设备使用截断或
  银行家舍入，需要替换 `quantizeAndClip`；
- 缺失哨兵占用 `int64` 最小值；若设备整数域包含该值，调用方需自行平移编码；
- 核验复杂度为 O(帧数 × 权重数 × 起始档数)，面向“有限个候选”的题面前提，
  未做大规模候选剪枝。
