"""Local synthetic networks used by the test suite and README examples.

All data is invented.  The fixtures are designed with hand-checkable expected
times so the tests can assert exact numbers, not merely "runs without error".
"""

from __future__ import annotations

from .model import NetworkBuilder, RouteNetwork


def build_loop_transfer_network() -> RouteNetwork:
    """The required same-public-stop internal-loop transfer case.

    Topology (times in minutes)::

        P_GATE(北门, public) --L_LOOP--> I_DEPOT1(一号库区, internal)
             ^                            |
             |                            v
             +---- L_LOOP -------- I_DEPOT2(二号库区, internal)
                                          (3 + 4 + 5 = 12 minute loop)

        P_GATE --L_MAIN--> P_CENTRAL(中心广场, public)   7
        P_CENTRAL --L_MAIN--> P_GATE                      8

    Transfer table: L_LOOP -> L_MAIN = 2, L_MAIN -> L_LOOP = 3.
    Tickets: FULL may ride everything; LOOP_ONLY may ride only the loop line.

    The contraction must retain the ``P_GATE -> P_GATE`` loop connection
    (12 minutes, first=last=L_LOOP) instead of dropping the self-edge.
    """
    b = NetworkBuilder()
    b.add_stop("P_GATE", "北门", public=True)
    b.add_stop("P_CENTRAL", "中心广场", public=True)
    b.add_internal_stop("I_DEPOT1", "一号库区")
    b.add_internal_stop("I_DEPOT2", "二号库区")
    b.add_line("L_LOOP", "库区环线")
    b.add_line("L_MAIN", "北门主线")
    b.set_ticket_classes(["FULL", "LOOP_ONLY"])
    b.add_segment("E_LOOP_1", "L_LOOP", "P_GATE", "I_DEPOT1", 3,
                  ["FULL", "LOOP_ONLY"])
    b.add_segment("E_LOOP_2", "L_LOOP", "I_DEPOT1", "I_DEPOT2", 4,
                  ["FULL", "LOOP_ONLY"])
    b.add_segment("E_LOOP_3", "L_LOOP", "I_DEPOT2", "P_GATE", 5,
                  ["FULL", "LOOP_ONLY"])
    b.add_segment("E_MAIN_FWD", "L_MAIN", "P_GATE", "P_CENTRAL", 7, ["FULL"])
    b.add_segment("E_MAIN_BACK", "L_MAIN", "P_CENTRAL", "P_GATE", 8, ["FULL"])
    b.set_permission("P_GATE", "L_LOOP", board=True, alight=True)
    b.set_permission("P_GATE", "L_MAIN", board=True, alight=True)
    b.set_permission("P_CENTRAL", "L_MAIN", board=True, alight=True)
    b.set_transfer("L_LOOP", "L_MAIN", 2)
    b.set_transfer("L_MAIN", "L_LOOP", 3)
    return b.build()


def build_internal_transfer_network() -> RouteNetwork:
    """Two lines switch at an internal transfer yard; must fold into one connection.

    ``P_A(东门) --L1--> I_Y(甲库,2) --> I_X(内部换乘场,5)``
    ``I_X --L2--> P_B(西门)`` (4); internal transfer L1->L2 costs 6.

    Expected folded connection P_A -> P_B: 2 + 5 + 6 + 4 = 17,
    first_line=L1, last_line=L2, with the internal transfer in its trace.
    """
    b = NetworkBuilder()
    b.add_stop("P_A", "东门", public=True)
    b.add_stop("P_B", "西门", public=True)
    b.add_internal_stop("I_Y", "甲号库区")
    b.add_internal_stop("I_X", "内部换乘场")
    b.add_line("L1", "东库接驳线")
    b.add_line("L2", "西库接驳线")
    b.set_ticket_classes(["STD"])
    b.add_segment("E_A1", "L1", "P_A", "I_Y", 2, ["STD"])
    b.add_segment("E_A2", "L1", "I_Y", "I_X", 5, ["STD"])
    b.add_segment("E_B1", "L2", "I_X", "P_B", 4, ["STD"])
    b.set_transfer("L1", "L2", 6)
    return b.build()


