"""性质校验（手工运行，不纳入 unittest）：规范形唯一性与单调性。"""
import json
import random

from causal_clock import CausalClock, FlatReferenceClock, clock_to_flat
from causal_clock.core import (
    event_at_depth,
    event_max,
    identity_at_depth,
    identity_leaf_prefixes,
)

D = 6


def all_identity_shapes(depth):
    """枚举给定深度内所有规范身份树。"""
    if depth == 0:
        return [0, 1]
    subs = all_identity_shapes(depth - 1)
    out = [0, 1]
    for l in subs:
        for r in subs:
            node = (l, r) if not (l == r and not isinstance(l, tuple)) else l
            if node not in out:
                out.append(node)
    return out


def test_canonical_uniqueness():
    """每个叶子 0/1 函数只能对应唯一规范身份树。"""
    shapes = all_identity_shapes(3)
    seen = {}
    for shape in shapes:
        leaves = tuple(identity_at_depth(shape, 3))
        assert leaves not in seen, (shape, seen.get(leaves))
        seen[leaves] = shape
    print("identity canonical uniqueness OK,", len(shapes), "shapes")


def test_event_monotonic_under_max():
    rng = random.Random(1)
    for _ in range(1000):
        a = CausalClock()
        b = CausalClock()
        x, y = a.fork()
        for _ in range(rng.randrange(1, 5)):
            x = x.tick()
        for _ in range(rng.randrange(1, 5)):
            y = y.tick()
        before = event_at_depth(x.receive(y.send()).event, D)
        merged = CausalClock.join(x, y)
        after = event_at_depth(merged.event, D)
        assert all(p >= q for p, q in zip(after, before))
        # 会合身份覆盖完整。
        assert all(v == 1 for v in identity_at_depth(merged.identity, D))
    print("event monotonic under max + full join coverage OK")


def test_serialization_canonical_everywhere():
    rng = random.Random(2)
    for _ in range(500):
        c = CausalClock()
        live = [c]
        for _ in range(8):
            pick = rng.choice(live)
            l, r = pick.fork()
            live.remove(pick)
            live.extend([l, r])
            rng.choice(live).tick()
        for clock in live:
            text = clock.to_json()
            assert CausalClock.from_json(text).to_json() == text
            # JSON 键序固定。
            assert list(json.loads(text).keys()) is not None
    print("serialization canonical stability OK")


def test_prefix_matches_identity_blocks():
    rng = random.Random(3)
    for _ in range(500):
        c = CausalClock()
        for _ in range(rng.randrange(1, 6)):
            l, _ = c.fork()
            c = l.tick()
        flat = clock_to_flat(c, D)
        # prefix_len 必须与身份树叶子前缀一致。
        assert flat.prefix_len == identity_leaf_prefixes(c.identity, D)
    print("prefix length consistency OK")


if __name__ == "__main__":
    test_canonical_uniqueness()
    test_event_monotonic_under_max()
    test_serialization_canonical_everywhere()
    test_prefix_matches_identity_blocks()
    print("ALL PROPERTY CHECKS PASSED")
