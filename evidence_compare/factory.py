"""本地合成数据构造器与覆盖全部题面现象的综合场景。

仅用于离线功能测试与演示；所有人名、条款、注文均为虚构。
"""

from __future__ import annotations

from typing import Any

from .model import (
    Anchor,
    Block,
    ComparisonOptions,
    Declaration,
    Edge,
    FootnoteFragment,
    Scenario,
)


class ScenarioBuilder:
    """流式构造 :class:`Scenario` 的 dict 输入。"""

    def __init__(self, title: str = "synthetic") -> None:
        self.title = title
        self._blocks: list[dict[str, Any]] = []
        self._columns: list[dict[str, Any]] = []
        self._edges: list[dict[str, Any]] = []
        self._anchors: list[dict[str, Any]] = []
        self._footnotes: list[dict[str, Any]] = []
        self._declarations: list[dict[str, Any]] = []
        self._options: dict[str, Any] = {}
        self._column_cursors: dict[tuple[int, int], int] = {}

    def block(
        self,
        bid: str,
        page: int,
        column: int,
        box: str,
        text: str,
        order: int | None = None,
    ) -> "ScenarioBuilder":
        key = (page, column)
        if order is None:
            order = self._column_cursors.get(key, 0)
            self._column_cursors[key] = order + 1
        self._blocks.append(
            {"id": bid, "page": page, "column": column, "box": str(box), "text": text, "order": order}
        )
        return self

    def column(self, page: int, column: int, block_ids: list[str]) -> "ScenarioBuilder":
        self._columns.append({"page": page, "column": column, "block_ids": block_ids})
        return self

    def edge(self, eid: str, source: str, target: str, kind: str = "body") -> "ScenarioBuilder":
        self._edges.append({"id": eid, "source": source, "target": target, "kind": kind})
        return self

    def anchor(
        self,
        aid: str,
        block_id: str,
        label: str,
        marker: str | None = None,
        offset: int | None = None,
    ) -> "ScenarioBuilder":
        self._anchors.append(
            {"id": aid, "block_id": block_id, "label": label, "marker": marker, "offset": offset}
        )
        return self

    def footnote(
        self,
        fid: str,
        page: int,
        column: int,
        box: str,
        text: str = "",
        label: str | None = None,
        note_id: str | None = None,
    ) -> "ScenarioBuilder":
        self._footnotes.append(
            {
                "id": fid,
                "note_id": note_id,
                "page": page,
                "column": column,
                "box": str(box),
                "label": label,
                "text": text,
            }
        )
        return self

    def declaration(self, did: str, text: str, references: list[str] | None = None) -> "ScenarioBuilder":
        self._declarations.append({"id": did, "text": text, "references": references or []})
        return self

    def options(self, **kwargs: Any) -> "ScenarioBuilder":
        self._options.update(kwargs)
        return self

    def to_dict(self) -> dict[str, Any]:
        return {
            "title": self.title,
            "blocks": list(self._blocks),
            "columns": list(self._columns),
            "edges": list(self._edges),
            "anchors": list(self._anchors),
            "footnotes": list(self._footnotes),
            "declarations": list(self._declarations),
            "options": dict(self._options),
        }

    def build(self) -> Scenario:
        return Scenario.from_dict(self.to_dict())


