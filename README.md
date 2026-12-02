# 词典表前缀索引模块 `dictionary_index`

为数据库词典表提供的**可导入 Python 索引模块**：检索键先做 Unicode
大小写折叠（`str.casefold`）再做 NFC 规范化；按规范化后的码点计算
插入 / 删除 / 替换 / 相邻换位代价（均为 1，换位严格遵守题面的
“两个前缀末两字交叉相等才从两边各截去末两字 +1”规则）；
索引基于共享前缀 Trie 搜索，可整支跳过不可能命中的前缀，并返回
**实际展开的前缀数**供核验；结果按 `(距离, 规范化键, 行号)` 排序，
同键的每一行都可分页翻到；写事务内增删整体提交，已打开的分页游标
继续读取提交前的旧版本（不可变快照 + 版本号的快照隔离）。

- 运行环境：Python **3.11.6**（仅使用标准库：`unicodedata`、`dataclasses`、
  `contextlib`、`threading`，无第三方依赖、不联网）。
- 交付内容：`dictionary_index.py`（模块）、`tests/test_*.py`（48 个用例）、
  `scenario_demo.py`（题面场景可运行复现脚本）。

---

## 1. 运行方法

在本工作区根目录（本 README 所在目录）执行：

```bash
# 运行全部测试（题面指定命令）
python3 -m unittest discover -s tests -v

# 复现题面固定场景并打印实测过程
python3 scenario_demo.py

# 字节码编译自检
python3 -m py_compile dictionary_index.py scenario_demo.py tests/*.py
```

测试通过时末尾输出：

```
Ran 48 tests in ~0.9s

OK
```

> 说明：`python3 -m unittest discover -s tests` 会把当前工作目录加入
> `sys.path`，而每个测试文件也内置了根目录引导，因此从其他目录以绝对
> 路径方式运行同样可以导入模块。

### 与数据库表衔接

模块只依赖 `(行号: int, 原词: str)` 序列，可直接由任意数据库游标结果构建
（下面是标准库 `sqlite3` 的示例，`tests/test_sqlite_integration.py`
对该路径有实测）：

```python
import sqlite3
from dictionary_index import DictionaryIndex

conn = sqlite3.connect("dictionary.db")
rows = conn.execute("SELECT row_id, word FROM dictionary").fetchall()
index = DictionaryIndex(rows)                 # rows: [(10, "CA"), ...]
page = index.search("ca", max_distance=1, limit=2)
print(page.row_ids)                            # [10, 20]
```

索引自身实现题面要求的事务原子提交与游标快照语义；若源数据库发生变更，
可用 `index.replace_all(new_rows)` 原子发布一个新快照版本。

---

## 2. 快速开始（题面场景）

```python
from dictionary_index import DictionaryIndex

index = DictionaryIndex([
    (10, "CA"), (20, "ac"), (30, "AC"),
    (40, "abc"), (50, "cab"),
])

# 查 "ca"，距离上限 1，首页 2 行 -> [10, 20]
page = index.search("ca", 1, limit=2)
assert page.row_ids == [10, 20]
print(page.expanded_prefixes)   # 7：实际展开 7 个前缀（Trie 共 8 个节点）

# 打开页大小 2 的游标，先读首页
cursor = index.open_cursor("ca", 1, page_size=2)
assert cursor.next_page().row_ids == [10, 20]

# 同一写事务内删除 30、插入行 15="CA"，退出时整体提交
with index.transaction() as txn:
    txn.delete(30)
    txn.insert(15, "CA")

# 旧游标仍读原版本：下一页是旧结果的 [30, 50]
assert cursor.next_page().row_ids == [30, 50]

# 新查询顺序：10、15、20、50
assert index.search("ca", 1).row_ids == [10, 15, 20, 50]

# 上限放宽到 2：行 40 "abc" 与 "ca" 的题面距离为 3，仍被排除
cap2 = index.search("ca", 2)
assert cap2.row_ids == [10, 15, 20, 50]
assert 40 not in cap2.row_ids
```

`python3 scenario_demo.py` 的真实输出（节选）：

