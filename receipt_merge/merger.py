"""回执归并器：按到达顺序消费回执，输出各层实际分类与末端唯一可观察结果。

核心语义
--------
1. 分类翻译：每跳用随请求固定的分类表把上游类别翻译成本跳契约类别；
   未映射的类别原样透传。分类表在 ReceiptMerger 构造时做深拷贝快照，
   网关升级（调用方随后修改原表）不影响已发出的调用。
2. 重试授权：某跳在某次尝试内给出终止性失败，且翻译后的类别属于其
   retryable、且本跳已用重试次数未达 max_retries 时，该跳获得一次重试
   授权。下一尝试的首张回执必须来自被授权的跳或其下游（更靠近源头的
   跳），否则记 unauthorized_retry 并丢弃；授权被消费时计入该跳的
   retries_used。只有被授权的那一级能发起下一尝试。
3. 备用上游：主上游失败后经备用上游成功时，保留先前的主上游错误作为
   诊断来源（diagnostics），面向调用方仍只是一次成功。
4. 唯一结果：最外层跳的首张终止回执决定末端可观察结果，成功只出现
   一次；此后到达的回执不再改变结果——重复终止回执记
   duplicate_terminal，迟到的成功记 late_success，其余记
   receipt_after_terminal。
"""

from __future__ import annotations

from dataclasses import dataclass

from .model import CallChain, Receipt, Status


@dataclass(frozen=True)
class LayerReport:
    """单跳（层）的归并结果。"""

    hop: str
    attempts: tuple[int, ...]          # 实际观察到回执的尝试序号
    classification: str | None         # 该跳最近一次的契约分类（成功为 "success"）
    retries_used: int                  # 该跳已消费的局部重试次数
    diagnostics: tuple[str, ...]       # 诊断来源（如备用成功前的主上游错误）
    anomalies: tuple[str, ...]         # 该跳上的异常记录


@dataclass(frozen=True)
class MergeResult:
    """归并输出：末端唯一可观察结果 + 各层报告。"""

    outcome: str                       # "success" | "failure" | "timeout" | "pending"
    category: str | None               # 失败/超时时的调用方契约类别
    diagnostics: tuple[str, ...]       # 全链诊断来源
    layers: tuple[LayerReport, ...]    # 按调用链顺序的各层报告
    anomalies: tuple[str, ...]         # 链级异常（如未知跳）


class _LayerState:
    __slots__ = (
        "attempts",
        "classification",
        "retries_used",
        "diagnostics",
        "anomalies",
        "primary_error",
    )

    def __init__(self) -> None:
        self.attempts: list[int] = []
        self.classification: str | None = None
        self.retries_used = 0
        self.diagnostics: list[str] = []
        self.anomalies: list[str] = []
        self.primary_error: str | None = None


