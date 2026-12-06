# reprodiff — 可复现构建资源包的语义比较库

两个不同架构的构建机生成**格式相同**的资源包，但对齐字节、对象物理排布、
目录别名等可能不同。`reprodiff` 不做裸二进制逐字节比较，而是依据
**对象目录**与**字段说明**把包还原成逻辑对象图，判断两份包是否只存在
许可噪声，并报告**第一处可从导出根到达的语义差异路径**。

- 纯 Python 标准库实现，要求 Python ≥ 3.11（开发与核对环境为 3.11.6）。
- 不依赖任何第三方包、不联网、不读取凭据。
- 全部测试使用本地合成数据，可离线运行。

## 1. 判定规则

| 字段类型 (`kind`) | 比较方式 |
| --- | --- |
| `bytes`（业务字节） | 逐字节比较；不一致时给出字段内首个差异下标与对象内偏移 |
| `padding`（填充/对齐） | 许可噪声，直接忽略（记录到 `report.ignored`） |
| `time`（构建时间戳） | 许可噪声，直接忽略 |
| `pointer`（指向某对象内部的相对偏移） | 解码偏移 → 经**本包对象目录**解析为 `(目标逻辑编号, 对象内位移)` → 比较该逻辑对，而不是比较原始偏移字节 |

目录与图层面的处理：

- **对象重排**：逻辑对象按稳定的 `logical_id` 配对，物理偏移/顺序不同不影响结论。
- **对齐字节**：对象目录区间之外的填充间隙不参与比较；对象内部的对齐填充用
  `padding` 字段声明后忽略。
- **循环引用**：遍历带活动栈与已访问集合，A↔B 互指、自指都能终止；回边记录在
  `report.cycles`，环内字段差异仍会带着指针链路径被报告。
- **一份包内多个目录项指向同一对象**：目录允许若干条目共享同一
  `(offset, size)` 物理区间；指针解析会返回全部命中的逻辑编号。
- **共享对象被拆成两个独立副本**：除指针目标集合比较外，引擎还会比较目录的
  共享分区（share partition）；每个逻辑对象仍按各自目录区间独立逐字段比较，
  因此拆分副本中的业务差异会定位到 `root[<逻辑编号>].<字段>`（或经由指针链的
  `root[1].ptr => obj[3]+0x8.payload` 路径），共享拓扑变化另报
  `sharing_topology_changed`。

报告的差异种类 (`reprodiff.DiffKind`)：

| `kind` | 含义 | 默认是否使结论为不等价 |
| --- | --- | --- |
| `business_bytes` | 业务字段逐字节不一致 | 是 |
| `pointer_target` | 指针解析出的 `(逻辑编号, 内位移)` 集合不一致 | 是 |
| `pointer_unresolved` | 指针在某一包中解析不到任何目录对象（悬空） | 是 |
| `object_size_mismatch` | 同一逻辑对象的目录尺寸不一致 | 是 |
| `field_out_of_bounds` | 字段说明超出对象/包范围 | 是 |
| `catalog_entry_missing` | 逻辑编号只出现在一侧目录 | 是 |
| `sharing_topology_changed` | 目录项共享/拆分拓扑不一致 | 是（可用选项关闭） |

## 2. 安装与目录结构

无需安装：在仓库根目录直接使用 `reprodiff/` 包即可。

```
workspace/
├── reprodiff/
│   ├── __init__.py      # 公共 API 导出
│   ├── model.py         # FieldSpec / CatalogEntry / Package / DiffPath / DiffReport ...
│   ├── catalog.py       # Catalog：区间解析、别名分组、JSON 载入
│   ├── spec.py          # Layout：字段说明分组与 JSON 载入
│   ├── engine.py       # 遍历与比较核心（循环安全、路径累积）
│   ├── report.py       # 文本报告渲染
│   ├── cli.py           # `python -m reprodiff compare ...`
│   └── __main__.py
├── tests/               # 离线 unittest 测试（合成包，无外部夹具）
│   ├── synth.py         # 内存合成包构建器
│   ├── helpers.py
│   ├── test_equivalence.py
│   ├── test_business_diff.py
│   ├── test_pointer.py
│   ├── test_cycles.py
│   ├── test_aliases_split.py
│   ├── test_model.py
│   └── test_io_cli.py
├── examples/
│   └── quickstart.py    # 可直接运行的合成演示
└── README.md
```

