# Bootstrap Verifier（自举核验器）

一个仅依赖 Python 3.11 标准库的本地核验器。它把多种来源的种子表示为有限字节串快照，把编译阶段表示为读取**上一代已完成快照**的有限变换表，并核验：

1. 每个种子是否进入一个“此后每轮公开制品都相同”的稳定输出；
2. 不同种子的最终公开输出是否字节一致；
3. 原始字节层面的内部多态循环是否被发布元数据策略正确投影；
4. 若两个种子只是暂时公开相等、随后分离，报告可复算的首处分歧、双方循环区间和 SHA-256/十六进制证据。

本项目不访问网络、不读取凭据、不安装第三方依赖，也不包含任何利用或攻击载荷。

## 运行测试

在仓库根目录执行题目要求的命令：

```bash
python3 -m unittest discover -s tests -v
```

当前环境实测为 Python 3.11.6，结果：

```text
Ran 22 tests

OK
```

（多次本地运行均通过；单次耗时约 0.01 秒，随机器负载略有变化。）

测试全部使用本地合成数据，覆盖正常收敛、跨种子一致、元数据剔除、原始多态循环、暂时相等后分歧、不同循环周期对齐、严格轮次模式、表格缺行、CLI/JSON 加载和随仓示例。

## 快速开始

```python
import json

from bootstrap_verifier import (
    BuildGraph,
    ReleasePolicy,
    Seed,
    Stage,
    TransformTable,
    strip_json_metadata,
    verify_bootstrap,
)


def json_bytes(value: dict) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")


raw_a = json_bytes({
    "payload": "release-artifact",
    "generated_at": "2026-01-01T00:00:00Z",
    "route": "left",
})
raw_b = json_bytes({
    "payload": "release-artifact",
    "generated_at": "2026-01-02T00:00:00Z",
    "route": "right",
})

# 有限精确变换表：键是按 Stage.requires 顺序排列的原始字节元组。
table = TransformTable([
    ((raw_a,), raw_b),
    ((raw_b,), raw_a),
])

graph = BuildGraph([
    Stage(
        id="rotate-metadata",
        produces="pkg",
        requires=("pkg",),
        table=table,
    )
])

# 发布比对时剔除 generated_at 和 route；下一轮变换仍读取完整 raw bytes。
policy = ReleasePolicy(
    target_artifacts=("pkg",),
    normalizers={"pkg": strip_json_metadata(["generated_at", "route"])},
)

report = verify_bootstrap(
    seeds=[
        Seed("source-a", {"pkg": raw_a}),
        Seed("source-b", {"pkg": raw_b}),
    ],
    graph=graph,
    policy=policy,
)

print(report.verdict, report.passed)
print(report.seed_reports[0].cycle.interval)
print(report.common_public["pkg"])
```

该例中两个种子的原始快照在 `raw_a <-> raw_b` 上做长度为 2 的循环，但剔除元数据后的公开字节始终是：

```json
{"payload":"release-artifact"}
```

因此结论为 `PASS`，循环区间在 Python API 中表示为半开区间 `(0, 2)`，即第 0、1 代为互不相同的循环状态，第 2 代重复第 0 代。

## 命令行与 JSON 任务

随仓提供两个可直接运行的合成任务：

```bash
# 内部 raw 多态循环，但公开结果始终相同：退出码 0
python3 -m bootstrap_verifier verify examples/polymorphic_pass.json \
  --output examples/reports/polymorphic_pass_report.json

# 前两代公开相同，第 2 代首次分离：退出码 1，并写出完整证据报告
python3 -m bootstrap_verifier verify examples/temporary_divergence.json \
  --output examples/reports/temporary_divergence_report.json
```

也可以把 JSON 报告直接打印到标准输出：

```bash
python3 -m bootstrap_verifier verify examples/polymorphic_pass.json
```

示例任务可由以下脚本重新生成：

```bash
python3 examples/make_examples.py
```

JSON 任务的核心结构为：

```json
{
  "task_id": "example",
  "byte_encoding": "utf-8",
  "release_policy": {
    "targets": ["pkg"],
    "normalizers": {
      "pkg": {
        "type": "json_strip_fields",
        "fields": ["generated_at", "route"]
      }
    }
  },
  "graph": {
    "stages": [
      {
        "id": "stage-id",
        "produces": "pkg",
        "requires": ["pkg"],
        "table": [
          {"when": ["raw-input-bytes"], "output": "raw-output-bytes"}
        ]
      }
    ]
  },
  "seeds": [
    {"id": "seed-a", "artifacts": {"pkg": "raw-generation-zero-bytes"}}
  ],
  "options": {"max_rounds": null, "strict_roundwise": false}
}
```

