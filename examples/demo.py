"""端到端合成数据演示（无网络、无第三方依赖）。

运行：python3 examples/demo.py

覆盖：多客户端/多版本混装、重叠聚合、尾部填充不产生分数、窗口失败重试、
前缀摘要三重一致重用、边界窗口超时、请求取消与迟到结果丢弃、跨版本滚动更新。
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from batchmerge import (
    AttemptFailed,
    AttemptOutcome,
    BatchSealed,
    Canceled,
    Emitted,
    OverlapRule,
    PrefixCached,
    Request,
    RequestState,
    SimulationEngine,
    StaleResult,
    VersionSpec,
)


def build_plan():
    # r1:w0 首次失败、第二次成功（验证重试 + 前缀重用）；
    # r2 的边界窗口首次超时、第二次成功（验证边界超时）。
    table = {
        ("r1:w0", 1): AttemptOutcome(False, duration=0.5,
                                     reason="synthetic-transient"),
        ("r2:w0", 1): AttemptOutcome(True, duration=8.0),
    }

    def plan(window, attempt, now, prefix_reused):
        return table.get((window.window_id, attempt),
                         AttemptOutcome(True, duration=1.0))

    return plan


def main() -> None:
    engine = SimulationEngine(capacity=3, max_padding=1,
                              attempt_plan=build_plan())

    # 两个版本：v1 均值聚合；v2 求和聚合，t=10 才生效（滚动更新）。
    engine.deploy(
        VersionSpec("v1", window_size=4, stride=2,
                    overlap_rule=OverlapRule.MEAN,
                    boundary_timeout=2.0, default_timeout=10.0,
                    max_attempts=3),
        when=0.0,
    )
    engine.deploy(
        VersionSpec("v2", window_size=4, stride=2,
                    overlap_rule=OverlapRule.SUM,
                    valid_after=10.0),
        when=10.0,
    )

    engine.submit(Request("r1", "client-a", "v1", token_count=10,
                          submit_time=0.0))
    engine.submit(Request("r2", "client-b", "v1", token_count=6,
                          submit_time=0.0))
    # r3 在途期间被取消，其迟到结果必须丢弃。
    engine.submit(Request("r3", "client-c", "v1", token_count=4,
                          submit_time=0.0))
    engine.cancel("r3", when=0.5)

    result = engine.run()

    print("== 请求终态 ==")
    for rid, state in result.states.items():
        print(f"  {rid}: {state.value}")

    print("\n== 物理批次占位 ==")
    for sealed in result.events(BatchSealed):
        print(f"  {sealed.batch.batch_id} tail={sealed.is_tail} "
              f"windows={list(sealed.window_ids)} "
              f"padding={sealed.padding_slots}")

    print("\n== 失败/超时与重试 ==")
    for failed in result.events(AttemptFailed):
        print(f"  {failed.window_id} attempt={failed.attempt} "
              f"reason={failed.reason} will_retry={failed.will_retry}")

    print("\n== 前缀摘要缓存 ==")
    for cached in result.events(PrefixCached):
        print(f"  {cached.window_id} fp={cached.summary.fingerprint[:8]} "
              f"range=[{cached.summary.valid_from},{cached.summary.valid_to})")

    print("\n== 取消与迟到结果 ==")
    for canceled in result.events(Canceled):
        print(f"  cancel {canceled.request_id} "
              f"queued={list(canceled.removed_queued)} "
              f"batch={list(canceled.removed_from_batch)} "
              f"in_flight={list(canceled.in_flight)}")
    for stale in result.events(StaleResult):
        print(f"  stale {stale.window_id} attempt={stale.attempt} "
              f"reason={stale.reason}")

    print("\n== 按序流出的位置（节选 r1 前 6 个）==")
    emitted = [e for e in result.events(Emitted) if e.request_id == "r1"]
    for event in emitted[:6]:
        print(f"  pos={event.position} score={event.score}")

    assert result.states["r1"] == RequestState.COMPLETED
    assert result.states["r2"] == RequestState.COMPLETED
    assert result.states["r3"] == RequestState.CANCELED
    assert result.emissions["r3"] == []
    # 尾批填充位不产生分数：r1 恰好 10 个位置、r2 恰好 6 个位置。
    assert len(result.emissions["r1"]) == 10
    assert len(result.emissions["r2"]) == 6
    print("\n全部断言通过。")


if __name__ == "__main__":
    main()
