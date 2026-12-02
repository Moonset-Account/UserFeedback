"""本地合成面板规格：覆盖正常场景、边界与多组交错。

这些规格只用于离线验证，不访问任何真实硬件或网络。
"""

from __future__ import annotations

import random
from itertools import product

from eink_clear import EraseCommand, GroupSpec, PanelProblem


def equivalent_whites_problem() -> PanelProblem:
    """边界：两个外观相同且翻页行为也等价的白状态 -> 空序列即最优（耗时 0）。"""
    group = GroupSpec(
        name="互换白组",
        states=("W1", "W2"),
        colors={"W1": "white", "W2": "white"},
        erase={"idle": {"W1": "W1", "W2": "W2"}},
        page={"p": {"W1": "W2", "W2": "W1"}},
        white_color="white",
    )
    return PanelProblem(
        groups=(group,),
        initial_states=(("W1",), ("W2",)),
        commands=(EraseCommand("idle", 1),),
        page_keys=("p",),
    )


def impossible_identity_problem() -> PanelProblem:
    """无解场景：唯一擦屏指令对所有状态恒等，两个可区分白初态永远无法安全。"""
    group = GroupSpec(
        name="恒等擦屏组",
        states=("A", "B", "K"),
        colors={"A": "white", "B": "white", "K": "black"},
        erase={"noop": {"A": "A", "B": "B", "K": "K"}},
        page={"p": {"A": "A", "B": "K", "K": "K"}},
        white_color="white",
    )
    return PanelProblem(
        groups=(group,),
        initial_states=(("A",), ("B",)),
        commands=(EraseCommand("noop", 2),),
        page_keys=("p",),
    )


def weighted_merge_problem() -> PanelProblem:
    """加权取舍：昂贵一步融合(cost5) vs 两个廉价指令按序组合(cost2, 唯一 uv)。

    翻页表使 A/B/K 三个状态两两颜色等价类不同（A 稳定白、B 翻到黑 K、
    K 稳定黑），所以安全终态必须是单一白色状态；本规格中唯一 cost<=2 的
    安全词是 ``u`` 后 ``v``：

        A --u-> B --v-> A ;  B --u-> K --v-> A
    """
    group = GroupSpec(
        name="加权融合组",
        states=("A", "B", "K"),
        colors={"A": "white", "B": "white", "K": "black"},
        erase={
            "u": {"A": "B", "B": "K", "K": "K"},
            "v": {"A": "K", "B": "A", "K": "A"},
            "deep": {"A": "A", "B": "A", "K": "A"},
        },
        page={"p": {"A": "A", "B": "K", "K": "K"}},
        white_color="white",
    )
    return PanelProblem(
        groups=(group,),
        initial_states=(("A",), ("B",)),
        commands=(
            EraseCommand("u", 1),
            EraseCommand("v", 1),
            EraseCommand("deep", 5),
        ),
        page_keys=("p",),
    )


def interleaved_two_group_problem() -> PanelProblem:
    """两组共享指令、需求顺序相反的交错场景。

    * G1 的候选 {A0,A1} 需要 ``x`` 启动（A1->A2 待收口）再 ``y`` 收口；
    * G2 的候选 {B0,B1} 需要 ``y`` 启动（B1->B2）再 ``x`` 收口。

    单组视角的 ``xy`` / ``yx`` 都只能让一组安全；共享词 ``xyx`` 与
    ``yxy``（耗时各 3）可同时满足两组，短于把两条链拼接成的 ``xyyx``
    之类，是典型的“同一串指令交错满足多组”。
    """
    group_g1 = GroupSpec(
        name="组G1",
        states=("A0", "A1", "A2", "AK"),
        colors={
            "A0": "white",
            "A1": "white",
            "A2": "white",
            "AK": "black",
        },
        erase={
            "x": {"A0": "A0", "A1": "A2", "A2": "A2", "AK": "AK"},
            "y": {"A0": "A0", "A1": "A1", "A2": "A0", "AK": "AK"},
        },
        page={
            "p": {"A0": "A0", "A1": "AK", "A2": "AK", "AK": "AK"},
        },
        white_color="white",
    )
    group_g2 = GroupSpec(
        name="组G2",
        states=("B0", "B1", "B2", "BK"),
        colors={
            "B0": "white",
            "B1": "white",
            "B2": "white",
            "BK": "black",
        },
        erase={
            "x": {"B0": "B0", "B1": "B1", "B2": "B0", "BK": "BK"},
            "y": {"B0": "B0", "B1": "B2", "B2": "B2", "BK": "BK"},
        },
        page={
            "p": {"B0": "B0", "B1": "BK", "B2": "BK", "BK": "BK"},
        },
        white_color="white",
    )
    return PanelProblem(
        groups=(group_g1, group_g2),
        initial_states=(("A0", "B0"), ("A1", "B1")),
        commands=(EraseCommand("x", 1), EraseCommand("y", 1)),
        page_keys=("p",),
    )


