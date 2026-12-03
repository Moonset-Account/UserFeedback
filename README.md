# 压缩探测器（方向导数回调 / 稀疏 Jacobian）

科学计算引擎只提供一个方向导数回调，一次返回 `J @ x`，其中 `x` 是列上的 0/1 向量。
调用方按行给出“可能非零位置”的上界；本模块据此把“结构上互斥的列”分批塞进不同探
测向量，求**最少回调次数**，并把回包解回稀疏坐标。

核心结论：设 probe atom（一个开关，或一个自由列）为顶点，“在某一行上同时出现”为边，
最少回调次数就是该冲突图的**精确色数**。本题给出的是精确最优值，不是启发式近似。

## 公开 API

| 名称 | 作用 |
| --- | --- |
| `plan_probes(ncols, pattern, switches=None) -> Plan` | 校验输入并构建最优探测方案；**不调用回调** |
| `run_probes(plan, derivative) -> replies` | 按方案逐轮调用回调，校验回包形状 |
| `decode_replies(plan, replies) -> Report` | 把 0/1 回包解回稀疏坐标 `(row, col) -> value` |
| `compress(ncols, pattern, derivative, switches=None)` | `plan → run → decode` 一步到位 |
| `minimum_rounds(ncols, pattern, switches=None)` | 只返回最少回调次数 |
| `conflict_graph(...)` / `probe_atoms(...)` | 暴露冲突图与 atom 划分，便于复核 |
| `render_plan(plan) -> str` | 输出每轮 0/1 向量、驱动列与解码规则 |
| `apply_direction(plan, i)` | 取第 i 轮的 0/1 方向（开关位已合并） |

数据类：`Plan`（`.calls`、`.directions`、`.atoms`、`.lower_bound`、`.switches`、
`.declared_zero_columns`）、`Round`、`Atom`、`Report`（`.values`、`.zeros`、
`.all_zero_rows`、`.raw_replies`）。异常：`ProbePlanError`，其 `.conflicts`
（`SwitchConflict(row, switch_id, columns)`）回答“冲突行 + 开关”，
`.binding_conflicts` 覆盖“同一列被绑定到两个开关”。

### 输入约定

- `pattern[row]`：该行**可能**非零的列集合（上界）。不在其中的坐标按结构零处理。
- `switches`：`{switch_id: [columns...]}`。同一开关的所有列**必须同批、同一位**，
  因此它们构成一个不可分割的 atom。
- 不出现在任何行的列被视为上界声明为零：记入 `declared_zero_columns`。
  - 若它属于某个还有其它成员在界内的开关，则该位随开关一起驱动（保证同批）；
  - 若整个开关的成员都不在任何行，该开关不可能改变任何回包，其所有成员逐轮都取 0，
    仍保持“同一开关同一位”，并全部记入 `declared_zero_columns`。
- `ncols` 必须为正、`pattern` 至少一行、列下标必须在 `0..ncols-1`、同一行不得重复列。

### 解码规则（关键：不以观测到的非零来猜列）

对上界中的每个坐标 `(row, col)`：

1. 找到含 `col` 的 atom；
2. 找到探测该 atom 的那一轮 `r`；
3. **直接取** `J[row, col] = reply[r][row]`。

即“恢复出的非零结构 = 上界 ∩ 被探测列”，回包只提供数值。

- 值恰为 `0` 的坐标是**真实的零**（来自上界），并未被丢弃，见 `Report.zeros`；
  因此即使某行的导数全为零，也不会被误读成“这行没有列”。
- 某行所有回包都为 0 时列入 `Report.all_zero_rows`（结构零或恰好为零）。
- 该规则成立的两个前提：(a) `J` 在上界之外没有非零；(b) 同一 atom 内没有两列
  同处一行。前提 (b) 由 `plan_probes` 在规划期强制——见下。

## 最小性

- `Plan.lower_bound`：冲突图的**精确最大团**（所有互斥的 atom 都必须各占一轮）。
- 最优值：集合覆盖递推
  `f[S] = 1 + min_{v∈S} f[S \ I(v,S)]`，其中 `I(v,S)` 是含 `v` 的最大独立集。
  按子集大小递增求出全部 `f[S]`，故是**最小性证明**而非近似。
- 输出确定：颜色类按最小 atom 编号重排，同一输入的探测向量逐位相同。
- 规模：题面范围为 ≤14 列（开关合并后 atom 更少）。实测 14 atom 的稠密图
  解算 < 0.15 s；`MAX_ATOMS=18`（约 4 s）作为硬上限，超过则抛出明确错误。

## 绑定不能满足时

下列情况在**调用回调之前**抛出 `ProbePlanError`，消息中给出冲突行与开关：

