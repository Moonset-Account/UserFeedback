"""测试用公共构造辅助。"""

from custody_state import CustodyLedger

# 标准三层谱系：外袋 outer -> 内袋 inner -> 见证片 slide
THREE_LAYER_LINEAGE = [
    {"node_id": "outer", "parent_id": None, "kind": "bag"},
    {"node_id": "inner", "parent_id": "outer", "kind": "bag"},
    {"node_id": "slide", "parent_id": "inner", "kind": "witness_slide"},
]

PERSONS = ["alice", "bob", "witness-a", "witness-b"]


def build_ledger(grants=None, persons=None, lineage=None):
    ledger = CustodyLedger(lineage or THREE_LAYER_LINEAGE, persons or PERSONS)
    for g in grants or []:
        ledger.grant(
            grant_id=g[0], subject=g[1], node_id=g[2], limit=g[3]
        )
    return ledger
