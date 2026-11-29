# 介质检查器 · 离线位置表更新模块

介质检查器会交错收到两类回执：

1. **逻辑块校验记录**（`ChecksumRecord`）：某逻辑块的校验和，外加“算这个校验和时实际读到的物理扇区”。读取可以向前跳，因此读集合不必连续。
2. **向前跳过回执**（`SkipReceipt`）：一段物理窗口被“向前跳过”，其中的扇区从未被读取，其中内容未获证明。

本模块用这两类记录维护**离线位置表**：逻辑块 → 物理链的映射、每个逻辑块的健康度、保留修补区的分配与来源，以及一份审计日志。

实现完全离线：只处理调用方传入的纯数据，不读设备、不发网络请求、不落盘。

## 运行

```bash
python3 demo.py                                  # 打印演示报告（JSON）
python3 -m unittest discover -s tests -v         # 运行全部测试
```

要求：Python 3.11+，仅标准库。

## 公共 API

### 数据类型

| 名称 | 说明 |
| --- | --- |
| `Interval(start, end)` | 半开物理区间 `[start, end)`，不可变 |
| `MappedSegment(lba, pba, nblocks, patched_by=None)` | 链上一条 LBA→PBA 连续段；`patched_by` 为补丁槽号 |
| `ReadHead(head_id, frontier, band)` | 读头及其扫描边界；`band` 取 `BAND_A` / `BAND_B`（两类读头） |
| `AccessCheck(lba, nblocks, label="")` | 一次访存检查区间（逻辑） |
| `ChecksumRecord(...)` | 逻辑块校验记录，含代际 `generation` 与被读物理扇区 |
| `SkipReceipt(start, resume, head_id, generation)` | 向前跳过回执，窗口 `[start, resume)` |
| `PatchSlot(slot_id, pba, nblocks)` | 修补区内一个已分配槽 |
| `PatchArea(free=[(start,end), ...], slot_size=1)` | 保留修补区；`plan/commit/snapshot/restore` 支持原子分配 |

`ChecksumRecord` 关键字段：

- `chain`：捕获时的映射链，形如 `((lba, pba, nblocks), ...)`，必须无缝铺满 `[lba, lba+nblocks)`；
- `read_sectors`：实际读到的物理扇区（可含前向跳空）；
- `heads`：产生该记录的读头名；
- `generation`：捕获时位置表代际；
- `digest`：可选稳定 ID，缺省按 `sum:<lba>+<nblocks>@<gen>` 生成。

### 位置表

```python
table = mc.LocationTable(patch_area=None)
table.map_chain(100, [mc.MappedSegment(100, 1000, 3),
                      mc.MappedSegment(103, 1003, 3)])
table.generation            # 当前代际
table.chain(100)            # 当前链（副本）
table.chain_generation(100) # 该块链的代际
table.health(100)           # "verified" | "suspect" | "untracked"
table.defect_windows(100)   # 未获证明的物理窗口
table.to_dict() / LocationTable.from_dict(state)   # 往返序列化
```

`map_chain` 替换链时推进代际并把该块降为 `suspect`（`pending="mapping_changed"`），因此映射一变，旧的验证自动失效、块会出现在复核清单里。`advance_generation()` 用于标记“新一轮扫描开始”。

### 应用函数

```python
mc.apply_observation(table, record, heads=(), access=()) -> ObservationResult
mc.apply_skip(table, receipt, heads=())                  -> SkipResult
mc.apply_backfill(table, area, record, gaps=None)        -> BackfillResult
mc.apply_record(table, record, heads=(), access=())      -> (result, kind)
mc.apply_stream(table, records, heads=(), access=())     -> dict
mc.needs_review(table)                                   -> list[dict]
```

所有应用函数**以返回值表达拒绝**，不抛异常，便于整段交错流顺序处理。

## 语义规则（题面要求逐条对应）

### 1. 先证明当时读到的物理扇区

`apply_observation` 只有在下列全部成立时才认为记录“被证明”：

