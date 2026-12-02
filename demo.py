#!/usr/bin/env python3
"""Local synthetic-data demonstration of the replayable bucket-tree module.

Runs entirely offline with the Python standard library and the
``replay_oram`` package in this workspace.  It prints, for each scenario:

* the client-visible result;
* the storage-side bucket read/write sequence with physical addresses and
  per-slot block numbers (``·`` = equal-length filler block);
* the atomic rollback / same-failure-point replay behaviour.

Run:  python3 demo.py
"""

from replay_oram import (
    FILLER_BID,
    ReplayORAM,
    make_payload,
)


def fmt_ids(ids):
    return "[" + ",".join("·" if b == FILLER_BID else str(b) for b in ids) + "]"


def print_ops(title, ops):
    print(f"  {title}")
    for op in ops:
        print(
            f"    {op.phase:<10} d={op.depth} addr={op.address:<2} "
            f"slots={fmt_ids(op.block_ids)}"
        )


def print_trace(title, result):
    print_ops(title, result.ops)


def section(title):
    print("\n" + "=" * 72)
    print(title)
    print("=" * 72)


def demo_normal():
    section("场景 1：正常读 / 写 —— 客户端结果与存储端桶序列")
    depth, k, bs = 2, 2, 16
    blocks = {i: make_payload(i, bs) for i in range(6)}
    tape = [0, 1, 2, 3, 0, 2, 1, 3]
    sess = ReplayORAM(
        depth=depth, bucket_capacity=k, block_size=bs,
        tape=tape, initial_blocks=blocks, stash_capacity=16,
    )
    print(f"树: depth={depth} (叶子数={sess.num_leaves}), 每桶 {k} 槽, "
          f"块长={bs}; 桶总数={sess.storage.num_buckets}")
    print("初始桶镜像 (物理地址 -> 槽内块号):")
    for addr, slots in enumerate(sess.storage.buckets):
        print(f"  addr={addr:<2} d={(addr + 1).bit_length() - 1}: {fmt_ids(tuple(b.bid for b in slots))}")

    r = sess.read(3)
    print("\n[read bid=3] 客户端结果: found=%s, data==合成载荷=%s"
          % (r.found, r.data == make_payload(3, bs)))
    print(f"  读路径叶={r.answer.path_leaf}, 磁带新叶={r.answer.tape_leaves[0]}, "
          f"诱饵={r.answer.decoy}, 紧凑序列={r.sequence}")
    print_trace("存储端所见 (本次请求)", r)
    sess.assert_invariants()

    new_data = b"X" * bs
    w = sess.write(3, new_data)
    r2 = sess.read(3)
    print("\n[write bid=3 -> 16 字节 0x58] 回读一致:", r2.data == new_data)
    print("  write 紧凑序列:", w.sequence)
    print("  磁带游标:", sess.tape.cursor, "/", len(tape))
    sess.assert_invariants()


def demo_decoy():
    section("场景 2：查询不存在的块 —— 走磁带指定的诱饵路径")
    sess = ReplayORAM(
        depth=2, bucket_capacity=2, block_size=8,
        tape=[3, 1], initial_blocks={0: make_payload(0, 8)},
        stash_capacity=8,
    )
    miss = sess.read(99)
    print(f"[read bid=99] 客户端结果: found={miss.found}, data={miss.data}")
    print(f"  诱饵路径叶={miss.answer.path_leaf} (磁带第 1 片), "
          f"decoy={miss.answer.decoy}, 位置表不变={sess.position}")
    print_trace("存储端所见 (诱饵路径与普通请求同形)", miss)

    known = sess.read(0)
    print(f"\n[随后 read bid=0] 旧映射叶={known.answer.path_leaf}, "
          f"磁带下一叶={known.answer.tape_leaves[0]}, 重映射后 position[0]={sess.position[0]}")
    print("  磁带游标连续推进到:", sess.tape.cursor)
    sess.assert_invariants()


