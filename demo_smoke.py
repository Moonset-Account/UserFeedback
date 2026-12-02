"""手动冒烟演示：撤回使先前因环跳过的移动复活。"""

from replicated_tree import Move, Replica, Withdrawal


def main() -> None:
    initial = {"r": None, "a": "r", "b": "r"}
    replica = Replica(initial)
    replica.deliver(Move("m1", "a", "b", sort_key=1))
    replica.deliver(Move("m2", "b", "a", sort_key=2))

    first = replica.snapshot()
    print("撤回前:")
    for op in first.replay_order:
        outcome = first.outcomes[op]
        print(" ", op, outcome.status, "|", outcome.reason)
    print(" parents:", first.parents)

    replica.deliver(Withdrawal("m1"))
    second = replica.snapshot()
    print("撤回 m1 后:")
    for op, outcome in second.outcomes.items():
        print(" ", op, outcome.status, "|", outcome.reason)
    print(" replay:", second.replay_order)
    print(" parents:", second.parents)


if __name__ == "__main__":
    main()
