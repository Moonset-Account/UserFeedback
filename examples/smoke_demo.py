"""端到端冒烟演示：本地合成数据，逐步驱动一轮完整的跨服务循环回收。

运行方式（隔离模式，不读取工作区外任何环境）：
    python3 -I examples/smoke_demo.py

场景覆盖：
1. 两个服务互握回调形成环，试删判定为可回收；
2. 在途消息在确认前保护目标对象；
3. 试删期间业务把环临时接回根，终判版本核对作废该决定；
4. 摘除根后开新轮，环被成功释放；
5. 同批两个封闭环，其中一个在试删期被改动时另一个仍独立回收。
"""

import sys
from pathlib import Path

# 支持在 -I 隔离模式下直接运行：把工作区根目录（本脚本的上一级）
# 显式加入模块搜索路径，不依赖 PYTHONPATH 或当前工作目录。
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cycle_gc import (
    CycleCollector,
    HoldSource,
    ObjectId,
    ReferenceBus,
)


def main() -> None:
    bus = ReferenceBus()
    a = ObjectId("svc-a", "callback")
    b = ObjectId("svc-b", "callback")
    bus.register(a)
    bus.register(b)
    bus.connect(a, b)
    bus.connect(b, a)
    print("[setup] svc-a/callback <-> svc-b/callback 互握回调环")

    # --- 场景 2：在途消息保护 -----------------------------------------
    sender = ObjectId("svc-c", "sender")
    bus.register(sender, root=True)
    bus.send_message("msg-1", sender, b)
    print("[send ] msg-1 在途，svc-c/sender 仍持有 svc-b/callback 句柄")

    collector = CycleCollector(bus)
    round1 = collector.start_round()
    report = round1.analyze([a, b])
    print(
        "[trial] 外部持有计数:",
        {str(k): v for k, v in report.external_holds.items()},
    )
    result1 = round1.finalize()
    assert result1.reclaimed == ()
    assert HoldSource.IN_FLIGHT in result1.retained[b].direct_sources
    print("[final] 在途保护生效，本轮无回收")

    # 确认送达并释放引用后，环恢复为垃圾
    bus.acknowledge("msg-1")
    bus.disconnect(sender, b)
    print("[ack  ] msg-1 确认且引用释放，在途保护消失")

    # --- 场景 3：试删期间临时接回根，决定作废 --------------------------
    round2 = collector.start_round()
    round2.analyze([a, b])
    bus.add_root(a)
    print("[mutate] 试删后 svc-a/callback 被临时接回根")
    result2 = round2.finalize()
    assert result2.reclaimed == ()
    assert len(result2.aborted) == 1
    print(
        "[final] 版本变化服务:",
        sorted(result2.aborted[0].changed_services),
        "-> 过期决定作废，证据:",
        result2.aborted[0].recheck_evidence,
    )

    # --- 场景 4：新轮回收 ---------------------------------------------
    bus.drop_root(a)
    result3 = collector.collect([a, b])
    assert set(result3.reclaimed) == {a, b}
    print(f"[round3] 新轮回收: {[str(o) for o in result3.reclaimed]}")

    # --- 场景 5：同批两个封闭环独立处理 --------------------------------
    c, d = ObjectId("svc-d", "x"), ObjectId("svc-d", "y")
    e, f = ObjectId("svc-e", "x"), ObjectId("svc-e", "y")
    for node in (c, d, e, f):
        bus.register(node)
    bus.connect(c, d)
    bus.connect(d, c)
    bus.connect(e, f)
    bus.connect(f, e)

    round4 = collector.start_round()
    report4 = round4.analyze([c, d, e, f])
    print(f"[trial] 同批切出 {len(report4.garbage_components)} 个独立封闭环")
    bus.add_root(c)  # 试删期只动第一个环
    result4 = round4.finalize()
    assert set(result4.reclaimed) == {e, f}
    assert len(result4.aborted) == 1
    print(
        "[final] 安静的环回收:",
        [str(o) for o in result4.reclaimed],
        "；被改的环作废:",
        sorted(str(o) for o in result4.aborted[0].members),
    )
    print("SMOKE OK")


if __name__ == "__main__":
    main()
