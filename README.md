# redact-accept

离线验收库：给定带旋转/平移的嵌套矩形图层、剪裁框、打印出血范围、
辅助阅读顺序、已批准外发的原始字段和拟采用的遮盖，逐页、逐投影地报告
仍有哪一部分可见，并给出对应的原始字段与变换链。

纯标准库，Python 3.11+，不做任何联网或外部调用。几何全部用
`fractions.Fraction` 精确计算，数据集被约束在整数网格上，因此没有浮点误差。

## 三个投影

公开表单在不同通道里经过不同的投影，库把三者独立评估：

| 投影 | 可见范围 | 说明 |
|------|----------|------|
| `preview` | 剪裁框 `clip` | 交互预览 |
| `print` | 打印出血 `bleed`（缺省回退到 `clip`） | 分页打印 |
| `text` | 剪裁框 `clip` | 文本辅助阅读顺序 |

关键语义：

- 所有几何都先映射到**投影空间**（`layer -> ... -> view -> projection`），
  剪裁/出血边界和页首区域也一样映射。遮盖只在它所在投影里遮盖当前可见的范围。
- 因此同一个遮盖在不同投影里效果可能不同：例如 `preview` 的 `clip` 截掉了字段
  尾部因而"完全盖住"，而 `print` 的 `bleed` 更大，字段尾部重新露出。
- 文字项进入阅读顺序后**按自身几何与自身来源单独核查**，不因原字段被遮盖就
  判定为不可读，也不因原字段可见就判定为与来源一致。
- 页首告知（`notices`）若声称某字段被遮盖，但该字段在该投影里仍可读，则判为
  `false-alarm`（页首误告）；只有落在页首区域内才按页首告知评估。
- 共享图层在两页上采用不同放置（rotation/translation）或不同裁剪时会单独列出，
  并区分 `placement` 与 `crop` 两类差异。

## 数据集格式

```jsonc
{
  "schema": "redact-acceptance/1",
  "name": "optional",
  "layers": [
    {"id": "root", "parent": null},
    // transform 为仿射矩阵 [a,b,c,d,e,f]；仅允许旋转(90°整数倍)/反射/平移，
    // 且所有矩阵元素与坐标必须是整数。
    {"id": "turn", "parent": "root", "transform": [0,1,-1,0,0,0]}
  ],
  "fields": [
    // 已批准外发的原始字段，rect 为图层内坐标。
    {"id": "acct", "label": "account", "value": "1234",
     "layer": "turn", "rect": [0,0,4,2]}
  ],
  "covers": [
    // 拟采用的遮盖。visible_on 为 "all" 或投影名列表；默认 opaque=true。
    {"id": "c", "layer": "root", "rect": [0,0,2,4],
     "opaque": true, "visible_on": ["preview", "print"]}
  ],
  "pages": [
    {"id": "p1",
     "clip": [0,0,20,20],           // 必填
     "bleed": [-1,-1,22,22],        // 可选；缺失时 print 回退到 clip
     "header": [0,0,20,2],          // 可选；页首区域（页坐标）
     "view": [1,0,0,1,0,0],         // 可选；页视图矩阵
     "layers": ["root","turn"],     // 可选；缺省为该页放置全部图层
     "placements": {"root":[1,0,0,1,0,0], "turn":[1,0,0,1,10,0]},
     "projections": {               // 可选；缺省为单位矩阵
       "preview": [1,0,0,1,0,0],
       "print":   [1,0,0,1,5,5],
       "text":    [1,0,0,1,0,0]
     },
     "approved": ["acct"],          // 本页已批准外发的字段
     "proposed": ["c"],             // 本页拟采用的遮盖
     "text_items": [
       {"id":"t1","layer":"turn","rect":[0,0,4,2],
        "text":"1234","source":"acct","order":0}
     ],
     "notices": [
       {"id":"n1","layer":"root","rect":[0,0,20,2],
        "text":"account hidden","field":"acct"}   // claims 仅支持 "covered"
     ]}
  ]
}
```

