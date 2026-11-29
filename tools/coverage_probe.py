"""一次性探针：统计随机测试实际覆盖到的提交形态（不参与测试发现）。"""

import os
import random
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)
sys.path.insert(0, os.path.join(_ROOT, "tests"))

from test_randomized_invariants import Model, RandomizedInvariantTest  # noqa: E402

from config_center import ConfigCenter, CreateGroup  # noqa: E402


def main() -> None:
    t = RandomizedInvariantTest()
    rng = random.Random(20261130)
    center = ConfigCenter()
    model = Model()
    res = center.commit("bootstrap", [CreateGroup(n) for n in ["n0", "n1", "n2"]])
    model.groups = {gid: st.name for gid, st in res.groups.items()}
    free = ["n3", "n4", "n5"]

    committed = skipped = rename_commits = batch_moves = 0
    for seq in range(1, 151):
        ops = t._build_ops(rng, model, free)
        if not ops:
            continue
        trial = Model.__new__(Model)
        trial.__dict__.update(
            {
                "groups": dict(model.groups),
                "global_": dict(model.global_),
                "ns": {k: dict(v) for k, v in model.ns.items()},
                "svc": {k: dict(v) for k, v in model.svc.items()},
                "masks": set(model.masks),
            }
        )
        try:
            trial.apply(ops)
        except AssertionError:
            skipped += 1
            continue
        center.commit(f"c{seq}", ops)
        model.apply(ops)
        committed += 1
        moves = sum(1 for o in ops if type(o).__name__ == "RenameGroup")
        if moves:
            rename_commits += 1
        if moves > 1:
            batch_moves += 1

    print("committed", committed, "skipped", skipped,
          "rename_commits", rename_commits, "multi_move_commits", batch_moves)
    print("head", center.head, "masks", len(model.masks),
          "ns layers", len(model.ns), "svc layers", len(model.svc))


if __name__ == "__main__":
    main()