```
[建表] 行号 -> 原词 -> 规范化检索键(casefold + NFC)
  行  10: 'CA'   -> 'ca'
  行  20: 'ac'   -> 'ac'
  行  30: 'AC'   -> 'ac'
  行  40: 'abc'  -> 'abc'
  行  50: 'cab'  -> 'cab'
  Trie 前缀节点总数（含根）: 8

[查询] query='ca', max_distance=1, page_size=2
  首页行号: [10, 20]
  首页明细: [(10, 'ca', 0), (20, 'ac', 1)]
  本次实际展开前缀数: 7 / 前缀总数 8
  全量排序结果: [(10, 0, 'ca'), (20, 1, 'ac'), (30, 1, 'ac'), (50, 1, 'cab')]

[游标] 旧游标下一页: [30, 50] [(30, 'AC'), (50, 'cab')]

[新查询] query='ca', max_distance=1:
  顺序: [10, 15, 20, 50]
  实际展开前缀数: 7 / 8

[放宽上限] query='ca', max_distance=2:
  顺序: [10, 15, 20, 50]
  行 40 'abc' 与 'ca' 的题面距离 = 3 (>2)，是否命中: False
  实际展开前缀数: 8 / 8
全部题面断言通过 ✔
```

---

## 3. 公开 API

所有公开名字均在 `dictionary_index.__all__` 中导出。

### 3.1 规范化与距离

| API | 说明 |
| --- | --- |
| `normalize_key(word: str) -> str` | `unicodedata.normalize("NFC", word.casefold())`。建表行与查询词都经过同一函数；按返回字符串的码点序列计长与计距。 |
| `edit_distance(a: str, b: str) -> int` | 题面规则的码点级距离（完整 DP 参考实现）。空串、非 BMP 码点均按码点计数。 |
| `validate_max_distance(n) -> int` | 校验距离上限为 `0..3` 的整数；`bool`/浮点/字符串/越界分别抛 `InvalidDistanceError`（它同时是 `ValueError`）。 |

距离递推（`D[i][j]` 为 `a[:i]` 与 `b[:j]` 的距离）：

```
D[0][j] = j, D[i][0] = i
D[i][j] = min(
    D[i-1][j] + 1,                       # 删除
    D[i][j-1] + 1,                       # 插入
    D[i-1][j-1] + (a[i-1] != b[j-1]),    # 匹配 / 替换
)
# 仅当两个前缀末两字交叉相等时追加换位候选：
if i >= 2 and j >= 2 and a[i-1] == b[j-2] and a[i-2] == b[j-1]:
    D[i][j] = min(D[i][j], D[i-2][j-2] + 1)
```

**关键语义**：这是题面明确指定的受限换位规则（最优字符串对齐形式），
换位只能作为两个前缀末尾的一次截短。因此
`edit_distance("ca", "abc") == 3`：两步直觉脚本
`ca →(相邻换位) ac →(插入 b) abc` 中插入发生在换位对之间，
不在该递推可表示的路径内。这正是“上限放宽到 2，行 40 仍排除”的原因，
并有 `tests/test_normalization_distance.py` 中的断言固定。

### 3.2 数据与结果对象

- `Row(row_id: int, word: str, key: str)`（frozen dataclass）：
  一行；`Row.create(row_id, word)` 会自动计算 `key` 并校验行号/词类型。
- `Match(row_id, word, key, distance)`：一条命中；`Match.as_row()` 转回 `Row`。
- `Page(matches: tuple[Match, ...], offset, limit, total,
  expanded_prefixes, total_prefixes, normalized_query, max_distance,
  snapshot_version, has_more)`：分页结果。常用属性：
  - `page.row_ids`：本页行号列表（按全局排序后的页内顺序）；
  - `page.rows`：本页 `Row` 列表；
  - `page.total`：该快照下命中总行数（不是本页条数）；
  - `page.expanded_prefixes` / `page.total_prefixes`：本次搜索实际展开的
    前缀数 / 当前快照 Trie 前缀节点总数（含根前缀 `""`）。
- `ResultCursor`：由 `DictionaryIndex.open_cursor(...)` 创建，
  打开时固定快照并完成全量前缀搜索与排序。方法/属性：
  `next_page() -> Page`（耗尽后返回空页，`has_more=False`）、
  `iter_pages()`、`fetch_all() -> list[Match]`、
  `page_size`、`total`、`offset`、`exhausted`、`closed`、`close()`，
  以及 `expanded_prefixes`、`total_prefixes`、`snapshot_version`。
- `Snapshot(version, rows, trie)`：不可变表版本；一般由索引内部持有，
  测试/高级用法可经 `index._current_snapshot()` 取得（下划线表示内部）。

### 3.3 `DictionaryIndex`

```python
DictionaryIndex(rows: Iterable[Row | tuple[int, str]] | None = None, *,
                version: int | None = None)
```

用 `(行号, 原词)` 元组或 `Row` 序列构建初始快照（默认版本号 1；
空索引版本为给定值或 1 构建空快照）。行号重复抛 `DuplicateRowError`。

读方法：

