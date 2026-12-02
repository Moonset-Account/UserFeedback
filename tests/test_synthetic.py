"""本地合成数据的性质测试。

可行录像的构造方法：
  1. 随机生成初始队列（允许同值不同身份的消息）；
  2. 随机生成 18 次调用，按某个真实的原子顺序在具体队列上模拟，记录真实返回；
  3. 用“调用事件按真实顺序、调用/返回两类事件做随机拓扑交织”的方式派发全局
     事件位置，并随机抽一部分调用保持未返回。
由此得到的录像按构造必然可解释；检查库必须找到解释，且独立重放必须全部通过。
另外随机篡改一个已返回观测，必须定位到不晚于该调用返回处的不可解释前缀。
"""

import _bootstrap  # noqa: F401  隔离模式下的 sys.path 引导
import random
import time
import unittest

from history_checker import (
    Explainable,
    Message,
    Operation,
    QueueSpec,
    Recording,
    Unexplainable,
    check_recording,
)

from helpers import verify_plan


def _simulate(op_kind, state, capacities, rng, id_counter):
    names = list(state)
    if op_kind == "enqueue":
        q_name = rng.choice(names)
        msg = Message(f"msg-{id_counter[0]}", rng.choice([1, 2, 2, 3, 7]))
        id_counter[0] += 1
        q = state[q_name]
        if len(q) >= capacities[q_name]:
            result = "full"
        else:
            q.append(msg)
            result = True
        return {"queue": q_name, "message": msg}, result

    if op_kind == "dequeue":
        q_name = rng.choice(names)
        q = state[q_name]
        if not q:
            return {"queue": q_name}, "empty"
        head = q.pop(0)
        return {"queue": q_name}, head.value

    pairs = [(a, b) for a in names for b in names if a != b]
    src_name, dst_name = rng.choice(pairs)
    src, dst = state[src_name], state[dst_name]
    if not src:
        return {"source": src_name, "destination": dst_name}, "empty"
    if len(dst) >= capacities[dst_name]:
        return {"source": src_name, "destination": dst_name}, "full"
    dst.append(src.pop(0))
    return {"source": src_name, "destination": dst_name}, True


def build_feasible_recording(seed, n_calls=18, n_queues=3, pending_rate=0.2):
    rng = random.Random(seed)
    capacities = {f"Q{i}": rng.randint(1, 4) for i in range(n_queues)}
    state: dict[str, list[Message]] = {}
    queue_specs: list[QueueSpec] = []
    for name, cap in capacities.items():
        initial = tuple(
            Message(f"{name}-init-{j}", rng.choice([1, 2, 2, 9]))
            for j in range(rng.randint(0, cap))
        )
        state[name] = list(initial)
        queue_specs.append(QueueSpec(name, cap, initial))

    id_counter = [0]
    records: list[dict] = []
    for k in range(n_calls):
        op_kind = rng.choices(
            ["enqueue", "dequeue", "transfer"], weights=[4, 3, 3]
        )[0]
        params, result = _simulate(
            op_kind, state, capacities, rng, id_counter
        )
        records.append(
            {"op_id": f"op{k:02d}", "op_kind": op_kind, **params,
             "true_result": result}
        )

    # 事件 DAG：调用按真实顺序 c0<c1<...；返回 r_k 在 c_k 之后。
    # 随机拓扑排序派发全局位置，天然满足实时偏序。
    positions = {}
    pending = [rng.random() < pending_rate for _ in records]
    ordered_events: list[tuple[str, int]] = []
    call_done = 0
    returns_open: list[int] = []
    while call_done < n_calls or returns_open:
        choices = []
        if call_done < n_calls:
            choices.append(("call", call_done))
        choices.extend(("return", k) for k in returns_open)
        kind, k = rng.choice(choices)
        if kind == "call":
            ordered_events.append(("call", k))
            call_done += 1
            if not pending[k]:
                returns_open.append(k)
        else:
            ordered_events.append(("return", k))
            returns_open.remove(k)

    for pos, (kind, k) in enumerate(ordered_events):
        positions[(kind, k)] = pos

    operations = []
    for k, rec in enumerate(records):
        call_pos = positions[("call", k)]
        if pending[k]:
            ret_pos, observed = None, None
        else:
            ret_pos = positions[("return", k)]
            observed = rec["true_result"]
        operations.append(
            Operation(
                op_id=rec["op_id"],
                op_kind=rec["op_kind"],
                call_position=call_pos,
                return_position=ret_pos,
                observed=observed,
                queue=rec.get("queue"),
                message=rec.get("message"),
                source=rec.get("source"),
                destination=rec.get("destination"),
            )
        )
    return Recording(tuple(queue_specs), tuple(operations))


