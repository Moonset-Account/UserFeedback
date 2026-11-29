# 双时点车位归属映射模块（bitemporal）

收费库按日期登记车位编号，更正会把过去某段编号重新归属。本模块为查询层
实现**双时点（bitemporal）映射**：每条记录同时带两条时间轴——

| 时间轴 | 含义 | 表示 |
| --- | --- | --- |
| 业务时间 valid time | 车位归属**实际生效**的日期区间 `[valid_from, valid_to)` | `datetime.date`，`valid_to=None` 表示至今 |
| 提交时间 transaction time | 声明进入收费库的顺序，即查询可见的**提交高水位** | 单调递增整数序号，由存储层分配 |

查询必须同时给出**业务日期**和**可看到的提交高水位**。旧高水位永远返回
该水位当时对应的车位归属，后续追溯更正不会改写历史查询结果。

仅使用 Python 3.11 标准库，无第三方依赖。

## 目录结构

```
bitemporal/
  __init__.py     # 公开 API 导出
  models.py       # 输入/输出数据模型（不可变 dataclass）
  errors.py       # 防御性异常类型
  store.py        # 双时点存储、版本物化与查询
tests/            # unittest 测试（本地合成数据，27 个用例）
examples/
  demo_headline.py  # 题面主场景可运行演示
```

## 公开 API

### 输入模型（`bitemporal.models`）

车位区间统一为半开整数区间 `[lo, hi)`；日期区间为半开 `[valid_from, valid_to)`。

- `Register(owner, lo, hi, valid_from, valid_to=None, reason="")`：初次登记。
- `Rename(...)`：整排改名，字段同 `Register`，把区间内既有归属整体替换。
- `Correct(...)`：追溯更正，把过去/当前某段编号重新归属，来源链自动保留。
- `Split(..., split_at, new_owners)`：按切分点把一段拆成多段；
  `new_owners` 长度为 1（各段同归属）或 `len(split_at)+1`（逐段指定）。
- `Merge(...)`：把相邻若干段在生效区间内合并为同一归属，保留全部来源。
- `Submission(declarations, note="")`：一次提交，可含多条声明；
  提交序号由 `submit()` 分配并作为新高水位返回。

### 存储与查询（`bitemporal.store.BitemporalStore`）

- `submit(submission) -> int`：接收一笔提交，返回提交序号（高水位）。
  同批声明在「车位 × 生效日」矩形上意外重叠、边界非法、更正无目标时，
  **整笔拒绝并回滚**（copy-on-write，高水位与版本号均不消耗）。
- `as_of(business_date, hwm=None) -> AsOfResult`：双时点查询，
  `hwm` 缺省取当前最高水位；返回的 `Entry` 按车位升序、互不重叠。
- `lookup(spot, business_date, hwm=None) -> Entry | None`：单车位查询。
- `lineage(version_id) -> tuple[Version, ...]`：沿 `source_ids` 追溯来源链，
  根版本在前、当前版本在后，去重且保序。
- `explain_bill(spot, business_date, old_hwm, new_hwm=None) -> Explanation`：
  解释一条账单为何在两个观察时点归属不同，含旧/新归属、是否变化、
  区间内发生的带原因声明与中文叙述。
- `hwm`（属性）：当前提交高水位；`all_versions()`：含已闭合版本的审计快照。

### 异常（`bitemporal.errors`）

- `BitemporalError`：基类。
- `InvalidBoundaryError`：车位/日期边界或参数类型非法。
- `OverlapError`：同批声明意外重叠，整笔拒绝。
- `NoTargetError`：更名/更正/拆分/合并在指定区间找不到既有登记。

## 运行方法

```bash
# 完整测试（题面指定命令）
python3 -m unittest discover -s tests -v

# 主场景演示
python3 -m examples.demo_headline
```

## 核心语义与题面对应

1. **双时点可见性**：每个内部版本带 `[tx_from, tx_to)` 提交区间。
   `as_of` 只选 `tx_from <= hwm < tx_to` 且业务日期落在生效区间内的版本。
   旧版本在被新声明闭合后，对旧 `hwm` 仍然可见，对新 `hwm` 不可见。
2. **意外重叠整笔拒绝**：提交前先两两做矩形相交判定（车位轴与日期轴都
   半开比较，相邻/端点相接不算重叠）；任何重叠直接抛 `OverlapError`，
   提交内容先在副本上演算，失败即回滚。
3. **更正拆分保留每段来源**：新声明与旧版本在二维矩形上重叠时，旧版本
   经矩形差集切成若干残余片段（`kind="clip"`），每段 `source_ids` 指向
   被替换版本；更正/拆分/合并新版本同样记录来源，`lineage()` 可一路
   追溯到初次登记。
4. **拆分/合并声明**：`Split` 在切分点生成互不相交的新段并逐段挂来源；
   `Merge` 的新版本 `source_ids` 包含所有被合并段。

## 主场景（与 `examples/demo_headline.py` 一致，本地合成数据）

1. 提交#1：2026-01-01 起 1–100 号车位登记给「城东运营」。
2. 提交#2：2026-02-01 起整排改名给「市政停车集团」。
3. 提交#3：追溯纠正 31–60 号自 2026-02-01 起仍归「城东运营」，
   原因「2 月划转合同未覆盖 31-60 号，追溯纠正」。

以 45 号车位、业务日期 2026-03-15 的账单为例：

- 高水位 1：归属「城东运营」（只看得到初次登记）；
- 高水位 2：归属「市政停车集团」（看得到整排改名，看不到更正）；
- 高水位 3：归属「城东运营」（追溯更正生效）。

`explain_bill(45, 2026-03-15, old_hwm=2, new_hwm=3)` 给出变化结论与原因；
同笔更正把原记录在车位维度切成 `[1,31)`、`[61,101)` 两个残余片段，
每段保留对原改名版本的来源引用。

## 验证范围

`tests/` 下 28 个 unittest 用例，全部基于本地合成数据：

- `test_headline_scenario.py`（9 个）：主场景全流程、旧水位稳定性、
  更正后片段划分与来源链、条目无缝不重叠覆盖、生效日前不受影响、
  零水位/未登记车位查询、账单双时点解释。
- `test_overlap_and_boundaries.py`（11 个）：车位轴/日期轴重叠整笔拒绝、
  半开边界相邻不算重叠、无目标更正拒绝、失败不消耗高水位与版本号、
  非法车位与日期边界、布尔/负数类型防御、空提交、追溯更正不影响未来
  登记、连续多次更正下每个历史水位结果稳定、重复查询幂等。
- `test_split_merge.py`（8 个）：拆分逐段来源、单归属拆分、非法切分点
  拒绝、合并保留多来源、同批拆分重叠拒绝、对拆分片段再更正的完整
  来源链（register → split → correct）、异构相邻版本拆分时每段只挂
  实际覆盖它的来源。

## 边界与限制

- 车位编号为非负整数，半开区间 `[lo, hi)`，要求 `0 <= lo < hi`。
- 日期为 `datetime.date`，要求 `valid_from < valid_to`；`valid_to=None`
  归一化为开放哨兵 `INF_DATE`。
- 本模块只实现题面规定的防御性判断与双时点映射，不含任何网络、持久化
  或外部服务调用；所有数据均为进程内合成数据。