- 同一开关的两列出现在同一上界行（必须同批，又同行可能同时非零 → 无法分离）；
- 同一列被绑定到两个不同开关；
- 开关成员越界 / 开关为空 / 同一开关重复列。

```python
import compressed_probe as cp

cp.plan_probes(3, [[0, 1], [1, 2]], {7: [0, 1]})
# ProbePlanError: hardware binding cannot be satisfied:
#   row 0 contains columns 0, 1 of switch 7 ...
# err.conflicts == (SwitchConflict(row=0, switch_id=7, columns=(0, 1)),)
```

`compress` 同样在规划阶段失败，回调一次都不会被调用（单测 `test_callback_never_invoked_on_conflict` 验证）。

## 运行方法

```bash
python3 -m unittest discover -s tests -v     # 单测（25 个）
```

CLI（仅打印方案）：

```bash
python3 compressed_probe_cli.py plan --ncols 14 \
  --pattern "0,1,2;2,3,4;4,5,6;6,7,8;8,9,10;10,11,12;12,13,0;1,3,5;7,9,11;13,4,6"
```

实测输出（`calls=4`，`lower_bound=3`：最大团是 3，但该图是 4 色）：

```
columns=14 rows=10 calls=4 lower_bound=3
round 0: x=10010010010000  columns=[0, 3, 6, 9]
round 1: x=01001001001000  columns=[1, 4, 7, 10]
round 2: x=00100100100101  columns=[2, 5, 8, 11, 13]
round 3: x=00000000000010  columns=[12]
decode: ... J[row, col] = reply[r][row]. Reported zeros are real zeros, ...
```

这也说明下界只是下界，最优值必须靠精确搜索（`calls` 才是答案）。

CLI（用合成 JSON Jacobian 端到端跑通；`null` 表示上界之外）：

```bash
python3 compressed_probe_cli.py run --ncols 3 --jacobian '[[5,0,0],[0,7,0]]'
```

绑定冲突时 CLI 以退出码 2 打印冲突行与开关。

开发者复核脚本（不属于单测）：

```bash
python3 dev/check_recurrence.py   # 0–6 顶点全部图：递推 vs 暴力回溯
python3 dev/check_colouring.py    # 同上，直接核对 _exact_colouring
python3 dev/check_bigger.py       # 7–9 顶点随机图 600 例/规模 vs 暴力
python3 dev/bench.py              # 13–18 原子稠密图解算耗时
python3 dev/smoke.py              # 14 列随机实例端到端回放 + 计时
```

## 验证范围（均为实际执行结果）

| 项目 | 结果 |
| --- | --- |
| `python3 -m unittest discover -s tests -v` | 25 个测试全部 OK（约 14 s） |
| 精确色数 vs 暴力回溯，全部 0–6 顶点图（1+1+2+8+64+1024+32768 张） | 0 处不一致（`dev/check_recurrence.py`、`dev/check_colouring.py`） |
| 同上的精确最大团（与独立暴力最大团枚举比对） | 0 处不一致（单测 `test_all_graphs_six_atoms`，逐图断言） |
| 7/8/9 顶点各 600 张随机图 | 全部与暴力一致（`dev/check_bigger.py`） |
| 14 列随机实例（30 个种子，含开关变体与 14 列开关实例） | 回包解码逐坐标等于合成 Jacobian，含显式零 |
| 14 列稠密实例 / 14 atom | 0.06–0.14 s；18 atom 约 3.8 s |
| 冲突路径（开关同行、双开关绑定、越界成员、空开关） | 规划期报错，含冲突行与开关，回调零调用 |

单元测试覆盖：精确最优性（含 K3,3、C5、C14+弦、单行 14 列、星形、双子图）、确定性、
14 列开关同批、真零不被当作缺失、全零行标记、声明零列不探测、整开关在界外、各类非法输入、
回包形状校验、渲染输出含规则文本。

### 已知边界与取舍

- 精确色数是 NP-hard；本实现按题面规模（≤14 列）给出**可证明最优**，并对更大
  atom 数设 `MAX_ATOMS=18` 硬上限，超限直接报错而不是退化成近似解。
- 下界用精确最大团；当色数 > 团数时（如 C5、上面的 14 列例子），`calls` 与
  `lower_bound` 会有间隙，这是正常的，最优值由精确递推给出。
- 前提是调用方上界可信（哈希假设/结构假设）。若真实 Jacobian 在上界外有非零，
  解码会静默失真——这是压缩探测的固有前提，本模块不做（也无法做）运行时检测。
- 真正的零与“全部被掩蔽”在数值上不可区分；`Report.zeros` 只承诺“来自上界的零”，
  不承诺“该行结构上一定非零”。
