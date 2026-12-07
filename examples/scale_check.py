"""中等规模交错实例的离线健壮性 / 计时检查（合成数据，无外部依赖）。

运行：``python3 examples/scale_check.py``

它不参与 unittest 发现（文件名不以 test 开头），用于人工复核求解器在
12 人、6 值值域、6 个相互重叠子群、多轮随机候选下的表现，并做基本断言。
"""

from __future__ import annotations

import os
import random
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from median_gate import DataRoom, Status, evaluate  # noqa: E402


def log(*args: object) -> None:
    print(*args, flush=True)


def check_string_domain() -> None:
    decision = evaluate(
        domain=["low", "mid", "high"],
        persons=["a", "b"],
        groups={"g": ("a", "b")},  # 2 人组 lower median = 域顺序上的较小者
        history=[],
        candidate=("g", "mid"),
        protected=["a"],
    )
    assert decision.status is Status.ACCEPTED
    assert decision.after_possible["a"] == ("mid", "high")
    assert decision.after_possible["b"] == ("mid", "high")
    log("[1] 字符串有序域检查通过")


def check_scale() -> None:
    rng = random.Random(7)
    n_persons, domain_size = 12, 6
    persons = [f"p{i}" for i in range(n_persons)]
    groups: dict[str, tuple[str, ...]] = {}
    for gi in range(6):
        size = rng.randint(2, 8)
        groups[f"g{gi}"] = tuple(rng.sample(persons, size))

    true_values = [rng.randrange(domain_size) for _ in persons]

    def lower_median_answer(members: tuple[str, ...]) -> int:
        values = sorted(true_values[persons.index(p)] for p in members)
        return values[(len(values) - 1) // 2]

    history = [(f"g{gi}", lower_median_answer(groups[f"g{gi}"])) for gi in range(5)]
    candidate = ("g5", lower_median_answer(groups["g5"]))

    t0 = time.perf_counter()
    decision = evaluate(
        list(range(domain_size)), persons, groups, history, candidate,
        protected=persons[:4],
    )
    elapsed = time.perf_counter() - t0
    log(f"[2] 单次评估 N={n_persons} D={domain_size}: {elapsed:.3f}s "
        f"status={decision.status.value} locked={decision.locked_protected}")
    assert decision.status in {Status.ACCEPTED, Status.REJECTED_PRIVACY,
                               Status.INCONSISTENT}
    for p in persons:
        assert decision.before_possible[p]

    room = DataRoom(
        list(range(domain_size)), persons, groups,
        protected=persons[:4], history=history,
    )
    accepted = rejected = inconsistent = 0
    t0 = time.perf_counter()
    for step in range(10):
        gid = f"g{step % 6}"
        answer = rng.randrange(domain_size)
        history_len_before = len(room.history)
        result = room.submit((gid, answer))
        if result.status is Status.ACCEPTED:
            accepted += 1
            assert len(room.history) == history_len_before + 1
        elif result.status is Status.REJECTED_PRIVACY:
            rejected += 1
            assert len(room.history) == history_len_before
            assert result.before_assignments
        else:
            inconsistent += 1
            assert len(room.history) == history_len_before
    elapsed = time.perf_counter() - t0
    log(f"[3] 10 轮提交总耗时 {elapsed:.3f}s：accepted={accepted}, "
        f"rejected={rejected}, inconsistent={inconsistent}；"
        f"最终历史长度={len(room.history)}")
    log("SCALE CHECK OK")


if __name__ == "__main__":
    check_string_domain()
    check_scale()
