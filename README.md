# 交接单回执离线归档核对模块（receipt_archive）

离线、纯标准库（Python 3.11.6）的归档核对模块。输入几本"能从同一编号重新起印"的
交接单（页序、撕口图样、允许使用时段、换本需销号的页）以及已经确认的回执，
输出**回执可能对应的全部账页**、**在所有合法配对中都成立的对应关系**，并在冲突时
指出**哪几张回执已经没有足够的可用账页**。

不联网、不读取凭据、不写系统状态；只读取调用方显式给出的 JSON 清单。

---

## 一、题面规则如何落到实现上

| 题面要求 | 实现 |
| --- | --- |
| 几本单据"能从同一编号重新起印" | 每一页的物理身份是 `(book, ref)`，扁平写法 `BOOK:REF`。`A:01` 与 `B:01` 是两张不同的页，**不会**被当成同一页 |
| 一本单据的同一联只能认领一次 | 二部图匹配：每条回执恰好占用一页，每页至多被一条回执占用 |
| 作废页不得承接实物 | `voided_pages` 与"换本时需销号的页"都会让该页退出候选集合；即使被"已确认回执"指向也判为矛盾 |
| 部分回执只有撕口图样和交接时段 | 图样做连续子串匹配；回执时段必须与页面的可用时段**有交集** |
| 跨越午夜的时段按登记地解释 | 两个时刻按登记地（IANA 时区名或 `+08:00` 偏移）解释为本地墙钟；结束读数不晚于开始即视为次日；真实长度按 UTC 计算，夏令时切换按真实时间计 |
| 已确认的回执 | 可以是绝对时刻（用于按页面时段过滤），也可以钉死具体页（作为强制指派），二者可同时给出 |

判定为**冲突**的方式是 Hall 条件：若某组回执的可用页少于该组回执数，该组就不可能全部
认领。程序会给出一个**极小**的 Hall 亏缺集合（去掉其中任一条就不再亏缺），即"已经没有
足够可用账页"的那几张回执，并列出它们合起来可用的页。

## 二、公开 API

```python
from receipt_archive import (
    build_archive,          # dict -> Archive（严格校验）
    analyse,                # Archive -> CheckReport
    check_manifest,         # dict -> CheckReport（最常见入口）
    check_file,             # path -> CheckReport
    pairings_for_claim,     # Archive, 回执, 页 -> 该认领成立的全部合法配对
    render_text,            # CheckReport -> 多行文本
    format_key, page_key, parse_page_key,
    ParseError, ArchiveError,
)
```

### `check_manifest(manifest, *, pattern_mode="overlap", include_pairings=False) -> CheckReport`

`CheckReport` 主要字段/方法：

| 名称 | 含义 |
| --- | --- |
| `feasible` | 是否存在把每条回执都配到不同页的方案 |
| `candidates[rid]` | 满足图样/未作废/书范围/时段条件的页（候选边），含匹配位置 |
| `possible_pages(rid)` | **该回执可能对应的全部账页**（该边属于某个完整合法配对；用见证配对证明，不是"看起来能匹配"） |
| `forced_relations()` | **在所有合法配对中都成立**的 `回执 -> 页`（该边属于全部完美匹配；等价于 `possible_pages` 只有一个元素） |
| `conflicts` | 冲突时的极小 Hall 亏缺集合：`receipts`、`available_pages`、`deficiency`、`reason` |
| `failed_receipts()` | 冲突时"已经没有足够可用账页"的回执集合 |
| `pairings` | 可选，列出合法配对（有上限，`pairings_truncated` 标记截断） |
| `warnings` | 例如"已确认的页与撕口图样不符"（确认书优先于模糊图样，但记录警告） |
| `as_dict()` | 可直接 `json.dumps` 的结构 |

`pattern_mode`：

* `"overlap"`（默认）——图样是页面标记序列中的一段连续子序列，页面可更长；
* `"strict"`——页面标记必须与图样等长且完全一致。

标记比较大小写不敏感；`*` 恰好匹配一个标记。两种模式都保留，因为库存图样的
"重叠还是整页"并无定论，程序不替使用者假设。

### `pairings_for_claim(archive, receipt, page, *, max_pairings=1000)`

返回该回执占用指定页时**全部**合法配对（受上限约束），用于复核单条断言。

## 三、清单格式

```json
{
  "books": [
    {
      "id": "A",
      "page_order": ["01", "02", "03"],
      "pages": [
        {"ref": "01", "marks": ["crown", "wave"]},
        {"ref": "02", "marks": ["wave", "star"],
         "available": [{"locale": "Asia/Shanghai",
                        "start": "2026-11-30 23:00", "end": "01:00"}]}
      ],
      "default_locale": "Asia/Shanghai"
    }
  ],
  "receipts": [
    {"id": "R1", "book": "A", "pattern": ["crown"],
     "window": {"locale": "Asia/Shanghai",
                "start": "2026-11-30 22:00", "end": "2026-12-01 02:00"}}
  ],
  "confirmed_receipts": {
    "R1": "2026-11-30T23:30:00+08:00",
    "R2": {"page": "B:02", "at": "2026-11-30T23:30:00+08:00"}
  },
  "voided_pages": [{"book": "A", "ref": "03"}],
  "transitions": [
    {"book": "A", "at_index": 2,
     "voided_at_transition": ["02", "03"],
     "at": "2026-12-01T00:00:00+08:00",
     "note": "换本"}
  ]
}
```