class ReceiptMerger:
    """同一请求的回执归并器。一个请求对应一个实例。"""

    def __init__(self, chain: CallChain) -> None:
        self._chain = chain
        # 启动时快照各跳分类表：网关升级不影响在途调用。
        self._tables = {h.name: dict(h.classification) for h in chain.hops}
        self._config = {h.name: h for h in chain.hops}
        self._index = {h.name: i for i, h in enumerate(chain.hops)}
        self._outermost = chain.hops[0].name
        self._layers = {h.name: _LayerState() for h in chain.hops}
        self._terminal_seen: set[tuple[str, int]] = set()
        self._retry_credit = {h.name: 0 for h in chain.hops}
        self._last_attempt = 0
        self._finalized = False
        self._outcome = "pending"
        self._category: str | None = None
        self._diagnostics: list[str] = []
        self._anomalies: list[str] = []

    # ------------------------------------------------------------------ API

    def ingest(self, receipt: Receipt) -> None:
        """按到达顺序消费一张回执。不合法的回执被记录为异常并丢弃。"""
        hop = receipt.hop
        if hop not in self._config:
            self._anomalies.append(f"unknown_hop:{hop}")
            return
        layer = self._layers[hop]
        key = (hop, receipt.attempt)

        # 1) 调用阶段重复送达的终止回执：只认第一张。
        if receipt.terminal and key in self._terminal_seen:
            layer.anomalies.append(f"duplicate_terminal:attempt={receipt.attempt}")
            return

        # 2) 末端结果已定：迟到回执只记录，不改变结果。
        if self._finalized:
            if receipt.status is Status.SUCCESS:
                layer.anomalies.append(f"late_success:attempt={receipt.attempt}")
            else:
                layer.anomalies.append(f"receipt_after_terminal:attempt={receipt.attempt}")
            return

        # 3) 新尝试的首张回执：首个尝试直接建立；后续尝试必须持有重试授权。
        if receipt.attempt > self._last_attempt:
            if receipt.attempt != self._last_attempt + 1:
                layer.anomalies.append(f"skipped_attempt:attempt={receipt.attempt}")
                return
            if self._last_attempt >= 1:
                initiator = self._consume_retry_credit(hop)
                if initiator is None:
                    layer.anomalies.append(f"unauthorized_retry:attempt={receipt.attempt}")
                    return
                self._layers[initiator].retries_used += 1
            self._last_attempt = receipt.attempt

        # 4) 备用上游回执必须来自配置了备用的跳。
        if receipt.via == "backup" and self._config[hop].backup is None:
            layer.anomalies.append(f"unexpected_backup:attempt={receipt.attempt}")
            return

        # 5) 分类翻译并登记。
        translated = self._translate(hop, receipt)
        layer.attempts.append(receipt.attempt)
        layer.classification = (
            "success" if receipt.status is Status.SUCCESS else translated
        )
        if receipt.terminal:
            self._terminal_seen.add(key)

        # 6) 备用成功：保留先前主上游错误作为诊断来源。
        if receipt.via == "backup" and receipt.status is Status.SUCCESS:
            if layer.primary_error is not None:
                note = f"{hop}:backup_success_after:{layer.primary_error}"
                layer.diagnostics.append(note)
                self._diagnostics.append(note)
                layer.primary_error = None
        elif receipt.via == "primary":
            if receipt.status is Status.SUCCESS:
                layer.primary_error = None
            else:
                layer.primary_error = translated

        # 7) 终止性失败：按本跳策略授予一次重试授权。
        if receipt.terminal and receipt.status is not Status.SUCCESS:
            cfg = self._config[hop]
            if translated in cfg.retryable and layer.retries_used < cfg.max_retries:
                self._retry_credit[hop] += 1

        # 8) 最外层终止回执：确定末端唯一可观察结果。
        if receipt.terminal and hop == self._outermost:
            self._finalized = True
            if receipt.status is Status.SUCCESS:
                self._outcome = "success"
                self._category = None
            elif receipt.status is Status.TIMEOUT:
                self._outcome = "timeout"
                self._category = translated
            else:
                self._outcome = "failure"
                self._category = translated

    def finalize(self) -> MergeResult:
        """输出各层实际分类与末端唯一可观察结果。"""
        layers = tuple(
            LayerReport(
                hop=h.name,
                attempts=tuple(self._layers[h.name].attempts),
                classification=self._layers[h.name].classification,
                retries_used=self._layers[h.name].retries_used,
                diagnostics=tuple(self._layers[h.name].diagnostics),
                anomalies=tuple(self._layers[h.name].anomalies),
            )
            for h in self._chain.hops
        )
        return MergeResult(
            outcome=self._outcome,
            category=self._category,
            diagnostics=tuple(self._diagnostics),
            layers=layers,
            anomalies=tuple(self._anomalies),
        )

    # ------------------------------------------------------------- internal

    def _translate(self, hop: str, receipt: Receipt) -> str | None:
        if receipt.status is Status.SUCCESS:
            return None
        table = self._tables[hop]
        # 未映射类别原样透传。
        return table.get(receipt.category, receipt.category)

    def _consume_retry_credit(self, hop: str) -> str | None:
        """新尝试首张开票跳为 hop 时，消费一份重试授权。

        授权跳本身优先；否则允许授权跳下游（更靠近源头）的跳先开票，
        授权仍记在授权跳头上。返回实际持有授权的跳名，无授权返回 None。
        """
        if self._retry_credit[hop] > 0:
            self._retry_credit[hop] -= 1
            return hop
        hop_idx = self._index[hop]
        candidates = [
            name
            for name, credit in self._retry_credit.items()
            if credit > 0 and self._index[name] <= hop_idx
        ]
        if not candidates:
            return None
        initiator = min(candidates, key=lambda n: self._index[n])
        self._retry_credit[initiator] -= 1
        return initiator
