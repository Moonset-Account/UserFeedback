# 退役规划模块（XOR 条带 / GF(2)）

本模块为合规员提供一个纯 Python 标准库实现：输入二进制系数矩阵、设备销毁成本、
必须保留的线性查询和目标列，输出成本最低的**整机销毁集合**，并附上：

- 每条留存查询相对于剩余条带的 GF(2) 重建系数；
- 一对合成原始样例 `sample_a / sample_b`：二者产生的剩余条带完全相同，但目标列
  取值不同；
- 对查询系数、矩阵等式和反例性质的程序化校验结果。

所有数据均为本地合成数据；模块不访问网络、不读取凭据、不连接真实账户或设备，
也不生成攻击或利用代码。

## 1. 数学模型

将二进制系数矩阵记为 `A`，约定：

- `A[s][c]` 是第 `s` 条条带对原始记录第 `c` 列的 XOR 系数；
- 一行对应一条条带，一列对应一个原始记录列；
- 对原始样例 `x ∈ {0,1}^n`，条带值为

  ```text
  y_s = Σ_c A[s][c] · x_c (mod 2)
  ```

设备 `d` 持有一组条带行号 `D_d`。销毁设备意味着整组 `D_d` 中的本地条带退出
剩余集合。`permanent_strips` 中的行表示已发给合作方、永久存在的条带；即使其
行号同时出现在某个被销毁设备的组内，该矩阵行仍计入剩余条带。

设销毁后剩余行矩阵为 `A_R`，目标列为 `j`，目标单位向量为 `e_j`。

1. 目标列不能由剩余条带唯一重建，当且仅当

   ```text
   e_j 不在 A_R 的 GF(2) 行空间中
   ```

   等价地，存在差异向量 `δ` 满足

   ```text
   A_R δ = 0, 且 δ[j] = 1
   ```

   因而 `x` 与 `x XOR δ` 的剩余条带相同、目标列不同。

2. 留存查询 `q` 能被准确求值，当且仅当

   ```text
   q ∈ rowspace(A_R)
   ```

   即存在系数 `c_s ∈ {0,1}`，使得

   ```text
   q = XOR_{s ∈ R} c_s · A[s]
   ```

   对任意原始样例 `x`，查询答案就是

   ```text
   q·x (mod 2) = XOR_{s ∈ R} c_s · y_s
   ```

3. 优化目标为

   ```text
   minimize   Σ_{d ∈ destroyed_devices} cost[d]
   subject to e_j ∉ rowspace(A_R)
              q_k ∈ rowspace(A_R) for every required query k
   ```

设备组必须整体选择或整体保留；模块不会销毁组内单条条带。

## 2. 公开 API

主模块文件：[`retirement_planner.py`](retirement_planner.py)。

### 2.1 数据结构

```python
from retirement_planner import (
    DeviceSpec,
    QuerySpec,
    RetirementRequest,
    plan_retirement,
)

request = RetirementRequest(
    matrix=(
        (1, 1, 0),
        (0, 0, 1),
        (1, 0, 1),
        (0, 1, 0),
        (0, 1, 1),
    ),
    devices=(
        DeviceSpec("device-A", cost=10, strips=(0, 1)),
        DeviceSpec("device-B", cost=1, strips=(2,)),
        DeviceSpec("device-C", cost=2, strips=(3,)),
    ),
    queries=(
        QuerySpec("account-column-1", coefficients=(0, 1, 0)),
        QuerySpec("account-column-2", coefficients=(0, 0, 1)),
    ),
    target_column=0,
    permanent_strips=(4,),
    strip_ids=None,  # 可选；不传时使用 strip-0, strip-1, ...
)

plan = plan_retirement(request)
print(plan.total_cost, plan.destroyed_device_ids)
```

也可以直接传入 JSON 友好的字典；除 `devices` 列表外，适配器还接受题面常见的
分离形式 `device_costs`（设备 ID -> 成本）与 `device_strips`（设备 ID -> 行号
列表）：

```python
from retirement_planner import plan_retirement

plan = plan_retirement({
    "matrix": [[1, 1, 0], [0, 0, 1], [1, 0, 1], [0, 1, 0], [0, 1, 1]],
    "devices": [
        {"id": "device-A", "cost": 10, "strips": [0, 1]},
        {"id": "device-B", "cost": 1, "strips": [2]},
        {"id": "device-C", "cost": 2, "strips": [3]},
    ],
    "queries": [
        {"id": "account-column-1", "coefficients": [0, 1, 0]},
        {"id": "account-column-2", "coefficients": [0, 0, 1]},
    ],
    "target_column": 0,
    "permanent_strips": [4],
})
```

`plan_retirement(request, method="branch_bound")` 是默认精确搜索；
`method="exhaustive"` 会枚举全部 `2^m` 个设备子集，适合小规模实例审计和交叉
验证。找不到满足约束的方案时抛出 `NoFeasiblePlan`；输入结构或引用非法时抛出
`InvalidRetirementInput`。

### 2.2 输出中的关键内容

- `plan.total_cost`：最优销毁成本。
- `plan.destroyed_devices`：被销毁设备的 ID、成本、条带行号和条带 ID。
- `plan.remaining_strip_indices` / `remaining_strip_ids`：实际保留的条带。
- `plan.query_reconstructions[]`：
  - `coefficients`：与 `coefficient_strip_indices` /
    `coefficient_strip_ids` 一一对齐的 GF(2) 系数；
  - `expression`：可读的 XOR 重建表达式；
  - `vector_verified`：模块内部是否验证系数组合等于查询向量；
  - `sample_evaluation`：在反例样例上直接计算查询值与由条带重建值的比对。
