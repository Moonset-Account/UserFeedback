# 带弃权的公开协议验收库（duty_acceptance）

一个纯标准库的 Python 3.11 库，用于对“至多四方、一到两轮公开、指定一方可在
看到此前公开结果后弃权”的协议做概率验收。库以精确分数
（`fractions.Fraction`）计算指定班次发生概率的**上界与下界**，并产出两套
可按观察历史重放的确定性策略（最大化 / 最小化班次概率）。

## 协议语义（对应题面约束）

1. **诚实方照实开启**：非指定方在自己的公开点总是公开真实份额，
   `abstained=False`。
2. **指定方的信息受限**：决策时只知道自己的份额以及此前已经公开的
   数值与弃权标记。策略以 `Observation(own_share, history)` 为键，
   因而**同一可见历史必然映射到同一决定**。
3. **弃权**：公开替代值 `replacement_value` 并置 `abstained=True`；
   真实份额不公开、不改变。
4. **跨轮复用同一份额**：同一方在每一轮公开的真实份额相同。
5. **班次判定**：由调用方提供的 `shift_table` 在完整公开轨迹上判定。

## 公开 API

| 名称 | 说明 |
| --- | --- |
| `Action` | 枚举：`OPEN`（开启）、`ABSTAIN`（弃权）。 |
| `Publication(party, value, abstained)` | 一次公开（值 + 弃权标记）。 |
| `Observation(own_share, history)` | 指定方决策点可见信息；策略字典的键。 |
| `WorldRun(shares, probability, transcript, shift)` | 单个份额世界的重放轨迹与判定。 |
| `ProtocolSpec.create(...)` | 带完整校验的协议规格构造器。 |
| `Strategy(name, policy)` | `Observation -> Action` 的确定性策略。 |
| `Bounds` | 求解结果：`minimum_probability`、`maximum_probability`、两套策略与重放。 |
| `ReplayResult` | `replay` 的聚合结果（逐世界轨迹 + 命中概率）。 |
| `solve(spec) -> Bounds` | 求解精确分数上下界与两套最优策略。 |
| `replay(spec, strategy) -> ReplayResult` | 用给定策略在全部世界上确定性重放。 |

### `ProtocolSpec.create` 参数

- `joint_distribution: Mapping[tuple[Share, ...], Fraction]`：键为按
  `parties` 顺序排列的份额元组，值为非负精确分数（`int`/`Fraction`，
  拒绝 `float`），总概率必须为 1；零概率项可省略。
- `parties`：1–4 个互不相同、可哈希的参与方。
- `rounds`：1 或 2 轮，每轮是 `parties` 的一个排列（公开顺序）。
- `abstaining_party`：唯一可弃权的指定方。
- `replacement_value`：弃权时公布的替代值（可哈希）。
- `shift_table(transcript) -> shift`：完整轨迹到班次的判定函数。
- `target_shift`：需要统计概率的班次值。

## 算法

把协议展开成有限决策树。在指定方的每个决策点，把当前份额世界按
`(自身份额, 此前公开轨迹)` 分组；同一组只允许一个动作，强制
“同一可见历史同一决定”。对每组枚举 `OPEN`/`ABSTAIN` 两个动作，
以“期望命中目标班次的概率”为标量目标做后向递推，分别取最小与最大。
平局确定性地优先 `OPEN`。策略从叶子向上合并，兄弟分支的观察键互不冲突。

## 运行方法

```bash
# 单元测试（题面要求的命令）
python3 -m unittest discover -s tests -v

# 端到端示例（复现题面两个场景的数值）
python3 -I examples/acceptance_demo.py
```

仅使用 Python 标准库（`fractions`、`dataclasses`、`enum`、`typing`），
无需安装任何依赖。

## 验证范围

测试全部使用本地合成数据，无联网、无外部凭据。

### 题面验收场景（`tests/test_acceptance.py`）

- 相关分布 `(00,01,10,11) = (3/8,1/8,1/8,3/8)`，两轮均甲先开、
  乙后开，甲可弃权记 0，份额跨轮复用：
  - **最大夜班概率 = 7/8，最小 = 3/8**（精确 `Fraction` 断言）。
  - 用 `replay` 重放两套最优策略，分别复算得到 7/8 与 3/8。
- 改为相互独立的公平比特（仍跨轮复用）：
  - **最大 = 3/4，最小 = 1/4**，两套策略重放一致。
- 弃权公开只携带替代值 0 且 `abstained=True`；诚实方永不弃权。
- 同一方两轮真实份额相同（跨轮复用）；乙两轮公开值完全一致。
- 策略是观察历史的函数（相同 `Observation` 键同一动作）。

### 边界与交错（`tests/test_edge_cases.py`）

- **单轮边界**：甲先开（最大 3/4、最小 1/2）；乙先开的交错顺序
  （最大 7/8、最小 3/8），并断言甲决策时历史中含乙的公开。
- **轮次交错**：第一轮乙先甲后、第二轮甲先乙后（最大 7/8、最小 3/8）。
- **暴力枚举交叉验证**：对单轮与两轮、标准与逆序、相关与均匀分布，
  枚举全部“可达观察 → 动作”的确定性策略，确认 `solve` 的上下界
  与暴力最优完全相等。
- **多方**：三方单轮、四方两轮冒烟测试，概率落在 `[0,1]` 且重放自洽；
  单方边界（最大 1、最小 1/2）。
- **输入校验**：拒绝五方、0/3 轮、非排列轮次、未知弃权方、概率和不为 1、
  负概率、`float` 概率、不可哈希份额、元组长度错误；策略缺少可达观察时
  `replay` 抛 `KeyError`。

## 已知边界

- 设计上限为 4 方、2 轮；超出由 `ProtocolSpec.create` 拒绝。
- 决策树规模随轮次与份额域指数增长，当前规模（≤4 方、2 轮、小份额域）
  下为即时求解，未针对超大份额域做工程优化。
