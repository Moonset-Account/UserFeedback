"""签认凭据汇总库（signoff）。

面向“需本人签认的文书在手机 / 自助屏上接续阅读”的场景，提供：

* 稳定的段落版本与字符区间模型（:class:`ParagraphVersion`、:class:`Clause`、
  :class:`CharRange`）；
* 已认证阅读会话、每次真正可见内容片段（:class:`VisibilityReport`）与
  遮挡时段（:class:`Occlusion`）的录入；
* 同一已认证会话内“连续可见 + 滚动重叠区接续”的判定引擎
  （:mod:`signoff.engine`）；
* 换设备不拼接停留、已完成条款可继承、条款修订仅作废受影响凭据的
  :class:`~signoff.ledger.CredentialLedger`；
* 签字前报告 :class:`SigningReport`：缺读区间、逐会话努力值、可重放
  有效观察片段（:class:`ReplayFragment` / 操作日志重放）。

仅依赖 Python 3.11 标准库。
"""

from __future__ import annotations

from .model import (
    LedgerError,
    CharRange,
    ParagraphVersion,
    Clause,
    Session,
    VisibilityReport,
    Occlusion,
    ReadCredential,
    Episode,
    ClauseEvaluation,
    SessionEvaluation,
    MissingRead,
    ClauseReport,
    ReplayFragment,
    ReplayBundle,
    SigningReport,
    RevisionResult,
    canonical_json,
    fingerprint,
    to_plain,
)
from .ledger import CredentialLedger
from .replay import replay_bundle, replay_fragment, build_report_from_ops

__all__ = [
    "LedgerError",
    "CharRange",
    "ParagraphVersion",
    "Clause",
    "Session",
    "VisibilityReport",
    "Occlusion",
    "ReadCredential",
    "Episode",
    "ClauseEvaluation",
    "SessionEvaluation",
    "MissingRead",
    "ClauseReport",
    "ReplayFragment",
    "ReplayBundle",
    "SigningReport",
    "RevisionResult",
    "CredentialLedger",
    "replay_bundle",
    "replay_fragment",
    "build_report_from_ops",
    "canonical_json",
    "fingerprint",
    "to_plain",
]

__version__ = "1.0.0"
