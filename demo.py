"""端到端演示：虚构设备与事件卡的核定流程。

运行：python3 demo.py
"""

from forensics import (
    Case,
    SourceGroup,
    at_least_k_before,
    exactly_one,
    order_pair,
)


def main() -> None:
    # 八个可选事件（题面上限）。
    events = ("上电", "登录", "拷卡", "外发", "告警", "清日志", "重启", "断电")

    # 硬性设备先后记录：设备自身日志保证的顺序，恒为真。
    hard_edges = [
        ("上电", "登录"),
        ("登录", "拷卡"),
        ("告警", "清日志"),
    ]

    # 来源按共同记录介质归组。
    groups = [
        SourceGroup(
            "网关流量",
            [
                exactly_one(["外发", "拷卡"]),
                order_pair("登录", "外发"),
            ],
        ),
        SourceGroup(
            "终端代理",
            [at_least_k_before(1, "清日志", ["告警", "拷卡"])],
        ),
        SourceGroup(
            "机房门禁",
            [order_pair("重启", "断电")],
        ),
    ]

    case = Case(events=events, hard_edges=hard_edges, groups=groups)
    result = case.analyze()
    print(result.format_report())
    print()

    # 新增一条可信时序后重算（原案例不变）。
    updated = case.with_trusted_order("拷卡", "外发")
    print("新增可信时序 [拷卡 -> 外发] 后：")
    print(updated.analyze().format_report())


if __name__ == "__main__":
    main()
