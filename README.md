# Whiteboard Replay Exporter

一个仅依赖 Python 标准库的白板绘制回放导出库。它把“带作者的画笔/橡皮操作 + 撤销后分叉的版本树 + 按笔迹来源撤回许可”编译成可解码、可逐分支核对、并按给定字节费用优化的回放表达式。

运行环境：Python 3.11.6（代码使用 `from __future__ import annotations` 与标准库 `dataclasses`、`json`、`itertools`、`unittest`）。不需要安装第三方依赖，不访问网络。

## 1. 题面要求与实现对应

| 题面要求 | 实现位置与行为 |
| --- | --- |
| 小幅点阵、带作者的画笔与橡皮 | `replay_export/model.py`：`GridSpec`、`Stroke`、`BrushOperation`、`EraseOperation`、`DotMatrix` |
| 撤销后另画形成版本树 | `VersionTree` / `VersionNode`：节点的 `parent_id` 表示撤销后停留的旧版本，新操作作为该父节点的子节点；校验唯一根、缺失父节点和环 |
| 许可绑定笔迹来源 | `PublicationPolicy(revoked_stroke_ids=...)` 只按原始 `Stroke.stroke_id` 过滤；重编号发生在过滤之后 |
| 后来的橡皮按当时实际命中的笔迹编号擦除 | `replay/replay_tree()` 在每个橡皮执行前按当前层占用做几何命中，生成 `EraseHit.hit_stroke_ids`；不接受外部预先指定的目标编号 |
| 被撤回笔迹上方的公开笔迹仍可撤销 | 权限投影只保留获准层；`PublicBrushStep` / `PublicEraseStep` 和关键帧都可沿版本树重放。测试覆盖从 `v3` 回到 `v2` 时公开覆盖笔迹消失、底层仅显示获准笔迹 |
| 任意公布分支来回走，每个停留点等于当时获准笔迹合成 | `decode_archive()` 计算全部节点状态与点阵；`BranchPlayer` 支持 `next()` / `previous()` / `seek_version()`；`verify_archive()` 逐条 root-to-node 路径比较层掩码、坐标/颜色/作者 |
| 导出数据只能含获准笔迹及其坐标 | 归档只从 `CompiledPublication.allowed_ids` 和公开步骤/关键帧生成；`verify_archive(..., privacy check)` 检查撤回 ID 不出现在归档文本，且所有解码坐标都属于获准笔迹坐标集合 |
| 共同前缀共享关键帧、重编号、合并相邻操作 | 同一版本节点只有一个归档表示，天然被所有后代分支共享；优化器比较 compact/source ID；相邻 delta 边组成 `BlockPlan` |
| 关键帧保留后续撤销需要的层，层数计费 | keyframe 保存该节点所有非空公开层；`ByteCostTable["keyframe_header"]` 与 `["keyframe_layer"]` 分别计关键帧和层数费用 |
| 给定每种编码字节费用、最多 12 版本，求最小表达 | `optimize_expression()` 穷举模式与 ID 方案；12 个版本、11 个非根节点时最多评估 `2^11 × 2 = 4096` 个候选 |
| 两条分支当前画面相同、撤销后公开层不同 | `scenarios.same_picture_branch_tree()` 构造共享黑点、左右不同层被各自末端橡皮清除的分支；测试断言两个末端视觉键相同，回退后分别露出蓝色 `(0,0),(1,0)` 与橙色 `(4,0),(5,0)` |

## 2. 快速开始

```python
from replay_export import (
    ByteCostTable,
    PublicationPolicy,
    VersionTree,
    VersionNode,
    BrushOperation,
    Stroke,
    EraseOperation,
    GridSpec,
    export_publication,
    BranchPlayer,
)

grid = GridSpec(width=8, height=4)
tree = VersionTree(
    grid=grid,
    nodes=(
        VersionNode("v0", None, None),
        VersionNode(
            "v1", "v0",
            BrushOperation("op-1", Stroke("s-base", "alice", ((0, 1), (1, 1)), "#1f77b4")),
        ),
        VersionNode(
            "v2", "v1",
            BrushOperation("op-2", Stroke("s-secret", "bob", ((1, 1), (2, 1)), "#d62728")),
        ),
        VersionNode(
            "v3", "v2",
            BrushOperation("op-3", Stroke("s-cover", "alice", ((1, 1), (2, 1)), "#2ca02c")),
        ),
        VersionNode(
            "v4", "v3",
            EraseOperation("op-erase", "carol", ((1, 1), (2, 1))),
        ),
    ),
    root_id="v0",
)

policy = PublicationPolicy.revoke("s-secret")
result = export_publication(tree, policy)

assert result.verification.ok
print(result.optimization.best_bytes)       # 给定费用表下的最小费用
print(result.plan.modes)                     # 每个版本选择 delta/keyframe/inherit
result.write_json("replay-export.json")      # 写 JSON-safe 归档

player = BranchPlayer.for_path(result.decoded, tree.path_to("v3"))
player.seek_version("v3")
print(player.matrix.render())
player.previous()                            # 回到 v2：公开覆盖笔迹可撤销
print(player.version_id, player.matrix.visual_key())
```

