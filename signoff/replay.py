"""重放支持：操作日志整包重放 + 单个观察片段自校验重放。

* :func:`replay_bundle` 从 :class:`~signoff.model.ReplayBundle` 的有序操作
  日志重建账本并重新生成签字报告，结果应与原报告逐字段一致（全部 ID 与
  指纹均为确定性派生）。
* :func:`replay_fragment` 校验片段指纹后，用片段内嵌的段落 / 条款 / 会话 /
  观察 / 遮挡数据重建最小账本并复算该 Episode，核对关键判定字段。
"""

from __future__ import annotations

from typing import Any, Optional, Union

from .engine import evaluate_clause
from .ledger import CredentialLedger
from .model import LedgerError, ReplayBundle, ReplayFragment, SigningReport


def replay_bundle(bundle: Union[ReplayBundle, dict[str, Any], str]) -> SigningReport:
    """重放整包操作日志，返回重新计算的签字报告。"""
    if isinstance(bundle, str):
        bundle_obj = ReplayBundle.from_json(bundle)
    elif isinstance(bundle, dict):
        bundle_obj = ReplayBundle.from_dict(bundle)
    elif isinstance(bundle, ReplayBundle):
        bundle_obj = bundle
    else:
        raise LedgerError(f"不支持的 bundle 类型: {type(bundle)!r}")

    ledger = CredentialLedger.from_ops(bundle_obj.ops)
    return ledger.build_signing_report(bundle_obj.confirmed_at)


def build_report_from_ops(
    ops: list[dict[str, Any]], confirmed_at: Optional[float] = None
) -> SigningReport:
    """直接从操作日志重建账本并生成报告。"""
    ledger = CredentialLedger.from_ops(ops)
    return ledger.build_signing_report(confirmed_at)


def replay_fragment(fragment: Union[ReplayFragment, dict[str, Any]]) -> dict[str, Any]:
    """校验并重放单个片段，返回复算结果与逐字段核对明细。"""
    frag = (
        fragment
        if isinstance(fragment, ReplayFragment)
        else ReplayFragment.from_dict(fragment)
    )

    expected_fp = frag.fingerprint
    actual_fp = frag.compute_fingerprint()
    if expected_fp and expected_fp != actual_fp:
        raise LedgerError(
            f"片段 {frag.fragment_id} 指纹校验失败：片段载荷可能被篡改"
        )

    ledger = CredentialLedger(gap_tolerance=frag.gap_tolerance)
    ledger.register_paragraph(frag.paragraph)
    ledger.register_session(frag.session)
    ledger.register_clause(frag.clause)
    # 片段是自包含证据包：直接装载内嵌记录，避免其中引用的其他锚点区间
    # 触发主账本的全量登记校验；引擎只消费与本条款锚点匹配的部分。
    ledger.observations.update({o.observation_id: o for o in frag.observations})
    ledger.occlusions.update({o.occlusion_id: o for o in frag.occlusions})

    evaluation = evaluate_clause(
        frag.clause,
        ledger.sessions,
        list(ledger.observations.values()),
        list(ledger.occlusions.values()),
        cutoff=frag.expected_episode.get("cutoff"),
        gap_tolerance=frag.gap_tolerance,
    )

    target_id = frag.expected_episode.get("episode_id")
    replayed = None
    for session_eval in evaluation.sessions:
        for episode in session_eval.episodes:
            if episode.episode_id == target_id:
                replayed = episode
                break
        if replayed is not None:
            break
    if replayed is None:
        raise LedgerError(f"重放片段 {frag.fragment_id} 时未找到 Episode {target_id}")

    actual = replayed.to_dict()
    compare_keys = (
        "episode_id",
        "qualifies",
        "covers_full_clause",
        "dwell_seconds",
        "time_start",
        "time_end",
        "covered_ranges",
        "observation_ids",
        "atom_ids",
    )
    checks = {
        key: actual.get(key) == frag.expected_episode.get(key) for key in compare_keys
    }
    return {
        "ok": all(checks.values()),
        "fragment_id": frag.fragment_id,
        "kind": frag.kind,
        "fingerprint_match": expected_fp == actual_fp,
        "checks": checks,
        "replayed_episode": actual,
    }