def build_permission_network() -> RouteNetwork:
    """Boarding/alighting permissions change which fragments are legal.

    L1 runs P1(站前) -> I1(内库,3) -> P2(站中,4) -> P3(站后,2).
    At P2, L1 may neither board nor alight for a fresh exchange, but a
    passenger already aboard may stay through (the P2->P3 segment is used).
    L2 is a P2->P3 slow line that is boarding-forbidden at P2.
    L3 is a P2->P3 fast line with full permissions (2 minutes).
    """
    b = NetworkBuilder()
    b.add_stop("P1", "站前广场", public=True)
    b.add_stop("P2", "站中公园", public=True)
    b.add_stop("P3", "站后码头", public=True)
    b.add_internal_stop("I1", "保密内库")
    b.add_line("L1", "穿越库线")
    b.add_line("L2", "慢线")
    b.add_line("L3", "快线")
    b.set_ticket_classes(["STD"])
    b.add_segment("E_P1_I1", "L1", "P1", "I1", 3, ["STD"])
    b.add_segment("E_I1_P2", "L1", "I1", "P2", 4, ["STD"])
    b.add_segment("E_P2_P3_L1", "L1", "P2", "P3", 2, ["STD"])
    b.add_segment("E_L2", "L2", "P2", "P3", 5, ["STD"])
    b.add_segment("E_L3", "L3", "P2", "P3", 2, ["STD"])
    # L1 at P2: cannot alight or board an exchange; through-riding still works.
    b.set_permission("P2", "L1", board=False, alight=False)
    # L2 at P2: boarding forbidden (alighting at P3 is fine by default).
    b.set_permission("P2", "L2", board=False, alight=True)
    return b.build()


def build_ticket_network() -> RouteNetwork:
    """Ticket-class edge filtering plus a public transfer that wins for VIP.

    L1: PA -> IX(internal,2) -> PB (3)            (both classes)
    L2: PB -> PC (1)                             (VIP only)
    L3: PA -> PC direct (20)                    (both classes)
    Transfer L1 -> L2 at PB costs 1.

    STD: PA->PB = 5; PA->PC = 20 (L3; L2 blocked); PB->PC unreachable.
    VIP: PA->PC = min(20, 5 + 1 + 1) = 7 via L1 folded connection,
         public transfer at PB and the VIP-only L2 connection.
    """
    b = NetworkBuilder()
    b.add_stop("PA", "甲站", public=True)
    b.add_stop("PB", "乙站", public=True)
    b.add_stop("PC", "丙站", public=True)
    b.add_internal_stop("IX", "票控库区")
    b.add_line("L1", "库区间线")
    b.add_line("L2", "贵宾专线")
    b.add_line("L3", "直达大巴")
    b.set_ticket_classes(["STD", "VIP"])
    b.add_segment("E_T1", "L1", "PA", "IX", 2, ["STD", "VIP"])
    b.add_segment("E_T2", "L1", "IX", "PB", 3, ["STD", "VIP"])
    b.add_segment("E_T3", "L2", "PB", "PC", 1, ["VIP"])
    b.add_segment("E_T4", "L3", "PA", "PC", 20, ["STD", "VIP"])
    b.set_transfer("L1", "L2", 1)
    return b.build()


