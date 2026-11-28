"""证物封箱交接链质量核对模块。

题面背景：移送证物时只记录封箱毛重；有的箱子为复查临时取出过一件，
换内衬后又按同一个封条号复称。本模块把以下记录统一建模为整数最小
计量单位下的线性约束：

- 按箱内成员展开的交接链（每次称重时箱内有哪些证物）；
- 皮重版本：换内衬产生新的皮重变量，未换则各次称重共用同一皮重；
- 各秤允许的偏差范围与读数精度（读数按四舍五入窗口解释）；
- 同台秤的复称沿用同一偏差变量（偏差在复称间相关而非独立）；
- 少量已知的单件称重。

在此之上提供两类核对能力：

1. ``check``：整链是否自洽。若每条毛重各自都可解释、联立却无解，
   给出删除极小的冲突集合，列出触发冲突的称重记录与交接动作；
2. ``classify_change``：对指定一次出入箱，判断其质量变化
   （= 出入箱证物质量之和，箱内减少记为正）是必然、可能还是无法成立。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

from .solver import IntSolver


class Verdict(Enum):
    """对指定出入箱质量变化的三值判定。"""

    NECESSARY = "必然"      # 所有可行解中变化都等于申报值
    POSSIBLE = "可能"       # 存在取申报值的可行解，但也存在其他取值
    IMPOSSIBLE = "无法成立"  # 不存在取申报值的可行解


@dataclass(frozen=True)
class Scale:
    scale_id: str
    dev_lo: int      # 秤偏差下界（最小计量单位，可正可负）
    dev_hi: int      # 秤偏差上界
    precision: int   # 读数精度（最小计量单位的整数倍，>=1）


@dataclass(frozen=True)
class Action:
    """交接动作（入箱 / 出箱 / 换内衬），用于冲突报告中定位责任环节。"""

    action_id: str
    kind: str                 # 'in' | 'out' | 'reline'
    item: str | None = None
    tare_id: str | None = None
    box_id: str | None = None
    note: str = ""


@dataclass
class ConflictReport:
    """联立无解时的冲突说明。"""

    individually_satisfiable: bool   # 每条称重记录各自是否都可解释
    individual: dict                 # record_id -> 单独是否可满足
    records: list                    # 触发冲突的称重记录（dict 列表）
    actions: list                    # 被牵连的交接动作（Action 列表）
    items: list                      # 冲突涉及的证物编号
    tares: list                      # 冲突涉及的皮重版本
    scales: list                     # 冲突涉及的秤


@dataclass
class CheckResult:
    feasible: bool
    conflict: ConflictReport | None = None


@dataclass
class ChangeVerdict:
    """对一次出入箱质量变化的判定结果。"""

    feasible: bool                   # 基础记录整体是否自洽
    verdict: Verdict | None          # 记录自相矛盾时为 None
    claimed_delta: int
    delta_min: int | None            # 该变化在可行解中的最小值
    delta_max: int | None            # 该变化在可行解中的最大值
    conflict: ConflictReport | None = None


def _reading_window(gross, precision):
    """读数 gross、精度 p 对应的真值窗口 [lo, hi]（四舍五入到 p 的整数倍）。

    p 为偶数时端点一半归上：g - p/2 <= v < g + p/2；
    p 为奇数时窗口关于 g 对称。统一为整数区间：
    lo = g - p//2，hi = g + (p-1)//2。
    """
    return gross - precision // 2, gross + (precision - 1) // 2


class Reconciliation:
    """交接链核对器。所有质量、读数、偏差均为整数最小计量单位。"""

    def __init__(self, precision=1, mass_upper=None, min_mass=0):
        if int(precision) < 1:
            raise ValueError("precision must be >= 1")
        self._default_precision = int(precision)
        self._mass_upper = None if mass_upper is None else int(mass_upper)
        self._min_mass = int(min_mass)
        self._scales = {}
        self._records = []   # 称重记录 dict
        self._actions = []   # 交接动作 Action
        self._items = set()
        self._tares = set()

    # -------------------------------------------------------------- 录入
    def add_scale(self, scale_id, dev_lo, dev_hi, precision=None):
        """登记一台秤的允许偏差范围与读数精度（缺省用全局精度）。"""
        dev_lo, dev_hi = int(dev_lo), int(dev_hi)
        if dev_lo > dev_hi:
            raise ValueError("dev_lo must be <= dev_hi")
        p = self._default_precision if precision is None else int(precision)
        if p < 1:
            raise ValueError("precision must be >= 1")
        if scale_id in self._scales:
            raise ValueError(f"duplicate scale: {scale_id!r}")
        self._scales[scale_id] = Scale(scale_id, dev_lo, dev_hi, p)

    def add_weighing(self, record_id, items, tare_id, scale_id, gross):
        """登记一次封箱毛重称量。

        ``items``：当时箱内证物编号集合（交接链按成员展开）；
        ``tare_id``：本次称量对应的皮重版本（换内衬后应使用新版本号）；
        同一 ``scale_id`` 的各次称量共享同一个秤偏差变量。
        """
        items = tuple(sorted({str(i) for i in items}))
        self._records.append({
            "record_id": str(record_id), "kind": "weighing",
            "items": items, "tare_id": str(tare_id),
            "scale_id": str(scale_id), "gross": int(gross), "container": 0,
        })
        self._items.update(items)
        self._tares.add(str(tare_id))

    def add_item_weighing(self, record_id, item, scale_id, gross, container=0):
        """登记一次已知单件称重；``container`` 为已扣除的容器常量。"""
        item = str(item)
        self._records.append({
            "record_id": str(record_id), "kind": "item_weighing",
            "items": (item,), "tare_id": None,
            "scale_id": str(scale_id), "gross": int(gross),
            "container": int(container),
        })
        self._items.add(item)

    def add_action(self, action_id, kind, item=None, tare_id=None,
                   box_id=None, note=""):
        """登记交接动作（仅作标注，冲突报告时按证物/皮重关联）。"""
        self._actions.append(Action(str(action_id), str(kind), item,
                                    tare_id, box_id, note))

    def chain(self, box_id, tare_id):
        """创建一个交接链构建器，按事件顺序自动展开箱内成员。"""
        return BoxChain(self, box_id, tare_id)

    # -------------------------------------------------------------- 建模
    def _mass_bound(self):
        """质量变量的安全上界：任何变量都不超过其所在约束的最高读数窗。"""
        if self._mass_upper is not None:
            return self._mass_upper
        hi_max, dev_min = 0, 0
        for rec in self._records:
            scale = self._scale_of(rec)
            _, hi = _reading_window(rec["gross"], scale.precision)
            hi_max = max(hi_max, hi)
            dev_min = min(dev_min, scale.dev_lo)
        return max(0, hi_max - dev_min)

    def _scale_of(self, rec):
        try:
            return self._scales[rec["scale_id"]]
        except KeyError:
            raise ValueError(
                f"record {rec['record_id']!r} references unknown scale "
                f"{rec['scale_id']!r}") from None

    def _build(self):
        """把全部记录编译为整数约束；返回 (solver, 约束对应的记录id列表)。"""
        solver = IntSolver()
        bound = self._mass_bound()
        for item in sorted(self._items):
            solver.add_var(f"m:{item}", self._min_mass, bound)
        for tare in sorted(self._tares):
            solver.add_var(f"t:{tare}", 0, bound)
        for scale in self._scales.values():
            solver.add_var(f"d:{scale.scale_id}", scale.dev_lo, scale.dev_hi)
        con_records = []
        for rec in self._records:
            scale = self._scale_of(rec)
            lo, hi = _reading_window(rec["gross"], scale.precision)
            terms = [f"m:{i}" for i in rec["items"]]
            if rec["kind"] == "weighing":
                terms.append(f"t:{rec['tare_id']}")
            else:  # 单件称重：扣除已知容器常量
                lo -= rec["container"]
                hi -= rec["container"]
            terms.append(f"d:{rec['scale_id']}")
            solver.add_con(terms, lo=lo, hi=hi, label=rec["record_id"])
            con_records.append(rec["record_id"])
        return solver, con_records

    # -------------------------------------------------------------- 核对
    def check(self):
        """核对整链自洽性；不可行时附冲突报告。"""
        solver, con_records = self._build()
        if solver.feasible():
            return CheckResult(feasible=True)
        return CheckResult(feasible=False,
                           conflict=self._conflict(solver, con_records))

    def _conflict(self, solver, con_records):
        individual = {}
        for cid, rid in enumerate(con_records):
            individual[rid] = solver.feasible(only=[cid])
        iis = solver.minimal_conflict()
        rec_by_id = {r["record_id"]: r for r in self._records}
        records = [rec_by_id[con_records[c]] for c in iis]
        items = sorted({i for r in records for i in r["items"]})
        tares = sorted({r["tare_id"] for r in records if r["tare_id"]})
        scales = sorted({r["scale_id"] for r in records})
        item_set, tare_set = set(items), set(tares)
        actions = [a for a in self._actions
                   if (a.item is not None and a.item in item_set)
                   or (a.tare_id is not None and a.tare_id in tare_set)]
        return ConflictReport(
            individually_satisfiable=all(individual.values()),
            individual=individual, records=records, actions=actions,
            items=items, tares=tares, scales=scales)

    def classify_change(self, items, claimed_delta):
        """对指定一次出入箱，判定申报的质量变化是必然/可能/无法成立。

        ``items``：本次出入箱的证物编号；质量变化定义为这些证物的不变
        质量之和（箱内减少记为正）。``claimed_delta`` 为申报的变化值。
        """
        items = tuple(dict.fromkeys(str(i) for i in items))
        unknown = [i for i in items if i not in self._items]
        if unknown:
            raise ValueError(f"unknown item(s): {unknown}")
        claimed_delta = int(claimed_delta)
        solver, con_records = self._build()
        if not solver.feasible():
            return ChangeVerdict(
                feasible=False, verdict=None, claimed_delta=claimed_delta,
                delta_min=None, delta_max=None,
                conflict=self._conflict(solver, con_records))
        names = [f"m:{i}" for i in items]
        dmin = solver.bound_of(names, minimize=True)
        dmax = solver.bound_of(names, minimize=False)
        if solver.feasible_with_sum(names, claimed_delta, claimed_delta):
            verdict = (Verdict.NECESSARY
                       if dmin == dmax == claimed_delta else Verdict.POSSIBLE)
        else:
            verdict = Verdict.IMPOSSIBLE
        return ChangeVerdict(feasible=True, verdict=verdict,
                             claimed_delta=claimed_delta,
                             delta_min=dmin, delta_max=dmax)


class BoxChain:
    """交接链构建器：按事件顺序维护箱内成员与当前皮重版本。"""

    def __init__(self, rec: Reconciliation, box_id, tare_id):
        self._rec = rec
        self.box_id = str(box_id)
        self._tare_id = str(tare_id)
        self._members = set()

    def put_in(self, item, action_id):
        """证物入箱。"""
        self._members.add(str(item))
        self._rec.add_action(action_id, "in", item=str(item),
                             box_id=self.box_id)

    def take_out(self, item, action_id):
        """证物出箱（如复查临时取出）。"""
        item = str(item)
        if item not in self._members:
            raise ValueError(f"item {item!r} is not in box {self.box_id!r}")
        self._members.discard(item)
        self._rec.add_action(action_id, "out", item=item, box_id=self.box_id)

    def replace_lining(self, new_tare_id, action_id):
        """更换内衬：之后的称量使用新的皮重版本。"""
        self._tare_id = str(new_tare_id)
        self._rec.add_action(action_id, "reline", tare_id=self._tare_id,
                             box_id=self.box_id)

    def weigh(self, record_id, scale_id, gross):
        """在当前成员与当前皮重下登记一次封箱毛重。"""
        self._rec.add_weighing(record_id, sorted(self._members),
                               self._tare_id, scale_id, gross)
