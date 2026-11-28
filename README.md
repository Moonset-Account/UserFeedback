# 列式内存库：字典归并与游标层

多批数据各自用局部字典编号；后台归并（merge）把各批改写到全局字典。本仓库实现归并
过程与游标层，并给出局部字典可回收时刻的精确刻画（含证明）与三类交错场景的读取
顺序重放。纯标准库，Python 3.11.6。

## 模型

- **版本**：`Store.version` 单调递增。追加批、删除行、归并中每一批的改写各推进一次
  版本。
- **字典纪元（epoch）**：每批维护一条纪元链 `(dictionary, codes, from_version)`。
  纪元 `i` 对满足 `from_version_i <= v < from_version_{i+1}` 的读者版本 `v` 有效。
- **读者**：`open_cursor()` 在打开时刻钉住当前版本，逐批解析该版本可见的纪元；
  打开后追加的批对其不可见（快照语义）。
- **删除**：`delete()` 记录 `(version, positions)`，版本 `v` 的读者跳过所有
  `delete_version <= v` 的位置；老读者不受其后的删除影响。
- **编号外借**：`Cursor.next()` 返回 `CodeRef`（编号 + 所属纪元），并把该纪元的
  `borrowed` 计数加一；`decode()` / `release()` 时减一。已外借编号保持旧意义——
  即使归并已改写该批、甚至游标已关闭，解码仍走借出时的纪元。

## 字典排序规则

全局字典按**读者快照中解码出的逻辑值**排序赋号（`sort_key`）：
`NULL < 数值 < 字符串`，空串是普通字符串，排在 `NULL` 之后、非空串之前。
同一逻辑值在全局字典里只有一个编号（`set` 去重）；`NULL` 哨兵与 `""` 永远不同号。
归并的输入是各批**当前纪元的字典解码值**，而非原始外部输入，因此归并前后任何读者
的解码视图不变（有测试 `test_merge_preserves_decoded_view_for_every_row` 验证）。

## 公开 API

| 名称 | 说明 |
| --- | --- |
| `NULL`, `is_null(v)` | 缺失值哨兵（单例），与 `""` 区分 |
| `sort_key(v)` | 全局字典的逻辑值排序键 |
| `LocalDictionary(values)` | 局部字典，`encode(v)`/`decode(code)`/`values`，按出现顺序赋号 |
| `GlobalDictionary(values)` | 全局字典，同一逻辑值唯一编号，按逻辑值排序赋号 |
| `Store()` | 存储；属性 `version`/`batches`/`readers`/`events`/`reclaimed` |
| `Store.append_batch(values) -> batch_id` | 追加一批原始值（建局部字典） |
| `Store.delete(batch_id, positions)` | 记录删除位置（带版本） |
| `Store.merge(fail_after=None) -> [batch_id]` | 逐批改写为全局字典；`fail_after` 模拟归并打断，抛 `MergeInterrupted` |
| `Store.open_cursor() -> Cursor` | 在当前版本打开游标 |
| `Store.can_reclaim(batch_id, epoch_index) -> bool` | 回收判定（见定理） |
| `Store.reclaim() -> [(batch_id, epoch_id)]` | 回收所有可证已死的纪元 |
| `Cursor.next() -> CodeRef | None` | 借出下一个可见编号（跳过删除行） |
| `Cursor.decode(ref) -> value` | 按借出时的旧意义解码（可晚于归并、可晚于关闭） |
| `Cursor.release(ref)` | 放弃一个外借编号（不解码） |
| `Cursor.close()` / 上下文管理器 | 解除版本钉住；未解码的外借编号仍有效 |
| `MergeInterrupted.rewritten` | 打断前已改写的批列表 |

## 运行方法

```bash
cd <workspace>
python3 -m unittest discover -s tests -v
```

## 局部字典回收定理（何时能回收每个局部字典）

设批 `b` 的纪元链为 `e_0, …, e_k`，起始版本 `f_0 < … < f_k`。版本为 `v` 的游标在批
`b` 上解析出的纪元是满足 `f_i <= v < f_{i+1}` 的 `e_i`（`i = k` 时上界为无穷）。