def two_press_distinction_problem() -> PanelProblem:
    """诊断边界：两个白初态在一次翻页后仍同色，第二次翻页才露出差异。

    X 轨迹颜色: white -> white(U) -> black(P)；
    Y 轨迹颜色: white -> white(V) -> white(V)。
    最短区分键序列应为 ``("p", "p")``（2 次按键）。
    """
    group = GroupSpec(
        name="两步暴露组",
        states=("X", "Y", "U", "V", "P"),
        colors={
            "X": "white",
            "Y": "white",
            "U": "white",
            "V": "white",
            "P": "black",
        },
        erase={"idle": {state: state for state in ("X", "Y", "U", "V", "P")}},
        page={
            "p": {
                "X": "U",
                "U": "P",
                "P": "P",
                "Y": "V",
                "V": "V",
            }
        },
        white_color="white",
    )
    return PanelProblem(
        groups=(group,),
        initial_states=(("X",), ("Y",)),
        commands=(EraseCommand("idle", 1),),
        page_keys=("p",),
    )


def already_different_problem() -> PanelProblem:
    """诊断边界：交接当下两种初态颜色已不同，最短按键序列为空。"""
    group = GroupSpec(
        name="当下异色组",
        states=("W", "K"),
        colors={"W": "white", "K": "black"},
        erase={"idle": {"W": "W", "K": "K"}},
        page={"p": {"W": "W", "K": "K"}},
        white_color="white",
    )
    return PanelProblem(
        groups=(group,),
        initial_states=(("W",), ("K",)),
        commands=(EraseCommand("idle", 1),),
        page_keys=("p",),
    )


def random_problem(seed: int) -> PanelProblem:
    """生成确定性的随机小规模多组规格（含 cost=4 的全归白 reset 指令）。

    reset 把每组所有状态映到该组的规范白状态，因此必有 cost<=4 的可行解，
    可供“求解器 vs 代价上界内暴力枚举”的最优性对拍。
    """
    rng = random.Random(seed)
    group_count = rng.randint(1, 3)

    command_specs: list[tuple[str, int]] = [("c1", rng.randint(1, 3))]
    if rng.random() < 0.7:
        command_specs.append(("c2", rng.randint(1, 3)))
    command_specs.append(("reset", 4))

    page_keys = ["p"] + (["q"] if rng.random() < 0.5 else [])

    groups: list[GroupSpec] = []
    for group_index in range(group_count):
        state_count = rng.randint(2, 6)
        states = tuple(f"g{group_index}s{i}" for i in range(state_count))
        canonical = states[0]
        colors = {state: rng.choice(("white", "black")) for state in states}
        colors[canonical] = "white"

        def random_table() -> dict[str, str]:
            return {state: rng.choice(states) for state in states}

        erase = {}
        for name, _cost in command_specs:
            if name == "reset":
                erase[name] = {state: canonical for state in states}
            else:
                erase[name] = random_table()
        page = {key: random_table() for key in page_keys}

        groups.append(
            GroupSpec(
                name=f"G{group_index}",
                states=states,
                colors=colors,
                erase=erase,
                page=page,
                white_color="white",
            )
        )

    # 互不相同的整屏初态数量不能超过各组状态笛卡尔积的大小。
    all_combinations = list(product(*(group.states for group in groups)))
    initial_count = rng.randint(1, min(4, len(all_combinations)))
    initial_states = tuple(
        rng.sample(all_combinations, k=initial_count)
    )

    return PanelProblem(
        groups=tuple(groups),
        initial_states=tuple(initial_states),
        commands=tuple(EraseCommand(name, cost) for name, cost in command_specs),
        page_keys=tuple(page_keys),
    )
