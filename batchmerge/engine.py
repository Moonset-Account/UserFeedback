"""组批 / 重试 / 归并的离散事件模拟引擎。

引擎不做任何真实网络调用：窗口尝试的成败与耗时完全由注入的
``attempt_plan`` 决定，所有分数由本地合成 ``score_fn`` 产生。
时间由引擎内部的虚拟时钟推进，便于确定性地构造超时、取消与迟到轨迹。
"""

from __future__ import annotations

import dataclasses
import heapq
from collections import deque
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Tuple

from .batcher import Batcher, PhysicalBatch
from .events import (
    AttemptFailed,
    AttemptRecord,
    AttemptStarted,
    AttemptSucceeded,
    BatchSealed,
    Canceled,
    Deployed,
    Emitted,
    PrefixCached,
    RequestFinished,
    RunResult,
    StaleResult,
    Submitted,
    WindowRetried,
)
from .merger import Merger
from .specs import (
    PrefixSummary,
    Request,
    RequestState,
    ScoreChunk,
    VersionSpec,
    Window,
)
from .windowing import plan_windows


class UnknownVersionError(KeyError):
    """提交请求引用了未部署的模型版本。"""


@dataclass(frozen=True)
class AttemptOutcome:
    """一次窗口尝试的计划结果（测试注入）。"""

    success: bool
    duration: float
    reason: Optional[str] = None
    prefix: Optional[Tuple[int, ...]] = None
    # 提供时模拟“前缀内容不一致”，使旧摘要不可重用
    prefix_override: Optional[PrefixSummary] = None


def default_attempt_plan(window: Window, attempt: int, now: float,
                         prefix_reused: bool) -> AttemptOutcome:
    """默认计划：首次即成功，耗时 1 个时间单位。"""
    return AttemptOutcome(success=True, duration=1.0)


def default_score_fn(window: Window, position: int, attempt: int) -> float:
    """默认合成分数：位置 + 1，确定性、无外部数据。"""
    return float(position + 1)


PlanFn = Callable[[Window, int, float, bool], AttemptOutcome]
ScoreFn = Callable[[Window, int, int], float]


@dataclass
class _RequestCtx:
    request: Request
    spec: VersionSpec
    windows: List[Window]
    merger: Merger
    state: RequestState = RequestState.PENDING
    attempts: Dict[str, int] = None  # type: ignore[assignment]
    in_flight: set = None            # type: ignore[assignment]

    def __post_init__(self) -> None:
        self.attempts = {w.window_id: 0 for w in self.windows}
        self.in_flight = set()


