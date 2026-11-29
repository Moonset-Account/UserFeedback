"""双时点存储与查询实现。

内部把每条声明物化为一个不可变版本（version），版本同时带：

* 业务时间区间 ``[valid_from, valid_to)``；
* 提交时间区间 ``[tx_from, tx_to)``，``tx_from`` 即该版本进入系统的提交
  序号，``tx_to`` 是它被后续声明闭合的序号；
* 车位半开区间 ``[lo, hi)``；
* ``source_ids`` 来源链：被更正 / 拆分 / 合并时指向被替换的旧版本。

新声明与旧版本在「车位 × 业务日期」二维矩形上重叠时，旧版本被切成若干
仍然存活的残余片段（每个片段保留自己的来源），重叠部分在新的提交水位
闭合；新版本自该水位起可见。旧水位因此永远读到旧版本，读不到更正。
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, replace
from datetime import date
from typing import Optional

from .errors import (
    BitemporalError,
    InvalidBoundaryError,
    NoTargetError,
    OverlapError,
)
from .models import (
    INF_DATE,
    AsOfResult,
    Correct,
    Declaration,
    Entry,
    Explanation,
    Merge,
    Register,
    Rename,
    Split,
    Submission,
)

#: 版本类型的中文展示名。
KIND_LABELS = {
    "register": "登记",
    "rename": "整排改名",
    "correct": "追溯更正",
    "split": "拆分",
    "merge": "合并",
    "clip": "残余片段",
}


@dataclass(frozen=True)
class Version:
    """不可变内部版本（审计 / 测试可通过 ``all_versions`` 读取快照）。"""

    version_id: int
    lo: int
    hi: int
    valid_from: date
    valid_to: date
    owner: str
    reason: str
    kind: str
    tx_from: int
    tx_to: Optional[int]
    source_ids: tuple[int, ...]


# 矩形 = (车位下界含, 车位上界不含, 生效日含, 截止日不含)
_Rect = tuple[int, int, date, date]


class BitemporalStore:
    """双时点车位归属映射存储。"""

    def __init__(self) -> None:
        self._versions: list[Version] = []
        self._next_id = 1
        self._hwm = 0

    # ------------------------------------------------------------------
    # 基本属性
    # ------------------------------------------------------------------

    @property
    def hwm(self) -> int:
        """当前提交高水位（已接收的最大提交序号）。"""
        return self._hwm

    def all_versions(self) -> tuple[Version, ...]:
        """全部版本快照（含已闭合版本），按版本号升序。"""
        return tuple(self._versions)

    # ------------------------------------------------------------------
    # 提交入口
    # ------------------------------------------------------------------

    def submit(self, submission: Submission) -> int:
        """接收一笔提交，返回分配后的提交序号（即新高水位）。

        同笔提交内若出现意外重叠，或存在非法边界 / 无目标更正，整笔
        拒绝，存储层回滚到提交前状态并抛出异常。
        """
        decls = submission.declarations
        if not decls:
            raise BitemporalError("空提交：至少需要一条声明")

        rects = [self._decl_rect(d) for d in decls]

        # 同批意外重叠：整笔拒绝（不区分声明类型，拆分/合并也必须先切成
        # 互不相交的片段，因此两两相交一律视为意外）。
        for i in range(len(rects)):
            for j in range(i + 1, len(rects)):
                if _rects_overlap(rects[i], rects[j]):
                    raise OverlapError(
                        f"提交内声明 #{i} 与 #{j} 在车位×生效日上重叠，整笔拒绝"
                    )

        # 非登记类声明必须能命中既有记录，否则是无的放矢的更正。
        for d, rect in zip(decls, rects):
            if not isinstance(d, Register) and not self._open_hits(rect):
                raise NoTargetError(
                    f"声明 {type(d).__name__} 在区间 "
                    f"[{rect[0]},{rect[1]}) × [{rect[2]},{rect[3]}) 内"
                    "找不到可作用的既有登记，整笔拒绝"
                )
            if isinstance(d, Split):
                self._validate_split(d)

        # copy-on-write：任何意外都不污染已提交状态。
        snapshot = deepcopy(self._versions)
        snapshot_next_id = self._next_id
        try:
            seq = self._hwm + 1
            for d, rect in zip(decls, rects):
                self._apply(d, rect, seq)
            self._hwm = seq
        except Exception:
            self._versions = snapshot
            self._next_id = snapshot_next_id
            raise
        return seq

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------

    def as_of(
        self,
        business_date: date,
        hwm: Optional[int] = None,
    ) -> AsOfResult:
        """双时点查询：给定业务日期与可见提交高水位，返回当时可见归属。"""
        if not isinstance(business_date, date):
            raise InvalidBoundaryError("business_date 必须是 date")
        if hwm is None:
            hwm = self._hwm
        if not isinstance(hwm, int) or isinstance(hwm, bool) or hwm < 0:
            raise InvalidBoundaryError("hwm 必须是非负整数")

        visible = [
            v
            for v in self._versions
            if v.tx_from <= hwm
            and (v.tx_to is None or v.tx_to > hwm)
            and v.valid_from <= business_date < v.valid_to
        ]
        visible.sort(key=lambda v: (v.lo, v.version_id))
        entries = tuple(
            Entry(
                lo=v.lo,
                hi=v.hi,
                owner=v.owner,
                valid_from=v.valid_from,
                valid_to=None if v.valid_to == INF_DATE else v.valid_to,
                reason=v.reason,
                kind=v.kind,
                source_ids=v.source_ids,
                version_id=v.version_id,
            )
            for v in visible
        )
        return AsOfResult(hwm=hwm, business_date=business_date, entries=entries)

    def lookup(
        self,
        spot: int,
        business_date: date,
        hwm: Optional[int] = None,
    ) -> Optional[Entry]:
        """查询单个车位在某业务日期、某高水位下的归属条目。"""
        if not isinstance(spot, int) or isinstance(spot, bool):
            raise InvalidBoundaryError("spot 必须是整数")
        result = self.as_of(business_date, hwm)
        for e in result.entries:
            if e.lo <= spot < e.hi:
                return e
        return None

    def lineage(self, version_id: int) -> tuple[Version, ...]:
        """沿来源链向上追溯，根版本在前、当前版本在后，去重并保持稳定序。"""
        by_id = {v.version_id: v for v in self._versions}
        if version_id not in by_id:
            raise NoTargetError(f"版本 {version_id} 不存在")

        ordered: list[Version] = []
        seen: set[int] = set()

        def walk(vid: int) -> None:
            if vid in seen or vid not in by_id:
                return
            seen.add(vid)
            for src in by_id[vid].source_ids:
                walk(src)
            ordered.append(by_id[vid])

        walk(version_id)
        return tuple(ordered)

    def explain_bill(
        self,
        spot: int,
        business_date: date,
        old_hwm: int,
        new_hwm: Optional[int] = None,
    ) -> Explanation:
        """解释一条账单为何在两个观察时点归属不同。"""
        if new_hwm is None:
            new_hwm = self._hwm
        if old_hwm > new_hwm:
            raise InvalidBoundaryError("old_hwm 不能晚于 new_hwm")

        old_entry = self.lookup(spot, business_date, old_hwm)
        new_entry = self.lookup(spot, business_date, new_hwm)
        old_owner = old_entry.owner if old_entry else None
        new_owner = new_entry.owner if new_entry else None

        reasons: list[str] = []
        if new_entry is not None and (
            old_entry is None or new_entry.version_id != old_entry.version_id
        ):
            chain = self.lineage(new_entry.version_id)
            for v in chain:
                if v.tx_from > old_hwm and v.reason:
                    reasons.append(
                        f"提交#{v.tx_from} 的{KIND_LABELS.get(v.kind, v.kind)}"
                        f"声明（原因：{v.reason}）"
                    )
        changed = old_owner != new_owner
        if changed:
            why = "；其间发生：" + "；".join(reasons) if reasons else "；其间发生了追溯更正"
            narrative = (
                f"车位 {spot} 在业务日期 {business_date.isoformat()}："
                f"高水位 {old_hwm} 时归属「{old_owner}」，"
                f"高水位 {new_hwm} 时归属「{new_owner}」{why}。"
            )
        else:
            narrative = (
                f"车位 {spot} 在业务日期 {business_date.isoformat()} 的归属"
                f"「{old_owner}」在高水位 {old_hwm} 与 {new_hwm} 之间未发生变化。"
            )
        return Explanation(
            spot=spot,
            business_date=business_date,
            old_hwm=old_hwm,
            new_hwm=new_hwm,
            old_owner=old_owner,
            new_owner=new_owner,
            changed=changed,
            reasons=tuple(reasons),
            narrative=narrative,
        )

    # ------------------------------------------------------------------
    # 内部：校验与矩形
    # ------------------------------------------------------------------

    def _decl_rect(self, d: Declaration) -> _Rect:
        if (
            not isinstance(d.lo, int)
            or isinstance(d.lo, bool)
            or not isinstance(d.hi, int)
            or isinstance(d.hi, bool)
            or d.lo < 0
            or d.lo >= d.hi
        ):
            raise InvalidBoundaryError(
                f"车位边界非法，需满足 0 <= lo < hi，得到 lo={d.lo!r}, hi={d.hi!r}"
            )
        if not isinstance(d.valid_from, date):
            raise InvalidBoundaryError("valid_from 必须是 date")
        end = d.end
        if not isinstance(end, date) or end <= d.valid_from:
            raise InvalidBoundaryError(
                "生效区间非法，需满足 valid_from < valid_to"
            )
        if not d.owner or not isinstance(d.owner, str):
            raise InvalidBoundaryError("owner 必须是非空字符串")
        return (d.lo, d.hi, d.valid_from, end)

    def _validate_split(self, d: Split) -> None:
        cuts = d.split_at
        if any(not isinstance(c, int) or isinstance(c, bool) for c in cuts):
            raise InvalidBoundaryError("split_at 必须是整数切分点")
        if list(cuts) != sorted(set(cuts)) or not all(d.lo < c < d.hi for c in cuts):
            raise InvalidBoundaryError(
                f"split_at 必须是严格递增且落在 ({d.lo},{d.hi}) 内的切分点"
            )
        owners = d.new_owners
        if not owners:
            raise InvalidBoundaryError("Split 必须给出 new_owners")
        if len(owners) not in (1, len(cuts) + 1):
            raise InvalidBoundaryError(
                "new_owners 长度必须为 1 或等于切分后段数 len(split_at)+1"
            )

    # ------------------------------------------------------------------
    # 内部：版本物化
    # ------------------------------------------------------------------

    def _open_hits(self, rect: _Rect) -> list[Version]:
        lo, hi, vf, vt = rect
        return [
            v
            for v in self._versions
            if v.tx_to is None
            and v.lo < hi
            and lo < v.hi
            and v.valid_from < vt
            and vf < v.valid_to
        ]

    def _new_version(self, **kwargs: object) -> Version:
        v = Version(version_id=self._next_id, **kwargs)  # type: ignore[arg-type]
        self._next_id += 1
        self._versions.append(v)
        return v

    def _clip_old_versions(self, rect: _Rect, seq: int) -> None:
        """把与 rect 重叠的开放旧版本闭合，并保留全部残余片段。"""
        lo, hi, vf, vt = rect
        for old in list(self._open_hits(rect)):
            closed = replace(old, tx_to=seq)
            self._versions[self._versions.index(old)] = closed

            pieces = _subtract_rect(
                (old.lo, old.hi, old.valid_from, old.valid_to), rect
            )
            for plo, phi, pvf, pvt in pieces:
                self._new_version(
                    lo=plo,
                    hi=phi,
                    valid_from=pvf,
                    valid_to=pvt,
                    owner=old.owner,
                    reason=old.reason,
                    kind="clip",
                    # 残余片段在旧版本被闭合的水位起才可见；旧水位仍然
                    # 读到旧版本本身，不会读到这里的拆分结果。
                    tx_from=seq,
                    tx_to=None,
                    source_ids=(old.version_id,),
                )

    def _apply(self, d: Declaration, rect: _Rect, seq: int) -> None:
        lo, hi, vf, vt = rect

        if isinstance(d, Split):
            cuts = (lo,) + tuple(c for c in d.split_at if lo < c < hi) + (hi,)
            owners = d.new_owners
            if len(owners) == 1:
                owners = owners * (len(cuts) - 1)
            whole_sources = tuple(
                sorted({v.version_id for v in self._open_hits(rect)})
            )
            self._clip_old_versions(rect, seq)
            for k in range(len(cuts) - 1):
                piece = (cuts[k], cuts[k + 1], vf, vt)
                sources = tuple(
                    vid for vid in whole_sources
                    if self._version_covers(vid, piece)
                ) or whole_sources
                self._new_version(
                    lo=cuts[k],
                    hi=cuts[k + 1],
                    valid_from=vf,
                    valid_to=vt,
                    owner=owners[k],
                    reason=d.reason,
                    kind="split",
                    tx_from=seq,
                    tx_to=None,
                    source_ids=sources,
                )
            return

        if isinstance(d, Merge):
            sources = tuple(sorted({v.version_id for v in self._open_hits(rect)}))
            self._clip_old_versions(rect, seq)
            self._new_version(
                lo=lo,
                hi=hi,
                valid_from=vf,
                valid_to=vt,
                owner=d.owner,
                reason=d.reason,
                kind="merge",
                tx_from=seq,
                tx_to=None,
                source_ids=sources,
            )
            return

        sources = tuple(sorted({v.version_id for v in self._open_hits(rect)}))
        kind = {
            Register: "register",
            Rename: "rename",
            Correct: "correct",
        }[type(d)]
        self._clip_old_versions(rect, seq)
        self._new_version(
            lo=lo,
            hi=hi,
            valid_from=vf,
            valid_to=vt,
            owner=d.owner,
            reason=d.reason,
            kind=kind,
            tx_from=seq,
            tx_to=None,
            source_ids=sources,
        )

    def _version_covers(self, version_id: int, rect: _Rect) -> bool:
        """来源版本（已被本笔提交闭合前的形态）是否与片段矩形相交。"""
        lo, hi, vf, vt = rect
        for v in self._versions:
            if v.version_id != version_id:
                continue
            return v.lo < hi and lo < v.hi and v.valid_from < vt and vf < v.valid_to
        return False


# ---------------------------------------------------------------------------
# 纯函数：矩形运算
# ---------------------------------------------------------------------------


def _rects_overlap(a: _Rect, b: _Rect) -> bool:
    return (
        a[0] < b[1]
        and b[0] < a[1]
        and a[2] < b[3]
        and b[2] < a[3]
    )


def _subtract_rect(whole: _Rect, hole: _Rect) -> list[_Rect]:
    """从 whole 中挖掉与 hole 的交集，返回互不相交的残余矩形（可为空）。"""
    wlo, whi, wvf, wvt = whole
    hlo, hhi, hvf, hvt = hole

    ilo, ihi = max(wlo, hlo), min(whi, hhi)
    ivf, ivt = max(wvf, hvf), min(wvt, hvt)
    if ilo >= ihi or ivf >= ivt:
        return [whole]

    pieces: list[_Rect] = []
    # 车位方向：左、右残余
    if wlo < ilo:
        pieces.append((wlo, ilo, wvf, wvt))
    if ihi < whi:
        pieces.append((ihi, whi, wvf, wvt))
    # 日期方向：早于、晚于残余（仅交叠车位段）
    if wvf < ivf:
        pieces.append((ilo, ihi, wvf, ivf))
    if ivt < wvt:
        pieces.append((ilo, ihi, ivt, wvt))
    return pieces
