# 身份复核模块（Identity Review）

一个身份登记台同时收到三类字段来源：人工录入（`MANUAL`）、证件扫描（`SCAN`）与
发证方签认（`ISSUER`）。多个同名记录的不同字段可能分属不同的人。本模块用**规则表**给出的
名字转写、字符别名和「日月互换标记」生成匹配候选，记录每个字段的出处，并输出：

* **可确认对象**（`confirmed`）
* **待复核候选**（`pending`）
* 每个对象**仍缺哪类证据**（`missing_evidence`）

纯标准库实现，无第三方依赖，不联网、不读取凭据、不执行外部程序。

## 核心不变式

1. **证号与生日只在同一份记录中成对出现时才一起呈现。** 引擎绝不会把 A 记录的证号与
   B 记录的生日拼成一份「看起来完整」的证件。若某字段存在但没有与另一身份字段同属一条
   记录，该字段会被列入 `blocked_fields` 并给出原因。
2. **确认（`confirmed`）要求单份 `ISSUER` 记录原生同时载有证号与生日**，且生日无歧义、
   组内无冲突。其他情况一律为 `pending`。
3. **人工更正只可替代被指定的字段。** `ManualCorrection.designated_field` 之外的键一律
   忽略并记入 `ReviewResult.notes`；人工无法凭更改造出「发证方签认」——被更正补上的字段
   不算原生签认。
4. **旧拼写与新拼写命中同一人时只列一次。** 规则表把不同拼写归并到同一规范形式
   （`canonical_name`），同一身份不会因为拼写差异被重复列出；原始拼写保留在
   `spelling_variants` 与 `observations` 中供审计。
5. **同名候选不拼接。** 名称只是「候选信号」而非合并许可；同名但证号/生日冲突的记录各自
   成为独立候选，绝不互相补全字段。

## 公开 API

```python
from identity_review import (
    Record, ManualCorrection, Source, Status,
    load_rules, review, build_candidates,
)
```

### 输入

* `Record(record_id, source, fields, markers=frozenset())`
  * `source`：`Source.MANUAL` / `Source.SCAN` / `Source.ISSUER`（也可传字符串）。
  * `fields`：`{"name": ..., "certificate_id": ..., "birthday": ...}`；其他键作为附加
    观测保留但不参与匹配。
  * `markers`：规则表中配置的「日月互换标记」令牌（见下）。
* `ManualCorrection(correction_id, target_record_id, designated_field, fields)`
  * 只读取 `fields[designated_field]`，其余键被忽略并记录。

### 规则表（`load_rules`）

```python
rules = load_rules({
    "name_transliterations": {          # 规范拼写 -> [旧拼写/别名拼写...]
        "wei zhang": ["wei chang", "weizhang"],
    },
    "character_aliases": {              # 规范字符 -> [别名字符...]
        "a": ["á", "à", "ä"],
    },
    "day_month_swap_marker": "DOB_DM_SWAP",   # 触发放日/月双读的令牌
    "ignored_fields": ["nationality"],  # 可选：仅记录不参与匹配
})
```

转写规则用于把「旧拼写/新拼写」归并到同一 `canonical_name`；字符别名用于折叠形近字符；
当一个 `Record` 的 `markers` 含有 `day_month_swap_marker` 且生日是可在 `DD/MM` 与
`MM/DD` 间互换的数字日期时，`birthday_candidates` 会生成**两个**生日候选，二者都参与匹配，
但歧义未消解前不发布单一生日、不确认对象。

### 主入口

```python
result = review(records, rules, corrections=None)

result.confirmed   # tuple[Subject] 可确认对象
result.pending     # tuple[Subject] 待复核候选
result.notes       # tuple[str] 规则表/更正层面的说明，如「同名若干候选各自独立」
result.to_dict()   # 可直接 json.dumps 的结构
```

### `Subject` 关键字段

| 字段 | 含义 |
| --- | --- |
| `status` | `confirmed` 或 `pending` |
| `name` | 规范名（旧/新拼写归并后的唯一形式） |
| `spelling_variants` | 组内出现过的原始拼写，供审计 |
| `resolved_fields` | 允许一起呈现的字段；证号与生日仅在单条记录同时载有时并存 |
| `provenance` | 每个已解析字段的 `Provenance(record_id, source, raw_value, correction_id?)` |
| `record_ids` / `sources` | 组内记录与来源 |
| `missing_evidence` | 仍缺的证据类别，可能含 `name` / `certificate_id` / `birthday` / `issuer_attested_pair` / `unambiguous_birthday` / `conflict_resolution` |
| `blocked_fields` | 因「不在同一记录」而被冻结、不参与呈现的字段 |
| `conflicts` | 组内冲突字段及其取值集合 |
| `ambiguous_birthdays` | 被日月互换标记影响时的两个生日读数 |
| `document_complete` | 是否存在单条记录同时载有证号与生日 |
| `observations` | 逐字段原始观测（含更正来源），完整审计线索 |
| `review_reasons` | 人类可读的复核理由 |

### 候选审计

```python
cand = build_candidates(record, rules)
cand.canonical_name   # 转写+别名后的规范名
cand.certificate_id   # 规范化证号（保留前导零）
cand.birthdays        # 生日候选（可能两个）
```

## 运行方法

```bash
python3 -m unittest discover -s tests -v
```

演示脚本（可选，非测试）：

```bash
python3 demo.py
```

## 验证范围（均已实测通过）

测试文件均位于 `tests/`，共 42 个用例，覆盖：

* `test_rules.py` — 名字转写/字符别名/大小写与全半角折叠、证号前导零保留、生日归一化、
  日月互换标记的双候选与单候选、候选审计对象。
* `test_engine.py` — 单份发证记录成对确认；非发证来源不确认；**分记录证号+生日不拼接**；
  同名不同人绝不合并；证号缺省的名称记录不随意贴附；旧/新拼写只列一次；人工更正只改指定
  字段、附加键被忽略、未知记录被忽略、缺指定字段被忽略、人工更正无法伪造发证签认。
* `test_scenarios.py` — 日月歧义阻断确认且可与任一读数匹配；生日冲突拆分同名候选；混合
  来源只取发证记录成对字段；两人同名交错时更正互不影响；空输入、仅名称记录、JSON 结构、
  附加字段只记录不匹配。
* `test_conflicts.py` — 同证号不同生日/不同姓名的冲突进入待复核且不外泄他记录字段；在已有
  发证字段上更正仍保持单记录成对；更正写入观测记录；多字段独立更正仍不伪造签认；人工记录
  自带的完整成对字段不能替代发证签认；旧/新拼写归并在待复核状态下同样只列一次。

### 已知边界（据实记录）

* 生日归一化仅对全数字 `A/B/C` 做结构折叠；纯文本或其他格式按紧凑字面比较，不做语义猜测。
* 名称仅靠规则表归并；规则表未收录的拼写不会被自动判定为同一人，只做通用大小写/分隔符
  折叠。
* 当一条仅含名称的记录同时与**多个**同名身份兼容时，不做任何猜测，单独列为待复核候选，
  并在原因中标注同名歧义。

## 目录结构

```
identity_review/
  __init__.py   公开 API 导出
  model.py      数据模型（Record / Correction / Subject / ReviewResult / Provenance）
  rules.py      规则表加载与名字/证号/生日归一化、候选生成
  engine.py     匹配、分组、防拼接、确认与复核判定
tests/          单元与场景测试
demo.py         人工演示脚本
```