## 3. 快速上手（Python API）

```python
from reprodiff import (
    Package, Catalog, CatalogEntry, FieldSpec, FieldKind, Layout,
    compare_packages,
)

# 1) 两份包各自携带自己的对象目录（物理布局可以不同）
catalog_left = Catalog([
    CatalogEntry(logical_id=1, offset=0,  size=24, name="root"),
    CatalogEntry(logical_id=2, offset=32, size=20, name="child"),
])
catalog_right = Catalog([
    CatalogEntry(logical_id=2, offset=0,  size=20, name="child"),  # 重排
    CatalogEntry(logical_id=1, offset=32, size=24, name="root"),
])

# 2) 字段说明按逻辑对象编号组织（两种架构共用同一份格式说明）
layout = Layout({
    1: [
        FieldSpec("magic",    offset=0,  size=4, kind=FieldKind.BYTES),
        FieldSpec("align",    offset=4,  size=4, kind=FieldKind.PADDING),
        FieldSpec("built_at", offset=8,  size=8, kind=FieldKind.BUILD_TIME),
        FieldSpec("version",  offset=16, size=4, kind=FieldKind.BYTES),
        FieldSpec("child_ptr", offset=20, size=4, kind=FieldKind.POINTER,
                  endian="little", base="package"),
    ],
    2: [
        FieldSpec("ctype",    offset=0,  size=4, kind=FieldKind.BYTES),
        FieldSpec("pad",      offset=4,  size=4, kind=FieldKind.PADDING),
        FieldSpec("built_at", offset=8,  size=8, kind=FieldKind.BUILD_TIME),
        FieldSpec("payload",  offset=16, size=4, kind=FieldKind.BYTES),
    ],
})

left = Package(left_bytes, catalog_left, label="build-machine-A")
right = Package(right_bytes, catalog_right, label="build-machine-B")

report = compare_packages(left, right, layout)
print(report.format_text())

if report.equivalent:
    print("仅存在许可噪声（对齐/填充/构建时间/排布）")
else:
    print("第一处语义差异路径：", report.first.path_text)
    for diff in report.diffs:
        print(diff.kind, diff.path_text, diff.message)
```

指针的 `base` 支持三种寻址基址：

- `"package"`（默认）：指针值即包内绝对偏移；
- `"object"`：指针值相对于**所属对象起点**；
- `"field"`：指针值相对于**指针字段自身的位置**。

指针整数宽度取 `size`（仅允许 1/2/4/8），字节序由 `endian`（`little`/`big`）
指定。解析后的目标恒为 `(目标逻辑编号, 对象内位移)`，与物理偏移无关。

更完整的可运行示例见 [`examples/quickstart.py`](examples/quickstart.py)
（`python examples/quickstart.py`，仅用标准库与本库）。

## 4. JSON 输入格式（CLI 与 `Layout.from_json` / `Catalog.from_json`）

对象目录 `catalog.json`：

```json
{
  "entries": [
    {"logical_id": 1, "offset": 0,  "size": 24, "name": "root"},
    {"logical_id": 2, "offset": 32, "size": 20, "name": "child"}
  ]
}
```

也接受裸数组 `[{"logical_id": 1, ...}]` 或简写映射
`{"1": {"offset": 0, "size": 24}, "2": [32, 20]}`。

字段说明 `fields.json`（嵌套式，推荐）：

```json
{
  "objects": {
    "1": [
      {"name": "magic", "offset": 0,  "size": 4, "kind": "bytes"},
      {"name": "align", "offset": 4,  "size": 4, "kind": "padding"},
      {"name": "built_at", "offset": 8, "size": 8, "kind": "time"},
      {"name": "child_ptr", "offset": 20, "size": 4, "kind": "pointer",
       "endian": "little", "base": "package"}
    ],
    "2": [
      {"name": "ctype", "offset": 0, "size": 4, "kind": "bytes"},
      {"name": "payload", "offset": 16, "size": 4, "kind": "bytes"}
    ]
  }
}
```

