"""端到端合成数据演示（不依赖测试框架，直接打印保全过程）。

运行：python3 -I demo/demo_custody.py
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from custody_state import CustodyLedger  # noqa: E402


def brief(snap):
    return {
        nid: (
            {
                "sealed": n["sealed"],
                "seal": n["current_seal"],
                "usage": n["usage_by_subject"],
            }
            if n["kind"] == "bag"
            else {"in_place": n["in_place"]}
        )
        for nid, n in snap["nodes"].items()
    }


def main():
    ledger = CustodyLedger.from_spec({
        "lineage": [
            {"node_id": "outer", "parent_id": None, "kind": "bag"},
            {"node_id": "inner", "parent_id": "outer", "kind": "bag"},
            {"node_id": "slide", "parent_id": "inner", "kind": "witness_slide"},
        ],
        "persons": ["alice", "bob", "w1", "w2"],
        "grants": [
            {"grant_id": "g-out", "subject": "alice", "node_id": "outer", "limit": 2},
            {"grant_id": "g-in", "subject": "alice", "node_id": "inner", "limit": 1},
            {"grant_id": "g-bob", "subject": "bob", "node_id": "inner", "limit": 1},
        ],
    })

    print("== 初始状态 ==")
    print(json.dumps(brief(ledger.snapshot()), ensure_ascii=False, indent=2))

    # 第一次部分拆封：只开外袋。
    ledger.open_layer("outer", "alice", ["w1"])
    ledger.replace_seal("outer", "rcpt-1", "seal-O2")
    print("\n== 第一次部分拆封后（外袋开后即封） ==")
    print(json.dumps(brief(ledger.snapshot()), ensure_ascii=False, indent=2))
    print("外袋许可解释:", json.dumps(
        ledger.explain_grant("g-out") | {"consumptions": "...省略..."},
        ensure_ascii=False,
    ))
    print("内袋许可解释:", json.dumps(
        ledger.explain_grant("g-in") | {"consumptions": "...省略..."},
        ensure_ascii=False,
    ))

    # 第二次部分拆封：外袋+内袋，取出见证片再归袋。
    ledger.open_layer("outer", "alice", ["w2"])
    ledger.open_layer("inner", "alice", ["w2"])
    removed = ledger.remove_witness_slide("slide", "alice", ["w2"])
    print("\n== 见证片取出，途经袋层 ==", removed["traversed_layers"])

    returned = ledger.return_witness_slide(
        "slide", "alice", ["w1", "w2"],
        new_seals={"inner": "seal-I2", "outer": "seal-O3"},
        receipt_ids={"inner": "rcpt-I2", "outer": "rcpt-O3"},
    )
    print("== 归袋逐层加封 ==", [l["node_id"] for l in returned["re_sealed"]])

    print("\n== 最终状态 ==")
    print(json.dumps(brief(ledger.snapshot()), ensure_ascii=False, indent=2))
    print("外袋许可:", json.dumps(ledger.explain_grant("g-out"), ensure_ascii=False))
    print("内袋许可:", json.dumps(ledger.explain_grant("g-in"), ensure_ascii=False))

    # 撤销 + 迟到重复回执。
    ledger.revoke_grant("g-bob")
    dup = ledger.replace_seal("inner", "rcpt-I2", "seal-I2")
    print("\n== 迟到重复回执 ==", dup)
    print("bob 许可状态:", ledger.snapshot()["grants"]["g-bob"])

    # 审计记录条数与每次前后快照存在性自检。
    history = ledger.history()
    assert all("before" in h and "after" in h for h in history)
    print(f"\n审计记录共 {len(history)} 条，每条均含 before/after 快照")


if __name__ == "__main__":
    main()
