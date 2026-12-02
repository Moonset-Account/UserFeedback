# 软件供应链安装介质条款准入审核库

根据**实际打包的文件**、组件版本的候选使用条款（含条款自带义务与互斥项）、
组件间三种关系（静态并入 / 动态链接 / 独立进程）以及规则表，判断整套安装介质
是否存在一组**一致的条款选择**：

- 同一组件版本即使散落在多个安装包中，也只能选择同一套条款；
- 义务按规则表沿关系边向上层传递（支持多层传递），传递后在同一组件版本上
  触发冲突义务对或全局禁用义务即构成冲突；
- **可发布**时给出各安装包需随附的声明与一组条款选择，并在所有可行解中使
  整套介质需要随附的**不同声明数最少**；
- **不可发布**时给出一个极小输入约束集（冲突核 / MUS）：删去其中**任意一项**
  即可解除冲突，每项都带可一路追到实际打包文件的责任来源，且极小性经
  逐项实测验证。

仅依赖 Python 3.11 标准库，无第三方依赖。

## 目录结构

```
supplychain/
  model.py      输入模型与结构/引用/环校验
  solver.py     CNF 编码、DPLL 求解、声明数最小化、极小冲突核
  audit.py      审核门面与结果/证据组装
  cli.py        命令行入口
audit_cli.py    隔离模式（python3 -I）启动器
examples/
  media_example.json   示例输入
tests/          unittest 测试套件
```

## 公开 API

### `audit_media(source) -> AuditResult`

主入口。`source` 可以是输入字典，也可以是预先构造的 `AuditModel`。

```python
from supplychain import audit_media

result = audit_media(input_dict)
result.releasable            # True/False
result.to_dict()             # 可直接 json.dumps 的完整结果
```

`AuditResult` 字段：

| 字段 | 说明 |
| --- | --- |
| `releasable` | 是否存在一致的条款选择 |
| `choices` | 可发布时：每个出现组件版本的 `TermChoice`（含所属安装包、自带义务、有效义务） |
| `package_notices` | 可发布时：每个安装包需随附的 `PackageNotices`（声明标识、文本、责任来源） |
| `distinct_notice_count` | 整套介质需随附的不同声明数（已最小化） |
| `conflict_items` | 不可发布时：极小冲突核的 `ConflictItem` 列表 |
| `minimal_core_verified` | 冲突核极小性是否已逐项实测通过 |
| `summary` | 人读摘要 |

其他可直接导入的类型：`AuditModel`、`ModelError`、`NoSolution`、
`TermChoice`、`PackageNotices`、`NoticeEntry`、`ConflictItem`。

### `AuditModel.from_dict(data)`

做完整输入校验（重复定义、悬空引用、未知关系类型、关系环等抛 `ModelError`），
需要重复审核同一模型时可只构造一次。

## 输入数据约定

```json
{
  "components": [
    {
      "component": "app",
      "version": "1.0",
      "terms": [
        {
          "term_id": "eula",
          "obligations": ["notice_copyright"],
          "incompatible_terms": ["libcrypto/2.1#gpl"]
        }
      ]
    }
  ],
  "packages": [
    {
      "package_id": "pkg-server",
      "files": [
        {"path": "bin/app", "component": "app", "version": "1.0"}
      ]
    }
  ],
  "relationships": [
    {
      "relation": "static_inclusion",
      "upper": {"component": "app", "version": "1.0"},
      "lower": {"component": "libcrypto", "version": "2.1"}
    }
  ],
  "rule_table": {
    "static_inclusion": ["copyleft", "notice_copyright", "patent_grant"],
    "dynamic_linking": ["notice_copyright"],
    "separate_process": []
  },
  "conflicting_obligations": [["copyleft", "patent_grant"]],
  "forbidden_obligations": [],
  "notices": {"notice_copyright": "版权声明文本"}
}
```

- 关系 `relation` 仅允许 `static_inclusion` / `dynamic_linking` /
  `separate_process`，方向为上层 `upper` 使用下层 `lower`；关系图必须无环。