- 记录声明的链与**当前**链逐 LBA 完全一致（否则 `refused/chain_mismatch`）；
- 记录的 `generation` 不早于该块当前链代际（否则 `refused/chain_stale`）；
- 每个被声称读取的物理扇区都在该块的链上（否则 `refused/read_outside_chain`）；
- 每个被读扇区都在某个具名读头的扫描边界之内（否则 `refused/outside_scan_boundary`）；
- 若给出访存检查区间，则区间覆盖的逻辑块必须都被读到（否则 `suspect/access_check_not_read`）；区间与该记录无交集则 `refused/no_access_check_overlap`；
- 记录不能声称读过一个**同代或更新代际**的跳过回执已声明“未读”的扇区（否则 `refused/read_contradicts_skip`）。

### 2. 只有与当前映射链吻合才更新健康度

- 链一致且全链扇区都被证明 → `verified`，清空缺陷窗口；
- 链一致但存在未读扇区（前向跳空）→ `suspect`，未读窗口记入缺陷窗口；
- 链不吻合 / 代际落后 / 读集越界 → `refused`，**健康度不变**，仅登记待复核原因；
- 已处理过的同一记录再次到达 → `duplicate`，不重复证明（一次校验只作一次证据）；
- 代际早于该块上次已应用观测 → `superseded`，不改健康度。

### 3. 一次补记可以覆盖多段

`apply_backfill` 的 `gaps` 默认取“记录未读到的逻辑块”，可跨多条映射段。分配时：

- 相邻 LBA 缺口在逻辑上合并为一次连续分配（即使它们落在不同物理段）；
- 分配在模拟空闲表上进行，整条记录放不下则 `refused/insufficient_patch_space`，位置表与修补区**均不变**（原子性）；
- 记录代际落后或链不吻合时同样整体拒绝。

### 4. 已修补子段保留来源

若缺口覆盖到已带 `patched_by` 的子段，该子段原样保留，其槽号与来源记录写入 `kept`，不消耗新槽；只有裸段才分配新槽，来源记为本次记录的 `record_id`。

### 5. 同一记录重放不重复分配

`record_id` 已在该表应用过时返回 `already_applied`，`slots` 为空，修补区与链完全不变（测试对整表 `to_dict` 做等值断言）。

### 6. 仍需复核的逻辑块

`needs_review` 列出满足任一条件的块：健康度非 `verified`、链代际已超过上次验证、存在未获证明的缺陷窗口、存在待处理原因（被拒/被跳过的记录）。返回字段含 `lba / health / chain_generation / verified_at / reasons / defect_windows / chain`。

## 演示：跨两段旧校验迟到

`python3 demo.py` 复现题面场景：

- 逻辑块 100 的六个子块分布在两段：PBA `1000..1003` 与 `1003..1006`；
- 代际 1 捕获一条校验记录，只读到 `1002` 与 `1005`（中间 `1003..1005` 前向跳过）；
- 随后映射把第二段挪到 `1010..1013`，旧记录迟到送达；
- 交错中还收到一条 `[1003, 1005)` 的跳过回执。

输出要点：

- 旧校验 `refused`，原因 `chain_stale`；
- 块 100 健康度 `suspect`，出现在 `needs_review`，原因为 `health_suspect`、`mapping_changed_since_verification`、`pending:late_checksum:chain_stale`；
- `still_needs_review = [100]`。

## 验证范围

`tests/` 共 44 个用例，全部基于本地合成数据，覆盖：

- **区间/链基础**：反向区间拒绝、零长区间、合并与相交、布尔不当整数、链必须无缝铺满、同链重映射为 no-op；
- **观察正常路径**：全读验证；前向跳空降级并记录缺陷窗口；读集越界拒绝；超出读头边界拒绝；未知读头报错；
- **观察边界/交错**：迟到记录不改健康度；代际落后拒绝；同代链不匹配拒绝；重复记录只证明一次；访存检查区间未覆盖、无交集、全覆盖三种结果；
- **跳过回执**：切割即降级；验证后跳过仍降级；旧代跳过不覆盖新代重读；
- **补记**：跨两物理段填充、默认缺口推导、相邻缺口合并、重放零分配、已修补子段保来源、空间不足原子回滚、代际落后拒绝、越界缺口拒绝；
- **集成**：校验/跳过/校验交错顺序、双块健康度不串扰、多段补记后状态持久化往返；
- **持久化**：健康度与复核清单往返一致，非法状态被拒绝。

无法实测的部分：题面未给出真实设备格式、真实读头编号或修补区物理布局，因此上述行为均以本地合成数据验证，未与任何真实介质对照。
