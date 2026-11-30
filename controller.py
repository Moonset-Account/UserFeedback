"""按索引批作业控制器.

题面语义:
- 平台按索引启动容器, 整项作业配置若干"成功规则"(索引分组 + 组内成功门槛),
  任一分组内的成功数达到门槛即整项作业提前成功并停止派发.
- 作业级失败上限: 全作业计数失败数超过上限即宣布失败.
- 各索引重试上限: 某索引的计数失败数超过其重试上限即终止该索引(不再补发).
- 退出记录按原因计数或忽略: 命中忽略原因集合的失败既不消耗重试也不计入作业失败.
- 替补容器可能与旧实例同时回报: 同一索引可能有多条不同世代(generation)的记录,
  只有控制面确认(confirmed)的记录参与结算, 终态以最高已确认世代的记录为依据.
- 一次观测快照内: 先结算已确认的有效结果, 若已有成功规则满足则停止派发;
  否则在所有成功规则都不可达或超过失败上限时宣布失败.
- 快照可乱序、可重复回放: 记录按 (index, generation) 去重, 终态判定单调收敛.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Iterable, Mapping, Sequence, Union

SUCCESS = "success"
FAILURE = "failure"
_VALID_OUTCOMES = frozenset({SUCCESS, FAILURE})

#: 作业失败原因: 计数失败超过作业级失败上限
CAUSE_FAILURE_LIMIT = "FailureLimitExceeded"
#: 作业失败原因: 所有成功规则都不可达
CAUSE_UNREACHABLE = "SuccessRulesUnreachable"


class JobStatus(Enum):
    """作业级状态."""

    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


@dataclass(frozen=True)
class ExitRecord:
    """一条容器退出记录.

    - index: 作业内索引.
    - generation: 尝试世代, 同一索引的多次尝试按世代区分.
    - outcome: "success" 或 "failure".
    - reason: 退出原因, 用于按原因计数/忽略, 并作为终止原因上报.
    - confirmed: 是否已被控制面确认为有效尝试世代; 未确认的记录不参与结算.
    """

    index: int
    generation: int
    outcome: str
    reason: str = ""
    confirmed: bool = True

    def __post_init__(self) -> None:
        if self.outcome not in _VALID_OUTCOMES:
            raise ValueError(f"非法 outcome: {self.outcome!r}, 期望 {sorted(_VALID_OUTCOMES)}")
        if self.generation < 0:
            raise ValueError(f"非法 generation: {self.generation}, 必须 >= 0")


@dataclass(frozen=True)
class SuccessRule:
    """一条成功规则: 指定索引集合内成功数达到 threshold 即满足."""

    indices: frozenset
    threshold: int


@dataclass(frozen=True)
class SnapshotReport:
    """一次快照结算后的报告.

    - status / cause: 结算后的作业状态与失败原因(未失败为 None).
    - settled: 本快照中新结算的、已成为所在索引有效终态依据的已确认记录.
    - pending: 结算后仍需补发的索引(终态下为空).
    - counted_failures: 截至目前的全作业计数失败总数.
    """

    status: JobStatus
    cause: "str | None"
    settled: tuple
    pending: tuple
    counted_failures: int


class BatchController:
    """按索引批作业控制器.

    参数:
    - indices: 作业全部索引.
    - groups: 成功规则列表, 每项为 SuccessRule 或 (索引集合, 门槛) 二元组;
      任一规则满足即作业成功.
    - job_failure_limit: 作业级失败上限, 计数失败数 > 上限时宣布失败.
    - retry_limit: 各索引重试上限, int 表示统一上限, Mapping[index, int]
      表示按索引指定(未列出的索引默认为 0). 索引的计数失败数 > 上限时终止该索引.
    - ignored_reasons: 忽略原因集合, 命中该集合的失败记录不计数
      (不消耗重试、不计入作业失败上限), 索引需重新补发.
    """

    def __init__(
        self,
        indices: Iterable[int],
        groups: Sequence[Union[SuccessRule, tuple]],
        job_failure_limit: int,
        retry_limit: Union[int, Mapping[int, int]] = 0,
        ignored_reasons: Iterable[str] = (),
    ) -> None:
        ordered = sorted(set(indices))
        if not ordered:
            raise ValueError("indices 不能为空")
        self._indices = ordered
        self._index_set = frozenset(ordered)

        rules = []
        for g in groups:
            rule = g if isinstance(g, SuccessRule) else SuccessRule(frozenset(g[0]), int(g[1]))
            if not rule.indices:
                raise ValueError("成功规则的索引集合不能为空")
            if not rule.indices <= self._index_set:
                raise ValueError(f"成功规则包含未知索引: {sorted(rule.indices - self._index_set)}")
            if not 1 <= rule.threshold <= len(rule.indices):
                raise ValueError(
                    f"门槛必须满足 1 <= threshold <= 组大小, 实际 {rule.threshold}"
                )
            rules.append(rule)
        if not rules:
            raise ValueError("至少需要一条成功规则")
        self._rules = tuple(rules)

        if int(job_failure_limit) < 0:
            raise ValueError("job_failure_limit 必须 >= 0")
        self._job_failure_limit = int(job_failure_limit)

        if isinstance(retry_limit, Mapping):
            self._retry_map = {int(k): int(v) for k, v in retry_limit.items()}
            unknown = set(self._retry_map) - self._index_set
            if unknown:
                raise ValueError(f"retry_limit 包含未知索引: {sorted(unknown)}")
            if any(v < 0 for v in self._retry_map.values()):
                raise ValueError("retry_limit 必须 >= 0")
            self._retry_default = 0
        else:
            if int(retry_limit) < 0:
                raise ValueError("retry_limit 必须 >= 0")
            self._retry_map = {}
            self._retry_default = int(retry_limit)

        self._ignored = frozenset(ignored_reasons)

        # index -> {generation: ExitRecord}
        self._records = {i: {} for i in ordered}
        self._status = JobStatus.RUNNING
        self._cause: "str | None" = None

    # ------------------------------------------------------------------
    # 公开只读属性
    # ------------------------------------------------------------------
    @property
    def status(self) -> JobStatus:
        return self._status

    @property
    def cause(self) -> "str | None":
        """作业失败原因(CAUSE_FAILURE_LIMIT / CAUSE_UNREACHABLE), 未失败为 None."""
        return self._cause

    @property
    def counted_failures(self) -> int:
        """全作业计数失败总数(仅已确认且原因未被忽略的失败记录)."""
        return sum(self.index_failures(i) for i in self._indices)

    # ------------------------------------------------------------------
    # 公开查询接口
    # ------------------------------------------------------------------
    def index_failures(self, index: int) -> int:
        """某索引的计数失败次数(已确认、未被忽略)."""
        self._check_index(index)
        return sum(
            1
            for r in self._records[index].values()
            if r.confirmed and r.outcome == FAILURE and r.reason not in self._ignored
        )

    def effective_record(self, index: int) -> "ExitRecord | None":
        """某索引当前的有效终态依据: 最高已确认世代的记录, 无则 None."""
        self._check_index(index)
        confirmed = [r for r in self._records[index].values() if r.confirmed]
        if not confirmed:
            return None
        return max(confirmed, key=lambda r: r.generation)

    def is_succeeded(self, index: int) -> bool:
        eff = self.effective_record(index)
        return eff is not None and eff.outcome == SUCCESS

    def is_terminated(self, index: int) -> bool:
        """索引是否已终止(成功或重试耗尽), 终止后不再补发."""
        return self.is_succeeded(index) or self._terminally_failed(index)

    def pending_dispatches(self) -> list:
        """仍需补发的索引, 按索引升序; 作业进入终态后为空.

        需要补发的条件: 未成功、未因重试耗尽而终止、且没有更新世代的
        未确认记录在飞(在飞尝试等待控制面确认, 不重复补发).
        """
        if self._status is not JobStatus.RUNNING:
            return []
        return [i for i in self._indices if self._needs_dispatch(i)]

    def terminated_reasons(self) -> dict:
        """每个已终止索引的终止原因.

        - 成功: 有效记录的 reason(为空时为 "Succeeded").
        - 重试耗尽: 最高世代计数失败记录的 reason(为空时为 "Failed").
        - 作业已宣布失败时, 其余未终止索引一并视为终止, 原因为作业级失败原因.
        """
        out = {}
        for i in self._indices:
            eff = self.effective_record(i)
            if self.is_succeeded(i):
                out[i] = eff.reason or "Succeeded"
            elif self._terminally_failed(i):
                last = max(
                    (
                        r
                        for r in self._records[i].values()
                        if r.confirmed and r.outcome == FAILURE and r.reason not in self._ignored
                    ),
                    key=lambda r: r.generation,
                )
                out[i] = last.reason or "Failed"
        if self._status is JobStatus.FAILED:
            for i in self._indices:
                out.setdefault(i, self._cause)
        return out

    def group_progress(self) -> list:
        """各成功规则的进度, 供观测与测试."""
        progress = []
        for rule in self._rules:
            succeeded = sum(1 for i in rule.indices if self.is_succeeded(i))
            possible = sum(
                1 for i in rule.indices if self.is_succeeded(i) or not self._terminally_failed(i)
            )
            progress.append(
                {
                    "indices": sorted(rule.indices),
                    "threshold": rule.threshold,
                    "succeeded": succeeded,
                    "satisfied": succeeded >= rule.threshold,
                    "reachable": possible >= rule.threshold,
                }
            )
        return progress

    # ------------------------------------------------------------------
    # 快照结算
    # ------------------------------------------------------------------
    def apply_snapshot(self, records: Iterable[ExitRecord]) -> SnapshotReport:
        """结算一次观测快照.

        步骤: 逐条并入记录(按 (index, generation) 去重) -> 以最高已确认世代
        结算各索引终态 -> 若已有成功规则满足则停止派发(成功), 否则在超过
        失败上限或所有成功规则不可达时宣布失败. 终态一旦达成即锁存.
        """
        records = list(records)
        for rec in records:
            self._check_index(rec.index)
            self._ingest(rec)
        self._evaluate()

        settled = []
        seen = set()
        for rec in records:
            key = (rec.index, rec.generation)
            if key in seen:
                continue
            seen.add(key)
            stored = self._records[rec.index][rec.generation]
            eff = self.effective_record(rec.index)
            if stored.confirmed and eff is not None and eff.generation == stored.generation:
                settled.append(stored)

        return SnapshotReport(
            status=self._status,
            cause=self._cause,
            settled=tuple(settled),
            pending=tuple(self.pending_dispatches()),
            counted_failures=self.counted_failures,
        )

    # ------------------------------------------------------------------
    # 内部实现
    # ------------------------------------------------------------------
    def _check_index(self, index: int) -> None:
        if index not in self._index_set:
            raise ValueError(f"未知索引: {index}")

    def _ingest(self, rec: ExitRecord) -> None:
        """并入一条记录: 完全重复的直接忽略; 同键冲突时已确认记录优先,
        都已确认时保留先到的(确定性), 未确认的可被已确认的覆盖."""
        slot = self._records[rec.index]
        existing = slot.get(rec.generation)
        if existing is None:
            slot[rec.generation] = rec
        elif existing == rec:
            pass
        elif rec.confirmed and not existing.confirmed:
            slot[rec.generation] = rec

    def _retry_limit(self, index: int) -> int:
        return self._retry_map.get(index, self._retry_default)

    def _terminally_failed(self, index: int) -> bool:
        if self.is_succeeded(index):
            return False
        return self.index_failures(index) > self._retry_limit(index)

    def _in_flight(self, index: int) -> bool:
        eff = self.effective_record(index)
        eff_gen = eff.generation if eff is not None else -1
        return any(
            (not r.confirmed) and r.generation > eff_gen
            for r in self._records[index].values()
        )

    def _needs_dispatch(self, index: int) -> bool:
        return (
            not self.is_succeeded(index)
            and not self._terminally_failed(index)
            and not self._in_flight(index)
        )

    def _rule_satisfied(self, rule: SuccessRule) -> bool:
        return sum(1 for i in rule.indices if self.is_succeeded(i)) >= rule.threshold

    def _rule_reachable(self, rule: SuccessRule) -> bool:
        possible = sum(
            1 for i in rule.indices if self.is_succeeded(i) or not self._terminally_failed(i)
        )
        return possible >= rule.threshold

    def _evaluate(self) -> None:
        if self._status is not JobStatus.RUNNING:
            return  # 终态锁存
        if any(self._rule_satisfied(r) for r in self._rules):
            self._status = JobStatus.SUCCEEDED
        elif self.counted_failures > self._job_failure_limit:
            self._status = JobStatus.FAILED
            self._cause = CAUSE_FAILURE_LIMIT
        elif all(not self._rule_reachable(r) for r in self._rules):
            self._status = JobStatus.FAILED
            self._cause = CAUSE_UNREACHABLE
