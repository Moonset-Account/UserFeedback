"""测试共享的合成场景脚本（不是 test_* 文件，不会被 discover 收集）。

场景包含：初始额度授予、两轮正文传输、两轮暂停/恢复握手、小窗口恢复、
多个可在任意检查点保存-重启-重放的中间态。全部数据本地合成。
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from longrpc import Network, ReceiverSession, SenderSession, State  # noqa: E402

FRAME_SIZE = 16
INITIAL_WINDOW = 40

P1 = bytes(range(35))  # 35 字节，跨 3 帧
P2 = bytes((i * 7 + 3) % 256 for i in range(50))
P3 = b"resume-stream-" * 4  # 56 字节
P4 = bytes((255 - i) % 256 for i in range(33))

# 场景中所有可重启的检查点
CHECKPOINTS = [
    "after_offer",
    "mid_flight",
    "pause_sent",
    "pausing",
    "paused",
    "resume_sent",
    "after_resume",
    "pausing2",
    "paused2",
    "resume2_sent",
    "end",
]


def new_sessions():
    sender = SenderSession(frame_size=FRAME_SIZE, initial_grant=0)
    receiver = ReceiverSession(frame_size=FRAME_SIZE, initial_window=INITIAL_WINDOW)
    return sender, receiver


def _pump_reads(net, delivered):
    """反复跑到空闲并让接收端应用取走正文，直到没有新数据。"""

    while True:
        net.run_until_idle()
        chunk = net.receiver.read()
        if not chunk:
            break
        delivered.extend(chunk)


def _save(snapshots, name, sender, receiver):
    snapshots[name] = (sender.snapshot(), receiver.snapshot())


def _maybe_restart(net, restart_at, name, restart_side="both"):
    """restart_side: 'both' 双端重启；'sender'/'receiver' 仅单侧重启。

    单侧重启时另一端实例保持不动，但两个方向的在途帧日志仍按水位重放，
    由状态机的幂等处理消化。
    """
    if restart_at != name:
        return
    marks = net.watermarks()  # 崩溃瞬间两个方向的投递水位
    new_sender = (
        SenderSession.restore(net.sender.snapshot())
        if restart_side in ("both", "sender")
        else None
    )
    new_receiver = (
        ReceiverSession.restore(net.receiver.snapshot())
        if restart_side in ("both", "receiver")
        else None
    )
    net.restart(new_sender, new_receiver, watermarks=marks)
    net.run_until_idle()


def canonical_state(sender, receiver, delivered):
    """顺跑与重放跑完后用于逐字段比对的规范状态。"""

    return {
        "sender": {
            "state": sender.state.name,
            "gen": sender.gen,
            "sent": sender.sent,
            "acked": sender.acked,
            "granted": sender.granted,
            "pending": bytes(sender.pending),
            "seal": sender.seal,
            "drain_first": sender.drain_first,
            "pause_count": sender.pause_count,
            "outbox_len": len(sender.outbox),
        },
        "receiver": {
            "state": receiver.state.name,
            "gen": receiver.gen,
            "recv": receiver.recv,
            "consumed": receiver.consumed,
            "granted": receiver.granted,
            "window": receiver.window,
            "seal": receiver.seal,
            "pause_count": receiver.pause_count,
            "ready": bytes(receiver.ready),
            "buffer_gaps": len(receiver.buffer),
            "outbox_len": len(receiver.outbox),
        },
        "delivered": bytes(delivered),
    }


def run_scenario(restart_at=None, ordered=True, seed=1234, restart_side='both'):
    """跑完整场景；restart_at 给检查点名时在该点双端保存-重启-重放。"""

    sender, receiver = new_sessions()
    net = Network(sender, receiver, ordered=ordered, seed=seed)
    delivered = bytearray()
    snapshots = {}

    # 初始 GRANT 投递
    net.run_until_idle()

    # ---- 第一批正文：offer 即检查点，随后跑空闲并消费 ----------------
    net.sender.offer(P1)
    net.drain()
    _maybe_restart(net, restart_at, "after_offer", restart_side=restart_side)
    net.run_until_idle()
    _maybe_restart(net, restart_at, "mid_flight", restart_side=restart_side)
    _pump_reads(net, delivered)

    # ---- 第一批暂停握手（封口后保留在途数据，握手停在 PAUSING） ------
    net.receiver.pause_request()
    net.drain()  # PAUSE 进入 r2s 队列但尚未投递
    _maybe_restart(net, restart_at, "pause_sent", restart_side=restart_side)
    # 先投递 PAUSE：发送端进入 PAUSING 并确认封口线
    net.tick()
    # 握手在途时再投递一批正文；它们仍属旧代，被封口线封住、暂不消费
    net.sender.offer(P3)
    net.run_until_idle()  # SEAL/旧代 DATA 全部落位，应用不读 -> PAUSING
    # 消费掉已就绪正文的一部分，刻意保留封口线内的在途数据，维持 PAUSING
    assert net.receiver.state == State.PAUSING
    first_chunk = net.receiver.read(20)
    assert first_chunk
    delivered.extend(first_chunk)
    net.run_until_idle()
    assert net.receiver.state == State.PAUSING, "old-gen data still in flight"
    _save(snapshots, "pausing", net.sender, net.receiver)
    _maybe_restart(net, restart_at, "pausing", restart_side=restart_side)
    assert net.receiver.state in (State.PAUSING, State.PAUSED)
    _pump_reads(net, delivered)  # 消费到封口线 -> 两端 PAUSED
    _save(snapshots, "paused", net.sender, net.receiver)
    _maybe_restart(net, restart_at, "paused", restart_side=restart_side)
    assert net.sender.state == State.PAUSED
    assert net.receiver.state == State.PAUSED

    # ---- 小窗口恢复（额度 8，小于正常窗口 40） -----------------------
    net.receiver.resume(window=8)
    net.drain()  # RESUME 在途
    _maybe_restart(net, restart_at, "resume_sent", restart_side=restart_side)
    net.run_until_idle()
    _maybe_restart(net, restart_at, "after_resume", restart_side=restart_side)

    # ---- 恢复后新正文：小窗口下先被额度卡住，读一批后再放行 ----------
    net.sender.offer(P2)
    net.run_until_idle()
    sent_before_reads = net.sender.sent
    _pump_reads(net, delivered)
    net.run_until_idle()

    # ---- 第二批暂停握手 ---------------------------------------------
    net.receiver.pause_request()
    net.run_until_idle()
    _save(snapshots, "pausing2", net.sender, net.receiver)
    _maybe_restart(net, restart_at, "pausing2", restart_side=restart_side)
    _pump_reads(net, delivered)
    _save(snapshots, "paused2", net.sender, net.receiver)
    _maybe_restart(net, restart_at, "paused2", restart_side=restart_side)
    assert net.receiver.state == State.PAUSED

    # ---- 第二次恢复 + 最后一批正文 -----------------------------------
    net.receiver.resume(window=64)
    net.drain()
    _maybe_restart(net, restart_at, "resume2_sent", restart_side=restart_side)
    net.run_until_idle()
    net.sender.offer(P4)
    _pump_reads(net, delivered)
    net.run_until_idle()
    _maybe_restart(net, restart_at, "end", restart_side=restart_side)

    return (
        canonical_state(net.sender, net.receiver, delivered),
        net,
        snapshots,
        sent_before_reads,
    )


def expected_payload():
    # P1 与 P3 在旧代封口中按 offer 顺序交付，P2 恢复后交付，P4 最后
    return P1 + P3 + P2 + P4
