# 签认比对库 `signature_verify`

纯 Python 3.11 标准库实现（无第三方依赖）的离线签认比对库。解决四件事：

1. **分包还原**：采样包可重送、可乱序，按会话及序号还原；重号异文或缺包
   只报告"采样不完整"，绝不猜测数据；按抬笔标记切笔。
2. **笔内对齐**：两条点列首末点分别对应，沿任一点列不得倒退或跳过点、
   允许在同一笔内重复对应相邻样点；按各点对**最大平方距离**取最小可能值
   （瓶颈 / minimax），平局再按**平方距离和**择优。
3. **笔划对应**：在"必须先写"笔划对约束下求模板笔 ↔ 采样笔的双射；
   相互独立的笔允许交换书写顺序；按最大瓶颈、距离和、模板笔序三级择优。
4. **整次判定**：旋转和平移候选集合**整次签名共选一次**；用登记阈值
   （平方距离口径，严格小于才算通过）逐笔判定，并能说明两笔各自可过、
   却需要相反旋转时究竟在哪一笔超限。

## 目录结构

```
signature_verify/
  geometry.py     # Point / Transform / squared_distance
  reassembly.py   # Packet / Reassembly / reassemble
  alignment.py    # align_stroke / align_cost_matrix / AlignmentResult
  matching.py     # find_best_correspondence（先写约束双射搜索）
  verify.py       # verify_signature / VerificationResult / StrokeMatch
tests/
  test_reassembly.py
  test_alignment.py
  test_matching.py
  test_verify.py
```

## 运行方法

```bash
python3 -m unittest discover -s tests -v
```

库本身只用标准库，无需安装任何依赖。测试中的合成数据全部在本地构造，
不访问网络、不读取外部凭据或素材。

## 公开 API

### `geometry` — 点与变换

| 名称 | 说明 |
| --- | --- |
| `Point(x, y)` | 不可变二维点；`Point.coerce(p)` 可接受 `(x, y)` 元组 |
| `Transform(angle_rad, tx, ty, name="")` | 刚体校正变换 `T(p) = R(angle)·p + (tx, ty)`；`apply(p)` / `apply_all(points)` |
| `squared_distance(a, b)` | 平方欧氏距离（阈值也按平方距离登记） |

变换的语义是"把采样点校正回模板坐标系"。若要构造物理上被 `T` 扰动的
采样，对模板点施加 `T` 的逆即可（测试中的 `inverse_apply` 演示了这一点）。

### `reassemble(packets) -> Reassembly`

输入 `Packet(session_id, seq, points, pen_up)` 的可迭代对象：

- 同会话、同序号且载荷（点 + 抬笔标记）完全一致 → 视为重传，去重；
- 同序号载荷不一致（**重号异文**），或去重后 `min..max` 序号不连续
  （**缺包**），或混入多个会话，或最后一笔没有抬笔 →
  `Reassembly(complete=False, reason=...)`，只给"采样不完整"；
- 完整时按序号回放、在 `pen_up` 处切笔，返回
  `Reassembly(complete=True, strokes=(...))`。空抬笔不产生空笔。

### `align_stroke(template, sample) -> AlignmentResult`

带端点约束的单调瓶颈对齐（动态规划）：

- 格路只走 `(1,0)` / `(0,1)` / `(1,1)` 三种步——两条点列都不倒退、
  不跳过点；水平/竖直步即"同一点重复对应相邻样点"；
- 状态键为 `(瓶颈平方距离, 平方距离和)`，逐格取字典序最小，因此
  先最小化最大点对距离，再在该瓶颈下最小化距离和；
- `pairs` 为 `(模板点下标, 采样点下标)` 序列，首对恒为 `(0,0)`、
  末对恒为 `(m-1,n-1)`。
- `align_cost_matrix(cost)` 直接对平方距离矩阵做同一 DP，便于复用与测试。

### `find_best_correspondence(n_template, n_sample, cost, precedence_pairs=())`

- `cost[i][j] = (瓶颈, 距离和)`；笔数不等返回 `None`；
- `precedence_pairs` 为必须先写的模板笔下标对 `(i, j)`，对应后必须
  满足 `a[i] < a[j]`；约束无法满足时返回 `None`；
