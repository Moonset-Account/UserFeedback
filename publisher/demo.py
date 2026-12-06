"""本地合成演示数据与可读演示。

场景是一个 5×5 可通行楼层，实际起点 ``A=(2,2)``，8 个候选起点，
3 个公开路标。坐标经过手工核验，刻意覆盖：

* 方位向量正好落在预定义整数边界射线上（东/北/东北/西北/西等），
  用于检验“端点归顺时针一侧”；
* 非射线整数向量与射线交错（如 ``(2,1)``、``(1,2)``、``(2,-1)``）；
* 路标宽度不同（45° 与 90°），合并扇区端点规则；
* 三个路标的候选约束掩码相互嵌套/交叉（交错），
  例如 L1 的等值集 ⊂ L3 的等值集，而 L2 与它们交叉。

``build_canonical_problem`` 默认是题面字面策略（静音代价 0）；
传入 ``mute_costs`` 可演示带静音代价的联合优化权衡。
"""

from __future__ import annotations

from .model import Floor, Landmark, Problem
from .solver import publish, verify_solution


def canonical_floor() -> Floor:
    cells = {(x, y) for x in range(5) for y in range(5)}
    return Floor.from_cells(cells)


CANONICAL_ACTUAL = (2, 2)

CANONICAL_CANDIDATES: tuple[tuple[int, int], ...] = (
    (2, 2),  # 0 实际起点
    (3, 2),  # 1
    (1, 2),  # 2
    (2, 3),  # 3
    (2, 1),  # 4
    (3, 3),  # 5
    (1, 1),  # 6
    (3, 4),  # 7
)

#: 手工核验的各路标“实际起点真实扇区”（默认 8 扇区编号 / 90° 合并编号）。
CANONICAL_EXPECTED_ACTUAL_SECTORS = {
    "L1": 0,  # A→(4,2)：(2,0) 正东射线，端点归 S0
    "L2": 6,  # A→(2,4)：(0,2) 正北射线，端点归 S6
    "L3": 3,  # A→(4,4)：(2,2) 东北射线；90° 宽 w=2，base 7 // 2 = 3
}

#: 手工核验的约束掩码（候选下标集合），见模块文档与 tests/test_solver.py。
CANONICAL_EXPECTED_CONSTRAINT_SETS = {
    "L1": {0, 1, 2, 3},
    "L2": {0, 2, 3, 4, 6},
    "L3": {0, 1, 2, 3, 4, 5, 6},
}


def build_canonical_problem(
    k: int = 5,
    mute_cost: int | float = 0,
    mute_costs: tuple[float, float, float] | None = None,
) -> Problem:
    """构造规范合成问题。

    :param k: 匿名阈值。
    :param mute_cost: 全局默认静音代价（题面字面模型取 0）。
    :param mute_costs: 若给出，则按 ``(L1, L2, L3)`` 为每个路标单独设置
        静音代价（运营策略旋钮，用于展示非退化的代价权衡）。
    """
    raw_landmarks = [
        ("L1", "东公开厅", (4, 2), 45, 1),
        ("L2", "北公开房", (2, 4), 45, 2),
        ("L3", "东北公开廊", (4, 4), 90, 3),
    ]
    landmarks: list[Landmark] = []
    for idx, (lid, name, pos, width, cost) in enumerate(raw_landmarks):
        mc = mute_costs[idx] if mute_costs is not None else None
        landmarks.append(
            Landmark(
                id=lid,
                name=name,
                position=pos,
                sector_width_deg=width,
                error_cost=cost,
                mute_cost=mc,
            )
        )
    return Problem(
        floor=canonical_floor(),
        actual=CANONICAL_ACTUAL,
        candidates=list(CANONICAL_CANDIDATES),
        k=k,
        landmarks=landmarks,
        default_mute_cost=mute_cost,
    )


def build_demo_problem() -> Problem:
    """演示用的带静音代价策略：k=5，三个路标静音代价均为 10。

    手工最优为 ``(L1 静音, L2 播报 6 扇区, L3 播报 3 扇区)``，
    总代价 15，审核候选集为 5 个候选。
    """
    return build_canonical_problem(k=5, mute_costs=(10, 10, 10))


def _print_section(title: str) -> None:
    print()
    print("=" * 72)
    print(title)
    print("=" * 72)


def run_demo() -> int:
    """运行本地合成演示并打印访客播报与审核员集合；返回进程退出码。"""
    # 策略一：严格按题面字面——静音允许且无静音代价，播报承担误差代价。
    literal = build_canonical_problem(k=5, mute_cost=0)
    sol_literal = publish(literal)
    assert verify_solution(literal, sol_literal)

    _print_section("策略 A：题面字面模型（静音代价 0，播报代价为各路标误差代价）")
    print(f"阈值 k={literal.k}，候选数={literal.candidate_count}")
    print("访客播报：")
    assert sol_literal.broadcast is not None
    print(sol_literal.broadcast.visitor_message())
    print(f"方案模式（L1,L2,L3；0=静音 1=播报）：{sol_literal.plan.pattern}")
    print(f"最低总代价：{sol_literal.cost}")
    print("审核员核对候选集合（不对外）：" + ", ".join(map(str, sol_literal.auditor)))
    print(f"匿名集大小：{sol_literal.anonymity_size}（要求 >= {literal.k}）")
    print("说明：静音不提供几何约束且代价为 0，因此字面模型下全静音是最优解；")
    print("      这正是题面“允许个别路标静音、静音也算可观察结果”的边界情形。")

    # 策略二：引入运营静音代价（例如静音意味着访客失去该方向指引的损失）。
    guided = build_demo_problem()
    sol_guided = publish(guided)
    assert verify_solution(guided, sol_guided)

    _print_section("策略 B：带静音代价的联合优化（每路标静音代价 10，k=5）")
    print(f"阈值 k={guided.k}，候选数={guided.candidate_count}")
    print("访客播报：")
    assert sol_guided.broadcast is not None
    print(sol_guided.broadcast.visitor_message())
    print(f"方案模式（L1,L2,L3；0=静音 1=播报）：{sol_guided.plan.pattern}")
    print("动作代价明细：")
    for a in sol_guided.plan.actions:  # type: ignore[union-attr]
        detail = f"  {a.landmark_id}: {a.choice}"
        if a.sector is not None:
            detail += f" sector={a.sector}"
        detail += f" cost={a.cost}"
        print(detail)
    print(f"最低总代价：{sol_guided.cost}")
    print("审核员核对候选集合（不对外）：" + ", ".join(map(str, sol_guided.auditor)))
    print(f"匿名集大小：{sol_guided.anonymity_size}（要求 >= {guided.k}）")
    print("独立复核（用发布串反推候选集并比对）：通过"
          if verify_solution(guided, sol_guided) else "独立复核：失败")

    _print_section("几何约定速查（实际起点 A=(2,2)）")
    for lid, q in CANONICAL_EXPECTED_ACTUAL_SECTORS.items():
        print(f"  {lid}: 实际方位扇区编号 = {q}")
    print("  边界射线归属：正东 (1,0)→S0、东南 (1,-1)→S1、正北 (0,1)→S6、")
    print("  东北 (1,1)→S7；非射线交错向量 (2,1)→S7、(1,2)→S6。")
    print()
    print("演示完成：所有结果均由本地合成数据离线计算，未访问任何外部系统。")
    return 0