def build_campus_network() -> RouteNetwork:
    """Rich end-to-end fixture mixing every feature.

    Public stops: 东门(P_GATE), 商业中心(P_MALL), 图书馆(P_LIB), 体育馆(P_STAD).
    Internal stops: 一号库区(I_DEPOT_A), 二号库区(I_DEPOT_B), 内部换乘场(I_YARD).
    Lines L1..L4 with ticket subsets, an internal transfer (L1<->L2 at I_YARD),
    a public transfer at P_MALL (L1->L3), permission restrictions and an
    opaque-edge-id privacy challenge (segment ids literally contain internal
    tokens such as ``SEG_I_DEPOT_A``).
    """
    b = NetworkBuilder()
    # Public stops with publishable Chinese names.
    b.add_stop("P_GATE", "东门", public=True)
    b.add_stop("P_MALL", "商业中心", public=True)
    b.add_stop("P_LIB", "图书馆", public=True)
    b.add_stop("P_STAD", "体育馆", public=True)
    # Confidential internal stops — names/ids are secret.
    b.add_internal_stop("I_DEPOT_A", "一号库区")
    b.add_internal_stop("I_DEPOT_B", "二号库区")
    b.add_internal_stop("I_YARD", "内部换乘场")

    b.add_line("L1", "1号环线")
    b.add_line("L2", "2号库区接驳")
    b.add_line("L3", "体育馆快线")
    b.add_line("L4", "东门直达车")
    b.set_ticket_classes(["STD", "VIP"])

    # L1: P_GATE -> I_DEPOT_A(4) -> I_YARD(6) -> P_MALL(5)
    b.add_segment("SEG_L1_GATE_A", "L1", "P_GATE", "I_DEPOT_A", 4,
                  ["STD", "VIP"])
    b.add_segment("SEG_L1_A_YARD", "L1", "I_DEPOT_A", "I_YARD", 6,
                  ["STD", "VIP"])
    b.add_segment("SEG_L1_YARD_MALL", "L1", "I_YARD", "P_MALL", 5,
                  ["STD", "VIP"])
    # L2: P_MALL -> I_DEPOT_B(3) -> I_YARD(7) -> P_LIB(4)
    b.add_segment("SEG_L2_MALL_B", "L2", "P_MALL", "I_DEPOT_B", 3,
                  ["STD", "VIP"])
    b.add_segment("SEG_L2_B_YARD", "L2", "I_DEPOT_B", "I_YARD", 7,
                  ["STD", "VIP"])
    b.add_segment("SEG_L2_YARD_LIB", "L2", "I_YARD", "P_LIB", 4,
                  ["STD", "VIP"])
    # L3: P_MALL -> P_STAD direct, VIP only, fast.
    b.add_segment("SEG_L3_MALL_STAD", "L3", "P_MALL", "P_STAD", 2, ["VIP"])
    # L4: P_GATE -> P_STAD direct, all classes.
    b.add_segment("SEG_L4_GATE_STAD", "L4", "P_GATE", "P_STAD", 10,
                  ["STD", "VIP"])
    # Reverse-ish coverage so "from any public stop" is non-trivial.
    b.add_segment("SEG_L4_STAD_GATE", "L4", "P_STAD", "P_GATE", 11,
                  ["STD", "VIP"])
    b.add_segment("SEG_L2_LIB_YARD", "L2", "P_LIB", "I_YARD", 4,
                  ["STD", "VIP"])
    b.add_segment("SEG_L2_YARD_MALL_R", "L2", "I_YARD", "P_MALL", 9,
                  ["STD", "VIP"])

    # Internal transfer at the confidential yard.
    b.set_transfer("L1", "L2", 4)
    b.set_transfer("L2", "L1", 4)
    # Public transfer at the mall.
    b.set_transfer("L1", "L3", 3)
    b.set_transfer("L3", "L1", 3)
    b.set_transfer("L4", "L1", 2)
    b.set_transfer("L1", "L4", 2)

    # Permission restrictions.
    b.set_permission("P_LIB", "L2", board=False, alight=True)  # L2 only alights at library
    b.set_permission("P_MALL", "L3", board=True, alight=True)
    return b.build()


def campus_network_dict() -> dict:
    """JSON-compatible dict form of :func:`build_campus_network` (loader test)."""
    return {
        "ticket_classes": ["STD", "VIP"],
        "stops": [
            {"id": "PG", "name": "南门", "public": True},
            {"id": "PM", "name": "市集", "public": True},
            {"id": "IX", "name": "秘密车库", "public": False},
        ],
        "lines": [
            {"id": "A", "name": "甲线"},
            {"id": "B", "name": "乙线"},
        ],
        "segments": [
            {"id": "s1", "line": "A", "from": "PG", "to": "IX", "minutes": 3,
             "ticket_classes": ["STD"]},
            {"id": "s2", "line": "A", "from": "IX", "to": "PM", "minutes": 4,
             "ticket_classes": ["STD"]},
            {"id": "s3", "line": "B", "from": "PM", "to": "PG", "minutes": 6,
             "ticket_classes": ["STD", "VIP"]},
        ],
        "permissions": [
            {"line": "A", "stop": "PM", "board": True, "alight": True},
        ],
        "transfer_times": {"A->B": 5, "B->A": 2},
    }
