"""离线演示：合成小稿上的可行与不可行两种结果。运行：python3 demo.py"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from pseudonym_allocator import allocate  # noqa: E402


def main() -> None:
    sol = allocate(
        [["A", "B"], ["A", "B"], ["A", "B"]],
        forbidden_pairs=[((0, "A"), (2, "A"))],
        change_cost=[5, 2],
    )
    print("== 可行实例 ==")
    print("feasible:", sol.feasible, "| total_cost:", sol.total_cost)
    print("names:", sol.names_by_paragraph)
    for change in sol.changes:
        print("change:", change)

    bad = allocate(
        [["A"], ["B"], ["A"]],
        forbidden_pairs=[((0, "A"), (2, "A"))],
        known_links=[
            ((0, "A"), (1, "B")),
            ((1, "B"), (2, "A")),
        ],
    )
    print("\n== 不可行实例 ==")
    print("feasible:", bad.feasible)
    print("conflict chain:", bad.conflict.chain)
    print("paragraphs:", bad.conflict.paragraphs)


if __name__ == "__main__":
    main()
