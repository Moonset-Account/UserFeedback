# 固件安全更新模拟器（Secure Update Simulator）

在更换受信签名库之前，模拟器根据当前的**允许库**与**撤销库**、签发者标识、
已验签镜像签名以及带先后依赖的更新包，求解一条安全的安装次序：

1. 指定的旧镜像（legacy）从**隔离点**（首次被拒绝的那一步）起，在之后的
   每一步都必须保持被拒绝；
2. 每一步安装之后至少保留一件可启动的恢复镜像（recovery）；
3. 每个更新包只对四个库中的**一个**执行一次原子 `append` 或 `replace`。

仅使用内存中的合成数据，不执行任何密码学运算、不访问网络、不读取凭据。

## 判定规则（题面映射）

镜像是否可启动按以下优先级逐条判定：

1. **镜像摘要被撤销 ⇒ 整件不可启动**，即使它同时在允许库中、或带有有效签名；
2. 镜像摘要在允许库中 ⇒ 可启动（无需任何签名）；
3. 否则逐条检查已验签签名：
   - 签发者在允许签发者库且未被撤销 ⇒ 该签名路径有效；
   - **签发者撤销只否决该签名路径**，不影响同一镜像的其他签名；
   - 多签镜像只要还有一条有效路径就仍可启动；
4. 无摘要许可且无任何有效签名路径 ⇒ 不可启动。

更新包语义：

- `append`：向目标库原子追加条目（空追加被拒绝）；
- `replace`：用给定条目原子替换目标库（允许替换为空，即整库擦除）；
- 撤销库的替换可能让先前撤销的条目重新生效，因此规划器会检查“隔离后再激活”。

## 目录结构

```
secure_update/
  __init__.py     # 公开 API 导出
  model.py        # EntrySet / Image / Package / DatabaseState
  planner.py      # 启动判定、依赖排序搜索、逐步证据与报告
tests/
  test_model.py       # 数据模型与单库原子操作
  test_evaluation.py  # 撤销优先、签发者撤销范围、多签路径
  test_planner.py     # 可行次序、回溯剪枝、不可行诊断、依赖约束
  test_integration.py # 端到端合成场景与报告
demo.py           # 离线冒烟示例（合成数据）
```

## 公开 API

```python
from secure_update import (
    # 数据模型（secure_update.model）
    EntrySet,        # 不可变、保序、去重的条目集合
    Image,           # digest, role("legacy"|"recovery"|"other"), signed_by
    Package,         # package_id, target, mode("append"|"replace"),
                     # entries: EntrySet, depends_on: tuple[str, ...]
    DatabaseState,   # 四个库的不可变快照；apply(package) 返回新快照

    # 规划与判定（secure_update.planner）
    evaluate_bootability,   # (Image, DatabaseState) -> BootDecision
    find_installation_order,  # 求解安全次序，失败抛 NoFeasibleOrderError
    render_report,          # PlanResult -> 人类可读的逐步依据文本
    BootDecision, PathResult, StepReport, PlanResult,
    NoFeasibleOrderError,
)
```

四个库目标常量：`ALLOW_DIGESTS`、`ALLOW_ISSUERS`、`REVOKED_DIGESTS`、
`REVOKED_ISSUERS`；模式常量 `APPEND`、`REPLACE`；角色常量
`ROLE_LEGACY`、`ROLE_RECOVERY`、`ROLE_OTHER`（均位于 `secure_update.model`）。

`find_installation_order(images, packages, initial_state)`：

- 按依赖图做 Kahn 风格的回溯枚举（候选按 id 字典序，结果确定）；
- 一旦某状态没有可启动恢复镜像，或隔离点之后旧镜像重新可启动，立即剪枝；
- 返回 `PlanResult`：安装次序 `order`、每步 `StepReport`（含全部镜像的
  `BootDecision`、可启动恢复介质列表、旧镜像状态与原因）、隔离点步号
  `isolation_step`（初始状态已隔离时为 `0`）以及最终库 `final_state`；
- 无可行次序时抛出 `NoFeasibleOrderError`，`diagnostics` 记录被剪枝原因
  （`no_bootable_recovery` / `legacy_reactivated` / `legacy_still_bootable`）。

输入校验（抛 `ValueError`）：镜像摘要唯一、恰好一个 legacy 且至少一个
recovery、包 id 唯一、依赖必须存在、依赖图不得成环等。

## 运行方法

要求 Python 3.11.6，仅使用标准库，无需安装依赖。

```bash
python3 -m unittest discover -s tests -v
```

隔离模式（忽略环境与用户站点包）同样可运行：

```bash
python3 -I -m unittest discover -s tests -v
python3 -I demo.py
```

## 验证范围

全部为本地合成输入，共 41 个测试用例：

- **判定优先级**：撤销摘要否决允许项与有效签名；允许摘要免签启动；无签名、
  无许可镜像被拒；
- **签发者撤销范围**：仅否决对应路径，多签镜像的另一路径仍可启动；
  全部路径失效才拒绝；同一签发者既允许又撤销时按撤销处理；
- **原子库操作**：`append` 只改目标库、`replace` 可整库擦除、历史快照不可变；
- **规划器正常场景**：先锚定恢复介质再撤销旧摘要，逐步保留可启动 recovery，
  隔离点步号与最终四库内容均有断言；
- **交错与回溯**：撤销库替换导致“隔离后再激活”时剪枝并回溯到安全次序；
  append/replace 在不同库上的交错链与依赖顺序；
- **不可行场景**：擦除唯一恢复信任路径、依赖强制再激活、旧镜像始终无法隔离，
  均断言抛出 `NoFeasibleOrderError` 且诊断原因正确；
- **边界情况**：初始状态旧镜像已隔离（隔离点为 0 且后续不得复活）、空替换、
  多恢复镜像、重复签发者去重、依赖成环/未知依赖/重复 id 等输入校验；
- **证据一致性**：手工按返回次序重放每个包，逐镜像比对 `BootDecision` 与
  规划器记录，并检查 `render_report` 输出包含每步库变更、签名路径与隔离点。

未覆盖项：不做真实密码学验签（签名按题设视为“已验签”输入）、不接触真实
设备/账户/网络、不生成或执行任何利用或绕过载荷。
