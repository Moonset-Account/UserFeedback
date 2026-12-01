"""续证判定模块（长期归档证据链有效性判定）。

以已完成基础验签的时间戳回执为输入，判定某份电子材料到指定日期是否仍能
证明“签署发生在证书有效期内”，并返回能支撑结论的最少回执集合与时间选择。

模型化规则（对应题面）：
  1. 签名算法退役前，必须已有受信回执固化那次签名（覆盖 "signature" 项）。
  2. 散列算法退役前，必须用仍有效的新散列重新覆盖【原始材料 + 所依赖的旧
     回执】；仅给旧摘要再盖时间戳（不覆盖原始材料）无效。
  3. 退役时刻起旧算法即失效：凡“须早于退役时刻 T”的判断均为严格小于；
     回执标明时间恰等于 T 时，一律按退役后规则处理（该回执不能承担
     “退役前固化/续盖”的角色，其自身若用该算法签发也视为无效）。
  4. 时间不确定性：同一机构的所有回执共用输入给出的该机构时钟偏差
     δ_inst ∈ [-s_inst, +s_inst]，回执真实签发时间 = 标明时间 + δ_inst。
     判定分三档：
       - CERTAINLY_VALID：存在一条回执链，其全部时间约束在偏差区间内
         对【任意】δ 取值都成立（稳健链）；
       - POSSIBLY_VALID：不存在稳健链，但存在链与某一组合法的 δ 取值
         使全部约束成立；
       - NO_CHAIN：不存在任何可行链。
  5. 覆盖关系隐含物理时序：回执的真实签发时间必须严格晚于它所覆盖的
     任何前序回执。

仅使用标准库，无第三方依赖。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Mapping, Optional, Sequence, Tuple

#: 覆盖集合中代表“被签名的那份签名”的保留项标识。
SIGNATURE_ITEM = "signature"

#: 严格不等式（<）在线性约束求解中按 ≤ (上界 - _EPS) 处理。
_EPS = 1e-6

#: 内部约束标记：因边界规则等原因不可满足。
_UNSAT = ("unsat",)


class Verdict(Enum):
    """三档判定结论。"""

    CERTAINLY_VALID = "certainly_valid"  # 必然有效（对一切合法时钟偏差成立）
    POSSIBLY_VALID = "possibly_valid"    # 仅可能有效（存在合法偏差使其成立）
    NO_CHAIN = "no_chain"                # 无可行链


@dataclass(frozen=True)
class Receipt:
    """一张已完成基础验签的时间戳回执。

    rid          回执标识（输入内唯一）。
    institution  签发机构标识（决定共用的时钟偏差）。
    stated_time  回执标明的签发时刻；真实时刻 = stated_time + δ_institution。
    hash_alg     回执使用的散列算法。
    covers       覆盖项集合：原始材料标识、SIGNATURE_ITEM 或前序回执 rid。
    sig_alg      回执自身签名所用算法（可选；若给出且退役，则退役前须被
                 后续回执覆盖固化）。
    """

    rid: str
    institution: str
    stated_time: float
    hash_alg: str
    covers: frozenset
    sig_alg: Optional[str] = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "covers", frozenset(self.covers))


@dataclass(frozen=True)
class SignatureInfo:
    """被证明的原始签名。

    sig_alg          签名算法。
    cert_not_before  证书有效期起点。
    cert_not_after   证书有效期终点（含端点：回执真实时刻 ≤ 该值即可证明
                     签名在证书失效前已存在）。
    """

    sig_alg: str
    cert_not_before: float
    cert_not_after: float


@dataclass(frozen=True)
class AlgorithmPolicy:
    """算法退役策略。值为退役时刻；None 表示该算法不退役。"""

    hash_retirement: Mapping[str, Optional[float]]
    sig_retirement: Mapping[str, Optional[float]]


@dataclass(frozen=True)
class RenewalResult:
    """判定结果。

    verdict       三档结论。
    receipts      支撑结论的最少回执 rid（升序元组）；NO_CHAIN 时为空。
    skew_witness  POSSIBLY_VALID 时给出各机构时钟偏差的一个可行取值
                  （真实时刻 = 标明时间 + 该值）；CERTAINLY_VALID 时为
                  None（表示对区间内任意偏差均成立）；NO_CHAIN 时为 None。
    time_choices  链中每张回执采用的时间选择 (下界, 上界)：
                  CERTAINLY_VALID 时为真实时刻所处区间 [st-s, st+s]；
                  POSSIBLY_VALID 时为按 witness 取定的具体时刻（两端相同）。
    detail        人类可读的结论说明。
    """

    verdict: Verdict
    receipts: Tuple[str, ...]
    skew_witness: Optional[Mapping[str, float]]
    time_choices: Mapping[str, Tuple[float, float]]
    detail: str


def issuance_interval(receipt: Receipt, skews: Mapping[str, float]) -> Tuple[float, float]:
    """回执的签发时间区间：标明时间 ± 所属机构时钟偏差上界。"""
    s = skews[receipt.institution]
    return (receipt.stated_time - s, receipt.stated_time + s)


# ---------------------------------------------------------------------------
# 输入校验
# ---------------------------------------------------------------------------

def _is_number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _validate(material_id, signature, receipts, policy, skews, evaluation_date):
    if not isinstance(material_id, str) or not material_id:
        raise ValueError("material_id 必须为非空字符串")
    if material_id == SIGNATURE_ITEM:
        raise ValueError(f"material_id 不得使用保留标识 {SIGNATURE_ITEM!r}")
    if not _is_number(evaluation_date):
        raise ValueError("evaluation_date 必须为数值")
    if not (_is_number(signature.cert_not_before) and _is_number(signature.cert_not_after)):
        raise ValueError("证书有效期必须为数值")
    if signature.cert_not_before > signature.cert_not_after:
        raise ValueError("证书有效期起点晚于终点")
    if signature.sig_alg not in policy.sig_retirement:
        raise ValueError(f"策略缺少签名算法 {signature.sig_alg!r} 的退役信息")

    ids = set()
    for r in receipts:
        if r.rid in ids:
            raise ValueError(f"回执标识重复: {r.rid!r}")
        ids.add(r.rid)
        if r.rid in (SIGNATURE_ITEM, material_id):
            raise ValueError(f"回执标识与保留项冲突: {r.rid!r}")
        if r.institution not in skews:
            raise ValueError(f"缺少机构 {r.institution!r} 的时钟偏差")
        if not (_is_number(skews[r.institution]) and skews[r.institution] >= 0):
            raise ValueError(f"机构 {r.institution!r} 的时钟偏差必须为非负数值")
        if not _is_number(r.stated_time):
            raise ValueError(f"回执 {r.rid!r} 的标明时间必须为数值")
        if r.hash_alg not in policy.hash_retirement:
            raise ValueError(f"策略缺少散列算法 {r.hash_alg!r} 的退役信息")
        if r.sig_alg is not None and r.sig_alg not in policy.sig_retirement:
            raise ValueError(f"策略缺少签名算法 {r.sig_alg!r} 的退役信息")
    for r in receipts:
        for x in r.covers:
            if x != SIGNATURE_ITEM and x != material_id and x not in ids:
                raise ValueError(f"回执 {r.rid!r} 覆盖了未知项 {x!r}")
    for table_name, table in (("hash_retirement", policy.hash_retirement),
                              ("sig_retirement", policy.sig_retirement)):
        for alg, t in table.items():
            if t is not None and not _is_number(t):
                raise ValueError(f"{table_name}[{alg!r}] 必须为数值或 None")
    return ids


# ---------------------------------------------------------------------------
# 时钟偏差约束求解
#   约束形式（δ_i 为机构 i 的时钟偏差，|δ_i| ≤ skews[i]）：
#     ("le",   i, b)     δ_i ≤ b
#     ("ge",   i, b)     δ_i ≥ b
#     ("diff", i, j, b)  δ_i - δ_j ≤ b
#     ("unsat",)         不可满足（边界规则触发）
# ---------------------------------------------------------------------------

def _holds_certainly(cons, skews) -> bool:
    """所有约束在偏差盒 [-s_i, +s_i] 上对任意取值均成立（逐约束取最坏角点）。"""
    for c in cons:
        kind = c[0]
        if kind == "unsat":
            return False
        if kind == "le":
            if skews[c[1]] > c[2]:
                return False
        elif kind == "ge":
            if -skews[c[1]] < c[2]:
                return False
        else:  # diff
            _, i, j, b = c
            worst = 0.0 if i == j else skews[i] + skews[j]
            if worst > b:
                return False
    return True


def _bellman_ford_witness(cons, institutions, skews):
    """求一组满足全部约束的 δ 取值；不可行返回 None。

    差分约束系统，Bellman-Ford 判负环；解取最短路径势（相对源点归零）。
    """
    src = "@src"
    nodes = [src] + sorted(institutions)
    edges = []
    for i in institutions:
        edges.append((src, i, float(skews[i])))   # δ_i ≤ s_i
        edges.append((i, src, float(skews[i])))   # δ_i ≥ -s_i
    for c in cons:
        kind = c[0]
        if kind == "unsat":
            return None
        if kind == "le":
            edges.append((src, c[1], c[2]))
        elif kind == "ge":
            edges.append((c[1], src, -c[2]))
        else:  # diff: δ_i - δ_j ≤ b  ⇒  边 j→i 权 b
            edges.append((c[2], c[1], c[3]))

    dist = {v: 0.0 for v in nodes}
    for _ in range(len(nodes)):
        changed = False
        for u, v, w in edges:
            if dist[v] > dist[u] + w:
                dist[v] = dist[u] + w
                changed = True
        if not changed:
            break
    else:
        return None  # 第 |V| 轮仍可松弛 ⇒ 负环 ⇒ 不可行
    base = dist[src]
    return {i: dist[i] - base for i in institutions}


# ---------------------------------------------------------------------------
# 链搜索
# ---------------------------------------------------------------------------

def _search(mode, material_id, signature, receipts, policy, skews, eval_date):
    """在 mode ∈ {"certain", "possible"} 下搜索最少回执的可行链。

    返回 (frozenset(rid), 约束列表) 或 None。
    """
    assert mode in ("certain", "possible")
    by_id = {r.rid: r for r in receipts}
    th = policy.hash_retirement
    ts = policy.sig_retirement
    anchors = sorted((r for r in receipts if SIGNATURE_ITEM in r.covers),
                     key=lambda r: r.rid)
    if not anchors:
        return None
    n = len(receipts)
    t_as = ts[signature.sig_alg]
    need_sigfix = t_as is not None and t_as <= eval_date
    all_insts = {r.institution for r in receipts}

    def feasible(cons) -> bool:
        if mode == "certain":
            return _holds_certainly(cons, skews)
        return _bellman_ford_witness(cons, all_insts, skews) is not None

    def obligations_of(r):
        """回执 r 入链后产生的结构性义务（须由后续回执履行）。"""
        obs = []
        t = th[r.hash_alg]
        if t is not None and t <= eval_date:
            obs.append(("renew", r.rid))   # 散列退役前须重新覆盖材料+本回执
        if r.sig_alg is not None:
            t = ts[r.sig_alg]
            if t is not None and t <= eval_date:
                obs.append(("sigcov", r.rid))  # 签名算法退役前须被覆盖固化
        return obs

    def base_cons(r):
        """回执自身有效性：签发时所用散列尚未退役（严格早于；恰在边界按
        退役后规则 ⇒ 不可满足）。"""
        t = th[r.hash_alg]
        if t is None:
            return []
        if r.stated_time == t:
            return [_UNSAT]
        return [("le", r.institution, t - r.stated_time - _EPS)]

    def ordering_cons(r, c_ids):
        """覆盖时序：r 的真实时刻严格晚于它覆盖的/覆盖它的链内回执。"""
        cons = []
        for x in r.covers:
            if x in c_ids:  # r 覆盖 x ⇒ t(r) > t(x)
                xr = by_id[x]
                cons.append(("diff", xr.institution, r.institution,
                             r.stated_time - xr.stated_time - _EPS))
        for o in c_ids:
            other = by_id[o]
            if r.rid in other.covers:  # other 覆盖 r ⇒ t(other) > t(r)
                cons.append(("diff", r.institution, other.institution,
                             other.stated_time - r.stated_time - _EPS))
        return cons

    def fulfillment_cons(ob, f):
        """回执 f 履行义务 ob 的时间约束：严格早于对应退役时刻。"""
        kind, target = ob
        tr = by_id[target]
        t = th[tr.hash_alg] if kind == "renew" else ts[tr.sig_alg]
        if f.stated_time == t:  # 恰在边界 ⇒ 按退役后规则 ⇒ 不能承担
            return [_UNSAT]
        return [("le", f.institution, t - f.stated_time - _EPS)]

    def candidates(ob):
        kind, target = ob
        out = []
        for r in receipts:
            if kind == "renew":
                # 续盖必须同时覆盖原始材料与旧回执；仅盖旧摘要无效
                if material_id in r.covers and target in r.covers:
                    out.append(r)
            elif target in r.covers:
                out.append(r)
        return out

    def dfs(c_ids, cons, queue, limit):
        if not feasible(cons):
            return None
        if not queue:
            return (frozenset(c_ids), list(cons))
        ob, rest = queue[0], queue[1:]
        # 优先复用链内回执（不增加链规模），再考虑引入新回执
        cands = sorted(candidates(ob), key=lambda r: (r.rid not in c_ids, r.rid))
        for f in cands:
            nc = list(cons) + fulfillment_cons(ob, f)
            nq = list(rest)
            nids = set(c_ids)
            if f.rid not in c_ids:
                if len(c_ids) + 1 > limit:
                    continue
                nc += base_cons(f)
                nc += ordering_cons(f, c_ids)
                nids.add(f.rid)
                nq += obligations_of(f)
            res = dfs(nids, nc, nq, limit)
            if res is not None:
                return res
        return None

    # 迭代加深：按链规模 1..n 搜索，保证返回最少回执
    for limit in range(1, n + 1):
        for a1 in anchors:  # 证书有效期锚点：覆盖签名且 t(a1) ≤ cert_not_after
            sig_choices = anchors if need_sigfix else [None]
            for a2 in sig_choices:  # 签名算法固化锚点：t(a2) < T(sig_alg)
                ids = {a1.rid} | ({a2.rid} if a2 is not None else set())
                if len(ids) > limit:
                    continue
                cons = [("le", a1.institution,
                         signature.cert_not_after - a1.stated_time)]
                if a2 is not None:
                    if a2.stated_time == t_as:  # 恰在边界 ⇒ 退役后规则
                        cons.append(_UNSAT)
                    else:
                        cons.append(("le", a2.institution,
                                     t_as - a2.stated_time - _EPS))
                queue = []
                for rid in sorted(ids):
                    r = by_id[rid]
                    cons += base_cons(r)
                    queue += obligations_of(r)
                for rid in sorted(ids):
                    cons += ordering_cons(by_id[rid], ids - {rid})
                res = dfs(ids, cons, queue, limit)
                if res is not None:
                    return res
    return None


# ---------------------------------------------------------------------------
# 公开入口
# ---------------------------------------------------------------------------

def evaluate(material_id: str,
             signature: SignatureInfo,
             receipts: Sequence[Receipt],
             policy: AlgorithmPolicy,
             skews: Mapping[str, float],
             evaluation_date: float) -> RenewalResult:
    """判定到 evaluation_date 是否仍能证明签署发生在证书有效期内。

    参数：
      material_id      原始材料标识（回执 covers 中引用）。
      signature        被证明的签名及其证书有效期。
      receipts         已完成基础验签的时间戳回执集合。
      policy           散列/签名算法退役策略（None 表示不退役）。
      skews            各机构时钟偏差上界 s（真实时刻 = 标明时刻 + δ，
                       |δ| ≤ s，同一机构的全部回执共用同一个 δ）。
      evaluation_date  指定评估日期 D。

    返回 RenewalResult（见该类文档字符串）。
    """
    receipts = list(receipts)
    _validate(material_id, signature, receipts, policy, skews, evaluation_date)
    by_id = {r.rid: r for r in receipts}

    found = _search("certain", material_id, signature, receipts, policy,
                    skews, evaluation_date)
    if found is not None:
        ids, _cons = found
        time_choices = {rid: issuance_interval(by_id[rid], skews) for rid in sorted(ids)}
        return RenewalResult(
            verdict=Verdict.CERTAINLY_VALID,
            receipts=tuple(sorted(ids)),
            skew_witness=None,
            time_choices=time_choices,
            detail=("必然有效：存在最少回执链，其全部时间约束对各机构偏差区间 "
                    "[-s, +s] 内任意取值均成立。"),
        )

    found = _search("possible", material_id, signature, receipts, policy,
                    skews, evaluation_date)
    if found is not None:
        ids, cons = found
        insts = {by_id[rid].institution for rid in ids}
        witness = _bellman_ford_witness(cons, insts, skews)
        time_choices = {}
        for rid in sorted(ids):
            r = by_id[rid]
            t = r.stated_time + witness[r.institution]
            time_choices[rid] = (t, t)
        return RenewalResult(
            verdict=Verdict.POSSIBLY_VALID,
            receipts=tuple(sorted(ids)),
            skew_witness={i: witness[i] for i in sorted(insts)},
            time_choices=time_choices,
            detail=("仅可能有效：不存在对一切时钟偏差都成立的链，但存在链与 "
                    "一组合法偏差取值（见 skew_witness）使全部约束成立。"),
        )

    return RenewalResult(
        verdict=Verdict.NO_CHAIN,
        receipts=(),
        skew_witness=None,
        time_choices={},
        detail="无可行链：在允许的时钟偏差范围内，没有任何回执组合满足全部规则。",
    )
