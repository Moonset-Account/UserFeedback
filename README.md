# 可撤回训练数据存储层（精确有理数实现）

研究参与者撤回某次采集许可后，已汇总的线性模型随之更新。本包实现一个
**可撤回的训练数据存储层**：按样本号接收带版本的特征、响应和授权事件，
一人可有多份样本；每个模型窗口只用窗口内**仍获准**的观测计算列均值、
填补缺失项，并拟合**含截距、只给斜率加正惩罚**的岭回归。全部数值使用
`fractions.Fraction` 精确有理数运算，不引入浮点不确定性。

## 运行环境

- Python 3.11.6，仅标准库（`fractions`、`dataclasses`、`json`、`pathlib`、`unittest` 等），无需安装任何依赖。

## 目录结构

```
revocable/
  core.py    充分统计量 GroupStat + 精确有理岭回归 fit_ridge / RidgeModel
  events.py  不可变入库事件 IngestEvent 与授权事件 AuthorizationEvent
  journal.py 只追加 JSONL 事件日志（样本原文封存处，flush+fsync）
  store.py   RetractableStore 存储层主入口
tests/
  _reference.py      独立参考实现：从获准明细直接构造矩阵重训
  test_core.py       充分统计量加减、填补约定、岭回归数值用例
  test_store.py      授权/撤回、版本切换、迟到撤回、多窗口、有理数
  test_journal.py    崩溃重放、幂等、截断恢复、事件序列化
  test_fuzz.py       400 步随机交错操作，逐步与参考实现逐项对照
demo.py              端到端手工数值演示
```

## 公开 API

### `RetractableStore(n_features, penalty=1, journal_path=None)`

| 方法 | 说明 | 返回 |
| --- | --- | --- |
| `ingest(sample_id, person_id, version, features, response, windows, *, authorized=False)` | 带版本入库；同一样本号再次入库即换版本，**先移出旧贡献再按新缺失模式归组**。`features` 元素为 `int`/`Fraction`/`None`（`None`=缺失） | 受影响窗口元组（排序去重） |
| `grant(sample_id, version)` | 授予/恢复许可，贡献进入对应窗口分组 | 受影响窗口元组 |
| `revoke(sample_id, version)` | 撤回许可，幂等；**版本不匹配（如老版本迟到）绝不触碰当前新版本** | 受影响窗口元组 |
| `fit(window)` | 均值填补（全缺列补零）→ 中心化 → 岭回归，返回 `RidgeModel` | `RidgeModel` |
| `predict(window, features)` | 先拟合再按窗口均值填补缺失，给出 **`Fraction` 有理数预测** | `Fraction` |
| `column_means(window)` | 窗口内仍获准观测的各列均值，全缺列为零 | `tuple[Fraction, ...]` |
| `group_stats(window)` | 运行态可见的按 **人 × 缺失模式** 归组充分统计量（副本） | `tuple[GroupStat, ...]` |
| `active_observation_count(window)` / `is_authorized(sample_id)` / `active_version(sample_id)` / `windows()` | 状态查询 | — |
| `close()` / 上下文管理器 | 落盘关闭日志 | — |

`RidgeModel` 字段：`intercept: Fraction`、`coef: tuple[Fraction, ...]`、
`means: tuple[Fraction, ...]`（各列填补均值）、`n_observations: int`，
方法 `predict(features) -> Fraction`。

### 数学约定（单窗口，仅统计仍获准观测）

1. 列均值 μ_j 只由该列非缺失的获准观测计算；**整列全缺时 μ_j = 0**。
2. 缺失项按 μ_j 填补，得设计矩阵 X̃。
3. 最小化 `‖y − X̃β − β0·1‖² + λ‖β‖²`（λ > 0）：截距不受惩罚，
   仅斜率对角元加 λ；中心化后用 Fraction 高斯-约当消元精确求解，
   截距闭式 `β0 = ȳ − μᵀβ`。

### 充分统计量（运行态不保留样本原文）

对每个 `(窗口, 人, 缺失模式)` 分组维护可加可减的统计量：
观测数 n、各非缺失列一次和 s_j、响应和 r、二次和 q_jk（含平方和）、
交叉和 t_j。任意时刻的均值与岭回归矩阵都由这些量直接聚合得到，
撤回/换版本即对分组做一次减法（再加法），无需重扫明细。

> 说明：单条观测的分组统计量在数值上等价于该行的一次/二次量，因此
> 运行态保留的是**统计量贡献**而非特征/响应原文；真正的原文只存在于
> 只追加事件日志（封存归档），内存态重建完全依赖日志重放。

### 事件日志与重放

- 所有变更先追加写入 JSONL 日志（`flush` + `fsync`），再改内存态。
- 重开存储时按序重放：重复事件按序号去重；授权事件由“当前生效版本 +
  授权位”双重守卫，故**同一条撤回重放任意次、崩溃后重放，系数完全相同**。
- 不给 `journal_path` 时为纯内存模式（测试与临时计算用）。

## 运行方法

```bash
# 完整测试（32 个测试，含 12 个随机模糊子用例）
python3 -m unittest discover -s tests -v

# 端到端数值演示
python3 demo.py
```

## 验证范围与实测证据

以下断言均由上述命令实际执行通过（最近一次运行：`Ran 32 tests ... OK`）：

1. **正常拟合**：含缺失的多模式观测，均值填补与岭回归系数和独立参考实现
   `tests/_reference.py`（直接构造填补矩阵 + 正规方程）逐项 `Fraction` 相等。
2. **全缺列补零**：撤回唯一持有某列非缺失值的人后，该列均值精确变为 0、
   斜率精确为 0；其他人的缺失填补值随之改变，系数整体联动
   （`test_retraction_propagation`，并由 `demo.py` 数值展示：列1均值 4→0）。
3. **版本切换**：换版本先减旧贡献再按新缺失模式入组；同版本重复入库被拒；
   未授权样本换版本后仍未授权。
4. **迟到撤回保护**：老版本撤回晚到不删除新版本样本；当前版本撤回正常生效；
   撤回幂等可重复（`test_late_revoke_of_old_version_does_not_touch_new`）。
5. **崩溃重放一致**：日志重放重建的截距/斜率/均值/预测与重放前逐值相等，
   并与获准明细重训相等；日志尾部截断模拟崩溃写入，剩余事件可正常恢复并
   继续追加；事件 JSON 序列化对 Fraction 往返无损。
6. **一人多样本与多窗口**：同一人同缺失模式样本归入同一分组；样本跨窗口时
   受影响窗口取旧窗口与新窗口并集。
7. **随机交错模糊**：固定种子的 400 步入库/换版本/授权/撤回/迟到/重复操作，
   每一步都对照参考实现校验均值、系数、截距、观测数与分组人数；
   内存模式与日志重放模式各跑多种子。
8. **输入边界**：空窗口拟合抛 `EmptyWindowError`；λ≤0、特征列数不符、
   `float` 输入（避免悄悄引入浮点）、空窗口集合等均有明确拒绝。

## 设计边界（如实记录）

- 版本号支持 `int`/`str`/`tuple` 等可比较标量；事件序号为存储内自增整数。
- 为保证全程精确有理，数值字段只接受 `int` 与 `Fraction`，不接受 `float`。
- 日志的崩溃一致性依赖单行 JSON 追加写 + `fsync`；未实现日志压缩/归档，
  长期运行的日志体积会随事件数线性增长。
- 未实现并发写入控制；多进程/多线程同时写同一存储需外部加锁。
