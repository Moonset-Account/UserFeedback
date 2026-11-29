# mountscope

一个纯数据检查模块：同一个只读样例目录被挂载到应用的两个位置，运维需要比较变更前后
每个位置的**实际可写范围**。

输入是纯数据——有序挂载规则、宿主路径树、不可写的宿主节点、用于遮挡的空目录、允许
写入的临时上层。模块不访问真实文件系统（除 `load_scenario` 读取 JSON 文件本身），
不解析符号链接，不执行数据中的任何代码。所有结果都是不可变 dataclass，可通过
`to_dict()` 转成可直接 `json.dumps` 的结构。

Python 3.11，仅标准库。

## 核心语义

### 挂载优先级

规则按输入顺序排列，`priority` 默认等于输入序号。两条规则声明**同一虚拟路径**时，
`(priority, order)` 较大者生效；落败者在 `Resolution` 中标记为 `superseded`，
不贡献任何内容。显式 `priority` 可以覆盖输入顺序。

### 父目录覆盖与显式传播

较新的规则覆盖较早规则目标的**父路径**时，较早的子挂载被埋没（`covered`），
除非新规则在 `propagates` 中显式点名它——不存在隐式保留：

```json
{"source": "/srv/new", "targets": ["/work/a"], "propagates": ["/work/a/sub"]}
```

之后挂载的子规则正常嵌套，成为更深一层的根。

### 空目录遮挡

`occluders` 中的每个宿主目录必须存在且为空。它按挂载源的相对位置映射到每个目标下，
在该虚拟位置呈现一个空目录：其下所有宿主内容、上层内容与挂载根全部不可见，且不可写
（`masked`）。遮挡最后应用，总是获胜。

### 两种写入分开判定

* **新建文件**：目标在有效视图中不存在 → 写入**临时上层**，从不触碰宿主，
  因此即使挂载的宿主内容只读也允许（只要父目录存在）。
* **改写已有宿主文件**：写入落在宿主节点 → 仅当挂载为 `read_write` **且** 该宿主
  节点未列入 `hosts_ro` 时允许。

上层中已存在的文件再次改写时仍写回上层，因此归入第一类。只读挂载拒绝改写宿主文件，
但仍接受新建文件——这正是"只读样例 + 可写临时上层"的组合用途。

### 别名核对

两个虚拟路径解析到同一宿主对象时互为别名。`alias_groups` 找出别名，
`compare_paths` 并排给出有效对象、可写结论与全部决策，`compare_scenarios` 报告
变更前后的差异。典型的核对场景：父目录被重新挂载后，原本互为别名的两个位置
指向不同对象、得到不同的可写结论——`alias_changes` 会报告旧别名组 `dissolved`。

## 公开 API

```python
import mountscope as ms

# 输入与校验
scenario = ms.parse_scenario(mapping)      # 结构非法时抛 ms.InputError
scenario = ms.scenario_from_json(payload)  # JSON 字符串 / bytes（严格 UTF-8）
scenario = ms.load_scenario(path)          # 只读文件，不执行其中任何内容

# 挂载解析
resolution = ms.resolve(scenario)          # .roots / .issues / .masks
root = ms.covering_root(scenario, path)    # 覆盖该虚拟路径的最深活动根

# 检查与写入判定
inspection = ms.inspect_path(scenario, path)      # 有效对象 + 可写理由
decision   = ms.decide_write(scenario, path, mode) # mode: auto / create / overwrite
decisions  = ms.decide_modes(scenario, path)      # 一次给出三种模式的结论

# 别名
groups   = ms.alias_groups(scenario, paths)
compare  = ms.compare_paths(scenario, left, right)
report   = ms.analyse(scenario)                   # 全部目标 + 决策 + 别名 + 比较

# 变更前后
change = ms.compare_scenarios(before, after)      # ChangeReport
```

`inspect_path` 的关键字段：

| 字段 | 含义 |
| --- | --- |
| `kind` | `dir` / `file` / `missing` |
| `layer` | `host` / `upper` / `mask` / `none` |
| `host_path` | 对应的宿主路径（虚拟路径减去挂载根，拼上挂载源） |
| `source` / `root` / `mount_order` | 生效的挂载源、根与规则序号 |
| `masked_by` | 遮挡该位置的空目录虚拟路径 |
| `host_read_only` | 宿主节点是否被 `hosts_ro` 覆盖 |
| `writable` / `write_code` / `write_reason` | 可写结论与理由 |

`decide_write` 的 `code` 取值：

| code | 含义 |
| --- | --- |
| `create_in_upper` | 允许：在临时上层新建 |
| `overwrite_upper` | 允许：替换上层文件 |
| `overwrite_host` | 允许：就地改写宿主文件 |
| `read_only_mount` | 拒绝：挂载声明为只读，无法改写宿主文件 |
| `host_read_only` | 拒绝：宿主节点列入 `hosts_ro` |
| `masked` | 拒绝：位于遮挡空目录之下 |
| `no_mount` | 拒绝：不在任何活动挂载根覆盖范围 |
| `directory` | 拒绝：路径是目录，写入只针对文件位置 |
| `parent_missing` | 拒绝：父目录不存在 |
| `parent_not_directory` | 拒绝：父级是文件 |
| `already_exists` | 拒绝：`create` 模式下目标已存在 |
| `nothing_to_overwrite` | 拒绝：`overwrite` 模式下目标不存在 |

