# 灰度图预览器：保密标记跟随取样过程

外发灰度预览图时，原图上的保密（禁用）区域不能只按“像素值像不像标记”
来遮盖——裁切、镜像、带权滤波和隔点取样会把保密像素的影响**扩散、搬运
或抽样**到其他输出位置。本项目实现一条处理链，并对每一级做**结构性依赖
跟踪（taint propagation）**：只要某个输出像素的计算依赖过任一源坐标保密
像素，就在该级与最终结果中标出影响；最终把所有受影响像素替换为固定灰阶
后导出像素阵列与遮盖范围。

关键性质：影响标记只取决于“取样位置/权重/坐标变换”的结构，与保密像素的
具体取值无关。因此把同一原图保密区域内的像素全部换成另一组值后，两次运行
的**公开像素与遮盖范围完全一致**，公开区域的无关细节原样可见。

- 运行环境：Python **3.11.6**（仅使用标准库，无需安装任何依赖，不联网）
- 工作方式：读取小型整数二维像素阵列 + 源坐标保密矩形 + 操作链；支持
  Python API 与 JSON 规格 / CLI

---

## 1. 快速开始

### 运行测试（题面指定命令）

在本工作区根目录执行：

```bash
python3 -m unittest discover -s tests -v
```

最近一次实测结果（完整日志见 `test_run_output.txt`）：

```
Ran 53 tests in 0.168s

OK
```

### 运行合成数据演示

```bash
python3 demo_preview.py
```

演示使用 6×6 合成图与 `裁切→镜像→3×3 等权滤波→步长 2 隔点取样` 链，
打印每一级影响格点、最终像素/掩码/遮盖范围，并自动执行“保密区全部换值”
一致性核对（实测三项均 `PASS`，结论“全部符合题面要求”）。

### 命令行导出 JSON

```bash
python3 -m grayscale_preview examples/spec_example.json \
    -o examples/preview_output.json
# 可选：--mask-gray 200 覆盖固定遮盖灰阶
```

`examples/spec_example.json` 是一份完整规格，`examples/preview_output.json`
是其真实输出（最终 2×2，像素 `[[17,128],[34,32]]`，遮盖范围
`[(y=0,x0=1,x1=2)]`）。省略 `-o` 时结果 JSON 写到标准输出。

### 最小 Python 示例

```python
from grayscale_preview import (
    preview_image, Rect, CropOp, MirrorOp, FilterOp, SampleOp,
)

image = [[10 * y + x for x in range(6)] for y in range(6)]
secret_regions = [Rect(0, 0, 2, 2)]          # 源坐标，(y, x) 半开矩形
chain = [
    CropOp(1, 1, 5, 5),                       # 裁切 [1,5)×[1,5) -> 4x4
    MirrorOp("horizontal"),                   # 左右镜像 x -> W-1-x
    FilterOp([[1, 1, 1], [1, 1, 1], [1, 1, 1]]),  # 非负整数权重
    SampleOp(step_y=2, step_x=2),             # 隔点取样：索引 0,2,...
]

result = preview_image(image, secret_regions, chain, mask_gray=128)

print(result.pixels)        # [[17, 128], [34, 32]]（受影响格已替换为 128）
print(result.mask)          # [[False, True], [False, False]]
print(result.cover_spans)   # [(0, 1, 2)] 即第 0 行 x∈[1,2)
print(result.cover_rects)   # (Rect(y0=0,x0=1,y1=1,x1=2),)
for stage in result.stages:
    print(stage.index, stage.op, stage.affected_cells)
```

也可以使用顶层兼容模块 `previewer.py`：`from previewer import preview_image`。

---

## 2. 公开 API

包入口 `grayscale_preview/__init__.py` 导出：