要点：

* `books` 的书写顺序即各本的使用先后；`transitions[].book` 表示该本在此处换出，
  **下一本书**从这个时刻起可用，该书从此不再可用。`at` 未知时可省略，此时只有
  `voided_at_transition` 起销号作用。
* `receipts[].book` 可选：给出则只在该本范围内找页，省略则跨书查找。
* 时段绑定：`window` 必须给出 `start`、`end`；`locale` 可写在 `window`、`receipt`
  或继承 `book.default_locale`。允许 `"02:00"` 这种只写钟点的结束值（沿用开始的日期），
  方便只有撕口图样的回执。
* 页的 `available` 是该页自身的可用时段；为空表示该页没有额外时间限制。
* 已确认回执：字符串=绝对时刻（必须带偏移或 `Z`）；对象可含 `page`（可写
  `"B:02"` 或 `{"book":"B","ref":"02"}`）与 `at`。
* 严格校验：未知键、重复 id、`page_order` 与 `pages` 不一致、作废页不存在、
  引用不存在的回执/书/页、无法解析的时刻、未知时区等都会抛 `ParseError`
  （`ArchiveError` 的子类），并带出错位置。

## 四、运行方法

```bash
# 测试（题面指定命令）
python3 -m unittest discover -s tests -v

# 命令行
python3 -m receipt_archive examples/ledger.json                # 文本报告
python3 -m receipt_archive examples/ledger.json --pairings     # 追加合法配对
python3 -m receipt_archive examples/ledger.json --pattern-mode strict
python3 -m receipt_archive examples/ledger.json --json         # JSON 报告
```

退出码：`0` 可行，`1` 冲突，`2` 清单无法解析或文件不可读。

## 五、验证范围（全部为本地合成数据，均已实际运行）

`tests/` 共 58 个用例，覆盖：

1. **时段跨越午夜**（`test_timewindow.py`）
   * 22:00→02:00 在登记地时区为 4 小时；
   * 结束早于开始视为次日；只写钟点的结束值沿用开始日期；
   * 同一墙钟在 `Asia/Shanghai` 与 `UTC` 下结论不同；
   * 夏令时切换按真实时间计（纽约 2026-11-01 回拨：22:00→02:00 为 5 小时）；
   * `+08:00` 偏移写法；非 ISO 时刻被拒。
2. **图样匹配**（`test_patterns.py`）：连续子串、整页严格、`*` 单标记、大小写不敏感、
   重复图样、非法标记/模式。
3. **匹配语义**（`test_matching.py`）
   * `possible_pages` 只含能进入完整合法配对的页（用见证配对证明）；
   * `forced_relations` 与穷举结果一致；
   * 两本同名编号的页是不同物理页；回执固定书时只在该书范围；
   * `pairings_for_claim` 与穷举一致；不可行认领返回空。
4. **业务语义**（`test_semantics.py`）
   * 作废页不承接实物；换本销号页退出候选；
   * 已确认页钉死回执；已确认时刻按页面时段过滤；同一页被两条确认同时钉住判冲突；
   * 确认页与图样不符 → 保留确认并给警告；
   * Hall 亏缺极小集合（3 条回执只有 2 页时精确点名 3 条，与无关的第 4 条区分）；
   * 回执时段与页时段无交集判冲突；午夜页时段与回执时段相接；
   * 已知换本时刻后，跨换本时刻的回执可取两侧任一本，换本后回执不能再用旧本。
5. **交叉校验**（`test_crosscheck.py`）
   * 300 个随机小清单：逐条把 `feasible`、`possible_pages`、`forced` 与**穷举枚举**
     的独立参考实现比对（可行、不可行两类都实际出现并被断言）；
   * 120 个随机清单：`--pairings` 列举结果与穷举集合完全一致。
6. **校验与命令行**（`test_validation.py`）：未知键、重复 id、页序不一致、作废未知页、
   歧义裸页号、未知时区、越界换本下标、未知回执确认；`check_file` 往返；CLI 退出码
   0/1/2、`--json`、`render_text` 内容。

另有 `examples/ledger.json` 作为可运行示例：两本书、三条跨午夜回执、一处旺本销号，
跑出 8 个合法配对且无强制关系。

未被实测覆盖的部分（如实记录）：真实档案馆藏清单未提供，故以上全部为**合成数据**；
`pattern_mode` 默认取 `overlap`，真实图样究竟是"连续段"还是"整页"需使用者按实物选择；
"换本时需销号的页"在清单中用 `voided_at_transition` 显式给出，模块不根据 `at_index`
自动推断哪些页需要销号（`at_index` 仅作位置记录与越界校验）。
