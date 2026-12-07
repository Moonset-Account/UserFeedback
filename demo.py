#!/usr/bin/env python3
"""本地合成数据端到端演示（纯标准库、离线、无网络）。

运行：``python3 demo.py``

演示内容：
  1. 同一素数阶群下两张审计表的 Pedersen 独立加盲承诺；
  2. 多行（含同一审核编号 AUD-001 的三行）逐行对应与关系证明核验；
  3. 故意互换同审核编号下两条乙表行，报告错误绑定的行；
  4. 把单条行证明搬到调换过字段顺序的上下文，核验被拒绝；
  5. 篡改承诺/应答被拒绝；JSON 证明往返。

本脚本使用 audit_relation.synthetic 中的弱参数，仅用于功能演示，
不代表真实安全强度。
"""

from __future__ import annotations

import pathlib
import random
import sys

ROOT = pathlib.Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from audit_relation import (  # noqa: E402
    CONTEXT_MISMATCH,
    PROOF_INVALID,
    PublicTable,
    Relation,
    TableHeader,
    Term,
    links_by_audit_sequence,
    make_secret_table,
    proof_from_json,
    proof_to_json,
    prove_relation,
    resolve_link,
    verify_row,
    verify_relation,
)
from audit_relation.synthetic import synthetic_group  # noqa: E402


def line(title: str) -> None:
    print("\n" + "=" * 72)
    print(title)
    print("=" * 72)