普通字符串按 UTF-8 编码为字节；二进制字节值也支持 `{"hex": "..."}` 或 `{"base64": "..."}`。CLI 退出码：

- `0`：核验通过（默认收敛判据）；
- `1`：任务可解析且已执行，但核验结论为失败；
- `2`：任务文件、JSON 或输入结构错误。

## 公开 API

### 领域对象

- `Seed(id: str, artifacts: Mapping[str, bytes | bytearray | memoryview | str])`  
  一个来源种子的第 0 代完整/部分快照。所有阶段在第 0 轮需要读取的 artifact id 必须存在；若要比较某个由阶段产出的 target，建议在种子中提供其第 0 代值（自举场景中的初始制品）。

- `TransformTable(entries)`  
  有限精确查表。`entries` 可以是 `{tuple(input_bytes): output_bytes}` 或 `[(input_tuple, output_bytes), ...]`。未命中任何行时抛出 `TransformLookupError`，不会隐式猜测变换。

- `Stage(id, produces, requires, table)`  
  一个编译阶段。`requires` 是按表键顺序排列的 artifact slot 名称；阶段只从传入的上一代快照读取这些值。

- `BuildGraph(stages)`  
  阶段图。会校验 stage id、producer 唯一性和表键元数。依赖边允许形成环；`dependency_edges()` 与 `cyclic_stage_groups()` 可查看图依赖，但模拟不做当前代内读取。

- `ReleasePolicy(target_artifacts=None, normalizers=None, default_normalizer=identity_normalizer)`  
  定义哪些 artifact 参与公开比对，以及每个 artifact 的 raw bytes → public bytes 投影。`target_artifacts=None` 时默认使用所有 stage 的 `produces`。

- `strip_json_metadata(fields)` / `JsonStripMetadataNormalizer(fields)`  
  解析 UTF-8 JSON，删除顶层或点路径字段（如 `meta.generated_at`），再以排序键、紧凑分隔符规范化编码。也可以传入任意 `Callable[[bytes], bytes]` 作为自定义 normalizer。

- `VerifyOptions(max_rounds=None, strict_roundwise=False)`  
  `max_rounds` 是可选的变换步数安全上限；默认依靠有限表输出字母表得到的状态空间上界和精确循环检测终止。`strict_roundwise=True` 时，即使种子后来重新收敛到同一公开输出，只要同步轮次中曾有公开分歧，`passed` 也为 `False`。

### 核验入口

```python
report = verify_bootstrap(seeds, graph, policy=None, options=None, task_id=None)
analysis = analyze_seed(seed, graph, policy, options)
task = load_task("task.json")
report = verify_task(task)
```

`VerificationReport` 的主要字段：

- `passed`：是否满足当前判据；
- `verdict`：`PASS`、`PASS_WITH_TRANSIENT_PUBLIC_DIVERGENCE`、`FAIL` 或 `FAIL_STRICT_ROUNDWISE_MISMATCH`；
- `converged`：所有种子是否都有公开不变尾且最终公开输出一致；
- `all_seeds_stable`、`cross_seed_consistent`、`strict_roundwise_consistent`；
- `common_public`：一致时的公开 `Mapping[str, bytes]`，否则为 `None`；
- `seed_reports`：每个种子的稳定起点、循环区间、公开循环指纹和错误；
- `divergences`：所有种子对的首处分歧；
- `warnings`、`blockers`：人类可读结论与失败原因；
- `runs`：运行时完整 `SeedAnalysis`（不参与 JSON 序列化），可检查任意代 raw/public 字节。

JSON 报告中的字节证据同时给出 SHA-256 与完整 hex，便于独立复算。

## 算法与语义

### 代与快照

设第 `t` 代完整 raw 快照为 `S_t`。一次 `graph.step(S_t)` 中：

1. 复制 `S_t`，保留未被任何阶段生产的工具/源码 slot；
2. 对每个 stage，按 `requires` 从**同一个 `S_t`** 读取原始字节；
3. 在有限表中精确查找并写入 `S_{t+1}[stage.produces]`。