也可以从 JSON 文件重新解码并独立核对：

```python
from pathlib import Path
from replay_export import archive_from_json, decode_archive, verify_archive

archive = archive_from_json(Path("replay-export.json").read_text(encoding="utf-8"))
decoded = decode_archive(archive)
report = verify_archive(archive, result.compiled, decoded)
assert report.ok
```

`export_publication()` 默认已经执行解码和全分支核对；若不一致会抛出 `ExportVerificationError`。

## 3. 公开 API

### 输入模型

- `GridSpec(width: int, height: int)`：校验正尺寸和坐标边界。
- `Cell = tuple[int, int]`：`(x, y)`，`x` 向右、`y` 向下。
- `Stroke(stroke_id, author, cells, color="#000000")`：不可变笔迹源记录。
- `BrushOperation(operation_id, stroke)`：画笔边。
- `EraseOperation(operation_id, author, cells)`：橡皮 footprint；命中编号由回放引擎计算。
- `VersionNode(version_id, parent_id, operation)`：根节点 `parent_id=None, operation=None`。
- `VersionTree(grid, nodes, root_id="v0")`：校验 ID 唯一、父节点存在、无环、操作坐标在点阵内；提供 `path_to()`、`all_paths()`、`leaf_paths()`、`children_map()`。
- `PublicationPolicy(revoked_stroke_ids=frozenset(...))` 或 `PublicationPolicy.revoke(*ids)`。

### 编译与回放

- `replay_tree(tree) -> ReplayResult`：计算每个版本的 `CanvasState`、橡皮命中和笔迹注册表。
- `compile_publication(tree, policy=None) -> CompiledPublication`：生成过滤后的 `public_states`、`public_steps`、`matrices` 和 `export_id_map`。
- `apply_public_step(state, step)`：应用编译后的公开转换。
- `CanvasState.masks[stroke_id]` 是该层仍占有的格子；`order` 是从底到顶的绘制顺序。
- `DotMatrix.visual_key()` 返回排序后的 `(x, y, color)`，用于判断“画面相同”；`Pixel` 还保留作者和归档层引用。

### 编码与费用

坐标编码由 `CoordinateCodec` 表示：

- `absolute`：每个点保存 `[x, y]`。
- `delta`：首点绝对坐标，后续点保存相邻差分。
- `rle`：按行把格子集合编码为 `(y, start_x, length)` 水平游程。

`encode_coordinates()` / `decode_coordinates()` 是 JSON-safe 的；RLE 表示集合，解码后不保留原始笔画点顺序，delta/absolute 保留顺序。

`ByteCostTable(prices={...})` 接收非负整数费用并与默认价格合并。默认计费键包括：

| 键 | 计费对象 | 默认费用 |
| --- | --- | --- |
| `archive_header` | 归档固定容器 | 16 |
| `version_record` | 每个非根版本拓扑记录 | 1 |
| `stroke_record` | 每条获准笔迹字典记录 | 2 |
| `text_byte` | 作者/颜色/橡皮作者 UTF-8 字节 | 1 |
| `block_header` | 一个相邻操作合并块 | 2 |
| `operation_record` | 一个 delta 操作 | 1 |
| `keyframe_header` | 一个关键帧 | 5 |
| `keyframe_layer` | 关键帧保存的一个非空公开层 | 1 |
| `compact_id` | 一个紧凑编号引用 | 1 |
| `source_id_byte` | 源 ID 方案中每个 ID 字符引用 | 1 |
| `absolute_cell` | 一个绝对坐标点 | 2 |
| `delta_cell` | 一个额外差分点 | 2 |
| `rle_run` | 一个 RLE 游程 | 3 |
| `codec_tag` | 一个坐标序列编码标记 | 1 |

费用模型统计的是“给定编码单价下的表达费用”；`ExportResult.archive_byte_length` 另外给出规范 JSON 归档的实际 UTF-8 字节数。

### 优化与导出

