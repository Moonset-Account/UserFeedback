"""Runnable demo: select one shared size table for three synthetic traces."""

from slab_alloc import (
    SizeClass,
    alloc,
    free,
    inspect_free_space,
    optimize_size_table,
)
from slab_alloc.engine import replay_and_verify

PAGE_SIZE = 64  # tiny pages keep the printed geometry hand-checkable

CANDIDATES = [
    SizeClass(8, 1),
    SizeClass(16, 1),
    SizeClass(32, 2),
    SizeClass(64, 2),
]

TRACES = {
    "small": [
        alloc("a", 8), alloc("b", 8), alloc("c", 8),
        free("a"), alloc("d", 8),
        free("b"), free("c"), free("d"),
    ],
    "mixed": [
        alloc("a", 8), alloc("b", 16), alloc("c", 24),
        free("a"), free("b"), free("c"),
    ],
    "aligned": [
        alloc("a", 8, alignment=16),
        alloc("b", 8, alignment=16),
        alloc("c", 8, alignment=16),
        free("b"),
        alloc("d", 8, alignment=16),  # reuses b's aligned slot
        free("a"), free("c"), free("d"),
    ],
}


def main() -> None:
    result = optimize_size_table(TRACES, CANDIDATES, page_size=PAGE_SIZE)
    print(result.format_report())
    for name, trace in TRACES.items():
        replay_and_verify(trace, result.schedules[name], result.classes,
                          PAGE_SIZE)
    print("Every schedule passed the independent replay validator.")

    # Free-space cross-check moment: same total free pages, different fit.
    from slab_alloc import Segment

    scattered = (
        Segment(0, 0, 1, 2, 8, 1),
        Segment(1, 1, 3, 4, 16, 1),
    )
    snap = inspect_free_space(scattered, tail_page=5)
    print("scattered snapshot:", snap)
    print("can a 2-page run fit?", snap.can_fit(2),
          "| can a 1-page run fit?", snap.can_fit(1))


if __name__ == "__main__":
    main()
