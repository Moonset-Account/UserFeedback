"""签认凭据汇总账本。

职责：

* 登记段落稳定版本、关键条款绑定、已认证会话、可见上报、遮挡时段；
* 维护确定性操作日志，支持操作级重放；
* 运行 :mod:`signoff.engine`，为达标的连续阅读片段签发确定性凭据；
* 条款修订时用 difflib 计算旧版本坐标上的改动区间，仅作废与受影响
  条款区间相交的凭据；内容未变（哪怕因别处编辑而平移偏移）的条款，
  其有效凭据在重新登记新绑定条款时自动继承；
* :meth:`build_signing_report` 产出签字前报告：可签性、有效凭据、
  缺读区间、逐会话努力值与可重放片段。
"""

from __future__ import annotations

import copy
import difflib
from typing import Any, Optional, Sequence

from .engine import evaluate_clause
from .model import (
    Clause,
    ClauseEvaluation,
    ClauseReport,
    LedgerError,
    MissingRead,
    Occlusion,
    ParagraphVersion,
    ReadCredential,
    ReplayBundle,
    ReplayFragment,
    RevisionResult,
    Session,
    SigningReport,
    VisibilityReport,
    fingerprint,
)

BUNDLE_FORMAT = "signoff-replay-bundle/1"
REPORT_FORMAT = "signoff-report/1"


# ---------------------------------------------------------------------------
# 修订影响分析
# ---------------------------------------------------------------------------

def diff_changed_ranges(old_text: str, new_text: str) -> list[list[int]]:
    """用 difflib 求旧文本坐标上的改动区间。

    返回 ``[[i1, i2), ...]``：替换 / 删除为正长度区间；纯插入在旧坐标上
    是 ``[p, p]`` 的点区间（插入位置 p）。
    """
    matcher = difflib.SequenceMatcher(a=old_text, b=new_text, autojunk=False)
    ranges: list[list[int]] = []
    for tag, i1, i2, _j1, _j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        ranges.append([int(i1), int(i2)])
    return ranges


def clause_is_affected(clause: Clause, changed_ranges: Sequence[list[int]]) -> bool:
    """判断条款绑定区间是否被修订改动波及。

    * 正长度改动区间与条款半开区间有正交集 => 受影响；
    * 纯插入点 p 落在条款内部（``start < p < end``）=> 条款文本被插入，
      受影响；插在条款边界外（p == start / end）不影响条款本身文本。
    """
    for item in changed_ranges:
        s, e = int(item[0]), int(item[1])
        if e > s:
            if max(s, clause.start) < min(e, clause.end):
                return True
        elif s == e:
            if clause.start < s < clause.end:
                return True
        else:
            raise LedgerError(f"非法改动区间 {[s, e]}")
    return False


# ---------------------------------------------------------------------------
# 账本
# ---------------------------------------------------------------------------