- 排序键：`(所有笔的最大瓶颈, 距离和之和, 排列元组字典序)`，
  第三项使结果在完全平局时偏向保持模板笔序的恒等对应。

### `verify_signature(template_strokes, sample_strokes, transforms, threshold_sq, precedence_pairs=()) -> VerificationResult`

主入口，字段：

| 字段 | 含义 |
| --- | --- |
| `accepted` / `below_threshold` | 是否所有笔的瓶颈都**严格小于** `threshold_sq` |
| `reason` | 未通过原因（笔划数不一致、先写约束无可行对应、哪些模板笔超限） |
| `transform` | 整次签名共选出的那个候选 `Transform` |
| `correspondence` | 每支模板笔的 `StrokeMatch`（对应采样笔、瓶颈、距离和、点对、`passed`） |
| `overall_bottleneck` / `total_sum_sq` | 选中变换与对应下的汇总指标 |
| `failed_template_indices` | 超限模板笔下标——即"在哪一笔超限" |
| `solo_best` | 诊断字典：每支模板笔**单独**最适合哪个候选变换及其瓶颈，用于解释"两笔各自能过但需要相反旋转" |

采样不完整时调用方应先依据 `Reassembly.complete` 拒绝，不进入比对。

## 关键设计与边界约定

- **全局共选**：先固定一个候选变换，变换全部采样点后再做全部笔的对齐
  与对应；最后才在候选变换之间择优。不存在逐笔各选各的变换。
- **平方距离口径**：对齐代价与登记阈值都使用平方距离，避免开方，
  比较结果与原距离口径完全等价。
- **严格低于阈值**：`bottleneck == threshold_sq` 判为不通过
  （有专门测试覆盖）。
- **确定性**：所有平局都有明确的决胜规则（DP 前驱顺序、排列字典序、
  候选变换按入参顺序），同样输入必得同样输出。
- **防御式输入**：空点列、空变换集、负阈值、越界先写对均抛
  `ValueError`；完整性问题不抛异常而返回 `complete=False`。

## 验证范围（本地合成数据，51 个用例）

| 测试文件 | 覆盖内容 |
| --- | --- |
| `test_reassembly.py` | 乱序还原、重传去重、重号异文（点不同 / 抬笔标记不同）、缺包、序号不从 0 开始但连续、多会话拒收、末笔缺抬笔、空抬笔、空输入、长笔跨多个乱序包、抬笔交错切笔 |
| `test_alignment.py` | 恒等对角路径、端点强制对应、瓶颈优先于距离和、同瓶颈下距离和决胜、单调性（不倒退/不跳过）、相邻样点重复对应、单点笔、几何漂移、空输入拒绝 |
| `test_matching.py` | 平局取恒等、独立笔交换、先写约束禁止交换、部分约束、不可行约束返回 `None`、瓶颈压过总和、总和决胜、笔数不等、非法先写下标 |
| `test_verify.py` | 精确模板通过、平移候选共选抵消、独立笔交换/先写拦截、阈值相等不通过、笔数不等、空模板/空变换集、单点笔、笔内重复样点端到端、**相反旋转场景**（两个候选各自只救一笔、`solo_best` 指明各笔所需方向、`failed_template_indices` 定位超限笔）、分包→还原→比对全链路、采样不完整短路 |

### 相反旋转场景的实测断言

`TestOppositeRotationDiagnosis` 构造一横一竖两笔：采样笔 0 物理上被
+90° 旋转、采样笔 1 被 −90° 旋转，并声明横必须先于竖。实测：

- 只给 `+90` 候选时 `failed_template_indices == (1,)`；
- 只给 `−90` 候选时 `failed_template_indices == (0,)`；
- 两个候选都给时整次签认不通过、恰好一笔超限，且 `solo_best` 显示
  笔 0 的独立最优是 `+90`、笔 1 的独立最优是 `−90`，瓶颈均可为 0。

## 未覆盖 / 非目标

- 不拟合旋转平移参数，只从调用方给定的候选集合中选择；
- 不做生物特征统计建模、不输出置信度概率；
- 不处理采样点时间戳、压力等额外通道（当前模型仅二维坐标）；
- 不含任何攻击/绕过载荷生成，只实现题面规定的防御性比对判断。
