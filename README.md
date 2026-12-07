# 模型集成输出融合模块

对分类树进行版本化管理，把多个成员模型在不同类别顺序、不同粒度（父类 /
叶类）下报出的概率，融合为叶类上的一组归一化非负分布。纯 Python 3.11
标准库实现，无任何第三方依赖，完全离线运行。

## 问题建模

设叶类集合为 `L`，待求分布 `x ∈ R^|L|`。每个模型 `m`（权重 `w_m > 0`）
把自己的每个输出标签映射到请求所固定版本的树节点（叶类或父类）。模型
报出的每条观测 `(节点 c, 概率 p)` 产生一行约束拟合项：子树 `c` 下所有
叶类概率之和应接近 `p`。融合结果为：

```
minimize   Σ_m w_m · Σ_(c,p)∈obs(m) ( Σ_{leaf ∈ subtree(c)} x_leaf − p )²
subject to Σ x = 1,  x ≥ 0
```

- **未报出的类不算零观测**：模型没报出的类不产生任何拟合行，其概率仅受
  归一化约束，而不会被压向 0。
- **最优解不唯一时**：凸二次规划的最优解集为
  `{x ≥ 0 : Σx = 1, Mx = Mx*}`（`M = diag(√w)·A`，`x*` 为任一最优解），
  对每个叶类各解两个小型 LP，给出该叶类在整个最优解集上的取值范围
  `[low, high]`；`unique=True` 表示所有范围退化为点。

## 公开 API

### `fusion.tree`

- `ClassNode(node_id, name, parent=None)` — 树节点；`parent=None` 为根。
- `ClassTree(version, nodes)` — 版本化分类树。校验：唯一根、父节点存在、
  无环、id 不重复。
  - `.version` / `.root` / `.leaves`（按 id 排序的叶类元组）
  - `.subtree_leaves(node_id)` — 子树下全部叶类 id
  - `.is_leaf(node_id)` / `.leaf_index(leaf_id)` / `.name_of(node_id)`

### `fusion.engine`

- `ModelSpec(model_id, version, weight, output_map)` — 模型注册信息；
  `output_map` 把模型自己的输出标签映射到该版本树的节点 id（可为父类）。
- `ModelObservation(model_id, probabilities)` — 单次请求中某模型的输出。
- `FusionRequest(request_id, version, observations)` — **固定版本**的请求。
- `FusionEngine`
  - `register_tree(tree)` / `register_model(spec)`
  - `fuse(request) -> FusionResult`
  - `fuse_batch(requests) -> dict[request_id, FusionResult]`：批处理中各
    请求按各自版本解析，旧请求晚于换版到达也不会套用新类别。
- `FusionResult`：`leaf_ids`、`distribution`（一个最优点）、
  `ranges`（每叶类 `LeafRange(low, high)`）、`unique`。
- 异常：`UnknownVersionError`、`UnknownModelError`、
  `UnknownOutputLabelError`、`DuplicateRegistrationError`、`FusionError`。

### `fusion.solver`

- `solve(rows, targets, weights, n)` — 积极集法求约束加权最小二乘的一个
  最优解。
- `ranges(rows, targets, weights, x_star, n)` — 两阶段单纯形（Bland 规则）
  求最优解集上每个叶类的取值范围。

## 版本语义

节点 id 只在所属版本内有意义。不同版本可复用同一 id 表示不同类别；
引擎按 `(version, model_id)` 注册模型、按 `request.version` 解析树与映射，
因此同编号的新类别永远不会被套用到旧请求的结果上。

## 运行方法

```bash
# 运行全部测试（41 个用例）
python3 -m unittest discover -s tests -v
```

最小使用示例：

```python
from fusion import (ClassNode, ClassTree, FusionEngine, FusionRequest,
                    ModelObservation, ModelSpec)

engine = FusionEngine()
engine.register_tree(ClassTree("v1", [
    ClassNode("root", "root"),
    ClassNode("animal", "animal", parent="root"),
    ClassNode("cat", "cat", parent="animal"),
    ClassNode("dog", "dog", parent="animal"),
    ClassNode("vehicle", "vehicle", parent="root"),
]))
engine.register_model(ModelSpec("detector", "v1", 2.0,
                                {"0": "cat", "1": "dog", "2": "vehicle"}))
engine.register_model(ModelSpec("coarse", "v1", 1.0,
                                {"a": "animal", "v": "vehicle"}))

result = engine.fuse(FusionRequest("r1", "v1", (
    ModelObservation("detector", {"0": 0.6, "1": 0.1, "2": 0.3}),
    ModelObservation("coarse", {"a": 0.9, "v": 0.1}),
)))
print(result.distribution)  # {'cat': 0.64, 'dog': 0.14, 'vehicle': 0.22}
print(result.unique)        # True
```

## 验证范围

全部验证基于本地合成数据，离线执行，不接触任何真实账户、设备或外部
系统：

- `tests/test_tree.py` — 树的构建、子树叶集、非法结构（重复 id、多根、
  悬空父节点、环、空版本）拒绝。
- `tests/test_solver.py` — 求解器：叶级精确拟合、权重偏移、父类观测只
  约束子树和、未报出类不被压零、非负约束生效、无观测退化情形；取值
  范围：唯一解退化为点、父类观测下子类分裂自由、未报出类范围覆盖全部
  剩余概率、无观测时范围为整个单形。关键期望值均手工推导（如双模型
  混合粒度例子的精确解 `(37/70, 23/70, 1/7)`）。
- `tests/test_engine.py` — 端到端融合（手工推导的最优点
  `(0.64, 0.14, 0.22)`）、不同类别顺序对齐、部分上报、注册与请求错误。
- `tests/test_versioning.py` — 版本固定：换版后旧请求仍按旧树融合且结果
  与换版前一致；批处理中 v1/v2 请求交错到达互不串扰；同 id 不同语义
  （v1 的 `n1`=cat，v2 的 `n1`=dog）不混淆。
- 另用 30 组随机合成问题做了临时交叉验证（未入库）：求解器目标值不差
  于 60 等分单形网格暴力搜索的最优值，且所求最优点落在自身给出的取值
  范围内。

已知限制：纯 Python 实现面向中小规模问题（数十叶类、数十观测）；数值
容差约 1e-7。
