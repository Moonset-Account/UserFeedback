"""临时性能评估：大量首尾相接窗口下的分段耗时（验证后可保留作基准）。"""

import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from address_translation import DeviceTree, Node, Window, translate  # noqa: E402


def bench(n: int) -> None:
    root = Node("root")
    bus = Node(
        "bus",
        parent=root,
        ranges=[
            Window(0x1000 * i, 0x4000_0000 + 0x1000 * i, 0x1000, index=i)
            for i in range(n)
        ],
    )
    tree = DeviceTree({"root": root, "bus": bus}, "root")
    t0 = time.perf_counter()
    segs = translate(tree, "bus", 0, n * 0x1000)
    dt = time.perf_counter() - t0
    assert len(segs) == n, (len(segs), n)
    assert segs[0].start == 0 and segs[-1].end == n * 0x1000
    print(f"n={n:6d} segments={len(segs):6d} elapsed={dt:.3f}s per-window={dt / n * 1e6:.2f}us")


if __name__ == "__main__":
    for n in (1_000, 5_000, 20_000):
        bench(n)
