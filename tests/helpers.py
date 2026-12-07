"""测试共享的本地合成数据构造（仅离线功能测试用）。

数据是人为构造的审计表片段，关系在群阶 q 下严格成立；
其中刻意包含：同一审核编号 AUD-001 的三行、唯一审核编号行、
值 0 / q-1 等边界整数。
"""

from __future__ import annotations

import os
import random
import sys
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from audit_relation import (  # noqa: E402
    Relation,
    TableHeader,
    Term,
    links_by_audit_sequence,
    make_secret_table,
    prove_relation,
)
from audit_relation.synthetic import synthetic_group  # noqa: E402

GROUP = synthetic_group()
GROUP.ensure_valid()
Q = GROUP.q

HA = TableHeader("table-a", "A-version-2026-01", ("debit", "tax"))
HB = TableHeader("table-b", "B-version-2026-01", ("total",))
REL = Relation((Term(0, 1), Term(1, 2)), b_column=0, constant=7)

# 关系：debit + 2*tax ≡ total + 7 (mod q)
AUDIT_IDS = ["AUD-001", "AUD-001", "AUD-001", "AUD-002", "AUD-003"]
VALUES_A = [
    [100, 5],        # 110 -> total 103
    [0, 0],          # 0   -> total -7 mod q
    [Q - 1, 1],      # 1   -> total -6 mod q
    [50, 3],         # 56  -> total 49
    [Q - 1, Q - 1],  # -3  -> total -10 mod q
]
VALUES_B = [
    [103],
    [Q - 7],
    [Q - 6],
    [49],
    [Q - 10],
]


def build_bundle(seed: int = 20261208):
    """构造一套完整的合成甲乙表、逐行链接与已生成证明。"""
    blind_rng_a = random.Random(seed)
    blind_rng_b = random.Random(seed + 1)
    proof_rng = random.Random(seed + 2)

    secret_a = make_secret_table(
        HA, AUDIT_IDS, VALUES_A, group=GROUP, rng=blind_rng_a
    )
    secret_b = make_secret_table(
        HB, AUDIT_IDS, VALUES_B, group=GROUP, rng=blind_rng_b
    )
    public_a = secret_a.public(GROUP)
    public_b = secret_b.public(GROUP)
    links = links_by_audit_sequence(secret_a, secret_b)
    proof = prove_relation(
        GROUP, REL, links, secret_a, secret_b, rng=proof_rng
    )
    return SimpleNamespace(
        group=GROUP,
        q=Q,
        rel=REL,
        ha=HA,
        hb=HB,
        audit_ids=AUDIT_IDS,
        values_a=VALUES_A,
        values_b=VALUES_B,
        secret_a=secret_a,
        secret_b=secret_b,
        table_a=public_a,
        table_b=public_b,
        links=links,
        proof=proof,
    )


def build_two_audit_bundle(seed: int = 11):
    """两行、两个不同审核编号的最小场景（用于错绑测试）。"""
    ha = TableHeader("table-a", "A-v1", ("debit", "tax"))
    hb = TableHeader("table-b", "B-v1", ("total",))
    rel = Relation((Term(0, 1), Term(1, 2)), 0, 7)
    ids = ["ALPHA", "BETA"]
    va = [[100, 5], [50, 3]]
    vb = [[103], [49]]
    sa = make_secret_table(ha, ids, va, group=GROUP, rng=random.Random(seed))
    sb = make_secret_table(hb, ids, vb, group=GROUP, rng=random.Random(seed + 1))
    ta, tb = sa.public(GROUP), sb.public(GROUP)
    links = links_by_audit_sequence(sa, sb)
    proof = prove_relation(
        GROUP, rel, links, sa, sb, rng=random.Random(seed + 2)
    )
    return SimpleNamespace(
        group=GROUP, q=Q, rel=rel, ha=ha, hb=hb, ids=ids,
        secret_a=sa, secret_b=sb, table_a=ta, table_b=tb,
        links=links, proof=proof,
    )