- 条款全局标识为 `component/version#term_id`，互斥项用该标识引用。
- `rule_table` 中未列出的关系默认不传递任何义务；义务仅在规则表允许时
  沿对应关系边向上传播，传播可跨多层。
- `notices` 是"义务标识 → 声明文本"的映射；未配置映射的义务以义务标识
  本身作为声明标识（文本为 `null`）。
- 只有被实际打包文件引入的组件版本才参与选择；定义了但未打包的版本
  不产生变量与声明。

## 运行方法

库调用：

```python
from supplychain import audit_media
import json

with open("examples/media_example.json", encoding="utf-8") as fh:
    result = audit_media(json.load(fh))
print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
```

命令行（退出码：可发布 `0`，不可发布 `1`，输入错误 `2`）：

```bash
# 常规方式
python3 -m supplychain.cli examples/media_example.json
python3 -m supplychain.cli input.json -o result.json

# 隔离模式（忽略环境变量与用户站点包，适合处理不可信输入目录）
python3 -I audit_cli.py examples/media_example.json
```

## 测试

```bash
python3 -m unittest discover -s tests -v
```

### 验证范围（均为本地合成数据，无网络、无外部依赖）

1. **模型校验（14 项）**：重复组件/条款/路径、悬空互斥与文件引用、
   未知关系类型、自环、关系环、非法冲突对、规则表键等。
2. **可发布正常场景（11 项）**：每版本恰好一条选择；同一版本跨两个
   安装包只产生一套条款且证据含全部所属包；静态并入/动态链接/独立进程
   的义务传递与规则表开关；多层链式传递；冲突义务对被规避；各包声明、
   传递来源 `propagated_from` 与声明文本。
3. **声明数最小化（5 项）**：共享义务只算一种声明；零义务条款把全局
   声明数压到 0；与**独立暴力枚举**的最小成本逐项一致。
4. **不可发布与极小冲突核（8 项）**：禁用义务、冲突义务对、条款互斥
   死锁、关系边传播冲突等场景；每个冲突项都断言
   `removal_resolves=True`，并在测试内**独立重建问题复核**"从完整约束集
   删除该原子即变为可满足"；冲突项可追溯到具体安装包内的文件路径。
5. **边界与交错（7 项）**：空介质、无文件安装包、三包共享同一版本、
   不同包内同名文件、未打包版本不参与、无义务条款、未映射声明。
6. **DPLL 求解器（6 项）**：直接构造 CNF 子句验证单元传播、纯文字、
   单元冲突不可满足、恰好选一编码与无解时抛 `NoSolution`。
7. **随机交叉验证（1 项 ×40 种子）**：生成器随机构造 2–4 个版本、
   1–3 条款/版本、随机 DAG 关系、随机规则表/互斥/冲突/禁用；测试内
   **独立实现**枚举与 BFS 传递检查，逐实例核对可行性结论与最优声明数，
   并对其中的不可发布实例复核冲突核（种子集合保证覆盖到不可发布案例）。
8. **CLI（3 项）**：以 `python3 -I` 子进程实测三种退出码与输出文件。

开发期另用 200 个随机种子与 12 版本×3 条款的链式大实例做过压力核对
（结论全部与独立枚举一致，大实例耗时约 0.03 秒）；该脚本为一次性验证，
未保留在仓库中。

## 求解方法摘要

- 对每个"实际出现的组件版本"的每个候选条款建一个布尔变量；跨包一致性
  由"同版本只对应同一组变量"天然保证。
- 子句：每版本恰好选一（至少一 + 两两至多一）、条款互斥二元子句、
  冲突义务对的两两"不可同时选择"子句、禁用义务的单元否定子句。
- DPLL（单元传播 + 纯文字 + 频次分支）判可行性；分支定界 DFS 在可行
  完整赋值中最小化全局不同声明数。
- 冲突核用删除法求极小集，并对每个成员做一次独立 SAT 实测，
  `minimal_core_verified` 仅在全部实测通过时为 `True`。