- `plan.counterexample`：
  - `sample_a`、`sample_b`：两个合成原始记录；
  - `target_value_a`、`target_value_b`：不同的目标列值；
  - `difference_vector`：两个样例的 XOR 差异；
  - `strip_values_a`、`strip_values_b`：按剩余矩阵计算出的条带值；
  - `strips_identical`、`target_differs`：性质断言结果。
- `plan.to_dict()` / `plan.to_json()`：转换为 JSON 安全结构。

底层还公开了 `GF2Basis`、`solve_row_combination`、`find_target_witness`、
`request_from_dict` 和 `plan_retirement_from_dict`，可供复核脚本直接调用。

### 2.3 JSON 输入格式

完整可运行示例见 [`examples/retirement_spec.json`](examples/retirement_spec.json)，
生成的规划见 [`examples/retirement_plan.json`](examples/retirement_plan.json)。

| 字段 | 含义 |
| --- | --- |
| `matrix` | 二进制矩阵；每行是一条条带的系数向量 |
| `strip_ids` | 可选，长度等于矩阵行数的条带名称 |
| `devices[].id` | 设备唯一 ID |
| `devices[].cost` | 非负整数或有限非负浮点销毁成本 |
| `devices[].strips` | 该设备整组持有的矩阵行号；设备组之间不得重叠 |
| `queries[].id` | 查询唯一 ID |
| `queries[].coefficients` | 长度等于矩阵列数的 0/1 查询系数 |
| `target_column` | 要删除/隐藏的原始记录列索引 |
| `permanent_strips` | 已发给合作方、必须永久保留的矩阵行号 |

如果外部输入的矩阵以“每列一条条带”排列，调用前先转置为本模块约定的
“每行一条条带”即可。

## 3. 命令行运行

在当前工作区根目录执行：

```bash
python3 -m retirement_planner examples/retirement_spec.json \
  --output examples/retirement_plan.json
```

省略输入路径时从标准输入读取 JSON；省略 `--output` 时将规划 JSON 打印到标准输出。
也可以选择穷举算法：

```bash
python3 -m retirement_planner examples/retirement_spec.json --method exhaustive
```

示例场景的最优结果为销毁 `device-A`（成本 10，持有条带 0、1）和
`device-B`（成本 1，持有条带 2），总成本 `11`；保留 `device-C` 的条带 3 和
合作方永久条带 4。两条查询的重建系数分别为：

```text
account-column-1 = 1 * strip-C1
account-column-2 = 1 * strip-C1 XOR 1 * strip-partner-P
```

反例为：

```text
sample_a = [1, 1, 1]，目标列 0 的值为 1
sample_b = [0, 1, 1]，目标列 0 的值为 0
剩余条带值两者均为 [1, 0]
```

## 4. 测试与验证范围

运行题目要求的测试命令：

```bash
python3 -m unittest discover -s tests -v
```

测试文件为 [`tests/test_retirement_planner.py`](tests/test_retirement_planner.py)。
上述命令当前执行 **18 个测试方法**，其中随机化测试在一个方法内运行 180 个固定
种子子例。覆盖：

- 手工构造的交错依赖场景：多设备整组销毁、合作方永久条带、跨设备查询系数、
  最优成本 `11` 和完整反例；
- 无需销毁即可隐藏目标列的空集合边界；
- 永久条带单独暴露目标列时正确报 `NoFeasiblePlan`；
- 留存查询本身等于目标列、或唯一查询所在设备同时持有目标条带时的无解情况；
- 永久条带与被销毁设备组重叠时，外部副本仍保留；
- 零成本设备、重复/依赖行、字符串条带 ID、`device_costs`/`device_strips`
  分离输入、JSON/CLI 往返和非法输入；
- 180 个固定种子的随机小规模实例，将默认分支限界结果与测试内独立
  位掩码穷举预言机比较成本，并逐项复核输出证明。

开发复核中还额外执行过 1000 个随机小实例以及 120 个最多 8 台设备的随机实例，
分支限界成本均与独立穷举一致，且每个规划的查询系数和反例性质都通过直接断言。

测试只使用 Python 标准库和本地合成输入；不需要安装依赖，不访问网络或真实系统。

## 5. 算法说明与复杂度

- GF(2) 向量用 Python 任意精度整数位掩码表示，消元按最高位主元进行。
- 默认搜索对设备做“保留/销毁”DFS，并维护当前保留行的线性基：
  - 若当前保留基已经包含目标单位向量，则该分支的所有后续保留只会扩大行空间，
    可安全剪枝；
  - 每个节点把“销毁所有尚未决策设备”作为一个候选方案；
  - 已承诺销毁成本是任何扩展方案成本的下界，配合当前最优值做分支限界；
  - 成本均为非负数，因此剪枝不影响最优值。
- `exhaustive` 方法枚举全部设备子集，适合作为审计和小规模对照。
- 最坏情况下设备子集搜索仍是指数级；本实现面向题面的合规规划和本地合成/中等
  规模档案。线性代数检查为标准高斯消元规模，不依赖第三方库。

## 6. 安全与数据边界

该模块只实现题面要求的防御性退役判断：线性空间约束、最小成本设备集合和可验证
反例。仓库中没有利用、入侵、攻击或绕过载荷；示例数据全部为虚构二进制系数。