def build_rollback():
    return ReplayORAM(
        depth=1, bucket_capacity=1, block_size=8,
        tape=[0] * 64,
        initial_blocks={0: make_payload(0, 8),
                        1: make_payload(1, 8),
                        2: make_payload(2, 8)},
        stash_capacity=0,  # 严格暂存容量：请求结束后暂存区不得留块
    )


def demo_rollback():
    section("场景 3：暂存区放不下 —— 整体回滚与同输入重放同一失败点")
    script = [("read", 0), ("read", 1)]

    first = build_rollback().run_script(script)
    err = first.failure
    print(f"首次运行: 失败于脚本第 {first.failure_index} 步 "
          f"(request_id={err.request_id}, bid={err.bid}); "
          f"回写后剩余暂存块={err.remaining}, 容量={err.capacity}")
    print_ops("失败请求在存储端留下的完整桶序列 (审计日志保留)", err.ops)
    s = build_rollback()
    s.run_script(script)
    print("回滚后状态: 游标=%d, position=%s, stash=%s"
          % (s.tape.cursor, s.position, [b.bid for b in s.stash]))
    print("回滚后桶镜像:",
          {a: fmt_ids(tuple(b.bid for b in slots))
           for a, slots in enumerate(s.storage.buckets)})

    second = build_rollback().run_script(script)
    same_point = second.failure_index == first.failure_index
    same_trace = [
        (o.phase, o.address, o.block_ids) for o in second.failure.ops
    ] == [(o.phase, o.address, o.block_ids) for o in err.ops]
    print(f"全新同输入重放: 同一失败点={same_point} "
          f"(index={second.failure_index}), 失败桶序列完全相同={same_trace}, "
          f"剩余块数={second.failure.remaining}")

    # Same-session retry after rollback.
    sess = build_rollback()
    sess.read(0)
    before_fp = sess.fingerprint()
    try:
        sess.read(1)
    except Exception as exc:  # StashCapacityError
        retry_sig = [(o.phase, o.address, o.block_ids) for o in exc.ops]
    print("回滚后同会话重试同一请求: 再次失败, 序列一致="
          f"{retry_sig == [(o.phase, o.address, o.block_ids) for o in err.ops]}, "
          f"指纹稳定={sess.fingerprint() == before_fp}")
    sess.assert_invariants()


def demo_interleaving_replay():
    section("场景 4：交错读写脚本的可重放一致性")
    script = [
        ("read", 0), ("write", 2, b"A" * 16), ("read", 2),
        ("read", 404), ("write", 9, make_payload(9, 16)), ("read", 9),
        ("write", 5, b"B" * 16), ("read", 404), ("read", 3),
    ]
    tape = [3, 1, 2, 0, 3, 2, 1, 0, 3, 2]
    blocks = {i: make_payload(i, 16) for i in range(6)}

    def run():
        sess = ReplayORAM(depth=2, bucket_capacity=3, block_size=16,
                          tape=list(tape), initial_blocks=dict(blocks),
                          stash_capacity=32)
        result = sess.run_script(script)
        sig = [(o.seq, o.request_id, o.phase, o.depth, o.address, o.block_ids)
               for o in sess.storage.events]
        return sess, result, sig

    s1, r1, sig1 = run()
    s2, r2, sig2 = run()
    print(f"脚本步数={len(script)}, 全部成功={r1.ok and r2.ok}")
    print(f"两次全新重放: 客户端逐结果一致="
          f"{[a.answer for a in r1.results] == [b.answer for b in r2.results]}")
    print(f"存储端完整桶序列(含序号/地址/槽号)完全一致={sig1 == sig2}")
    print(f"最终全状态指纹一致={s1.fingerprint() == s2.fingerprint()}")
    print("客户端关键结果: read(2) 写后 =", r1.results[2].data[:4], b"...",
          "| read(404) found =", r1.results[3].found,
          "| 新建 read(9) 匹配 =", r1.results[5].data == make_payload(9, 16))
    s1.assert_invariants()
    s2.assert_invariants()


if __name__ == "__main__":
    demo_normal()
    demo_decoy()
    demo_rollback()
    demo_interleaving_replay()
    print("\n全部演示完成，结构不变量校验通过。")
