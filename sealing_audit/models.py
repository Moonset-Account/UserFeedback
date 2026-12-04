"""领域模型与输入校验。

所有字段都是不透明标识或整数，不包含正文、收件人姓名等敏感内容。

输入结构（字典形式见 ``Problem.from_dict`` / ``problem_from_dict``）：

* pages: 每张实体页一次声明。page_id 全局唯一；(document_id, doc_index)
  表示该页在所属文件内的页序，doc_index 在同一文件内唯一。
* tab_candidates: 页签编号 -> 该页签可能对应的实体页编号列表。
* bundles: 不能拆开的连续折页束；每束给出同文件内连续的页编号列表，
  整束必须落在同一个封套内，且束内顺序固定。
* recipients: 每个收件人（仅用不透明 recipient_id 表示）应有的页序，
  即按 (文件, 页序) 排好的页编号列表；recipients 与 envelopes 按下标一一对应。
* envelopes: 各封套可见的前页签、后页签和总张数（实体页单位）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence


class ValidationError(ValueError):
    """输入数据自相矛盾或不满足题面前提时抛出。"""


@dataclass(frozen=True)
class Page:
    """一张实体页。全批中每张实体页只能使用一次。"""

    page_id: str
    document_id: str
    doc_index: int


@dataclass(frozen=True)
class Bundle:
    """不能拆开的连续折页束（同一份文件内的连续页，顺序固定）。"""

    bundle_id: str
    page_ids: tuple[str, ...]


@dataclass(frozen=True)
class RecipientPlan:
    """一个收件人应有的页序（仅不透明编号，不含姓名）。"""

    recipient_id: str
    expected_page_ids: tuple[str, ...]


@dataclass(frozen=True)
class EnvelopeScan:
    """封套扫描记录：可见的前/后页签与总张数。"""

    envelope_id: str
    front_tab: str
    back_tab: str
    sheet_count: int


@dataclass(frozen=True)
class Problem:
    pages: tuple[Page, ...]
    tab_candidates: Mapping[str, tuple[str, ...]]
    bundles: tuple[Bundle, ...]
    recipients: tuple[RecipientPlan, ...]
    envelopes: tuple[EnvelopeScan, ...]

    MAX_PAGES = 10

    @staticmethod
    def from_dict(data: Mapping[str, Any]) -> "Problem":
        if not isinstance(data, Mapping):
            raise ValidationError("输入必须是映射结构")

        raw_pages = data.get("pages")
        if not isinstance(raw_pages, Sequence) or isinstance(raw_pages, (str, bytes)):
            raise ValidationError("pages 必须是列表")
        pages: list[Page] = []
        seen_page_ids: set[str] = set()
        seen_doc_positions: set[tuple[str, int]] = set()
        for raw in raw_pages:
            if not isinstance(raw, Mapping):
                raise ValidationError("pages 中每项必须是映射")
            page_id = _require_str(raw, "page_id", "page")
            document_id = _require_str(raw, "document_id", "page")
            doc_index = _require_int(raw, "doc_index", "page")
            if page_id in seen_page_ids:
                raise ValidationError(f"页编号重复: {page_id}")
            position = (document_id, doc_index)
            if position in seen_doc_positions:
                raise ValidationError(
                    f"文件 {document_id} 内页序 {doc_index} 被多张页占用"
                )
            seen_page_ids.add(page_id)
            seen_doc_positions.add(position)
            pages.append(Page(page_id, document_id, doc_index))
        if not pages:
            raise ValidationError("至少需要一张实体页")
        if len(pages) > Problem.MAX_PAGES:
            raise ValidationError(
                f"本核对器仅支持 {Problem.MAX_PAGES} 张以内材料，"
                f"实际 {len(pages)} 张"
            )

        raw_tabs = data.get("tab_candidates")
        if not isinstance(raw_tabs, Mapping):
            raise ValidationError("tab_candidates 必须是映射")
        tab_candidates: dict[str, tuple[str, ...]] = {}
        for tab_id, candidates in raw_tabs.items():
            if not isinstance(tab_id, str) or not tab_id:
                raise ValidationError("页签编号必须是非空字符串")
            if not isinstance(candidates, Sequence) or isinstance(
                candidates, (str, bytes)
            ):
                raise ValidationError(f"页签 {tab_id} 的候选页必须是列表")
            candidate_tuple = tuple(candidates)
            if not candidate_tuple:
                raise ValidationError(f"页签 {tab_id} 没有任何候选页")
            if len(set(candidate_tuple)) != len(candidate_tuple):
                raise ValidationError(f"页签 {tab_id} 的候选页存在重复")
            for page_id in candidate_tuple:
                if not isinstance(page_id, str) or page_id not in seen_page_ids:
                    raise ValidationError(
                        f"页签 {tab_id} 引用了不存在的页: {page_id!r}"
                    )
            tab_candidates[tab_id] = candidate_tuple

        raw_bundles = data.get("bundles", [])
        if not isinstance(raw_bundles, Sequence) or isinstance(
            raw_bundles, (str, bytes)
        ):
            raise ValidationError("bundles 必须是列表")
        bundles: list[Bundle] = []
        bundled_pages: set[str] = set()
        page_by_id = {p.page_id: p for p in pages}
        for raw in raw_bundles:
            if not isinstance(raw, Mapping):
                raise ValidationError("bundles 中每项必须是映射")
            bundle_id = _require_str(raw, "bundle_id", "bundle")
            if any(b.bundle_id == bundle_id for b in bundles):
                raise ValidationError(f"折页束编号重复: {bundle_id}")
            page_ids = raw.get("page_ids")
            if not isinstance(page_ids, Sequence) or isinstance(
                page_ids, (str, bytes)
            ) or len(page_ids) < 2:
                raise ValidationError(
                    f"折页束 {bundle_id} 必须包含至少两个连续页编号"
                )
            id_tuple = tuple(page_ids)
            if len(set(id_tuple)) != len(id_tuple):
                raise ValidationError(f"折页束 {bundle_id} 内页编号重复")
            for page_id in id_tuple:
                if not isinstance(page_id, str) or page_id not in seen_page_ids:
                    raise ValidationError(
                        f"折页束 {bundle_id} 引用了不存在的页: {page_id!r}"
                    )
                if page_id in bundled_pages:
                    raise ValidationError(
                        f"页 {page_id} 同时属于多个折页束，折页束不得重叠"
                    )
            docs = {page_by_id[pid].document_id for pid in id_tuple}
            if len(docs) != 1:
                raise ValidationError(f"折页束 {bundle_id} 必须属于同一份文件")
            indices = [page_by_id[pid].doc_index for pid in id_tuple]
            if indices != sorted(indices) or len(set(indices)) != len(indices):
                raise ValidationError(f"折页束 {bundle_id} 必须按文件页序排列")
            if indices != list(range(indices[0], indices[-1] + 1)):
                raise ValidationError(
                    f"折页束 {bundle_id} 必须是文件内连续页，不得跳过中间页"
                )
            for page_id in id_tuple:
                bundled_pages.add(page_id)
            bundles.append(Bundle(bundle_id, id_tuple))

        raw_recipients = data.get("recipients")
        if not isinstance(raw_recipients, Sequence) or isinstance(
            raw_recipients, (str, bytes)
        ) or not raw_recipients:
            raise ValidationError("recipients 必须是非空列表")
        recipients: list[RecipientPlan] = []
        planned_pages: set[str] = set()
        recipient_ids: set[str] = set()
        for raw in raw_recipients:
            if not isinstance(raw, Mapping):
                raise ValidationError("recipients 中每项必须是映射")
            recipient_id = _require_str(raw, "recipient_id", "recipient")
            if recipient_id in recipient_ids:
                raise ValidationError(f"收件人编号重复: {recipient_id}")
            recipient_ids.add(recipient_id)
            expected = raw.get("expected_page_ids")
            if (
                not isinstance(expected, Sequence)
                or isinstance(expected, (str, bytes))
                or not expected
            ):
                raise ValidationError(
                    f"收件人 {recipient_id} 的应有页序必须是非空列表"
                )
            expected_tuple = tuple(expected)
            last_index: dict[str, int] = {}
            for page_id in expected_tuple:
                if not isinstance(page_id, str) or page_id not in seen_page_ids:
                    raise ValidationError(
                        f"收件人 {recipient_id} 的页序引用了不存在的页: {page_id!r}"
                    )
                if page_id in planned_pages:
                    raise ValidationError(
                        f"页 {page_id} 被分配给多个收件人的应有页序"
                    )
                page = page_by_id[page_id]
                previous = last_index.get(page.document_id)
                if previous is not None and page.doc_index <= previous:
                    raise ValidationError(
                        f"收件人 {recipient_id} 的页序中，文件 "
                        f"{page.document_id} 的页未保持页序"
                    )
                last_index[page.document_id] = page.doc_index
                planned_pages.add(page_id)
            recipients.append(RecipientPlan(recipient_id, expected_tuple))

        if planned_pages != seen_page_ids:
            missing = sorted(seen_page_ids - planned_pages)
            extra = sorted(planned_pages - seen_page_ids)
            raise ValidationError(
                "应有页序必须恰好覆盖全部实体页一次；"
                f"未纳入页序的页: {missing}，多余引用: {extra}"
            )

        raw_envelopes = data.get("envelopes")
        if not isinstance(raw_envelopes, Sequence) or isinstance(
            raw_envelopes, (str, bytes)
        ) or not raw_envelopes:
            raise ValidationError("envelopes 必须是非空列表")
        if len(raw_envelopes) != len(recipients):
            raise ValidationError(
                f"封套数 {len(raw_envelopes)} 与收件人数 {len(recipients)} 不一致，"
                "二者按下标一一对应"
            )
        envelopes: list[EnvelopeScan] = []
        envelope_ids: set[str] = set()
        total_sheets = 0
        for raw in raw_envelopes:
            if not isinstance(raw, Mapping):
                raise ValidationError("envelopes 中每项必须是映射")
            envelope_id = _require_str(raw, "envelope_id", "envelope")
            if envelope_id in envelope_ids:
                raise ValidationError(f"封套编号重复: {envelope_id}")
            envelope_ids.add(envelope_id)
            front_tab = _require_str(raw, "front_tab", "envelope")
            back_tab = _require_str(raw, "back_tab", "envelope")
            sheet_count = _require_int(raw, "sheet_count", "envelope")
            if sheet_count <= 0:
                raise ValidationError(
                    f"封套 {envelope_id} 的总张数必须为正整数"
                )
            for tab in (front_tab, back_tab):
                if tab not in tab_candidates:
                    raise ValidationError(
                        f"封套 {envelope_id} 引用了未声明的页签: {tab}"
                    )
            envelopes.append(
                EnvelopeScan(envelope_id, front_tab, back_tab, sheet_count)
            )
            total_sheets += sheet_count
        if total_sheets != len(pages):
            raise ValidationError(
                f"各封套总张数之和 {total_sheets} 与实体页总数 {len(pages)} 不一致"
            )

        return Problem(
            pages=tuple(pages),
            tab_candidates=dict(tab_candidates),
            bundles=tuple(bundles),
            recipients=tuple(recipients),
            envelopes=tuple(envelopes),
        )


@dataclass(frozen=True)
class EnvelopePosition:
    """某封套某页签位置在所有相容装封中可能对应的实体页集合。"""

    envelope_id: str
    position: int  # 从 1 开始的封内页签位置
    possible_page_ids: tuple[str, ...]
    observed_tab: str | None  # 仅首/尾位置有可见页签


@dataclass(frozen=True)
class ConflictRecord:
    """不存在任何相容装封时的单列冲突记录（不含正文/姓名）。"""

    reason_code: str
    detail: str
    envelope_ids: tuple[str, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class AuditResult:
    verdict: str
    compatible_packing_count: int
    correct_packing_count: int
    misinserted_packing_count: int
    # 证据不足时，每个封套需要补扫的页签位置（封内位置序号）
    rescan_positions: Mapping[str, tuple[int, ...]]
    # 每个封套各位置在所有相容装封中的可能实体页（供程序化复核）
    envelope_positions: Mapping[str, tuple[EnvelopePosition, ...]]
    conflict: ConflictRecord | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "verdict": self.verdict,
            "compatible_packing_count": self.compatible_packing_count,
            "correct_packing_count": self.correct_packing_count,
            "misinserted_packing_count": self.misinserted_packing_count,
            "rescan_positions": {
                envelope_id: list(positions)
                for envelope_id, positions in self.rescan_positions.items()
            },
            "envelope_positions": {
                envelope_id: [
                    {
                        "position": item.position,
                        "possible_page_ids": list(item.possible_page_ids),
                        "observed_tab": item.observed_tab,
                    }
                    for item in items
                ]
                for envelope_id, items in self.envelope_positions.items()
            },
            "conflict": None
            if self.conflict is None
            else {
                "reason_code": self.conflict.reason_code,
                "detail": self.conflict.detail,
                "envelope_ids": list(self.conflict.envelope_ids),
            },
        }


def _require_str(raw: Mapping[str, Any], key: str, kind: str) -> str:
    value = raw.get(key)
    if not isinstance(value, str) or not value:
        raise ValidationError(f"{kind} 的 {key} 必须是非空字符串")
    return value


def _require_int(raw: Mapping[str, Any], key: str, kind: str) -> int:
    value = raw.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValidationError(f"{kind} 的 {key} 必须是整数")
    return value
