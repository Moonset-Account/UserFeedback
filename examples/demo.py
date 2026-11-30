"""题面轨迹的可运行演示（仅使用本地合成数据，无网络、无第三方依赖）。

运行：python3 examples/demo.py
"""

import os
import sys

# 允许直接以脚本方式运行：把工作区根目录加入模块搜索路径。
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from forwarding_sim import (
    DrainReceipt,
    ForwardingScheduler,
    LinkSpec,
    Packet,
    POLICY_WAIT,
    SelectorContext,
    flow_trajectory,
    validate_schedule,
)


def main() -> None:
    links = [
        LinkSpec("A-slow", capacity_per_tick=2, min_delay=8, max_delay=12),
        LinkSpec("B-fast", capacity_per_tick=2, min_delay=1, max_delay=2),
    ]

    def selector(ctx: SelectorContext) -> str:
        # 首包走慢链路 A；空闲后换链评估挑快链路 B。
        return "A-slow" if ctx.current_link is None else "B-fast"

    packets = [
        Packet("f", 0, 0),   # 上一段：慢链路 A，仍在途中
        Packet("f", 1, 5),   # 下一段：本可走空闲快链路 B
        Packet("f", 2, 17),  # 足够空闲后安全换到 B
    ]

    print("== stay 策略：不安全就维持老路 ==")
    stay = ForwardingScheduler(links, idle_threshold=3, selector=selector)
    stay_result = stay.simulate(packets)
    for w in flow_trajectory(stay_result.scheduled, links, "f"):
        print(
            f"seq={w.seq} send={w.send_tick} link={w.link_id} "
            f"depart={w.departure_tick} 接收区间=[{w.earliest_arrival},"
            f"{w.latest_arrival}]"
        )
    print("独立复核违例:", validate_schedule(stay_result.scheduled, links))

    print()
    print("== wait 策略：收到 A 的排空回执后再走 B ==")
    waiter = ForwardingScheduler(
        links, idle_threshold=3, switch_policy=POLICY_WAIT, selector=selector
    )
    receipts = [DrainReceipt("f", "A-slow", watermark_seq=0, drain_tick=8)]
    wait_result = waiter.simulate(packets[:2], receipts)
    for w in flow_trajectory(wait_result.scheduled, links, "f"):
        print(
            f"seq={w.seq} send={w.send_tick} link={w.link_id} "
            f"depart={w.departure_tick} 接收区间=[{w.earliest_arrival},"
            f"{w.latest_arrival}]"
        )
    print(
        "独立复核违例:",
        validate_schedule(wait_result.scheduled, links, receipts),
    )


if __name__ == "__main__":
    main()