class SimulationEngine:
    """组批、重试与归并的事件驱动引擎。"""

    def __init__(self, capacity: int, max_padding: int,
                 attempt_plan: Optional[PlanFn] = None,
                 score_fn: Optional[ScoreFn] = None,
                 max_events: int = 100_000):
        self.batcher = Batcher(capacity=capacity, max_padding=max_padding)
        self.attempt_plan = attempt_plan or default_attempt_plan
        self.score_fn = score_fn or default_score_fn
        self.max_events = max_events

        self._specs: Dict[str, VersionSpec] = {}
        self._ctx: Dict[str, _RequestCtx] = {}
        self._window_index: Dict[str, Window] = {}
        self._queue: deque[Window] = deque()
        self._cache: Dict[str, PrefixSummary] = {}
        self._heap: List[tuple] = []
        self._seq = 0
        self._now = 0.0
        # 已登记但尚未由提交事件处理的请求数；存在未来提交时不得封尾批。
        self._pending_submissions = 0
        self._result = RunResult()

    # ------------------------------------------------------------------ 公共 API
    def deploy(self, spec: VersionSpec, when: Optional[float] = None) -> None:
        """登记一次模型版本部署/滚动更新，规格在部署时刻才生效。"""
        when = self._now if when is None else when
        self._push(when, "deploy", spec)

    def submit(self, request: Request) -> None:
        """登记一个客户端请求，实际窗口切分在其提交时刻的事件中完成。

        版本是否已部署在提交事件处理时判定，以支持先登记请求、后部署版本
        的事件编排。
        """
        self._pending_submissions += 1
        self._push(request.submit_time, "submit", request)

    def cancel(self, request_id: str, when: float) -> None:
        """登记请求取消时刻（允许在提交事件实际处理前登记）。"""
        self._push(when, "cancel", request_id)

    def run(self) -> RunResult:
        """推进虚拟时钟直到所有事件处理完毕。"""
        processed = 0
        while self._heap:
            if processed >= self.max_events:
                raise RuntimeError("事件数超过上限，疑似调度死循环")
            time, _seq, kind, payload = heapq.heappop(self._heap)
            self._now = time
            processed += 1
            if kind == "kick":
                self._handle_kick(time)
            elif kind == "submit":
                self._handle_submit(payload, time)
            elif kind == "deploy":
                self._handle_deploy(payload, time)
            elif kind == "cancel":
                self._handle_cancel(payload, time)
            elif kind == "window_done":
                self._handle_window_done(payload, time)
        self._result.finish_time = self._now
        self._result.cache = {
            (s.version_id, s.fingerprint, s.valid_from, s.valid_to): s
            for s in self._cache.values()
        }
        return self._result

    # ------------------------------------------------------------------ 事件处理
    def _handle_submit(self, request: Request, now: float) -> None:
        self._pending_submissions -= 1
        if request.version_id not in self._specs:
            raise UnknownVersionError(
                f"请求 {request.request_id} 引用了未部署的版本 "
                f"{request.version_id}"
            )
        # 固化提交时刻的版本规格快照：后续同 version_id 的滚动部署会替换
        # 字典中的对象，这里做逐字段拷贝，保证在途请求沿用旧规格。
        spec = dataclasses.replace(self._specs[request.version_id])
        windows = plan_windows(request, spec)
        merger = Merger(
            request_id=request.request_id,
            token_count=request.token_count,
            windows=windows,
            rule=spec.overlap_rule,
        )
        ctx = _RequestCtx(request=request, spec=spec, windows=windows,
                          merger=merger)
        self._ctx[request.request_id] = ctx
        self._result.emissions[request.request_id] = []
        self._result.states[request.request_id] = RequestState.PENDING
        for w in windows:
            self._window_index[w.window_id] = w
            self._queue.append(w)
        self._result.trace.append(
            Submitted(now, request.request_id, request.version_id,
                      len(windows))
        )
        if not windows:
            self._finish_request(request.request_id, now)
        # 同时刻紧随提交执行一次组批。
        self._handle_kick(now)

    def _handle_deploy(self, spec: VersionSpec, now: float) -> None:
        # 规格只在部署事件触发时写入字典，保证之前提交的请求拿到旧快照。
        self._specs[spec.version_id] = spec
        self._result.trace.append(
            Deployed(now, spec.version_id, spec.valid_after, spec.valid_before)
        )

    def _handle_kick(self, now: float) -> None:
        # 取消/失败的窗口可能仍留在队列中，入批前过滤。
        pending: deque[Window] = deque()
        while self._queue:
            w = self._queue.popleft()
            ctx = self._ctx[w.request_id]
            if ctx.state == RequestState.PENDING:
                pending.append(w)
        self._queue = pending

        while self._queue:
            window = self._queue[0]
            if not self.batcher.can_fit(window):
                sealed = self.batcher.flush(is_tail=False, now=now)
                if sealed is not None:
                    self._record_batch(sealed, now)
                    self._start_batch(sealed, now)
                continue
            self._queue.popleft()
            sealed = self.batcher.add(window)
            if sealed is not None:
                self._record_batch(sealed, now)
                self._start_batch(sealed, now)

        # 队列已空、没有在途窗口，且不存在尚未处理的未来提交时，
        # 开放批次才是真正的尾部批次。同刻稍后还排着取消等事件时，
        # 不能提前封尾批，否则取消将无法撤回开放批次中的窗口。
        any_in_flight = any(ctx.in_flight for ctx in self._ctx.values())
        if (not self._queue and not any_in_flight
                and self._pending_submissions == 0
                and not self._has_future_events(now)):
            open_batch = self.batcher.open_batch
            if open_batch is not None and open_batch.windows:
                tail = self.batcher.flush(is_tail=True, now=now)
                if tail is not None:
                    self._record_batch(tail, now)
                    self._start_batch(tail, now)

    # 纯规格/轨迹事件：不参与组批，不能阻塞尾批封口。
    _NON_BLOCKING_EVENTS = frozenset({"deploy"})

    def _has_future_events(self, now: float) -> bool:
        """堆中是否存在严格晚于 ``now`` 的组批相关事件。"""
        for time, _seq, kind, _payload in self._heap:
            if time > now and kind not in self._NON_BLOCKING_EVENTS:
                return True
        return False

    def _handle_cancel(self, request_id: str, now: float) -> None:
        ctx = self._ctx.get(request_id)
        # 取消可能先于/后于请求的其它终止事件到达：未知或已终止直接忽略。
        if ctx is None or ctx.state != RequestState.PENDING:
            return
        ctx.state = RequestState.CANCELED
        removed_queued: List[str] = []
        removed_from_batch: List[str] = []

        # 尚未入批的排队窗口直接移除。
        kept = deque()
        while self._queue:
            w = self._queue.popleft()
            if w.request_id == request_id:
                removed_queued.append(w.window_id)
            else:
                kept.append(w)
        self._queue = kept

        # 已在开放批次但未封口的窗口同样撤回。
        for w in list(ctx.windows):
            if w.window_id in ctx.in_flight:
                continue
            pulled = self.batcher.remove(w.window_id)
            if pulled is not None and w.window_id not in removed_queued:
                removed_from_batch.append(w.window_id)

        self._result.trace.append(
            Canceled(now, request_id, tuple(removed_queued),
                     tuple(removed_from_batch), tuple(sorted(ctx.in_flight)))
        )
        self._result.states[request_id] = RequestState.CANCELED
        self._finish_request(request_id, now)

    def _handle_window_done(self, payload: tuple, now: float) -> None:
        window_id, attempt = payload
        window = self._window_index[window_id]
        ctx = self._ctx[window.request_id]
        record = self._find_record(window_id, attempt)
        ctx.in_flight.discard(window_id)

        # 取消或失败终止后才到达的旧结果：记录为迟到并丢弃。
        if ctx.state in (RequestState.CANCELED, RequestState.FAILED):
            record.outcome = "stale"
            record.reason = "late result after terminal state"
            self._result.trace.append(
                StaleResult(now, window.request_id, window_id, attempt,
                            f"request {ctx.state.value}")
            )
            self._schedule_kick(now)
            return

        outcome = self._invoke_plan(window, attempt, record.start_time,
                                    record.prefix_reused)
        record.finish_time = record.start_time + outcome.duration
        timed_out = (
            record.deadline is not None and record.finish_time > record.deadline
        )

        summary = self._effective_summary(window, outcome)
        if summary is not None:
            self._cache[window_id] = summary
            self._result.trace.append(
                PrefixCached(now, window_id, window.request_id, summary)
            )

        if timed_out or not outcome.success:
            reason = "timeout" if timed_out else (outcome.reason or "failure")
            record.outcome = "timeout" if timed_out else "failure"
            record.reason = reason
            will_retry = attempt < ctx.spec.max_attempts
            self._result.trace.append(
                AttemptFailed(now, window_id, window.request_id,
                              record.batch_id, attempt, reason, will_retry)
            )
            if will_retry:
                self._queue.append(window)
                self._result.trace.append(
                    WindowRetried(now, window_id, window.request_id,
                                  attempt + 1, record.prefix_reused)
                )
            else:
                ctx.state = RequestState.FAILED
                self._result.states[window.request_id] = RequestState.FAILED
                self._finish_request(window.request_id, now)
            self._schedule_kick(now)
            return

        record.outcome = "success"
        positions = tuple(range(window.start, window.end))
        scores = tuple(
            self.score_fn(window, pos, attempt) for pos in positions
        )
        chunk = ScoreChunk(
            window_id=window_id,
            request_id=window.request_id,
            positions=positions,
            scores=scores,
            attempt=attempt,
            prefix_reused=record.prefix_reused,
        )
        self._result.trace.append(
            AttemptSucceeded(now, window_id, window.request_id,
                             record.batch_id, attempt, outcome.duration,
                             record.prefix_reused, chunk)
        )
        ctx.merger.receive(chunk)
        for pos, score in ctx.merger.drain():
            self._result.emissions[window.request_id].append((pos, score))
            self._result.trace.append(
                Emitted(now, window.request_id, pos, score)
            )
        if ctx.merger.complete:
            self._finish_request(window.request_id, now)
        self._schedule_kick(now)

    # ------------------------------------------------------------------ 内部工具
    def _start_batch(self, batch: PhysicalBatch, now: float) -> None:
        for window in batch.windows:
            ctx = self._ctx[window.request_id]
            attempt = ctx.attempts[window.window_id] + 1
            ctx.attempts[window.window_id] = attempt
            reused = self._reusable_summary(window)
            ctx.in_flight.add(window.window_id)

            timeout = (
                ctx.spec.boundary_timeout if window.is_boundary
                else ctx.spec.default_timeout
            )
            deadline = None if timeout is None else now + timeout

            # 先占位记录，计划结果在完成事件中确定。
            record = AttemptRecord(
                window_id=window.window_id,
                request_id=window.request_id,
                batch_id=batch.batch_id,
                attempt=attempt,
                start_time=now,
                finish_time=now,
                deadline=deadline,
                is_boundary=window.is_boundary,
                prefix_reused=reused is not None,
                outcome="pending",
                reason=None,
            )
            self._result.attempts.append(record)
            self._result.trace.append(
                AttemptStarted(now, window.window_id, window.request_id,
                               batch.batch_id, attempt, window.is_boundary,
                               deadline, reused is not None, reused)
            )

            plan_reused = reused is not None
            outcome = self._invoke_plan(window, attempt, now, plan_reused)
            record.finish_time = now + outcome.duration
            heapq.heappush(
                self._heap,
                (record.finish_time, self._next_seq(), "window_done",
                 (window.window_id, attempt)),
            )

    def _invoke_plan(self, window: Window, attempt: int, now: float,
                     prefix_reused: bool) -> AttemptOutcome:
        try:
            return self.attempt_plan(window, attempt, now, prefix_reused)
        except Exception as exc:  # 计划本身异常按失败处理，保证引擎可继续
            return AttemptOutcome(success=False, duration=0.0, reason=repr(exc))

    def _reusable_summary(self, window: Window) -> Optional[PrefixSummary]:
        cached = self._cache.get(window.window_id)
        if cached is None:
            return None
        expected = window.prefix_summary()
        # 三重一致：模型版本、前缀内容指纹、有效范围。
        if cached.version_id != window.version_id:
            return None
        if cached.fingerprint != expected.fingerprint:
            return None
        if (cached.valid_from, cached.valid_to) != (window.start, window.end):
            return None
        return cached

    def _effective_summary(self, window: Window,
                           outcome: AttemptOutcome) -> Optional[PrefixSummary]:
        if outcome.prefix_override is not None:
            return outcome.prefix_override
        if outcome.prefix is not None:
            base = window.prefix_summary()
            return PrefixSummary(
                version_id=base.version_id,
                fingerprint=base.fingerprint,
                valid_from=base.valid_from,
                valid_to=base.valid_to,
                length=len(outcome.prefix),
            )
        return window.prefix_summary()

    def _record_batch(self, batch: PhysicalBatch, now: float) -> None:
        self._result.batches.append(batch)
        self._result.trace.append(
            BatchSealed(now, batch, batch.is_tail, batch.padding_slots,
                        tuple(batch.window_ids))
        )

    def _find_record(self, window_id: str, attempt: int) -> AttemptRecord:
        for record in reversed(self._result.attempts):
            if record.window_id == window_id and record.attempt == attempt:
                return record
        raise KeyError(f"找不到 {window_id} 第 {attempt} 次尝试记录")

    def _finish_request(self, request_id: str, now: float) -> None:
        ctx = self._ctx[request_id]
        if ctx.state == RequestState.PENDING and ctx.merger.complete:
            ctx.state = RequestState.COMPLETED
        self._result.states[request_id] = ctx.state
        self._result.trace.append(
            RequestFinished(now, request_id, ctx.state,
                            ctx.merger.emitted_count)
        )

    def _push(self, when: float, kind: str, payload: object) -> None:
        heapq.heappush(self._heap, (when, self._next_seq(), kind, payload))

    def _schedule_kick(self, now: float) -> None:
        heapq.heappush(self._heap, (now, self._next_seq(), "kick", None))

    def _next_seq(self) -> int:
        self._seq += 1
        return self._seq