## 输入格式

```json
{
  "label": "可选描述",
  "targets": ["/work/a", "/work/b"],
  "hosts": [
    {"path": "/srv/sample", "kind": "dir"},
    {"path": "/srv/sample/notes.txt", "kind": "file"},
    {"path": "/srv/sample/private", "kind": "dir"}
  ],
  "mounts": [
    {"source": "/srv/sample", "targets": ["/work/a", "/work/b"],
     "read_only": true, "priority": 0, "propagates": [], "label": ""}
  ],
  "hosts_ro": ["/srv/sample/notes.txt"],
  "occluders": ["/srv/sample/private"],
  "upper": [{"path": "/work/a/new.txt", "content": ""}],
  "comparators": [["/work/a", "/work/b"]]
}
```

* `hosts` 也可写作 `tree`，`hosts_ro` 也可写作 `readonly`（不可混用）。
* 路径必须是绝对 POSIX 路径，不含 `.`/`..`/空段、反斜杠或尾随 `/`。
* `upper` 与 `occluders` 里的路径是**虚拟路径**；`hosts_ro` 与 `occluders` 里的
  路径是**宿主路径**。
* `hosts` 中的宿主机文件不能有后代；`occluders` 必须存在且为空。
* 未知键、非法类型、自相矛盾的规则都会抛出 `InputError`，不会猜测。

## 运行

无需安装依赖，直接以仓库根目录为工作目录：

```bash
# 单元测试
python3 -m unittest discover -s tests -v

# 单个场景
python3 -m mountscope examples/before.json

# 变更前后比较
python3 -m mountscope --before examples/before.json --after examples/after.json

# 从标准输入读取
cat examples/before.json | python3 -m mountscope -
```

`examples/before.json` 把同一个样例目录挂到 `/work/a` 和 `/work/b`（可写），
`/work/a/notes.txt` 与 `/work/b/notes.txt` 互为别名且都可改写宿主。
`examples/after.json` 把 `/work/a` 重新挂载到 `/srv/other` 并设为只读：
别名消失，`/work/a/notes.txt` 变为 `read_only_mount`，而 `/work/b/notes.txt` 不变。

## 验证范围

测试位于 `tests/`，用 `python3 -m unittest discover -s tests -v` 运行，共 127 个用例，
全部通过。覆盖：

* `test_statement.py`（8）— 逐条对照题面的验收用例：同一只读样例双位置别名、
  同路径按输入优先级、"覆盖父目录埋没子挂载 / 显式传播保留"、新建与改写分开判定、
  空目录遮挡、重挂载打断别名、以及纯数据（真实磁盘上不存在 `/srv/sample` 仍给出完整答案）。
* `test_parser.py`（31）— 路径规范化、宿主树一致性、挂载来源/目标校验、传播目标校验、
  `hosts_ro`/`occluders`/`upper`/`comparators` 校验、JSON 加载与 UTF-8 错误。
* `test_resolve.py`（13）— 同路径优先级（含显式 `priority` 与并列时按输入顺序）、
  父目录覆盖、显式传播、后挂子规则正常嵌套、空目录遮挡（含遮挡内部挂载）、
  解析报告与 `to_dict`。
* `test_inspect.py`（29）— 有效对象解析、目录/隐式目录、上层遮蔽宿主、只读挂载拒绝改写
  但接受新建、新建与改写的分别判定、`auto`/`create`/`overwrite` 三模式、遮挡写入、
  报告序列化。
* `test_aliases.py`（11）— 别名分组（含上层遮蔽仍视为同一宿主对象）、重挂载打断别名、
  同一宿主对象但可写结论不同、文件级别名比较。
* `test_changes.py`（11）— 变更前后目标差异、别名组 `dissolved`/`formed`、把挂载设为只读
  对"改写宿主"与"新建上层"的不同影响、遮挡报告、确定性、报告的端到端核对。
* `test_edge_cases.py`（13）— 优先级交错（覆盖后再挂载恢复子挂载）、孙级只随自身传播存活、
  并列优先级按输入顺序、挂载目标恰为宿主机文件、空宿主目录、上层新文件无别名、
  遮挡只作用于一侧别名、非挂载路径、隐藏根的遮挡不生效等。
* `test_warnings.py`（5）— 失效挂载、被顶替规则、无效传播、有效传播不告警、
  干净场景零告警。
* `test_end_to_end.py`（6）— 只读样例双位置别名、只读与可写位置并存、上层不泄漏到另一
  别名、JSON 往返、以及"路径不存在于真实磁盘仍得到完整答案"的纯净性检查。

### 设计取舍与已知限制

* `read_only` 描述**宿主内容**：新建文件仍落在可写临时上层；只有改写宿主文件被拒。
  这是题面"允许写入的临时上层"的直接含义。
* 遮挡目录必须为空，因此不能表达"非空目录的逐层合并"。
* 一个 `propagates` 只能点名另一条规则的**目标**（或目标之下的路径）；更深的隐式
  子孙即便父级被传播也不会自动存活。
* 别名只按宿主路径归类；纯上层文件、被遮挡位置与缺失位置不参与别名。
* 模块只做数据判断，不执行、不安装、不联网。安全相关逻辑仅为防御性判定：
  拒绝路径越界（`.`/`..`/`//`/反斜杠/NUL）、拒绝未知字段、拒绝自相矛盾的拓扑。