| 方法 | 说明 |
| --- | --- |
| `search(query, max_distance, *, limit=None, offset=0) -> Page` | 在**当前已提交版本**上做前缀搜索；`limit/offset` 做切片分页（`limit=None` 返回全部命中）。排序恒为 `(distance, key, row_id)`。 |
| `open_cursor(query, max_distance, *, page_size=20) -> ResultCursor` | 打开分页游标，**固定当前快照**；之后的提交不影响该游标。 |
| `brute_force_search(query, max_distance, *, limit=None, offset=0) -> Page` | 不走 Trie 剪枝的全表 `edit_distance` 暴力检索，排序/分页规则与 `search` 相同；主要用于测试交叉核验（`expanded_prefixes=0`）。 |
| `get_row(row_id) -> Row` | 读当前版本单行；不存在抛 `RowNotFoundError`。 |
| `rows() -> list[Row]` | 当前版本全部行，按行号升序。 |
| `version` / `row_count` / `prefix_count` | 当前快照版本号 / 行数 / Trie 前缀节点总数。 |

写方法（所有写都产生**新的不可变快照**并原子切换引用）：

| 方法 | 说明 |
| --- | --- |
| `transaction() -> Transaction`（上下文管理器） | `with index.transaction() as txn:`；`txn.insert(row_id, word)`、`txn.delete(row_id)` 只改事务草稿；正常退出自动 `commit()`，异常自动 `rollback()`。也可显式 `txn.commit()` / `txn.rollback()`（显式提交后上下文退出不会重复发布）。 |
| `insert(row_id, word) -> Row` | 自动提交的单行插入；行号冲突抛 `DuplicateRowError`。 |
| `delete(row_id) -> Row` | 自动提交的单行删除；不存在抛 `RowNotFoundError`。 |
| `replace_all(rows) -> Snapshot` | 用给定行集合单事务原子替换整表，返回新快照。 |

异常层次：`DictionaryIndexError`（基类）→ `DuplicateRowError`、
`RowNotFoundError`；`InvalidDistanceError(DictionaryIndexError, ValueError)`。

---

## 4. 前缀搜索与剪枝的实现口径

1. **Trie**：每个规范化键按码点逐字插入共享前缀树；终端节点挂行号列表
   （同一规范化键对应多行，如 `CA/ca/AC` 规范化后可能同键或近键）。
   每个节点记录深度与子树最大键长。每次提交整体重建 Trie 并生成新
   `Snapshot`；旧快照及其 Trie 不被原地修改，因此旧游标天然持有旧版本。
2. **增量 DP 列**：沿 Trie 下降时维护查询对当前前缀的 DP 列
   `D[:, j]` 与父列 `D[:, j-1]`、祖父列 `D[:, j-2]`；换位候选按题面
   交叉条件使用祖父列。终端节点的 `D[m][len(key)]` 即精确距离。
3. **整支剪枝（保证不漏命中）**，对每个子前缀同时应用：
   - 长度下界：距离不小于码点长度差；子树键长区间与
     `[m-cap, m+cap]` 不相交则跳过；
   - DP 前沿下界：含换位边（列坐标一次最多前进 2）的最短路穿过前缀
     前沿时必经过该节点列 `d` 或其父列 `d-1` 上的某格；若这两列的
     最小值都大于 `cap`，则子树内不可能有命中，整支跳过。
   该剪枝的正确性由 `tests/test_prefix_pruning_random.py` 的
   **2016 组**固定种子随机差分（Trie 搜索 vs 全表暴力 DP）逐组断言。
4. **`expanded_prefixes` 口径**：搜索过程中实际弹出并计算了 DP 列、
   进入处理的 Trie 前缀节点数（含根前缀；被剪枝跳过的子节点不计）。
   它是确定性的，与栈遍历顺序无关；同一查询重复执行数值稳定。
   题面数据上的实测值：cap=1 为 **7/8**（`abc` 叶支在前沿判定处被
   整支跳过），cap=2 为 **8/8**（`abc` 被展开，终端判距 3 不命中）。

---

## 5. 题面要求与实测对照