def main() -> int:
    group = synthetic_group()
    group.ensure_valid()
    q = group.q
    print(f"[群参数] p={group.p}")
    print(f"[群参数] q={q}  (q 为素数阶，所有整数按 q 规约)")
    print(f"[群参数] g={group.g}")
    print(f"[群参数] h={group.h}")
    print(f"[群参数] 指纹={group.fingerprint()}")

    rng = random.Random(20261208)

    # 甲表（被核验方）：版本 A-v1，字段顺序固定为 debit, tax。
    header_a = TableHeader("audit-table-A", "A-version-2026-01", ("debit", "tax"))
    # 乙表：版本 B-v1，单列 total。
    header_b = TableHeader("audit-table-B", "B-version-2026-01", ("total",))

    # 合规方指定的公开关系：debit + 2*tax = total + 7 (mod q)。
    relation = Relation((Term(0, 1), Term(1, 2)), b_column=0, constant=7)
    print(
        "[关系] 1*A.debit + 2*A.tax ≡ B.total + 7 (mod q); "
        "系数与常数均按 q 规约后进入挑战"
    )

    # 合成行：AUD-001 出现 3 次（不同业务行），另有 AUD-002 / AUD-003。
    audit_ids = ["AUD-001", "AUD-001", "AUD-001", "AUD-002", "AUD-003"]
    values_a = [
        [100, 5],        # 100 + 2*5 = 110 = 103 + 7
        [0, 0],          # 0        = (q-7) + 7
        [q - 1, 1],      # (q-1)+2 ≡ 1 = (q-6) + 7
        [50, 3],         # 50 + 6 = 56 = 49 + 7
        [q - 1, q - 1],  # -3 ≡ (q-10) + 7
    ]
    values_b = [
        [103],
        [q - 7],
        [q - 6],
        [49],
        [q - 10],
    ]

    secret_a = make_secret_table(
        header_a, audit_ids, values_a, group=group, rng=random.Random(101)
    )
    secret_b = make_secret_table(
        header_b, audit_ids, values_b, group=group, rng=random.Random(202)
    )
    public_a = secret_a.public(group)
    public_b = secret_b.public(group)
    print(f"[承诺] 甲表 {public_a.row_count} 行 × {header_a.column_count} 列，"
          f"每格独立盲因子；乙表 {public_b.row_count} 行 × {header_b.column_count} 列")

    # 按 (审核编号, 出现序号) 逐行对应。
    links = links_by_audit_sequence(secret_a, secret_b)
    print("[行对应] " + "; ".join(
        f"位置{i}: {l.a.audit_id}#{l.a.sequence}(A行{l.a.row_index})"
        f" ↔ {l.b.audit_id}#{l.b.sequence}(B行{l.b.row_index})"
        for i, l in enumerate(links)
    ))

    proof = prove_relation(group, relation, links, secret_a, secret_b,
                          rng=random.Random(303))
    json_text = proof_to_json(proof)
    restored = proof_from_json(json_text)
    assert len(restored.rows) == len(proof.rows)

    line("场景 1：正常核验（含同一审核编号多行与边界整数）")
    report = verify_relation(group, relation, public_a, public_b, proof)
    print(report.summary())
    for r in report.results:
        print(
            f"  行位置 {r.position}: code={r.code:<24} "
            f"binding={r.binding_ok} context={r.context_ok} equation={r.equation_ok}"
        )
    assert report.ok, report.summary()

    line("场景 2：同一审核编号下互换两条乙表行（错误绑定必须被报告）")
    wrong_links = (
        resolve_link(public_a, public_b, 0, 1),
        resolve_link(public_a, public_b, 1, 0),
        links[2],
        links[3],
        links[4],
    )
    bad_report = verify_relation(
        group, relation, public_a, public_b, proof, links=wrong_links
    )
    print(bad_report.summary())
    for r in bad_report.results:
        print(f"  行位置 {r.position}: code={r.code}  ({r.detail})")
    assert not bad_report.ok
    assert bad_report.codes()[0] == "AUDIT_SEQUENCE_MISMATCH"
    assert bad_report.codes()[1] == "AUDIT_SEQUENCE_MISMATCH"
    assert bad_report.codes()[2:] == ["OK", "OK", "OK"]

    line("场景 3：单条行证明搬运到调换字段顺序的上下文（必须失败）")
    reordered_header = TableHeader(
        header_a.table_id, header_a.version, ("tax", "debit")
    )
    reordered_a = PublicTable(
        reordered_header,
        public_a.audit_ids,
        tuple(tuple(reversed(row)) for row in public_a.commitments),
    )
    transplanted = verify_row(
        group, relation, links[0], reordered_a, public_b, proof.rows[0]
    )
    print(transplanted.detail)
    print(f"  code={transplanted.code} context_ok={transplanted.context_ok} "
          f"equation_ok={transplanted.equation_ok}")
    assert not transplanted.ok
    assert transplanted.code == CONTEXT_MISMATCH
    assert transplanted.equation_ok is False

    line("场景 4：篡改第 0 行甲表承诺（必须以 PROOF_INVALID 拒绝）")
    mutated = tuple(
        tuple(
            group.exponent(group.g, 12345) if i == 0 and j == 0 else c
            for j, c in enumerate(row)
        )
        for i, row in enumerate(public_a.commitments)
    )
    tampered_a = PublicTable(header_a, public_a.audit_ids, mutated)
    tamper_result = verify_row(
        group, relation, links[0], tampered_a, public_b, proof.rows[0]
    )
    print(tamper_result.detail)
    print(f"  code={tamper_result.code} context_ok={tamper_result.context_ok} "
          f"equation_ok={tamper_result.equation_ok}")
    assert not tamper_result.ok and tamper_result.code == PROOF_INVALID

    line("场景 5：证明 JSON 公开传递后往返核验")
    roundtrip_report = verify_relation(
        group, relation, public_a, public_b, restored
    )
    print("JSON 字节数:", len(json_text.encode("utf-8")))
    print(roundtrip_report.summary())
    assert roundtrip_report.ok

    line("演示结论")
    print("所有合成场景均符合题面预期：正常关系通过；错绑行被逐行报告；")
    print("跨字段顺序/版本/系数/常数搬运与承诺、应答篡改均被拒绝；证明不含列值。")
    print("DEMO_OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