`kind` 还接受常见别名：`data/payload/raw` → `bytes`，
`pad/alignment/align` → `padding`，`timestamp/build_time/mtime` → `time`，
`ptr/offset/relative_offset/reference` → `pointer`。
扁平式 `{"fields": [{"object": 1, "name": ..., ...}]}` 同样支持。

## 5. 命令行

```bash
python -m reprodiff compare \
  --left-pack  build_a/pack.bin \
  --right-pack build_b/pack.bin \
  --left-catalog  build_a/catalog.json \
  --right-catalog build_b/catalog.json \
  --fields fields.json \
  [--json] [--limit N] \
  [--no-check-catalog-ids] [--no-check-object-size] [--no-check-sharing-topology]
```

退出码：`0` 语义等价（仅许可噪声）；`1` 发现语义差异；`2` 用法或输入错误。
加 `--json` 输出完整结构化报告（含每条差异的 `path`、`path_steps`、
`details`、十六进制值、忽略字段统计与循环信息）。

## 6. 路径语法与报告对象

路径是从导出根（对象目录）出发的结构化步骤链，渲染为可读字符串：

- `root[7].payload` —— 根目录中逻辑对象 `#7` 的 `payload` 业务字段；
- `root[1](root).magic` —— 目录项带名字时附带 `(name)`；
- `root[1].child_ptr => obj[2]+0x0.data` —— 经 `child_ptr` 指针跳到对象
  `#2` 内位移 `0x0`，再到其 `data` 字段；
- 含特殊字符的字段名渲染为 `root[1]["weird-name"]`。

`DiffReport` 常用成员：

- `equivalent: bool`；
- `diffs: list[SemanticDiff]`，按确定性遍历顺序排列；
- `first: SemanticDiff | None` —— **第一处可从导出根到达的语义差异**；
- `report.find("root[3].payload")` —— 按路径子串查找；
- `report.by_kind(DiffKind.POINTER_TARGET)`；
- `ignored`（被忽略的噪声字段）、`cycles`（循环回边）；
- `to_dict()` / `format_text(limit=None)`。

遍历顺序是确定性的：逻辑编号升序作为根顺序，字段按说明列表顺序；
指针命中的目标按逻辑编号升序递归，`_visited` 保证每个逻辑对象只深比较一次。

## 7. 运行离线单测

```bash
# 在仓库根目录（本 README 所在目录）
python -m unittest discover -s tests -v
```

或直接运行单个模块：

```bash
python tests/test_aliases_split.py
python tests/test_cycles.py
```

测试覆盖：等价性（重排 + 对齐间隙 + 填充/时间噪声 + 指针归一化）、
业务字节差异与首路径定位、字段顺序、越界、指针内位移/目标编号/三种基址/
大小端/悬空指针、互环/自环、目录别名、共享→拆分副本定位、JSON 载入与
CLI 退出码。所有夹具均由 `tests/synth.py` 在内存中合成。

> 说明：本仓库由单轮构建生成；测试代码随库一起提供并可由评审环境离线执行，
> 构建过程本身未在该环境中运行测试（无 shell 执行工具），因此不在此声称
> 测试已实际通过。

## 8. 设计边界

- 库只做**防御性的格式语义比较**：输入是调用方提供的包字节、目录与字段
  说明；不解析未知私有格式、不执行包内任何代码、不生成或利用漏洞。
- 逻辑编号是跨架构配对对象的稳定键；若两种构建的目录编号体系本身不同，
  调用方应先把目录映射到统一逻辑编号再传入（可为每包构造各自的 `Catalog`）。
- 指针解析基于目录区间的半开匹配 `[offset, offset+size)`；共享区间会返回
  全部命中，比较规则对别名集合做精确比对，并额外输出共享拓扑变化。