**引理 1（产生）**：引用 `e_i` 的 `CodeRef` 只能由版本落在 `[f_i, f_{i+1})` 的游标
在 `next()` 中产生；即只可能存在于“仍有版本 `< f_{i+1}` 的注册读者”期间。

**引理 2（消耗）**：`CodeRef` 只在未解析时触及 `e_i.dictionary`。`next()` 恰好把
`borrowed` 加一，`decode()`/`release()` 恰好减一，且 `CodeRef` 只能解析一次
（实现中有 `resolved` 守卫），故 `borrowed > 0` ⟺ 存在未解析的外借编号。

**定理**：旧纪元 `e_i`（`i < k`）可回收，当且仅当

1. 它已被后续纪元取代（`i < k`，当前纪元永不可回收）；
2. 所有注册读者的版本 `>= f_{i+1}`（没有读者还能解析到它）；
3. `borrowed(e_i) == 0`（没有未解码/未释放的外借编号）。

**证明**：
*充分性*——由条件 2 与引理 1，任何活跃游标都不可能再产生指向 `e_i` 的引用（未来
打开的读者版本只会更大）；由条件 3 与引理 2，现存引用为零。`e_i.dictionary` 从此
无任何可达路径，回收安全。
*必要性*——若条件 2 不成立，存在版本 `v < f_{i+1}` 的读者，它尚未扫过批 `b` 时调用
`next()` 就会拿到 `e_i` 的编号（`test_old_reader_keeps_old_code_meaning` 展示了这种
读取）；若条件 3 不成立，某个外借编号稍后会 `decode()` 并观察 `e_i.dictionary`
（`test_decode_after_close_still_works`）。两种情况下提前回收都会被观察到，故每个
条件都不可缺。∎

`Store.can_reclaim()` 逐字实现条件 1–3，`Store.reclaim()` 是唯一退役纪元的入口；
`Cursor.decode()` 对已退役纪元会抛错（哨兵），测试证明在所有重放交错中该哨兵从未
触发，且 `reclaim()` 回收的恰好是可证已死的纪元。

## 读取顺序重放（`tests/test_replay.py`）

`Store.events` 记录结构化事件流，三个测试逐事件断言完整顺序：

1. **删除行**（`test_event_log_of_scan_with_deletes`）：`append → delete → open →
   code/decode 与 skip 交错 → eof → close`，验证删除位置被跳过且其余行顺序不变。
2. **归并打断**（`test_event_log_of_interrupted_merge_then_completion`）：
   `merge(fail_after=1)` 抛出 `MergeInterrupted` 后，混合态读者读到批 0 的全局编号
   与批 1、2 的局部编号（事件中含各自纪元 id），再次 `merge()` 后全部转为全局编号，
   解码值全程不变。
3. **迟到解码重叠**（`test_event_log_of_borrow_merge_late_decode`）：老读者借出局部
   编号 → 归并 → 新读者借出同一行的全局编号（号码不同）→ 老读者迟到解码仍得旧意义
   → 双方关闭后局部纪元被回收。事件种类序列为
   `append, open, code, merge-batch, merge-done, open, code, decode, decode,
   close, close, reclaim`。

## 验证范围

实测覆盖（38 个用例，全部通过）：

- 字典层：`NULL` 单例、与 `""` 区分、局部/全局字典编解码往返、全局去重与排序。
- 归并：同一逻辑值跨批同号、晚开读者用新编号、老读者与已外借编号保持旧意义、
  归并前后解码视图不变、打断后的混合态一致性与续归并、幂等性、版本化删除。
- 游标：跨批顺序、删除跳过、快照隔离（后追加批不可见）、先借后解、重复解码/跨
  游标解码/关闭后迭代均报错、关闭后迟到解码仍正确。
- 回收：定理三条件的充要性逐项验证、打断后仅已完成批可回收、回收幂等、
  多交错下“解码永不遇到已回收纪元”。

边界与限制：单线程、归并同步执行（打断用 `fail_after` 模拟崩溃点）；删除为版本化
墓碑，不做物理压缩；全局字典包含已删除行的值（安全超集，不影响正确性）；支持
`str`/`int`/`float`/`NULL` 类型的值。所有验证均基于本地合成数据，未访问任何外部
系统。
