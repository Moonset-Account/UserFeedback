"""测试共享的合成数据构建器 (仅 tests 目录内使用)。"""

from prepmats.engine import Receipt, Workbench
from prepmats.graph import Graph, Join, Mul, PrivateSelect, PublicBranch
from prepmats.store import BatchCommitment, MaterialRange, PartyStore

PARTIES = ["P1", "P2"]


def make_stores(ranges=None, parties=None):
    """两方各持有 1..20 的材料, 拆成两个批次承诺。"""
    parties = parties or PARTIES
    if ranges is None:
        ranges = [
            MaterialRange(1, 12, "B1"),
            MaterialRange(13, 20, "B2"),
        ]
    commitments = [
        BatchCommitment("B1", 1, 12, "commit-B1"),
        BatchCommitment("B2", 13, 20, "commit-B2"),
    ]
    return [PartyStore(p, ranges, commitments) for p in parties]


def make_workbench(graph, ranges=None, parties=None):
    stores = make_stores(ranges, parties)
    return Workbench(graph, stores), stores


def simple_graph():
    """线性图: m1 -> m2 -> m3。"""
    m1 = Mul("m1")
    m2 = Mul("m2", preds=[m1])
    m3 = Mul("m3", preds=[m2])
    return Graph(roots=[m3])


def shared_ref_graph():
    """m1 的结果被 m2、m3 同时引用 (多引用去重场景)。"""
    m1 = Mul("m1")
    m2 = Mul("m2", preds=[m1])
    m3 = Mul("m3", preds=[m1])
    join = Join("j", preds=[m2, m3])
    return Graph(roots=[join])


def public_branch_graph(selected="left"):
    """公开分支: 未选中一侧的乘法整体剪枝。"""
    a = Mul("a")
    left_mul = Mul("pub-left", preds=[a])
    right_mul = Mul("pub-right", preds=[a])
    br = PublicBranch("br", left_mul, right_mul, selected)
    join = Join("join", preds=[br])
    tail = Mul("tail", preds=[join])
    return Graph(roots=[tail])


def private_select_graph():
    """私密选择: 两侧都要占材, 交汇后再做一次乘法。"""
    a = Mul("a")
    left_mul = Mul("sel-left", preds=[a])
    right_mul = Mul("sel-right", preds=[a])
    sel = PrivateSelect("sel", left_mul, right_mul)
    join = Join("join", preds=[sel])
    tail = Mul("tail", preds=[join])
    return Graph(roots=[tail])


def branch_join_graph():
    """用于两方重启轨迹: 分支 + 交汇的完整大图。

    结构::

        m0
        |-- PublicBranch(选中 left): m1 | m1x (剪枝)
        |-- PrivateSelect: m2 (左), m3 (右)
        join
        m4
    """
    m0 = Mul("m0")
    m1 = Mul("m1", preds=[m0])
    m1x = Mul("m1x", preds=[m0])
    br = PublicBranch("br", m1, m1x, "left", preds=[m0])
    m2 = Mul("m2", preds=[br])
    m3 = Mul("m3", preds=[br])
    sel = PrivateSelect("sel", m2, m3)
    join = Join("join", preds=[sel])
    m4 = Mul("m4", preds=[join])
    return Graph(roots=[m4])


def receipt_for(party, instance_id, material_id, payload, round_no):
    from prepmats.engine import payload_hash

    return Receipt(
        party=party,
        instance_id=instance_id,
        material_id=material_id,
        payload_hash=payload_hash(payload),
        round_no=round_no,
    )


def drive_to_consumed(bench: Workbench, instance_id: str, payload=b"msg"):
    """便捷流程: 预留 -> 两方发送 -> 两方回执到齐 -> 耗用。"""
    mid = bench.reserve(instance_id)
    round_no = bench._rounds[instance_id]
    for party in bench.parties:
        bench.send(party, instance_id, payload)
    for party in bench.parties:
        bench.deliver_receipt(receipt_for(party, instance_id, mid, payload, round_no))
    return mid