加载时对以下情况严格报错（`SchemaError`，带 JSON 路径）：
未知/重复 id、未知父图层、图层环、未知投影、非整数坐标或矩阵、非正交/非单位
矩阵（剪切、缩放）、奇异矩阵、未知字段/遮盖引用、重复 order、缺少必填键等。

## 公开 API

```python
from redact_accept import load_json_file, load_dataset, evaluate, evaluate_page

scene  = load_json_file("fixtures/kitchen_sink.json")   # 或 load_dataset(dict)
report = evaluate(scene)                                 # 评估全部页面 × 三个投影
dump   = report.to_dict()                                # 纯 JSON 可序列化

page_report = report.page("p1", "print")                 # 取指定页/投影
```

`evaluate` 返回 `Report`：

- `Report.dataset`：数据集名称。
- `Report.pages`：每个 `(page, projection)` 一项 `PageReport`。
- `Report.setups`：共享图层在不同页上的差异（`SetupFinding`），
  `differences` 为 `("placement",)`、`("crop",)` 或二者。

`PageReport` 字段：

- `page_id` / `projection` / `boundary`（`clip` 或 `bleed`）/ `boundary_rect`
- `covers`：本投影下的遮盖，含 `effective_in_projection`
- `fields`：每个已批准字段的 `status`（`visible` / `covered` / `outside` /
  `unplaced`）、`visible_parts`（仍可见的矩形碎片）、`covered_by`、`chain`
- `text`：每个文字项的 `readable`、`source_matches_text`、`source_note`、`chain`
- `notices`：每条页首告知的 `verdict`（`accurate` / `false-alarm` /
  `not-in-header`）、`field_status`
- `shared_layers`：与其它页存在差异的图层 id
- `leaks`：字段已被完全覆盖、但声称来自该字段的文字项仍可读的情况

变换链 `chain` 是应用顺序的矩阵列表（`steps`），首个矩阵先作用于源矩形，
最后一步恒为投影矩阵；`chain.matrix` 是合成结果。

底层几何也可单独使用：`Rect`、`Affine`、`subtract`、`subtract_many`、
`build_chain`、`visible_region`、`layer_page_matrix`。

## 运行

```bash
# 测试
python3 -m unittest discover -s tests -v

# 单独运行某文件
python3 -m unittest tests.test_engine -v

# 命令行：输出 JSON 报告
python3 -m redact_accept fixtures/kitchen_sink.json
```

无需安装任何依赖；在仓库根目录运行即可（包目录 `redact_accept/` 与
`tests/` 同层）。

## 验证范围

`tests/` 中的断言全部基于整数网格上手算可核对的构造：

- `test_geometry.py`：精确矩形运算、90° 旋转、矩阵合成顺序、差集面积守恒、
  分数精确性。
- `test_schema.py`：各类非法输入（非整数、剪切、缩放、环、未知引用等）必须报错。
- `test_engine.py`：三投影独立映射、遮盖的投影可见性、部分/完全覆盖、
  文字项来源核查、泄漏判定、页首误告、共享图层的裁剪/放置差异、报告结构。
- `test_edge_cases.py`：相切边、零面积、堆叠与重叠遮盖、嵌套旋转合成、
  未放置图层、页面视图变换，以及"出血范围让被剪裁遮盖的字段尾部重新露出"
  这一核心交错情形。
- `test_fixtures.py`：从磁盘加载两个夹具并经 CLI 端到端验证。

`fixtures/kitchen_sink.json` 覆盖旋转+嵌套图层、三投影不同可见范围、两页不同
裁剪的共享图层与页首告知；`fixtures/leaks_and_notices.json` 覆盖仅打印投影
生效的遮盖与页首区域。

## 已知范围

- 旋转只支持 90° 的整数倍（整数网格上可精确表达的旋转）。
- 覆盖判定基于矩形碎片差集，不建模半透明或层级叠加顺序；`opaque=false` 的遮盖
  不参与遮挡。
- 不解析真实 PDF；数据集即本库的输入契约。
