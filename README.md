# 裂边拼合取证库 `fragment_match`

档案室同一批纸件碎片的裂边拼合核对工具。输入双面片号、可选翻面朝向、
各边齿形序列与保存完好的纸面横线交点，在整数网格上枚举最多八片碎片的
拼合，按“匹配齿数最大、无法解释横线最少”双目标求最优，并判定指定接缝
在全部最优拼法中是必然、可选还是被排除，返回可重画的布局见证，同时消去
整体平移与直角旋转造成的假多解。

## 运行环境

- Python 3.11.6，仅使用标准库，无第三方依赖，无需联网。
- 所有数据均为本地合成，不读取凭据、不访问真实目标、不上传材料。

## 目录结构

```
fragment_match/
  model.py      碎片/齿形/横线数据模型与输入校验
  geometry.py   格子边拓扑、翻面/直角旋转、布局规范化指纹
  edges.py      两条边的反向吻合局部判定
  solver.py     DFS 枚举、双目标优化、接缝地位判定
  witness.py    ASCII 重画与见证 JSON 往返
  io_json.py    碎片集合 JSON 读写
  synthetic.py  本地合成场景
scripts/
  generate_fixtures.py  把合成场景写入 data/
tests/
  test_model_edges.py  模型与边对判定
  test_geometry.py     朝向变换与规范化
  test_solver.py       枚举求解、双目标与接缝地位
  test_io_json.py      JSON 往返
data/                  生成的合成 JSON 夹具
```

## 公开 API

### 数据模型

- `Piece(piece_id, width, height, teeth=None, markers=(), cells=None)`
  - `teeth`：`{"north"|"east"|"south"|"west": [int | None, ...]}`。
    整数为齿形类别，`None` 表示该位置缺齿，缺齿是通配位，可与任意齿形
    （含另一侧缺齿）配对。
  - `Marker(side, offset, label)`：纸面横线与边的交点；`offset` 闭区间
    `[0, 边长]`，同一 `label` 的横线才允许跨缝对接。
  - `cells`：可选的非矩形整数网格轮廓（四连通格子集合），缺省为整块
    `width × height` 矩形。
  - `Piece.rectangle(...)`：矩形碎片便捷构造；`Piece.to_dict/from_dict`
    支持普通字典往返。
- 边序列方向按绕碎片逆时针的边界走向记录（north 西→东、east 北→南、
  south 东→西、west 南→北），因此物理贴合的一对边在序列中方向相反。

### 朝向与几何

- `orient_piece(piece, rotation=0, flipped=False) -> OrientedPiece`：
  翻面 + 90 度倍数旋转，齿形与横线绑定格子边一起变换。
- `all_orientations(piece)`：枚举 8 种朝向，签名完全等价的朝向自动折叠。
- `canonical_layout_key(placed_list)`：消去整体平移与四种直角旋转后的
  规范化指纹；整体镜像不参与（翻面差异保留为真实多解）。
- `PlacedPiece`、`LayoutWitness`、`Segment`：布局见证数据结构。

### 边对判定

- `evaluate_edge_pair(piece_a, side_a, piece_b, side_b) -> EdgePairResult`
  返回匹配齿数、缺齿位置、冲突位置、对齐/无法解释横线数与兼容性。

### 求解

- `solve(pieces, *, query_seams=None) -> SolutionResult`
  - 接受 1..8 片，片号必须唯一。
  - DFS 沿所有暴露边枚举放置，剪去格子重叠、非空齿冲突与横线 label 冲突。
  - 双目标按字典序：先最大化 `matched_teeth`，再最小化
    `unexplained_markers`。
  - `SolutionResult.feasible`、`matched_teeth`、`unexplained_markers`、
    `witness_count`、`witnesses`、`seam_statuses`、`states_explored`。
- `classify_seam(result, piece_a, piece_b) -> SeamStatus`
  - `SeamStatus.MANDATORY`：每个最优解都含该接缝。
  - `SeamStatus.OPTIONAL`：部分最优解含、部分不含。
  - `SeamStatus.EXCLUDED`：没有任何最优解含该接缝。

### 见证与持久化

- `render_ascii(witness) -> str`：可重画的 ASCII 网格与评分。
- `witness_to_json / witness_from_json`：见证 JSON 往返。
- `load_pieces(path) / dump_pieces(pieces, path)`：碎片 JSON 读写。

## 运行方法

```bash
# 生成合成夹具到 data/
python3 scripts/generate_fixtures.py

# 运行全部测试（题目指定命令）
python3 -m unittest discover -s tests -v
```

## 验证范围

全部结论均由本地合成数据与实际执行断言支持，共 41 个测试：

- 模型与输入：尺寸/片号/齿长校验、连续缺齿、marker 边界与重复点位、
  非矩形轮廓四连通、冻结 dataclass 与字典往返。
- 边对规则：反向序列吻合、同向错位冲突、缺齿通配、横线按反转偏移对齐、
  孤儿/错标横线、边长不一致拒绝。
- 几何变换：四种直角旋转循环、包围盒归一、8 朝向枚举与等价折叠、
  L 形内部边不生成接缝、平移/旋转规范化消假解、镜像不被错误合并。
- 求解器：
  - 单片可行且无接缝；两片正常拼合的必然接缝与连续横线。
  - 连续缺齿通配但实齿仍需吻合。
  - 孤儿横线计入无法解释但不阻断拼合；横线 label 冲突封死接缝。
  - 非空齿集合互斥时无可行拼法。
  - 三片双接口局面下 A-B、A-C 必然，B-C 被排除。
  - 2×2 四片绕回闭合、内部互不重叠、四条接缝全部计齿。
  - 四片完全相同：唯一自由形状（2×2 方块）下 24 种片号标注，
    平移/旋转假解已消去。
  - 八片唯一链条：7 接缝 7 齿、零无法解释横线，翻面镜像保留为 2 个见证。
  - L 形非矩形轮廓保持单连通、内部无接缝、周长边段数正确。
  - 双目标字典序：齿匹配优先于横线惩罚。
  - 超过 8 片、重复片号、未知查询接缝均被拒绝。
- 见证：ASCII 渲染、JSON 往返后与原见证相等。
- JSON：包装对象与裸数组两种顶层格式均可读回。

## 已知边界

- 上限 8 片；超出直接抛 `ValueError`。
- 只支持整数网格轮廓与 90 度倍数旋转/单面翻面，不支持任意角度或连续变形。
- 横线连续性按边端点 `label` 一致判定；无法解释数按“世界点 + label”
  去重统计。