def comprehensive_scenario() -> Scenario:
    """综合正常场景：单栏声明、同页跨栏注号重编、脚注跨页续接、
    正文跨页续接边、无注声明，且全部归属唯一确定。

    布局（全部为虚构合成数据）::

        第1页 第1栏                         第1页 第2栏
        b-p1c1-1 框A01  D1 文本[1]          b-p1c2-1 框B01  D2 文本[1]（注号重编）
        b-p1c1-2 框A02  D3 前半[2]          脚注 fn-p1c2-1 框F3 注号1 -> N_BETA
        脚注 fn-p1c1-1 框F1 注号1 -> N_ALPHA
        脚注 fn-p1c1-2 框F2 注号2 -> N_GAMMA（续接边 fe-gamma）
        -------- 跨页正文边 e-body-d3 --------
        第2页 第1栏
        b-p2c1-1 框C01  D3 后半
        b-p2c1-2 框C02  D4 文本（无注）
        脚注 fn-p2c1-1 框F4（N_GAMMA 续接片段，无注号）
    """
    b = ScenarioBuilder(title="综合合成场景：栏流/重编号/跨页脚注")

    # ---- 第 1 页第 1 栏 ----
    b.block("b-p1c1-1", 1, 1, "A01", "第一条 甲方应于三日内支付款项[1]。")
    b.block("b-p1c1-2", 1, 1, "A02", "第三条 尾款[2]于验收后")
    b.column(1, 1, ["b-p1c1-1", "b-p1c1-2"])

    # ---- 第 1 页第 2 栏（同页注号从 1 重新编号）----
    b.block("b-p1c2-1", 1, 2, "B01", "第二条 乙方应于七日内交付货物[1]。")
    b.column(1, 2, ["b-p1c2-1"])

    # ---- 第 2 页第 1 栏 ----
    b.block("b-p2c1-1", 2, 1, "C01", "十日内结清。")
    b.block("b-p2c1-2", 2, 1, "C02", "第四条 本合同自双方签署之日起生效。")
    b.column(2, 1, ["b-p2c1-1", "b-p2c1-2"])

    # ---- 正文跨页续接边（D3 的两半）----
    b.edge("e-body-d3", "b-p1c1-2", "b-p2c1-1", kind="body")

    # ---- 注号锚点 ----
    b.anchor("a-d1", "b-p1c1-1", "1", marker="[1]")
    b.anchor("a-d2", "b-p1c2-1", "1", marker="[1]")
    b.anchor("a-d3", "b-p1c1-2", "2", marker="[2]")

    # ---- 脚注片段 ----
    b.footnote("fn-alpha", 1, 1, "F1", "注一：付款账户以甲方书面通知为准。", label="1", note_id="N_ALPHA")
    b.footnote("fn-beta", 1, 2, "F3", "注一（第二栏重新编号）：交货地点为乙方仓库。", label="1", note_id="N_BETA")
    b.footnote("fn-gamma-head", 1, 1, "F2", "注二：尾款总额为人民币壹万元整。", label="2", note_id="N_GAMMA")
    b.footnote("fn-gamma-cont", 2, 1, "F4", "续注：验收期为收货后五个工作日。", label=None, note_id="N_GAMMA")
    b.edge("fe-gamma", "fn-gamma-head", "fn-gamma-cont", kind="footnote")

    # ---- 签认声明（原文 + 实际引用的规范注释）----
    b.declaration("D1", "第一条 甲方应于三日内支付款项[1]。", ["N_ALPHA"])
    b.declaration("D2", "第二条 乙方应于七日内交付货物[1]。", ["N_BETA"])
    b.declaration("D3", "第三条 尾款[2]于验收后十日内结清。", ["N_GAMMA"])
    b.declaration("D4", "第四条 本合同自双方签署之日起生效。", [])

    return b.build()


def ambiguity_scenario() -> Scenario:
    """双解释歧义场景：同一声明文本在两处物理框逐字重现，且两处锚点
    都能满足其实际引用注释；另含一项在两种解释中落点不变的声明。

    全局存在两个可行解释，D_AMB 在其中分别落在
    第2页框 X1 与第3页框 Y1；D_FIX 始终落在第4页框 Z1。
    """
    b = ScenarioBuilder(title="歧义合成场景：两处可核对落点")

    b.block("amb-x", 2, 1, "X1", "争议金额为人民币壹佰万元整[1]。")
    b.column(2, 1, ["amb-x"])
    b.block("amb-y", 3, 2, "Y1", "争议金额为人民币壹佰万元整[1]。")
    b.column(3, 2, ["amb-y"])

    b.block("fix-z", 4, 1, "Z1", "本确认书经双方签章后生效。[1]")
    b.column(4, 1, ["fix-z"])

    b.anchor("a-amb-x", "amb-x", "1", marker="[1]")
    b.anchor("a-amb-y", "amb-y", "1", marker="[1]")
    b.anchor("a-fix", "fix-z", "1", marker="[1]")

    # 两条竞争的物理脚注记录，链首注号均为 1，规范注释同为 N_AMB。
    b.footnote("fn-amb-x", 2, 1, "FX1", "争议金额说明（定位记录候选甲）。", label="1", note_id="N_AMB")
    b.footnote("fn-amb-y", 3, 2, "FY1", "争议金额说明（定位记录候选乙）。", label="1", note_id="N_AMB")
    b.footnote("fn-fix", 4, 1, "FZ1", "生效条件说明。", label="1", note_id="N_FIX")

    b.declaration("D_AMB", "争议金额为人民币壹佰万元整[1]。", ["N_AMB"])
    b.declaration("D_FIX", "本确认书经双方签章后生效。[1]", ["N_FIX"])
    # 注意：D_FIX 原文把 [1] 放在句末，而块文本中 [1] 在句末，一致。
    return b.build()


