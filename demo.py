"""端到端演示：题面点名的正常、唯一归因、反向路径、封装抵消场景。"""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from mtu_attribution import (  # noqa: E402
    AttributionInput,
    Edge,
    Observation,
    Path,
    ProbeRecord,
    analyze,
    effective_wire_sizes,
)


def show(title, result):
    print("=" * 64)
    print(title)
    print("-" * 64)
    print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))


# 1) 正常：送达给下界、超时未知、拒绝析取
edges = [Edge("a", 1000, 2000), Edge("b", 1000, 2000), Edge("c", 1000, 2000)]
path = Path("p", ["a", "b", "c"], [20, 20, -40])
print("逐段有效尺寸(原始1500):", effective_wire_sizes(path, 1500))
r1 = analyze(
    AttributionInput(
        edges,
        [path],
        [
            ProbeRecord("d1", Observation.DELIVERED, 1500, ["p"]),
            ProbeRecord("t1", Observation.TIMEOUT, 9000, ["p"]),
            ProbeRecord("x1", Observation.REJECTED, 1600, ["p"]),
        ],
    )
)
show("场景1 送达+超时+拒绝（共享一份链路参数）", r1)

# 2) 唯一归因：b 候选下界被钉死，故障唯一落在 a
edges2 = [Edge("a", 1000, 2000), Edge("b", 1828, 2000)]
p_low = Path("q-low", ["a"], [0])
p_full = Path("q-full", ["a", "b"], [0, 20])
r2 = analyze(
    AttributionInput(
        edges2,
        [p_low, p_full],
        [
            ProbeRecord("d1", Observation.DELIVERED, 1800, ["q-low"]),
            ProbeRecord("d2", Observation.DELIVERED, 1805, ["q-full"]),
            ProbeRecord("x1", Observation.REJECTED, 1808, ["q-full"]),
        ],
    )
)
show("场景2 唯一故障段归因", r2)

# 3) 反向路径不同导致矛盾
edges3 = [Edge("a", 1000, 2000), Edge("b", 1000, 2000)]
fwd = Path("forward", ["a", "b"], [0, 0])
rev = Path("reverse", ["b", "a"], [0, 0])
r3 = analyze(
    AttributionInput(
        edges3,
        [fwd, rev],
        [
            ProbeRecord("fwd", Observation.DELIVERED, 1800, ["forward"]),
            ProbeRecord("rev", Observation.REJECTED, 1700, ["reverse"]),
        ],
    )
)
show("场景3 反向路径不同 -> 可复算矛盾", r3)

# 4) 两处封装互相抵消，只看净开销会误判
edges4 = [Edge("a", 1000, 1550), Edge("b", 1000, 2000)]
tunnel = Path("tunnel", ["a", "b"], [100, -100])
r4 = analyze(
    AttributionInput(
        edges4, [tunnel], [ProbeRecord("d1", Observation.DELIVERED, 1500, ["tunnel"])]
    )
)
show("场景4 封装抵消（净0）但封装段 a 触发矛盾", r4)
