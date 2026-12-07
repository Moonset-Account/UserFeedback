"""端到端演示（合成数据，离线运行）：声称工况 vs 实际工况的验收。"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from fractions import Fraction

from acceptor import FSM, Transition, accept_protocol, format_word


def main() -> None:
    claimed = FSM(
        "s0",
        (
            Transition("s0", "a", Fraction(1, 2), 1),
            Transition("s0", "b", Fraction(1, 2), 1, 100),
        ),
    )
    actual = FSM(
        "s0",
        (
            Transition("s0", "a", Fraction(1, 4), 1),
            Transition("s0", "b", Fraction(3, 4), 1, 100),
        ),
    )
    result = accept_protocol(claimed, actual, window=1)
    print("equivalent:", result.equivalent)
    print("agreement :", result.agreement_probability)
    for diff in result.shortest_distinguishing_prefixes:
        print(
            "prefix:",
            format_word(diff.prefix),
            "| claimed:",
            diff.probability_left,
            "| actual:",
            diff.probability_right,
        )


if __name__ == "__main__":
    main()
