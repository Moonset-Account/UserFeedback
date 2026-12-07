"""本地合成演示场景（无任何外部依赖 / 网络 / 真实数据）。

场景覆盖：手机端滚动重叠接续读完长条款 A、自助屏单屏读完条款 B、
遮挡把条款 C 的接续轨道切成两段、手机读完条款 D 后修订仅作废 D 的凭据、
A/B 内容未变随修订自动继承、修订后 C 在新版本上再次被遮挡打断。
"""

from __future__ import annotations

from typing import Any

from .ledger import CredentialLedger
from .model import (
    Clause,
    Occlusion,
    ParagraphVersion,
    Session,
    VisibilityReport,
    CharRange,
)
from .replay import replay_bundle, replay_fragment

# -- 合成文书文本（全部为虚构内容） -----------------------------------------

A_TEXT = (
    "关键条款A：用户同意平台在本人主动确认后处理签认日志，处理范围限于"
    "阅读时长、设备标识与可见字符区间，不采集屏幕画面内容。"
)
B_TEXT = "关键条款B：违约金仅在本人未按约定完成签认且经两次催告后适用，金额不超过对应服务费用。"
C_TEXT = "关键条款C：本人可随时撤回授权，撤回后平台应在三个工作日内删除相关凭据副本并停止处理。"
D_OLD = "关键条款D：本协议自本人点击确认之时生效，服务费用以页面公示价格为准，调价提前七日公告。"
D_NEW = "关键条款D：本协议自本人点击确认之时生效，服务费用以页面公示价格为准，调价提前十五日公告并经本人再次确认。"

P1_V1 = (
    "电子签认服务协议（合成演示数据）\n"
    "第一条 阅读与签认。本人确认已在认证阅读会话中阅读本协议全部关键条款。\n"
    f"{A_TEXT}\n{B_TEXT}\n{C_TEXT}\n{D_OLD}\n"
    "第二条 其他。本协议适用中华人民共和国法律。\n"
)
P1_V2 = P1_V1.replace("调价提前七日公告", "调价提前十五日公告并经本人再次确认", 1)


def _span(text: str, piece: str) -> tuple[int, int]:
    start = text.index(piece)
    return start, start + len(piece)