class TestSyntheticFeasible(unittest.TestCase):
    def test_twenty_feasible_recordings_of_eighteen_calls(self):
        for seed in range(20):
            with self.subTest(seed=seed):
                recording = build_feasible_recording(seed)
                self.assertEqual(len(recording.operations), 18)
                start = time.monotonic()
                result = check_recording(recording, budget=5_000_000)
                elapsed = time.monotonic() - start
                self.assertIsInstance(result, Explainable)
                self.assertLess(elapsed, 10.0, f"seed={seed} 搜索过慢")
                verify_plan(
                    recording.queues,
                    recording.operations,
                    result.linearization,
                    result.steps,
                    result.ignored_pending,
                )
                # 所有已返回调用都必须被解释；未返回调用可执行可忽略
                returned = {
                    op.op_id for op in recording.operations if not op.pending
                }
                self.assertTrue(
                    returned.issubset(set(result.linearization))
                )
                all_ids = {op.op_id for op in recording.operations}
                self.assertTrue(
                    set(result.linearization).issubset(all_ids)
                )

    def test_all_overlapping_enqueues_performance(self):
        # 18 个完全重叠的 enqueue，容量充足：状态规范化后应快速收敛。
        rng = random.Random(99)
        q = QueueSpec("Q", capacity=18)
        ops = []
        for k in range(18):
            ops.append(
                Operation(
                    f"e{k}", "enqueue",
                    call_position=k,
                    return_position=18 + k,
                    observed=True,
                    queue="Q",
                    message=Message(f"m{k}", rng.choice([1, 1, 2, 3])),
                )
            )
        start = time.monotonic()
        result = check_recording(Recording((q,), tuple(ops)))
        elapsed = time.monotonic() - start
        self.assertIsInstance(result, Explainable)
        self.assertLess(elapsed, 10.0)
        self.assertEqual(len(result.linearization), 18)
        verify_plan((q,), tuple(ops), result.linearization, result.steps)

    def test_corrupted_observation_makes_prefix_unexplainable(self):
        for seed in (1, 7, 13):
            with self.subTest(seed=seed):
                recording = build_feasible_recording(seed, pending_rate=0.0)
                rng = random.Random(seed + 1000)
                target = rng.choice(
                    [op for op in recording.operations if not op.pending]
                )
                corrupted = _flip_observation(recording, target.op_id)
                result = check_recording(corrupted)
                self.assertIsInstance(result, Unexplainable)
                # 最早失败前缀不可能早于目标调用进入记录，也不能晚于它返回
                target_ops = [
                    op for op in corrupted.operations
                    if op.call_position <= target.return_position
                ]
                self.assertLessEqual(result.prefix_size, len(target_ops))
                self.assertLessEqual(
                    result.failed_at_event_position, target.return_position
                )


def _flip_observation(recording: Recording, op_id) -> Recording:
    new_ops = []
    for op in recording.operations:
        if op.op_id != op_id:
            new_ops.append(op)
            continue
        if op.op_kind == "enqueue":
            flipped = "full" if op.observed is True else True
        elif op.op_kind == "transfer":
            flipped = {True: "full", "full": "empty", "empty": True}[
                op.observed
            ]
        else:
            flipped = "empty" if op.observed != "empty" else -123456
        new_ops.append(
            Operation(
                op_id=op.op_id,
                op_kind=op.op_kind,
                call_position=op.call_position,
                return_position=op.return_position,
                observed=flipped,
                queue=op.queue,
                message=op.message,
                source=op.source,
                destination=op.destination,
            )
        )
    return Recording(recording.queues, tuple(new_ops))


if __name__ == "__main__":
    unittest.main()
