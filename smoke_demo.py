"""合成数据冒烟脚本：人工核对菱形两半链、缺凭证、映射抑制三类输出。"""

from policy_path import (
    Budgets,
    Cert,
    TrustAnchor,
    verify,
)


def c(cid, sub, iss, pol=(), mp=()):
    return Cert(
        cert_id=cid,
        subject=sub,
        issuer=iss,
        policies=frozenset(pol),
        mappings=tuple(mp),
    )


anchor = TrustAnchor(name="ROOT", policies=frozenset({"P1", "P2"}))

# 菱形：A 分支只保 P1，B 分支只保 P2，叶证书两者都列明。
certs = [
    c("leaf", "LEAF", "MID", ("P1", "P2")),
    c("mid-a", "MID", "ROOT-A", ("P1",)),
    c("mid-b", "MID", "ROOT-B", ("P2",)),
    c("root-a", "ROOT-A", "ROOT", ("P1", "P2")),
    c("root-b", "ROOT-B", "ROOT", ("P1", "P2")),
]
report = verify(
    certs,
    anchor,
    "LEAF",
    ["P1", "P2"],
    Budgets(any_policy=4, policy_mapping=4, explicit_grace=4),
)
print("status:", report.status.value)
print(
    "all_satisfied:",
    report.all_satisfied,
    "| single_chain_covers_all:",
    report.single_chain_covers_all,
)
for q in report.qualified:
    print(
        "  qualified",
        q.required_policy,
        "via",
        q.chain,
        "-> leaf",
        q.leaf_policy,
    )
for chain, reasons in report.chain_failures:
    print("  failure", chain, [r.value for r in reasons])

# 缺中间凭证。
broken = [c("leaf", "LEAF", "GHOST", ("P1",))]
r2 = verify(broken, anchor, "LEAF", ["P1"], Budgets(4, 4, 4))
print(
    "broken:",
    r2.status.value,
    r2.reason.value,
    "missing:",
    r2.missing_links[0].issuer,
)

# 映射被抑制（映射额度为 0）。
mapped = [c("leaf", "LEAF", "ROOT", ("Q",), (("P1", "Q"),))]
r3 = verify(mapped, anchor, "LEAF", ["P1"], Budgets(4, 0, 4))
print("mapping:", r3.status.value, r3.reason.value)