| 题面要求 | 实测证据（对应测试） |
| --- | --- |
| 行 10=CA、20=ac、30=AC、40=abc、50=cab 建表 | `test_prompt_scenario.py::test_normalized_keys_match_prompt`；demo 打印键映射 |
| 键先 casefold 再 NFC，按码点计距 | `test_normalization_distance.py`（CA/ac/AC→`ca`/`ac`；ß→ss；é 合成分解等价；非 BMP 码点换位=1） |
| 上限 0..3，操作代价 1，受限换位 | `test_normalization_distance.py` 全部距离用例 + 独立参考 DP 交叉核对；越界/类型校验 |
| 查 ca、上限 1、首页两行是 10、20 | `test_first_page_is_10_20_at_cap1`（`[10, 20]`，明细 `(10,d0,ca)`、`(20,d1,ac)`） |
| 排序按距离、规范化键、行号；同键每行可翻到 | `test_prompt_scenario` 全序断言；`test_pagination.py`（乱序 id 的三元组排序、8 行同键页大小 2 不重不漏） |
| 事务内删 30、插行 15=CA 整体提交 | `test_successful_transaction_publishes_all_changes_atomically`、`test_failed_transaction_rolls_back_everything`；场景测试提交后 `version==2` |
| 已打开游标继续读原版本，读到 30、50 | `test_old_cursor_reads_old_version_across_commit`（首页 `[10,20]`→提交→次页 `[30,50]`，原词 `AC`/`cab`；全量仍 `[10,20,30,50]`） |
| 新查询顺序 10、15、20、50 | `test_new_query_order_after_commit_is_10_15_20_50` |
| 上限放宽到 2，行 40 仍排除 | `test_cap2_still_excludes_row40_after_mutation`；`edit_distance("ca","abc")==3` 实测断言；cap2 结果 `[10,15,20,50]` |
| 返回实际展开前缀数供核验 | `Page.expanded_prefixes`；场景实测 7/8（cap1）与 8/8（cap2），并有精确回归断言 |
| 交错情况：新旧游标各自版本 | `test_interleaved_cursors_see_independent_versions`、`test_cursor_pins_snapshot_across_multiple_commits` |
| 数据库表衔接 | `tests/test_sqlite_integration.py` 3 个用例（内存 sqlite 建表/事务/重建与游标隔离） |

---

## 6. 验证范围与方式（如实记录）

已执行的验证（均为本机本地合成数据，未联网、未读取任何凭据、未安装依赖）：

1. `python3 -m unittest discover -s tests -v`：**48 个用例全部通过**
   （Python 3.11.6，macOS Darwin），耗时约 0.9 秒。测试文件：
   - `tests/test_normalization_distance.py`：规范化管线、Unicode 边界、
     距离递推规则、`ca/abc=3` 关键用例、cap 校验；
   - `tests/test_prompt_scenario.py`：题面固定场景端到端与交错；
   - `tests/test_pagination.py`：排序三元组、同键多行分页、offset/limit、
     游标元数据与参数校验；
   - `tests/test_transactions_snapshot.py`：事务提交/回滚原子性、
     重复行号/缺失行错误、游标快照隔离、多提交、读写并发烟雾；
   - `tests/test_prefix_pruning_random.py`：空表、长支剪枝、
     **固定种子 2016 组**随机数据上 Trie 搜索与暴力 DP 的逐组一致性
     （其中 1927 组实际触发剪枝）、2016 次游标全量核对、
     119 行随机表的分页分区不重不漏；
   - `tests/test_sqlite_integration.py`：标准库 sqlite3 内存表接入。
2. `python3 scenario_demo.py`：题面场景完整跑通，末尾断言全部通过，
   输出见第 2 节。
3. `python3 -m py_compile`：全部源文件编译通过。

未覆盖 / 边界说明：

- 本模块是**单进程内存索引**，快照隔离针对本模块的游标与事务；
  不直接连接真实数据库服务，也不做跨进程事务协调。与数据库的衔接方式是
  读取表行后构建/`replace_all`（已用 sqlite3 内存库验证接口形态）。
- 距离上限按题面只接受 `0..3`；更大上限需先扩展题面约定。
- 随机差分使用固定种子与小规模合成词（长度 ≤6、行数 ≤60），用于证明
  剪枝不漏命中与排序/分页正确；未做大规模性能基准或模糊压力测试。
- 并发写事务采用“基于同一快照草稿、提交时原子切换引用”的模型，
  串行化点为索引内的可重入锁；两个并发事务的提交为最后发布者生效，
  题面要求的交错场景（游标 vs 提交）由不可变快照保证。

## 7. 目录结构

```
workspace/
├── dictionary_index.py          # 索引模块（公开 API 全部在此）
├── scenario_demo.py             # 题面场景可运行复现脚本（带断言）
├── README.md                    # 本文件
├── .gitignore
└── tests/
    ├── test_normalization_distance.py
    ├── test_prompt_scenario.py
    ├── test_pagination.py
    ├── test_transactions_snapshot.py
    ├── test_prefix_pruning_random.py
    └── test_sqlite_integration.py
```