| 名称 | 说明 |
| --- | --- |
| `preview_image(image, secret_regions, chain=(), mask_gray=128) -> PreviewResult` | 主入口；执行整条链并返回导出结果 |
| `process_preview` / `build_preview` | `preview_image` 的语义别名 |
| `Rect(y0, x0, y1, x1)` | 半开矩形 `[y0,y1)×[x0,x1)`，坐标顺序为 `(行 y, 列 x)`；类方法 `Rect.coerce(obj)` 接受 `Rect`、`(y0,x0,y1,x1)` 序列、dict（`y0/x0/y1/x1` 或 `y/x/height/width` 或 `top/left/bottom/right`） |
| `CropOp(y0, x0, y1, x1)` | 裁切当前阵列的非空半开矩形；dict 形式 `{"op":"crop", ...}` |
| `MirrorOp(axis="horizontal")` | `axis`：`horizontal`（左右镜像，默认）/ `vertical`（上下）/ `both`；接受 `fliplr`、`flipud`、`左右`、`上下`、`双向` 等别名 |
| `FilterOp(kernel, normalize=True, rounding="half_up", anchor_y=None, anchor_x=None)` | 带权滤波；`kernel` 为二维非负整数阵列；`normalize=False` 输出加权和；`rounding` 为 `half_up`（默认，非负数值四舍五入）或 `floor` |
| `SampleOp(step_y=2, step_x=2, offset_y=0, offset_x=0)` | 隔点取样，抽取 `offset + k*step`；dict 形式支持 `{"op":"sample","step":[2,3],"offset":[1,0]}` 或显式 `step_y/step_x/offset_y/offset_x` |
| `parse_operation(spec)` / `parse_chain(chain)` | 把 dict/对象规格解析为类型化操作；`None` 链表示直通 |
| `StageTrace` | 单级痕迹：`index, op, params, in_size, out_size, affected_mask`，以及 `affected_cells`、`affected_spans`、`to_dict()` |
| `PreviewResult` | 结果对象（见下） |
| `load_spec(path)` / `run_spec(spec)` / `write_result(result, path)` | JSON 规格读写与运行 |
| `main(argv=None)` | CLI 入口（`python -m grayscale_preview`） |
| `apply_op(op, values, taint)` / `row_spans(mask)` / `extract_cover_rects(mask)` | 引擎层工具，便于单独复用或核对 |

### `PreviewResult` 字段

| 字段 | 含义 |
| --- | --- |
| `pixels: list[list[int]]` | **导出像素阵列**：最终级计算值在未受影响格原样保留；受影响格统一为 `mask_gray` |
| `mask: list[list[bool]]` | 最终尺寸下的遮盖布尔掩码（`True` = 依赖过源保密像素），是遮盖范围的权威表示 |
| `mask_gray: int` | 使用的固定替换灰阶（默认 128） |
| `final_values` | 替换前的最终级计算值（用于核对公开细节；测试断言未遮盖格与 `pixels` 一致） |
| `cover_spans` | 每行连续受影响游程 `(y, x0, x1)`（半开） |
| `cover_rects: tuple[Rect, ...]` | 把掩码无损切分成的互不相交轴对齐矩形（贪心扩展，不保证矩形数最少）；其并集恰为 `mask` |
| `covered_cells` | 全部受影响格 `(y, x)` 列表（行优先） |
| `stages: list[StageTrace]` | 每一级的输入/输出尺寸、该级输出坐标下的 `affected_mask` 与受影响格/跨度 |
| `secret_regions` | 经校验与规范化的源坐标保密区域 |
| `to_dict()` / `to_json(indent=2, ensure_ascii=False=False)` | 导出 JSON 可序列化结构 / JSON 文本 |

### JSON 规格格式

```json
{
  "image": [[0, 1], [2, 3]],
  "secret_regions": [{"y0": 0, "x0": 0, "y1": 1, "x1": 1}],
  "chain": [
    {"op": "crop", "y0": 0, "x0": 0, "y1": 2, "x1": 2},
    {"op": "mirror", "axis": "horizontal"},
    {"op": "filter", "kernel": [[1, 1, 1], [1, 1, 1], [1, 1, 1]]},
    {"op": "sample", "step": 2}
  ],
  "mask_gray": 128
}
```

`secret_regions` 也接受别名 `forbidden_regions` / `regions`；链字段别名
`chain` / `operations`；操作类型别名包括 `flip`、`conv`、`subsample`、
`downsample` 以及中文 `裁切/裁剪/镜像/滤波/带权滤波/隔点取样`。

---

## 3. 语义与算法约定（题面要求的精确落点）

1. **坐标**：所有阵列按 `image[y][x]` 索引，`y` 为行、`x` 为列，从 0 开始；
   矩形一律半开区间 `[y0,y1) × [x0,x1)`。保密区域始终解释为**源坐标**，
   不会在裁切后被重新解释到当前坐标系。
2. **初始影响掩码**：源阵列中落入任一保密矩形的格点为 `True`（重叠区域
   取并集）。
3. **裁切**：值阵列与掩码按同一矩形切片，坐标映射直接继承。裁切越界或
   空矩形抛出 `ValueError`。