def build_demo_ledger() -> CredentialLedger:
    ledger = CredentialLedger(gap_tolerance=0.0)

    ledger.register_paragraph(ParagraphVersion("p1", "v1", P1_V1))
    ledger.register_session(Session("s-phone", "phone-demo", authenticated=True))
    ledger.register_session(Session("s-kiosk", "kiosk-demo", authenticated=True))

    a0, a1 = _span(P1_V1, A_TEXT)
    b0, b1 = _span(P1_V1, B_TEXT)
    c0, c1 = _span(P1_V1, C_TEXT)
    d0, d1 = _span(P1_V1, D_OLD)

    ledger.register_clause(Clause("cA", "p1", "v1", a0, a1, 4.0, label="数据处理授权"))
    ledger.register_clause(Clause("cB", "p1", "v1", b0, b1, 3.0, label="违约金"))
    ledger.register_clause(Clause("cC", "p1", "v1", c0, c1, 5.0, label="授权撤回"))
    ledger.register_clause(Clause("cD", "p1", "v1", d0, d1, 3.0, label="生效与调价"))

    def rng(ver: str, s: int, e: int) -> CharRange:
        return CharRange("p1", ver, s, e)

    # 手机端：长条款 A 分两次滚动曝光，窗口重叠 [a0+40, a0+48)，时间首尾相接
    ledger.add_observation(VisibilityReport(
        "obs-a-phone-1", "s-phone", 0.0, 3.0, [rng("v1", a0, a0 + 48)]))
    ledger.add_observation(VisibilityReport(
        "obs-a-phone-2", "s-phone", 3.0, 7.0, [rng("v1", a0 + 40, a1)]))

    # 自助屏：条款 B 整段在一屏内可见 4 秒；同一时段手机无关片段不参与 B
    ledger.add_observation(VisibilityReport(
        "obs-b-kiosk-1", "s-kiosk", 20.0, 24.0, [rng("v1", b0, b1)]))
    ledger.add_observation(VisibilityReport(
        "obs-a-kiosk-partial", "s-kiosk", 20.0, 22.0, [rng("v1", a0, a0 + 20)]))

    # 手机端：条款 D 整段可见 4 秒（达标）
    ledger.add_observation(VisibilityReport(
        "obs-d-phone-1", "s-phone", 30.0, 34.0, [rng("v1", d0, d1)]))

    # 手机端：条款 C 滚动接续被全局遮挡 [42.5,43.5] 打断，两段各自不足覆盖整条
    ledger.add_observation(VisibilityReport(
        "obs-c-phone-1", "s-phone", 40.0, 43.0, [rng("v1", c0, c0 + 28)]))
    ledger.add_observation(VisibilityReport(
        "obs-c-phone-2", "s-phone", 43.0, 46.0, [rng("v1", c0 + 22, c1)]))
    ledger.add_occlusion(Occlusion(
        "occ-c-phone-1", 42.5, 43.5, session_id="s-phone", reason="合成：弹窗遮挡"))

    # 本人于 t=200 确认（所有 v1 证据均在此之前）；先完成一轮评估签发凭据
    ledger.confirm(200.0)
    ledger.reconcile()

    # --- 文书修订 v1 -> v2：改动落在条款 D 内部 -----------------------------
    revision = ledger.revise_paragraph("p1", "v2", P1_V2)
    assert "cD" in revision.affected_clause_ids
    assert set(revision.unaffected_clause_ids) == {"cA", "cB", "cC"}
    assert revision.voided_credential_ids  # D 的凭据被作废

    # 以新版本重新登记当前条款（A/B/C 文本与坐标不变；D 文本已变）
    a0v2, a1v2 = _span(P1_V2, A_TEXT)
    b0v2, b1v2 = _span(P1_V2, B_TEXT)
    c0v2, c1v2 = _span(P1_V2, C_TEXT)
    d0v2, d1v2 = _span(P1_V2, D_NEW)
    assert (a0v2, a1v2) == (a0, a1)
    assert (b0v2, b1v2) == (b0, b1)
    assert (c0v2, c1v2) == (c0, c1)

    ledger.register_clause(Clause("cA", "p1", "v2", a0v2, a1v2, 4.0, label="数据处理授权"))
    ledger.register_clause(Clause("cB", "p1", "v2", b0v2, b1v2, 3.0, label="违约金"))
    ledger.register_clause(Clause("cC", "p1", "v2", c0v2, c1v2, 5.0, label="授权撤回"))
    inherited_d = ledger.register_clause(
        Clause("cD", "p1", "v2", d0v2, d1v2, 3.0, label="生效与调价"))
    assert inherited_d == []  # D 旧凭据已作废，不得继承

    # 修订后 C 在 v2 上再次出现同样的“遮挡打断”（新版本证据）
    ledger.add_observation(VisibilityReport(
        "obs-c-v2-1", "s-phone", 60.0, 63.0, [rng("v2", c0v2, c0v2 + 28)]))
    ledger.add_observation(VisibilityReport(
        "obs-c-v2-2", "s-phone", 63.0, 66.0, [rng("v2", c0v2 + 22, c1v2)]))
    ledger.add_occlusion(Occlusion(
        "occ-c-v2-1", 62.5, 63.5, session_id="s-phone", reason="合成：遮罩遮挡"))

    return ledger


def demo_summary() -> dict[str, Any]:
    ledger = build_demo_ledger()
    report = ledger.build_signing_report()

    replayed = replay_bundle(report.bundle)
    replay_digest_match = replayed.report_digest == report.report_digest

    fragment_checks = [replay_fragment(f) for f in report.fragments]
    fragments_ok = all(item["ok"] and item["fingerprint_match"] for item in fragment_checks)

    return {
        "confirmed_at": report.confirmed_at,
        "all_satisfied": report.all_satisfied,
        "report_digest": report.report_digest,
        "replay_digest_match": replay_digest_match,
        "fragment_count": len(report.fragments),
        "fragments_replay_ok": fragments_ok,
        "operation_count": len(report.bundle.ops),
        "credentials": [
            {
                "credential_id": c.credential_id,
                "clause_id": c.clause_id,
                "binding": f"{c.paragraph_id}@{c.version}[{c.start},{c.end})",
                "session_id": c.session_id,
                "device_id": c.device_id,
                "dwell_seconds": c.dwell_seconds,
                "status": c.status,
                "provenance": c.provenance,
                "inherited_from": c.inherited_from,
            }
            for c in report.credentials
        ],
        "clauses": [
            {
                "clause_id": cr.clause.clause_id,
                "satisfied": cr.satisfied,
                "reason": cr.reason,
                "credential_ids": cr.credential_ids,
            }
            for cr in report.clauses
        ],
        "missing": [
            {
                "clause_id": m.clause_id,
                "reason": m.reason,
                "never_visible_ranges": m.never_visible_ranges,
                "best_single_session_dwell": m.best_single_session_dwell,
                "best_full_cover": m.best_full_cover,
                "shortfall_seconds": m.shortfall_seconds,
                "revision_voided": m.revision_voided,
            }
            for m in report.missing
        ],
    }