class CredentialLedger:
    """签认凭据汇总库的主入口。

    典型用法::

        ledger = CredentialLedger()
        ledger.register_paragraph(ParagraphVersion("p1", "v1", text))
        ledger.register_session(Session("s-phone", "phone-1"))
        ledger.register_clause(Clause("c1", "p1", "v1", 10, 40, 3.0))
        ledger.add_observation(VisibilityReport("o1", "s-phone", 0, 5, [...]))
        ledger.add_occlusion(Occlusion("oc1", 100, 102))
        report = ledger.build_signing_report(confirmed_at=60.0)
        assert report.all_satisfied

    所有可变录入都会写入 :meth:`export_ops` 的操作日志，可用
    :meth:`from_ops` 重建并复现同一份报告。
    """

    def __init__(self, gap_tolerance: float = 0.0) -> None:
        if gap_tolerance < 0:
            raise LedgerError("gap_tolerance 不能为负")
        self.gap_tolerance = float(gap_tolerance)
        self.paragraphs: dict[tuple[str, str], ParagraphVersion] = {}
        self.paragraph_current: dict[str, str] = {}
        self.sessions: dict[str, Session] = {}
        self.clause_current: dict[str, Clause] = {}
        self.clause_history: list[Clause] = []
        self.observations: dict[str, VisibilityReport] = {}
        self.occlusions: dict[str, Occlusion] = {}
        self.credentials: dict[str, ReadCredential] = {}
        self.revision_events: list[dict[str, Any]] = []
        self.confirmed_at: Optional[float] = None
        self._ops: list[dict[str, Any]] = [
            {"op": "init", "gap_tolerance": self.gap_tolerance}
        ]

    # -- 操作日志 -----------------------------------------------------------

    def _record(self, op: str, **payload: Any) -> None:
        self._ops.append({"op": op, **payload})

    def export_ops(self) -> list[dict[str, Any]]:
        """返回深拷贝的有序操作日志（全部为 JSON 可序列化的纯数据）。"""
        return copy.deepcopy(self._ops)

    @classmethod
    def from_ops(cls, ops: Sequence[dict[str, Any]]) -> "CredentialLedger":
        """按操作日志重建账本（重放录入与修订 / 继承 / 评估检查点）。"""
        ledger = cls()
        for op in ops:
            ledger.apply_op(op)
        # 保留源日志，使重放账本的导出与输入包一致（后续新检查点会追加）。
        ledger._ops = copy.deepcopy(list(ops))
        return ledger

    def apply_op(self, op: dict[str, Any]) -> None:
        """应用单条日志操作（用于重放 / 外部审计）。"""
        name = op.get("op")
        if name == "init":
            self.gap_tolerance = float(op.get("gap_tolerance", 0.0))
        elif name == "register_paragraph":
            self.register_paragraph(ParagraphVersion.from_dict(op["paragraph"]), _log=False)
        elif name == "register_session":
            self.register_session(Session.from_dict(op["session"]), _log=False)
        elif name == "register_clause":
            self.register_clause(Clause.from_dict(op["clause"]), _log=False)
        elif name == "add_observation":
            self.add_observation(VisibilityReport.from_dict(op["observation"]), _log=False)
        elif name == "add_occlusion":
            self.add_occlusion(Occlusion.from_dict(op["occlusion"]), _log=False)
        elif name == "revise_paragraph":
            self.revise_paragraph(
                op["paragraph_id"],
                op["new_version"],
                op["new_text"],
                changed_ranges=op.get("changed_ranges"),
                at=op.get("at"),
                _log=False,
            )
        elif name == "confirm":
            self.confirm(op["at"], _log=False)
        elif name == "reconcile":
            self.reconcile(op.get("confirmed_at"), _log=False)
        else:
            raise LedgerError(f"未知操作类型: {name!r}")

    # -- 录入 ---------------------------------------------------------------

    def register_paragraph(self, paragraph: ParagraphVersion, _log: bool = True) -> ParagraphVersion:
        key = (paragraph.paragraph_id, paragraph.version)
        if key in self.paragraphs:
            raise LedgerError(
                f"段落版本已存在: {paragraph.paragraph_id}@{paragraph.version}"
            )
        self.paragraphs[key] = paragraph
        self.paragraph_current[paragraph.paragraph_id] = paragraph.version
        if _log:
            self._record("register_paragraph", paragraph=paragraph.to_dict())
        return paragraph

    def register_session(self, session: Session, _log: bool = True) -> Session:
        if session.session_id in self.sessions:
            raise LedgerError(f"会话已存在: {session.session_id}")
        self.sessions[session.session_id] = session
        if _log:
            self._record("register_session", session=session.to_dict())
        return session

    def register_clause(self, clause: Clause, _log: bool = True) -> list[ReadCredential]:
        """登记（或更新某 clause_id 的当前）条款绑定。

        若同一 ``clause_id`` 此前绑定在另一坐标 / 版本上，且旧凭据仍有效、
        旧条款切片与新条款切片文本完全一致，则把旧凭据继承到新绑定
        （``provenance="inherited"``）。
        """
        paragraph = self.paragraphs.get((clause.paragraph_id, clause.version))
        if paragraph is None:
            raise LedgerError(
                f"条款 {clause.clause_id} 引用了未登记的段落版本 "
                f"{clause.paragraph_id}@{clause.version}"
            )
        if clause.end > len(paragraph.text):
            raise LedgerError(
                f"条款 {clause.clause_id} 区间 [{clause.start},{clause.end}) "
                f"超出段落 {clause.paragraph_id}@{clause.version} 长度 {len(paragraph.text)}"
            )

        old = self.clause_current.get(clause.clause_id)
        self.clause_current[clause.clause_id] = clause
        self.clause_history.append(clause)

        inherited: list[ReadCredential] = []
        if old is not None and old.binding_key() != clause.binding_key():
            inherited = self._migrate_inheritance(old, clause)

        if _log:
            self._record("register_clause", clause=clause.to_dict())
        return inherited

    def add_observation(self, report: VisibilityReport, _log: bool = True) -> VisibilityReport:
        if report.observation_id in self.observations:
            raise LedgerError(f"观察上报 ID 重复: {report.observation_id}")
        if report.session_id not in self.sessions:
            raise LedgerError(
                f"观察 {report.observation_id} 引用了未登记会话 {report.session_id}"
            )
        for r in report.ranges:
            p = self.paragraphs.get((r.paragraph_id, r.version))
            if p is None:
                raise LedgerError(
                    f"观察 {report.observation_id} 引用未登记段落版本 "
                    f"{r.paragraph_id}@{r.version}"
                )
            if r.end > len(p.text):
                raise LedgerError(
                    f"观察 {report.observation_id} 的区间 [{r.start},{r.end}) "
                    f"超出段落长度 {len(p.text)}"
                )
        self.observations[report.observation_id] = report
        if _log:
            self._record("add_observation", observation=report.to_dict())
        return report

    def add_occlusion(self, occlusion: Occlusion, _log: bool = True) -> Occlusion:
        if occlusion.occlusion_id in self.occlusions:
            raise LedgerError(f"遮挡记录 ID 重复: {occlusion.occlusion_id}")
        if occlusion.session_id is not None and occlusion.session_id not in self.sessions:
            raise LedgerError(
                f"遮挡 {occlusion.occlusion_id} 引用未登记会话 {occlusion.session_id}"
            )
        if occlusion.ranges is not None:
            for r in occlusion.ranges:
                p = self.paragraphs.get((r.paragraph_id, r.version))
                if p is None:
                    raise LedgerError(
                        f"遮挡 {occlusion.occlusion_id} 引用未登记段落版本 "
                        f"{r.paragraph_id}@{r.version}"
                    )
                if r.end > len(p.text):
                    raise LedgerError(
                        f"遮挡 {occlusion.occlusion_id} 区间超出段落长度"
                    )
        self.occlusions[occlusion.occlusion_id] = occlusion
        if _log:
            self._record("add_occlusion", occlusion=occlusion.to_dict())
        return occlusion

    def confirm(self, at: float, _log: bool = True) -> float:
        """记录本人签认确认时间（评估右边界）。"""
        self.confirmed_at = float(at)
        if _log:
            self._record("confirm", at=self.confirmed_at)
        return self.confirmed_at

    # -- 修订 ---------------------------------------------------------------

    def revise_paragraph(
        self,
        paragraph_id: str,
        new_version: str,
        new_text: str,
        changed_ranges: Optional[Sequence[Sequence[int]]] = None,
        at: Optional[float] = None,
        _log: bool = True,
    ) -> RevisionResult:
        """登记段落修订并作废受影响条款的凭据。

        ``changed_ranges`` 为旧版本坐标上的改动区间 ``[[s,e), ...]``
        （纯插入用 ``[p,p]``）；缺省时用 difflib 自动比对新旧文本。
        只有绑定在旧版本上、且区间与改动相交的当前条款，其有效凭据会被
        标记为 ``voided``；其余条款凭据保留，待新条款绑定登记时继承。
        """
        old_version = self.paragraph_current.get(paragraph_id)
        if old_version is None:
            raise LedgerError(f"未知段落，无法修订: {paragraph_id}")
        if new_version == old_version:
            raise LedgerError("修订后的版本号必须与旧版本不同")
        if (paragraph_id, new_version) in self.paragraphs:
            raise LedgerError(f"段落版本已存在: {paragraph_id}@{new_version}")
        if not isinstance(new_text, str):
            raise LedgerError("new_text 必须是字符串")

        old_paragraph = self.paragraphs[(paragraph_id, old_version)]
        if changed_ranges is None:
            changed: list[list[int]] = diff_changed_ranges(old_paragraph.text, new_text)
        else:
            changed = [[int(s), int(e)] for s, e in changed_ranges]

        new_paragraph = ParagraphVersion(paragraph_id, new_version, new_text)
        self.paragraphs[(paragraph_id, new_version)] = new_paragraph
        self.paragraph_current[paragraph_id] = new_version
        self.revision_events.append(
            {
                "paragraph_id": paragraph_id,
                "old_version": old_version,
                "new_version": new_version,
                "changed_ranges_old": changed,
                "at": at,
            }
        )

        affected_ids: list[str] = []
        unaffected_ids: list[str] = []
        voided_ids: list[str] = []
        for clause_id, clause in self.clause_current.items():
            if clause.paragraph_id != paragraph_id or clause.version != old_version:
                continue
            if clause_is_affected(clause, changed):
                affected_ids.append(clause_id)
                for cred in self.credentials.values():
                    if cred.status != "valid":
                        continue
                    if cred.binding_key() == clause.binding_key():
                        cred.status = "voided"
                        cred.status_note = (
                            f"段落 {paragraph_id} 修订 {old_version}->{new_version} "
                            f"且改动落入条款区间，凭据作废"
                        )
                        voided_ids.append(cred.credential_id)
            else:
                unaffected_ids.append(clause_id)

        result = RevisionResult(
            paragraph_id=paragraph_id,
            old_version=old_version,
            new_version=new_version,
            changed_ranges_old=changed,
            affected_clause_ids=sorted(affected_ids),
            voided_credential_ids=sorted(set(voided_ids)),
            unaffected_clause_ids=sorted(unaffected_ids),
        )
        if _log:
            self._record(
                "revise_paragraph",
                paragraph_id=paragraph_id,
                new_version=new_version,
                new_text=new_text,
                changed_ranges=changed,
                at=at,
            )
        return result

    def _migrate_inheritance(self, old: Clause, new: Clause) -> list[ReadCredential]:
        """内容切片一致时，把旧绑定的有效凭据复制继承到新绑定。"""
        old_p = self.paragraphs[(old.paragraph_id, old.version)]
        new_p = self.paragraphs[(new.paragraph_id, new.version)]
        if old_p.slice(old.start, old.end) != new_p.slice(new.start, new.end):
            return []

        inherited: list[ReadCredential] = []
        for cred in list(self.credentials.values()):
            if cred.status != "valid":
                continue
            if cred.clause_id != old.clause_id:
                continue
            if cred.binding_key() != old.binding_key():
                continue
            new_id = "cred-inh-" + fingerprint([cred.credential_id, new.binding_key()])[:16]
            if new_id in self.credentials:
                continue
            inh = ReadCredential(
                credential_id=new_id,
                clause_id=new.clause_id,
                paragraph_id=new.paragraph_id,
                version=new.version,
                start=new.start,
                end=new.end,
                content_hash=new.content_key(new_p),
                session_id=cred.session_id,
                device_id=cred.device_id,
                episode_id=cred.episode_id,
                observation_ids=list(cred.observation_ids),
                atom_count=cred.atom_count,
                dwell_seconds=cred.dwell_seconds,
                time_start=cred.time_start,
                time_end=cred.time_end,
                achieved_at=cred.achieved_at,
                status="valid",
                provenance="inherited",
                inherited_from=cred.credential_id,
                status_note=None,
            )
            self.credentials[new_id] = inh
            inherited.append(inh)
        return inherited

    # -- 评估与报告 ---------------------------------------------------------

    def _unique_history_clauses(self) -> list[Clause]:
        """按绑定键去重后的全部历史条款绑定（保持登记顺序）。"""
        seen: set[tuple[str, str, str, int, int]] = set()
        result: list[Clause] = []
        for clause in self.clause_history:
            key = clause.binding_key()
            if key in seen:
                continue
            seen.add(key)
            result.append(clause)
        return result

    def _credential_id_for_episode(self, clause: Clause, episode_id: str) -> str:
        return "cred-" + fingerprint([list(clause.binding_key()), episode_id])[:16]

    def _apply_revision_voiding(self) -> None:
        """依据修订事件，把“改动落入条款区间”的历史绑定的有效凭据作废。

        这是 :meth:`revise_paragraph` 即时作废的派生兜底：即使凭据在修订
        之后才由 reconcile 物化，重放 / 迟到评估也会得到一致的作废状态。
        """
        for event in self.revision_events:
            pid = event["paragraph_id"]
            old_version = event["old_version"]
            changed = event["changed_ranges_old"]
            new_version = event["new_version"]
            for clause in self.clause_history:
                if clause.paragraph_id != pid or clause.version != old_version:
                    continue
                if not clause_is_affected(clause, changed):
                    continue
                for cred in self.credentials.values():
                    if cred.status != "valid":
                        continue
                    if cred.binding_key() == clause.binding_key():
                        cred.status = "voided"
                        cred.status_note = (
                            f"段落 {pid} 修订 {old_version}->{new_version} "
                            f"且改动落入条款区间，凭据作废"
                        )

    def _propagate_inheritance(self) -> None:
        """报告期继承传播：把内容切片一致的旧绑定凭据复制到当前绑定。"""
        for current in self.clause_current.values():
            for old in self.clause_history:
                if old.clause_id != current.clause_id:
                    continue
                if old.binding_key() == current.binding_key():
                    continue
                self._migrate_inheritance(old, current)

    def reconcile(
        self,
        confirmed_at: Optional[float] = None,
        _log: bool = True,
    ) -> dict[tuple[str, str, str, int, int], ClauseEvaluation]:
        """对全部历史条款绑定运行引擎，upsert 确定性凭据并应用修订 / 继承。

        返回以绑定键为索引的 :class:`ClauseEvaluation` 映射。评估是确定性的：
        同一输入多次运行产生相同凭据 ID 与片段 ID。
        """
        cutoff = self.confirmed_at if confirmed_at is None else confirmed_at
        evaluations: dict[tuple[str, str, str, int, int], ClauseEvaluation] = {}
        observations = list(self.observations.values())
        occlusions = list(self.occlusions.values())

        for clause in self._unique_history_clauses():
            evaluation = evaluate_clause(
                clause,
                self.sessions,
                observations,
                occlusions,
                cutoff=cutoff,
                gap_tolerance=self.gap_tolerance,
            )
            evaluations[clause.binding_key()] = evaluation
            paragraph = self.paragraphs[(clause.paragraph_id, clause.version)]

            for session_eval in evaluation.sessions:
                for episode in session_eval.episodes:
                    if not episode.qualifies:
                        continue
                    cred_id = self._credential_id_for_episode(clause, episode.episode_id)
                    if cred_id in self.credentials:
                        continue
                    self.credentials[cred_id] = ReadCredential(
                        credential_id=cred_id,
                        clause_id=clause.clause_id,
                        paragraph_id=clause.paragraph_id,
                        version=clause.version,
                        start=clause.start,
                        end=clause.end,
                        content_hash=clause.content_key(paragraph),
                        session_id=episode.session_id,
                        device_id=episode.device_id,
                        episode_id=episode.episode_id,
                        observation_ids=list(episode.observation_ids),
                        atom_count=len(episode.atom_ids),
                        dwell_seconds=episode.dwell_seconds,
                        time_start=episode.time_start,
                        time_end=episode.time_end,
                        achieved_at=episode.time_end,
                        status="valid",
                        provenance="direct",
                    )

        self._apply_revision_voiding()
        self._propagate_inheritance()

        if _log:
            self._record("reconcile", confirmed_at=cutoff)
        return evaluations

    def _current_binding_keys(self) -> set[tuple[str, str, str, int, int]]:
        return {c.binding_key() for c in self.clause_current.values()}

    def _build_missing(self, clause: Clause, ev: ClauseEvaluation) -> MissingRead:
        revision_voided = any(
            cred.clause_id == clause.clause_id and cred.status == "voided"
            for cred in self.credentials.values()
        )

        if not ev.sessions:
            if ev.unauthenticated_observation_count > 0:
                reason = "unauthenticated_only"
            elif revision_voided:
                reason = "voided_by_revision"
            else:
                reason = "no_observation"
            best_dwell = 0.0
            best_full = False
            shortfall: Optional[float] = clause.required_seconds
            efforts = [se.to_dict() for se in ev.sessions]
        else:
            full_dwells = [
                se.best_dwell_seconds for se in ev.sessions if se.best_full_cover
            ]
            best_dwell = max((se.best_dwell_seconds for se in ev.sessions), default=0.0)
            best_full = bool(full_dwells)
            best_full_dwell = max(full_dwells, default=None)

            if best_full_dwell is not None and best_full_dwell + 1e-9 < clause.required_seconds:
                reason = "insufficient_duration"
                shortfall = max(0.0, clause.required_seconds - best_full_dwell)
            elif ev.never_visible_ranges == [] and len(ev.sessions) >= 2:
                # 所有字符在多台设备上都曾出现，但没有任何单会话轨道读完整条。
                reason = "device_switch_split"
                shortfall = None
            else:
                reason = "broken_continuity"
                shortfall = None

            efforts = [se.to_dict() for se in ev.sessions]

        return MissingRead(
            clause_id=clause.clause_id,
            paragraph_id=clause.paragraph_id,
            version=clause.version,
            start=clause.start,
            end=clause.end,
            label=clause.label,
            required_seconds=clause.required_seconds,
            reason=reason,
            never_visible_ranges=ev.never_visible_ranges,
            best_single_session_dwell=round(best_dwell, 9),
            best_full_cover=best_full,
            shortfall_seconds=None if shortfall is None else round(shortfall, 9),
            revision_voided=revision_voided,
            session_efforts=efforts,
        )

    def _make_fragment(
        self,
        clause: Clause,
        episode: Any,
        cutoff: Optional[float],
        kind: str,
    ) -> ReplayFragment:
        paragraph = self.paragraphs[(clause.paragraph_id, clause.version)]
        session = self.sessions[episode.session_id]
        obs_records = [
            self.observations[oid]
            for oid in episode.observation_ids
            if oid in self.observations
        ]
        relevant_occlusions = [
            oc
            for oc in self.occlusions.values()
            if (oc.session_id is None or oc.session_id == episode.session_id)
            and (
                oc.ranges is None
                or any(
                    r.paragraph_id == clause.paragraph_id and r.version == clause.version
                    for r in oc.ranges
                )
            )
        ]
        expected = episode.to_dict()
        expected["cutoff"] = cutoff
        fragment_id = "frag-" + fingerprint(
            [list(clause.binding_key()), episode.episode_id]
        )[:16]
        fragment = ReplayFragment(
            fragment_id=fragment_id,
            kind=kind,
            gap_tolerance=self.gap_tolerance,
            paragraph=paragraph,
            clause=clause,
            session=session,
            observations=obs_records,
            occlusions=relevant_occlusions,
            expected_episode=expected,
            fingerprint="",
        )
        fragment.fingerprint = fragment.compute_fingerprint()
        return fragment

    def build_signing_report(self, confirmed_at: Optional[float] = None) -> SigningReport:
        """运行全部评估并组装签字前报告（含缺读区间与重放片段）。"""
        cutoff = self.confirmed_at if confirmed_at is None else confirmed_at
        evaluations = self.reconcile(cutoff)
        current_keys = self._current_binding_keys()

        valid_credentials = sorted(
            (
                cred
                for cred in self.credentials.values()
                if cred.status == "valid" and cred.binding_key() in current_keys
            ),
            key=lambda c: c.credential_id,
        )

        clause_reports: list[ClauseReport] = []
        missing_reports: list[MissingRead] = []
        fragments: list[ReplayFragment] = []

        for clause_id in sorted(self.clause_current):
            clause = self.clause_current[clause_id]
            ev = evaluations[clause.binding_key()]
            matching = [
                cred for cred in valid_credentials if cred.binding_key() == clause.binding_key()
            ]
            satisfied = bool(matching)
            cred_ids = [c.credential_id for c in matching]

            if satisfied:
                provenances = {c.provenance for c in matching}
                if provenances == {"inherited"}:
                    reason = "inherited_completed_clause"
                elif "inherited" in provenances:
                    reason = "certified_with_inheritance"
                else:
                    reason = "read_within_authenticated_session"
                clause_reports.append(
                    ClauseReport(
                        clause=clause,
                        satisfied=True,
                        reason=reason,
                        credential_ids=cred_ids,
                        evaluation=ev,
                        missing=None,
                    )
                )
            else:
                missing = self._build_missing(clause, ev)
                missing_reports.append(missing)
                clause_reports.append(
                    ClauseReport(
                        clause=clause,
                        satisfied=False,
                        reason=missing.reason,
                        credential_ids=[],
                        evaluation=ev,
                        missing=missing,
                    )
                )

        # 片段覆盖全部历史绑定的全部 Episode：当前版本证据、被继承条款的
        # 原始合格轨道、以及被修订作废的合格轨道都可独立重放审计。
        for clause in self._unique_history_clauses():
            ev = evaluations[clause.binding_key()]
            for session_eval in ev.sessions:
                for episode in session_eval.episodes:
                    direct_cred_id = self._credential_id_for_episode(
                        clause, episode.episode_id
                    )
                    direct_cred = self.credentials.get(direct_cred_id)
                    if episode.qualifies:
                        if direct_cred is not None and direct_cred.status == "voided":
                            kind = "voided_qualifying"
                        else:
                            kind = "qualifying"
                    else:
                        kind = "effort"
                    fragments.append(self._make_fragment(clause, episode, cutoff, kind))

        fragments.sort(key=lambda f: f.fragment_id)

        all_satisfied = all(cr.satisfied for cr in clause_reports)

        digest_payload = {
            "format": REPORT_FORMAT,
            "confirmed_at": cutoff,
            "all_satisfied": all_satisfied,
            "credentials": [c.to_dict() for c in valid_credentials],
            "clauses": [cr.to_dict() for cr in clause_reports],
            "missing": [m.to_dict() for m in missing_reports],
            "fragments": [f.to_dict() for f in fragments],
        }
        report_digest = fingerprint(digest_payload)

        bundle = ReplayBundle(
            format=BUNDLE_FORMAT,
            confirmed_at=cutoff,
            ops=self.export_ops(),
            report_digest=report_digest,
        )
        return SigningReport(
            confirmed_at=cutoff,
            all_satisfied=all_satisfied,
            clauses=clause_reports,
            credentials=valid_credentials,
            missing=missing_reports,
            fragments=fragments,
            bundle=bundle,
            report_digest=report_digest,
        )