def interleaving_scenario() -> Scenario:
    """交错 + 物理块唯一归属场景。

    D_A 有两个局部候选：
      - 候选甲（第1页第1栏）[pre-a, shared-x]，但 shared-x 同时是 D_B
        唯一序列 [shared-x, b-only-z] 的首块；
      - 候选乙（第2页 [pre-a2] --边--> 第3页 [shared-y]），文本同样
        等于 D_A，且不与 D_B 争抢。
    全局回溯只能选择候选乙，因此 D_A 被唯一性约束确定到第2页框 PA2，
    D_B 确定到第1页框 X0。
    """
    b = ScenarioBuilder(title="交错合成场景：块争抢与唯一性消解")

    b.block("pre-a", 1, 1, "PA1", "甲方前置：")
    b.block("shared-x", 1, 1, "X0", "共有条款内容。")
    b.block("b-only-z", 1, 1, "Z0", "乙方专项说明。")
    b.column(1, 1, ["pre-a", "shared-x", "b-only-z"])

    b.block("pre-a2", 2, 1, "PA2", "甲方前置：")
    b.block("shared-y", 3, 1, "Y0", "共有条款内容。")
    b.column(2, 1, ["pre-a2"])
    b.column(3, 1, ["shared-y"])
    b.edge("e-alt-da", "pre-a2", "shared-y", kind="body")

    b.declaration("D_A", "甲方前置：共有条款内容。", [])
    b.declaration("D_B", "共有条款内容。乙方专项说明。", [])
    return b.build()


def unresolvable_contention_scenario() -> Scenario:
    """无解场景：两项声明都只能使用同一块，且没有替代序列。"""
    b = ScenarioBuilder(title="无解合成场景：不可消解的块争抢")
    b.block("only-x", 1, 1, "X0", "同一段唯一文本。")
    b.column(1, 1, ["only-x"])
    b.declaration("D1", "同一段唯一文本。", [])
    b.declaration("D2", "同一段唯一文本。", [])
    return b.build()


def text_mismatch_scenario() -> Scenario:
    """无解场景：声明原文在任何块序列中都无法逐字还原。"""
    b = ScenarioBuilder(title="无解合成场景：文本不匹配")
    b.block("b1", 1, 1, "A1", "实际记录的文本内容。")
    b.column(1, 1, ["b1"])
    b.declaration("D1", "签认原文与定位记录不一致的声明。", [])
    return b.build()


def reference_mismatch_scenario() -> Scenario:
    """文本能匹配，但锚点解析出的注释与声明实际引用不一致。"""
    b = ScenarioBuilder(title="约束过滤场景：引用注释不一致")
    b.block("b1", 1, 1, "A1", "条款正文[1]。")
    b.column(1, 1, ["b1"])
    b.anchor("a1", "b1", "1", marker="[1]")
    b.footnote("fn1", 1, 1, "F1", "物理脚注内容。", label="1", note_id="N_PHYSICAL")
    b.declaration("D1", "条款正文[1]。", ["N_DECLARED"])
    return b.build()