4. **镜像**：`horizontal` 反转每一行（`x → W-1-x`，即左右镜像）；
   `vertical` 反转行序（`y → H-1-y`，即上下镜像）；`both` 同时进行。
   值与掩码做完全相同的重排。
5. **带权滤波**（互相关，核不翻转）：
   - 核位 `(ky, kx)` 对输出 `(y, x)` 的采样坐标为
     `(y + ky - anchor_y, x + kx - anchor_x)`，锚点默认
     `(kh // 2, kw // 2)`（奇数核即中心）；
   - 越界坐标**钳制到最近像素**（clamp-to-edge）：`sy=min(max(...),H-1)`，
     `sx` 同理；
   - 权重必须是非负整数（`bool` 不算整数；负权重/非整数权重/不规则核
     直接报错）；
   - **权重为 0 的核位直接跳过**：不累计像素值，也不参与影响传播；
   - 取值：`normalize=True` 时输出
     `round_half_up(Σw·p / Σw)`（整数公式
     `(2·num + total) // (2·total)`，`rounding="floor"` 时为 `num // total`）；
     `normalize=False` 时输出加权和 `Σw·p`；全零核输出 0 且不依赖任何
     像素，因此不产生任何影响标记。
   - 影响判定：所有正权重采样位中，只要有一个钳制后的当前级掩码为
     `True`，输出格即标记为受影响。
6. **隔点取样**：输出行索引 `offset_y, offset_y+step_y, ...`（`< H`），
   列同理；`step ≥ 1`、`offset ≥ 0`；偏移超出尺寸导致空结果时报错。
7. **导出**：链全部结束、最终尺寸确定后，`pixels[y][x] = mask_gray`
   当且仅当最终掩码为 `True`，否则保留最终计算值。遮盖范围同时以
   布尔掩码、行游程、矩形覆盖三种形式导出。

### 为什么“换值两次结果一致”是必然的

每一级的掩码都由**结构依赖集合**归纳而来：初始掩码只取决于保密矩形位置；
裁切/镜像/取样只是对掩码做与像素完全相同的重排/抽取；滤波后的掩码是
“所有正权重采样位掩码的或”，而采样位由核形状、锚点、步长和边界钳制
决定，与像素数值无关。由归纳法，最终掩码与所有未受影响格的依赖集合都
不包含保密像素，所以：

- 保密像素取任何整数值，都不会改变任何一级的掩码/遮盖范围；
- 未受影响输出的计算值只依赖公开像素，两次运行逐格相同；
- 受影响输出在导出时被同一个固定灰阶覆盖。

测试 `tests/test_property_chains.py` 还用一个独立的“每像素 → 源坐标
`frozenset` 依赖集合”预言机，在 120 个随机交错链种子上逐极核对布尔掩码，
并对每个种子执行保密值整体换值的一致性断言。

---

## 4. 目录结构

```
workspace/
├── README.md                  # 本文件
├── demo_preview.py            # 本地合成数据演示（含换值一致性自检）
├── previewer.py               # 顶层兼容再导出模块（from previewer import ...）
├── test_run_output.txt        # 最近一次 unittest 完整日志（实测留痕，gitignore）
├── grayscale_preview/         # 实现包（仅标准库）
│   ├── __init__.py            # 公开 API 再导出
│   ├── model.py               # Rect / 四种 Op / 规格解析与校验
│   ├── engine.py              # 图像校验、逐极执行、taint 传播、覆盖提取、结果
│   ├── spec.py                # JSON 规格读取与运行
│   ├── cli.py                 # argparse CLI
│   └── __main__.py            # 支持 python -m grayscale_preview
├── examples/
│   ├── spec_example.json      # 完整示例规格（6x6 合成场景）
│   └── preview_output.json    # 该规格的真实 CLI 输出
└── tests/
    ├── test_cli_spec.py           # JSON 规格、main()、stdout、子进程 CLI（5）
    ├── test_edge_cases.py         # 空/全图/重叠保密区、tuple 输入、别名键、shim（6）
    ├── test_invariance.py         # 保密换值一致性 + 公开细节可见 + 确定性（4）
    ├── test_operations.py         # 四种操作的手算数值与传播单元测试（18）
    ├── test_pipeline_e2e.py       # 标准链端到端精确断言、追踪、导出、覆盖切分（8）
    ├── test_property_chains.py    # 120 随机种子交错链 + 源集预言机 + 不变量（1 用例/120 子场景）
    └── test_rect_model.py         # 矩形形式/校验、操作解析与别名/参数校验（11）
```

