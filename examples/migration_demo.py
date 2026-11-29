"""可运行示例：搬迁两个应用组，并让订阅者用旧游标补齐差量。

运行： python3 examples/migration_demo.py
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config_center import (  # noqa: E402
    AddMask,
    ConfigCenter,
    CreateGroup,
    Ident,
    MaskTarget,
    RenameGroup,
    SetOverride,
    apply_changes,
)


def main() -> None:
    center = ConfigCenter()

    center.commit(
        "bootstrap",
        [CreateGroup("legacy-payments"), CreateGroup("legacy-orders")],
    )
    pay = center.group_id("legacy-payments")
    orders = center.group_id("legacy-orders")

    center.commit(
        "baseline",
        [
            SetOverride(Ident.global_(), "db.host", "global-db"),
            SetOverride(Ident.global_(), "db.port", 5432),
            SetOverride(Ident.namespace("legacy-payments"), "db.host", "pay-db"),
            SetOverride(Ident.service("legacy-payments", "ledger"), "db.port", 6000),
            SetOverride(Ident.service("legacy-orders", "cart"), "cart.size", 10),
        ],
    )

    sub = center.subscribe("legacy-payments", "ledger", "ledger-watcher")
    old_cursor = sub.cursor
    baseline = dict(sub.values)
    print("订阅基线:", {k: str(v) for k, v in baseline.items()})

    # 一次提交里搬迁两个组；同时给旧路径 ledger 加一条屏蔽。
    center.commit(
        "migrate",
        [
            RenameGroup(pay, "legacy-payments", "team-payments"),
            RenameGroup(orders, "legacy-orders", "team-orders"),
            AddMask(MaskTarget.for_service("legacy-payments", "ledger")),
            SetOverride(Ident.namespace("legacy-payments"), "db.port", 6432),
        ],
    )

    print("\n搬迁后直接读取 team-payments/ledger:")
    direct = center.resolve("team-payments", "ledger")
    for key, resolved in direct.items():
        print(f"  {key:10} = {resolved.value!r:12} <- {resolved.provider}")

    result = center.poll("ledger-watcher", cursor=old_cursor)
    print(f"\n用旧游标 {old_cursor} 重连，收到 {len(result.changes)} 条差量:")
    for change in result.changes:
        for key, resolved in change.updates.items():
            shown = "<缺失>" if resolved is None else (
                f"{resolved.value!r} <- {resolved.provider}"
            )
            print(f"  seq={change.seq} {change.commit_id}: {key} -> {shown}")

    replay = apply_changes(baseline, result.changes)
    print("\n差量回放 == 直接读取:", replay == dict(direct))
    port = direct["db.port"]
    print(
        "db.port 数值未变 (6000)，但提供者路径已随组改名变成 team-payments/ledger:",
        port.value == 6000 and port.service == "ledger" and port.namespace == "team-payments",
    )


if __name__ == "__main__":
    main()