- `optimize_expression(compiled, costs=None, max_versions=12) -> OptimizationResult`
  - 枚举每个有效版本的 `delta` / `keyframe`；无公开效果的撤回/空擦除节点还考虑 `inherit` / 显式 `delta`。
  - 枚举 `renumber=True`（紧凑编号）与 `renumber=False`（源 ID）。
  - 每个坐标序列独立选择费用最低的 codec。
  - 固定模式下，非负 `block_header` 使所有合法的相邻 delta 链合并都不会更差，因此构造最大链块。
  - 返回 `plan`、`best_bytes`、`baseline_bytes`（紧凑 ID、全 delta、不合并）和 `candidates_evaluated`。
- `build_plan(...)`：手动构造一个带完整费用明细的计划。
- `build_archive(plan, compiled, cost_prices=None)`：渲染 JSON-safe 归档。
- `archive_to_json()` / `archive_from_json()` / `write_archive()`。
- `decode_archive(archive) -> DecodedArchive`：重建所有版本状态和点阵。
- `verify_archive(archive, compiled, decoded=None) -> VerificationReport`：逐路径核对并执行隐私检查。
- `BranchPlayer(decoded, path)`：分支来回播放。
- `export_publication(tree, policy=None, costs=None, max_versions=12, verify=True) -> ExportResult`：端到端入口。

## 4. 本地合成验证

测试目录：`tests/`。运行题面要求的命令：

```bash
python3 -m unittest discover -s tests -v
```

最近一次实际执行结果：

```text
Ran 20 tests in 5.582s

OK
```

测试覆盖：

1. `tests/test_codec_model.py`：三种坐标 codec 往返、RLE 游程、网格边界、缺失父节点/环/越界校验。
2. `tests/test_replay_semantics.py`：
   - 主分支橡皮在 `v4` 实际命中 `("a-base", "b-revoked", "a-cover")`；
   - 分叉橡皮在 `v5` 只命中 `("a-base",)`；
   - 撤回 `b-revoked` 后投影不含其 ID/坐标/红色点阵；
   - 公开覆盖笔迹 `a-cover` 可从 `v3` 退回 `v2`；
   - 两条同画面分支回退后分别露出不同公开层；
   - 编译后的公开步骤可独立重放出相同状态；
   - JSON 文本不含撤回 ID，隐私检查通过。
3. `tests/test_optimizer.py`：
   - 12 版本链恰好评估 4096 个候选；
   - 超过 `max_versions=12` 被拒绝；
   - 高关键帧费用选择全 delta 且合并成一个链块；
   - 自定义零坐标/低关键帧费用下全关键帧方案费用精确为 77；
   - 高紧凑 ID 费用可使优化器选择源 ID；
   - 费用明细之和等于总费用，非法负价格被拒绝。
4. `tests/test_archive_export.py`：
   - JSON 写盘、重载、逐分支验证；
   - 源 ID 编码归档仍不含撤回笔迹；
   - 全关键帧自定义计划可渲染和解码；
   - 归档可被标准 `json` 序列化。

可运行演示并重新生成 `examples/` 下的合成归档：

```bash
python3 -m replay_export --write-examples --cheap-keyframes
```

演示实际输出的关键结果为：

```text
permission / eraser / branch undo: verified=True, minimum cost 86, baseline 99, candidates 64
same tip picture / different undo layers: verified=True, minimum cost 105, baseline 113, candidates 64
twelve-version exhaustive boundary: verified=True, minimum cost 250, baseline 270, candidates 4096
shared prefix and mixed branches: verified=True, minimum cost 137, baseline 145, candidates 128
custom cheap-keyframe table: verified=True, minimum cost 77, all keyframes
DEMO_RESULT: OK
```

`examples/` 中的 JSON 仅来自本地合成数据；它们不是真实白板数据，也未访问任何网络或凭据。

## 5. 设计边界与复核说明

- 几何命中以离散格子相等为准；若输入是连续笔画，调用方可先用 `replay_export.codec` 或自行光栅化为点阵单元。库内不包含网络、上传、凭据读取或任何攻击/规避逻辑。
- 导出归档是权限过滤后的发布数据；内存中的 `CompiledPublication.replay` 仍保留完整源回放以供核对。发布时应使用 `result.archive` / `result.json_text` / `result.write_json()`，不要把内部 `compiled.replay` 直接当作导出文件。
- 优化器在题面限定的表达式语法和费用模型内穷举；自定义价格可改变最优编码，但解码和逐分支正确性由同一套 `verify_archive()` 断言保护。
- 本 README 中的测试结果来自本工作区实际执行；若修改代码后重新运行，应以最新 `unittest` 输出为准。