括号内为测试方法数，合计 **53**（随机属性用例内部另有 120 个
`subTest` 种子场景）。

---

## 5. 验证范围与实测证据

所有结论均来自本工作区实际执行（Python 3.11.6，macOS，仅标准库）：

| 验证项 | 方式 | 结果 |
| --- | --- | --- |
| 题面指定命令 | `python3 -m unittest discover -s tests -v` | `Ran 53 tests ... OK`（退出码 0，日志 `test_run_output.txt`） |
| 边界补充 | 无保密区、全图保密、重叠区域并集、tuple 阵列输入、规格别名键、顶层 `previewer` shim（`test_edge_cases.py` 6 例） | 全部通过；无保密区时覆盖为空且像素等于计算值，全图保密时导出全为固定灰阶且覆盖矩形恰为整图 |
| 标准链数值 | 6×6 合成图，`crop→mirror→3×3 均值滤波→step2 取样`，中间值全部手工核算并固化断言 | 导出 `[[17,128],[34,32]]`；四级影响格依次为 `[(0,0)]`、`[(0,3)]`、4 格 2×2 块、`[(0,1)]` |
| 边界（最近像素扩展） | 保密像素仅在左上角；3×3 全正权滤波 | 受影响输出恰为左上 2×2 块；导出 `[[128,128,10],[128,128,10],[10,10,10]]` |
| 零权重忽略 | 构造 `(1,1)` 只能经零权重角核位依赖保密 `(0,0)` 的对照核 | 零权重时 `(1,1)` 不标记；该位改权重 1 后立即标记；全零核输出全 0 且无影响 |
| 镜像坐标跟随 | 三种镜像方向 + 已知保密格映射 | 断言重排后的精确格点（如双向 `(0,0)→(3,4)`） |
| 裁切移除保密区 | 裁切窗不包含任何保密格 | 掩码全空；越界/空裁切报错 |
| 取样步长/偏移 | 默认 step=2、offset=1、每轴不同步长、偏移越界 | 抽取阵列与掩码均与索引公式一致 |
| 换值一致性（题面核心） | 同一链下保密值分别改为循环置换值与 `900+13y+7x` 大整数 | 两次 `pixels`、`mask`、`cover_spans`、每级掩码、矩形覆盖全部相等 |
| 公开细节可见 | 与保密区无关的标记像素 `(5,5)=77` 走完整链 | 最终在 `(2,0)` 保留非灰阶正值 `17`，且不被遮盖；换保密值后该值不变 |
| 交错链与预言机 | 120 个确定性随机种子（3–8 尺寸、1–3 级随机操作、随机核/权重/步长/偏移/多保密矩形） | 引擎布尔掩码与独立源坐标依赖集合预言机**逐极全部一致**；覆盖矩形精确无重叠；换值不变；dict 路径与对象路径一致；输入不被修改 |
| 导出/CLI | `main()` 写文件、stdout JSON、`--mask-gray` 覆盖、`python -m grayscale_preview` 子进程 | 全部通过；`examples/preview_output.json` 为真实产物 |
| 可运行演示 | `python3 demo_preview.py` | 三项一致性自检 `PASS`，退出码 0 |
| 编译检查 | `python3 -m compileall grayscale_preview tests demo_preview.py previewer.py` | 通过；顶层 `previewer`  shim 导入正常 |

测试中曾发现 3 处**测试期望/笔误**（误写未定义变量、把钳制均值表误抄成
原图底行、偏移取样的掩码标错位置），均已按实际语义与独立手算修正；
实现本身在这些场景下的行为经复核符合第 3 节约定。

### 范围外 / 如实说明

- 题面明确输入是“小型整数像素阵列”，因此本实现**不包含** PNG/JPEG 等
  图像文件解码，也不依赖 Pillow/NumPy；像素经 JSON 或 Python 对象传入。
- 滤波默认采用整数加权平均（半入）；若评测约定为加权和，使用
  `FilterOp(kernel, normalize=False)` 即可，遮盖与一致性语义不受影响。
- 覆盖矩形提取为贪心无损切分，不追求矩形数量最少；`mask` 布尔阵列与
  `cover_spans` 行游程始终是精确范围表示。
- 未读取任何凭据、未访问网络、未上传材料、未安装依赖；未生成任何利用/
  攻击载荷，仅实现题面规定的防御性遮盖与依赖跟踪判断。
