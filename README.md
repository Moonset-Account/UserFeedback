# 封闭采集网协议验收器

仅依据**发包时刻与包长**（静默时隙同样在观察范围内）判断两台设备工况的有限
状态机在有限观察窗内是否可区分。全部概率使用 `fractions.Fraction` 做**精确
有理运算**，不使用浮点；内部不同路径合流到同一可见序列时概率直接合并。

仅依赖 Python 3.11 标准库，全部输入为本地构造的**合成数据**，离线运行，
不接触任何真实账户、设备或外部系统。

## 1. 形式化语义（题面未完全形式化之处的明确约定）

1. 时间离散为等长时隙，观察窗含 `window` 个时隙，编号 `0 .. window-1`。
2. 一条转移 `Transition(source, target, probability, duration, packet_length)`
   从某时隙边界开始，耗时 `duration` 个时隙，并在可见序列中贡献恰好
   `duration` 个位置：
   - `packet_length=None`：纯静默转移，所有位置都是静默符号 `SILENCE`；
   - `packet_length=k`：产生一个长度为 `k` 的包，其余时隙为 `SILENCE`。
3. 包的发射位置由 `emission` 决定：
   - `"end"`（默认）：包在转移**最后一个**时隙出现，即传输完成才发包；
   - `"start"`：包在转移**第一个**时隙出现，之后为静默。
4. **未完成传输的截断**：转移跨越观察窗末尾时，只保留窗内已经发生的时隙
   （片段长度为 `min(duration, 剩余窗长)`）。
   - `"end"` 模式下未完成的包位于窗外，因此窗内只看到静默——对应题面
     “到观察窗末尾仍有未完成传输时只算已经发生的时隙”；
   - `"start"` 模式下首个时隙仍在窗内，包仍可见。
5. 终止状态（无出边）在窗内剩余时隙全部记为静默。
6. 有出边的状态，其出边概率之和必须**精确等于 1**；概率必须严格为正。
   完全由 0 时隙转移构成的环在建模阶段被拒绝（它在同一时刻无限自我触发，
   无法给出良定义的有限分布）。
7. 可见序列（词）是长度恒为 `window` 的元组，元素为 `SILENCE` 或
   `Packet(length)`；分布是 `{词: Fraction}`，总概率恒为 1。

## 2. 公开 API

包名 `acceptor`，无需安装依赖。

| API | 说明 |
| --- | --- |
| `Transition(source, target, probability, duration, packet_length=None)` | 一条带有理概率、包长、时隙耗时的转移；概率接受 `int`/`Fraction`/有理字符串（如 `"1/3"`），拒绝 `float` |
| `FSM(initial_state, transitions, states=frozenset())` | 工况概率有限状态机；`states` 可省略，自动从转移推导；构造时校验概率和、状态引用与 0 时隙环 |
| `as_fraction(value, name="probability")` | 精确有理数转换 |
| `SILENCE` | 静默时隙单例符号，可读形式 `"-"` |
| `Packet(length)` | 某时隙观察到的包，可读形式 `"P(length)"` |
| `build_segment(transition, window, emission="end")` | 单条转移在窗内贡献的可见片段（含截断） |
| `visible_distribution(fsm, window, emission="end") -> dict[Word, Fraction]` | 完整可见词的精确概率分布；合流路径合并；内置总概率=1 不变量检查 |
| `prefix_marginal(distribution, length)` | 按前 `length` 个时隙折叠的前缀边缘分布 |
| `compare_machines(left, right, window, emission="end") -> ComparisonResult` | 两台工况 FSM 的精确比较 |
| `accept_protocol(claimed, actual, window, emission="end")` | 协议验收入口，语义同 `compare_machines` |
| `format_symbol(symbol)` / `format_word(word)` | 可读化：`"-"` 与 `"P(100)"`，词以空格连接 |

`ComparisonResult` 字段：

- `equivalent: bool` —— 两个窗内可见分布是否完全相同；
- `agreement_probability: Fraction` —— 两边产生**完全相同可见序列**的总
  概率，按逐词 `min(P_left(w), P_right(w))` 精确求和；
- `shortest_distinguishing_prefixes: tuple[DistinguishingPrefix, ...]` ——
  分布不同时，**所有**达到最短长度的区分前缀；分布相同时为空元组。
  `DistinguishingPrefix` 含 `prefix`、`probability_left`、`probability_right`；
  规范排序为静默优先、包长按长度升序；
- `distribution_left` / `distribution_right` —— 两边完整词分布；
- `window`、`emission` —— 回显验收参数。

最短区分前缀的判定：对长度 `1, 2, ..., window` 依次计算前缀边缘分布，
首次出现边缘概率不等的长度即最短长度，该长度上所有分歧前缀一并返回。

## 3. 运行方法

```bash
# 题面指定的测试入口（工作区根目录执行）
python3 -m unittest discover -s tests -v

# 端到端演示
python3 -I demo.py

# 独立交叉验证（朴素路径枚举对拍 DP，400 组随机合成 FSM）
python3 -I scripts_crosscheck.py
```

## 4. 验证范围与实测证据

测试文件：`tests/test_distribution.py`、`tests/test_compare.py`，共 **40 个
测试用例**，最近一次运行 `Ran 40 tests ... OK` 全部通过。覆盖：

- **正常场景**：确定性/随机性 FSM、字符串有理概率（`"1/3"` 等）、多时长
  转移、自环、终止状态补静默、`"end"`/`"start"` 两种发射模式；
- **合流合并**：菱形结构两条等概率路径产生同一可见词时合并为概率 1；
  合流到不同词时分别保留；
- **静默在观察范围内**：纯静默转移、0 时隙静默转移、终止态尾部静默均计入；
- **未完成传输截断（边界）**：`"end"` 模式下跨窗发包与纯静默机器在窗内
  不可区分；`"start"` 模式下首时隙包仍可见并产生分歧；`window=0` 返回
  空词分布；
- **最短区分前缀（交错）**：首时隙不可区分、分歧推迟到第二时隙的场景；
  同一最短长度上的多个分歧前缀及其静默优先/包长升序排序；
- **精确概率**：一致性概率手算值断言（如 `4/9`、`3/4`、`1/2`），
  所有分布质量精确等于 1；
- **输入校验**：拒绝 `float` 概率、非正概率、负/布尔时长、概率和不为 1、
  未声明状态、0 时隙环、非法发射模式。

另有**独立第二实现**交叉验证（`scripts_crosscheck.py`，最近一次输出
`OK: 400 组随机合成 FSM 对拍 + 全部不变量核验通过`）：用与主实现完全
独立的朴素递归路径枚举对拍 DP 分布，并独立核验分布质量、词长、一致性
概率、更短前缀均不可区分、报告前缀的边缘概率与截断不变量。

## 5. 目录结构

```
acceptor/
  __init__.py      # 公开 API 导出
  model.py         # Transition / FSM，有理概率与建模校验
  observation.py   # 观察符号、片段构造（含截断）、可见词分布 DP
  compare.py       # 前缀边缘、最短区分前缀、协议验收结果
tests/
  test_distribution.py
  test_compare.py
demo.py            # 端到端演示
scripts_crosscheck.py  # 独立朴素枚举交叉验证
```

## 6. 安全边界

本实现只包含题面规定的防御性判断（输入校验、概率一致性、分布不变量），
不包含、也不会生成或执行任何利用、入侵、攻击或规避载荷；所有测试与脚本
仅使用本地合成输入，不发起任何网络访问，不读取凭据，不安装依赖。
