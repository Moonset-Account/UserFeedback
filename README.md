# 离线 LLC 缓存集合内存布置模块

把几组互不信任的机密虚机页请求安置到同一主机的合成物理页框上，保证互不信组不会
占用相同的末级缓存（LLC）末级集合 `(slice, set)`，并在可行时最大化保留的自然对齐
连续大页数量。全部输入均为本地合成数据，无任何硬件访问、网络调用或第三方依赖
（仅使用 Python 3.11 标准库）。

## 1. 问题语义（实现所依据的确定口径）

1. **集合号公式**：每个 cache slice 给出若干地址位掩码。物理地址先右移页内行长
   对应的位数得到 `line_word`，再对各掩码分别 `&` 后整体异或，得到该 slice 上的
   集合号：
   `set(slice, addr) = XOR_m ( (addr >> line_bits) & m )`。
   掩码必须落在 `0 .. sets_per_slice-1` 范围内，构造时即校验。
2. **全足迹判断**：每个页框逐缓存行、逐 slice 计算它能触及的全部
   `(slice_id, set_id)` 对（`CacheTopology.footprint`）。**页首颜色
   （首行集合 `head_sets`）相同或不同都不能代替全足迹判断**——同色页的内部行可能
   分叉，异色页也可能在内部行相撞。测试 `test_head_colour_never_replaces_*` 与
   `test_different_head_colours_can_still_collide_on_interior_set` 专门固化这一点。
3. **隔离规则**：两个组若未在同一个 `ImagePolicy` 中共同声明，则互不信任，其全部
   `(slice, set)` 足迹必须不相交；同一共享只读映像策略内的组互信，允许在登记于该
   映像的帧上重合（报告仍会给出相交集合与物理行见证）。
4. **普通页 / 大页**：普通页占一个帧；大页请求占 `huge_page_size /
   normal_page_size` 个帧。只有**自然对齐**（窗口首帧基址 `% huge_page_size == 0`）
   且物理连续、且全部帧满足映像/固定资格的窗口才算“保留大页”；否则大页可降级为
   离散普通帧（固定大页不允许降级）。优化目标是在所有可行分配中使保留大页数最大。
5. **共享只读映像**：登记了 `shared_image` 的帧只能承载声明同一映像的请求；私有
   请求不能使用共享帧；私有帧在任意请求间互斥；同一映像的互信请求可复用共享帧。
   一个共享帧只能承载它登记的那一份映像（映像不匹配即无可用帧）。
6. **固定页**：普通固定页必须落在指定帧；固定大页必须落在以指定帧为首帧的自然对齐
   连续窗口。
7. **候选页框上限 24**，超出在输入校验阶段拒绝。
8. **无解输出**：给出经独立复验的包含最小（inclusion-minimal）互斥请求子集
   `ConflictCore`，区分 `set_conflict`（放宽集合隔离后可解）与 `frame_capacity`
   （放宽隔离仍不可解），并列出两两在任何选择下都无法避开集合重叠的请求对
   `exclusive_pairs`。
9. **物理行见证**：可行报告中任何组间相交，都给出具体的两个物理行地址（各自帧内
   映射到该 `(slice,set)` 的最低对齐行），可用 `CacheTopology.set_index` 直接复算。

## 2. 公开 API

包名 `cache_placement`，两个模块：

### `cache_placement.cache`
- `SliceFormula(slice_id, masks)`：单个 slice 的异或掩码公式（frozen dataclass）。
- `CacheTopology(line_size, sets_per_slice, slices)`：合成 LLC 拓扑。
  - `set_index(address, slice_id) -> int`
  - `head_sets(base) -> dict[slice_id, set_id]`（页首颜色，仅供观察，不用于裁决）
  - `footprint(base, size) -> Footprint`
  - `witness_lines(base_a, size_a, base_b, size_b) -> tuple[WitnessLine, ...]`
- `Footprint`：`by_slice`（slice -> 排序后的集合元组）、`pairs()`、`to_dict()`。
- `WitnessLine(slice_id, set_id, address_a, address_b)`。

### `cache_placement.planner`
- `Frame(frame_id, base, size, shared_image=None)`
- `PageRequest(request_id, group_id, page_type=PAGE_NORMAL, page_count=1,
  fixed_frame=None, image=None)`，`page_type` 取 `PAGE_NORMAL` / `PAGE_HUGE`。
- `ImagePolicy(image, groups)`：声明可共享某只读映像的组（组间由此互信）。
- `PlannerConfig(topology, frames, requests, image_policies=(),
  normal_page_size=4096, huge_page_size=2*1024*1024)`
- `solve(config) -> PlacementReport`，报告字段：
  - `feasible`、`reason`
  - `placements: tuple[RequestPlacement, ...]`，每个含 `frame_ids`、`frame_bases`、
    `retained_huge`、`degraded_huge`、`footprint_pairs`
  - `group_sets`：每组实际占用的 slice -> 集合
  - `intersections: tuple[GroupIntersection, ...]`，含 `shared_sets` 与可复算的
    `WitnessPair`（具体行地址 + 来源请求）
  - `retained_huge_pages`、`total_huge_requests`、`candidate_frames`
  - `conflict: ConflictCore | None`
- 所有报告 dataclass 均提供 `to_dict()` 便于序列化；结果对相同输入确定（有测试固化）。

### 搜索方法
MRV（最少合法走步优先）回溯 + 分支定界：上界为“已保留数 + 尚未决定的大页父请求
数”，与决策池内容解耦，避免降级分支错误剪枝；走步顺序由输入帧序确定，保证可
重复。候选上限 24 帧使穷举在该规模下可证明最优。

## 3. 运行方法

```bash
python3 -m unittest discover -s tests -v
```

在隔离模式（忽略环境变量、不注入当前目录到 `sys.path`）下同样运行，测试文件会
自行把工作区根加入路径：

```bash
python3 -I -m unittest discover -s tests -v
```

无外部依赖，无需安装任何包。

## 4. 验证范围

`tests/test_cache.py`（16 个用例）覆盖：异或集合号手算值、页首颜色、单行/多行全
足迹扫描、同色足迹分叉、高位掩码、行对齐校验、拓扑/掩码/ slice 标识校验、见证行
可复算。

`tests/test_planner.py`（27 个用例）覆盖：

- 正常场景：互不信组不相交安置、固定页钉扎、共享映像互信复用与见证。
- 边界：24 帧上限全容量、25 帧拒绝、空请求平凡可行、物理帧重叠/重复 id/几何不合法
  拒绝、报告确定性、4KB/2MB 生产形状几何冒烟。
- 大页：自然对齐窗口保留、无对齐窗口时降级为互异离散帧、固定大页窗口钉扎与非法
  钉扎、两个可并存窗口的保留数最大化（含独立暴力枚举对账最优值）、容量不足时的
  最小互斥子集。
- 交错与见证：三组两两不相交交错、同首色冲突、异色内部行冲突、帧短缺
  `frame_capacity` 与集合冲突 `set_conflict` 的区分、组占用集合与逐帧重算一致。
- 无解：`ConflictCore.minimal_verified` 为真（子集不可解且移除任一请求即可解，
  由引擎内独立重算断言；开发期另用不共享搜索代码的 `itertools` 暴力枚举对 6 个
  场景的可行性与最大保留数做过对账，全部 MATCH——该临时脚本不属于交付物）。

## 5. 安全边界

本模块只实现题面规定的**防御性**隔离判断（集合不相交、映像资格、帧互斥、对齐
约束、输入校验）。不生成、不执行任何利用/入侵/攻击/规避载荷；不读取凭据、不发起
网络请求、不上传任何材料、不安装依赖。