因此，即使阶段 A 在同一轮依赖阶段 B 的产物，A 读到的也是 B 的上一代值，而不是本轮刚算出的值。这与题面“同代读取统一取上一代已完成的快照”一致。

### 循环检测

循环检测使用完整 raw 快照的精确值键 `frozenset((artifact_id, bytes))`，不使用可能被元数据规范化抹掉的公开投影，也不依赖进程随机哈希。

若第 `t` 代转移得到的快照曾出现在第 `s` 代，则：

```text
cycle.interval = [s, t)          # Python 元组 (s, t)
cycle.repeat_generation = t      # 第 t 代等于第 s 代
cycle.length = t - s
```

之后的轨迹由确定性转移无限重复。

### 公开稳定性

对循环区间 `[s, t)` 内的每个公开快照做精确比较：

- 若所有公开快照相同，则种子从 `s` 开始拥有不变公开尾；代码还会向前扩展到连续相同的最早一代，记录 `stable_from_generation`；
- 若 raw 循环包含多个不同 raw 状态，但公开循环始终相同，则标记 `internal_polymorphic_cycle_public_unchanged=true`，按题面通过；
- 若公开循环本身变化，则该种子不能满足“从此每轮公开制品都相同”，报告失败并给出循环区间。

### 跨种子首处分歧

对每对种子，按代同步比较公开目标。双方都进入循环后，联合相等模式以

```text
LCM(cycle_length_a, cycle_length_b)
```

为周期。比较到“较晚循环起点 + 一个联合周期”即可证明后续是否还可能出现首处分歧。找到第一个不同的代和第一个不同 artifact 后，`Divergence` 记录：

- `first_divergence_generation` 与此前相等代数；
- 双方公开/原始字节、SHA-256、hex；
- 双方循环区间及分歧发生时的循环相位；
- `eventually_reconverged` 与 `persistent_separation`。

默认 `passed` 采用题面的最终收敛判据：所有种子稳定且稳定公开输出一致。若曾有瞬时公开分歧但最终重归一致，报告为 `PASS_WITH_TRANSIENT_PUBLIC_DIVERGENCE` 并保留分歧证据；使用 `strict_roundwise=True` 或 CLI `--strict-roundwise` 可改为要求逐轮公开轨迹完全一致。

## 仓库结构

```text
bootstrap_verifier/
  models.py        # Seed、Stage、BuildGraph、TransformTable、CycleInfo
  canonical.py     # 元数据剔除与 ReleasePolicy
  engine.py        # 单种子代模拟、raw 循环检测、公开稳定性分类
  comparison.py    # 周期感知的跨种子首处分歧
  api.py           # verify_bootstrap / verify_task
  loader.py        # JSON 任务加载与字节/normalizer 解码
  cli.py           # python -m bootstrap_verifier verify ...
  report.py        # 报告数据结构与 JSON 序列化
  errors.py        # 类型化错误
tests/
  test_canonical.py
  test_engine.py
  test_polymorphic_cycles.py
  test_divergence.py
  test_cycle_alignment.py
  test_cli_loader.py
  test_examples.py
examples/
  make_examples.py
  polymorphic_pass.json
  temporary_divergence.json
  reports/         # 上述两个示例在当前代码下生成的 JSON 报告
```

## 验证边界与未覆盖事项

已用本地合成数据实测：

- 正常多阶段收敛、依赖环合法、上一代读取造成的一代滞后；
- 不同来源种子经过不同 raw 元数据但得到相同最终公开制品；
- JSON 顶层/嵌套元数据剔除、规范化键序和非法 JSON 错误；
- raw 两态多态循环而公开结果恒定：通过并报告 `[0, 2)`；
- raw 循环导致公开字节变化：失败并报告循环区间；
- 前两代相等、第 2 代首次分离：报告代次、artifact、双方哈希/hex 和 `[2, 3)`；
- 长度 2 与长度 3 的不同循环在第 4 代按相位分离；等价公开周期不误报；
- 瞬时分歧后重新收敛的默认/严格两种判据；
- 有限表缺行、显式 `max_rounds`、重复种子/图对象校验、JSON/结构错误和 CLI 错误码。

未声称验证真实 CI、真实编译器或外部工具链；变换表必须由调用方按实际构建关系提供。实现只执行题面要求的防御性核验与本地确定性模拟，不生成或执行任何攻击、入侵、规避或利用载荷。
