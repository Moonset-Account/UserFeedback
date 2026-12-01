"""可撤回的训练数据存储层。

运行态状态只包含：

1. 每个样本号当前生效版本的元数据（人、窗口、授权位）与其**单样本充分
   统计量贡献**——不保存特征/响应原文，原文只存在于只追加事件日志中；
2. 每个窗口按 ``(人, 缺失模式)`` 归组的 :class:`GroupStat`。

换版本、撤回都通过“先减旧贡献、再加新贡献”的可逆运算完成；所有判断
基于样本号 + 版本，因此老版本的迟到撤回不会误删新版本样本，同一条
撤回重放任意次结果都相同。
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from typing import Sequence

from .core import (
    EmptyWindowError,
    GroupStat,
    RidgeModel,
    _as_fraction,
    fit_ridge,
    missing_mask,
)
from .events import (
    GRANT,
    REVOKE,
    AuthorizationEvent,
    IngestEvent,
    _version_key,
    validate_features,
)
from .journal import Journal


@dataclass
class _VersionRecord:
    """样本当前生效版本的运行态记录（不含特征/响应原文）。"""

    person_id: str
    version: object
    windows: tuple[str, ...]
    mask: tuple[int, ...]
    contribution: GroupStat
    authorized: bool
    seq: int


class RetractableStore:
    """按样本号管理带版本观测与授权事件的可撤回存储层。

    Parameters
    ----------
    n_features:
        特征列数，所有样本一致（缺失以 ``None`` 占位）。
    penalty:
        岭回归正惩罚 λ（int 或 Fraction，必须 > 0），只作用于斜率。
    journal_path:
        事件日志路径；给定后所有变更先落日志再改内存态，重开存储时
        自动重放重建完全相同的状态。
    """

    def __init__(self, n_features: int, penalty: int | Fraction = 1,
                 journal_path: str | None = None):
        if not isinstance(n_features, int) or n_features <= 0:
            raise ValueError("n_features 必须是正整数")
        self.n_features = n_features
        self.penalty = _as_fraction(penalty)
        if self.penalty <= 0:
            raise ValueError("岭回归惩罚必须为正数")
        self.journal = Journal(journal_path) if journal_path else None
        self._seq = 0

        # sample_id -> 当前生效版本记录
        self._records: dict[str, _VersionRecord] = {}
        # window -> (person_id, mask) -> GroupStat
        self._groups: dict[str, dict[tuple[str, tuple[int, ...]], GroupStat]] = {}
        # 已落日志的事件序号集合，重放时用于跳过重复事件（双重保险）
        self._seen_seq: set[int] = set()

        if self.journal is not None:
            for event in self.journal.replay():
                self._replay(event)

    # ------------------------------------------------------------------
    # 事件写入与重放
    # ------------------------------------------------------------------

    def _next_seq(self) -> int:
        self._seq += 1
        return self._seq

    def _replay(self, event: IngestEvent | AuthorizationEvent) -> None:
        if event.seq in self._seen_seq:
            return
        self._seen_seq.add(event.seq)
        self._seq = max(self._seq, event.seq)
        if isinstance(event, IngestEvent):
            self._apply_ingest(event)
        else:
            self._apply_auth(event.sample_id, event.version, event.action)

    def _log_and_apply(self, event: IngestEvent | AuthorizationEvent) -> None:
        if self.journal is not None:
            self.journal.append(event)
        self._replay(event)

    # ------------------------------------------------------------------
    # 入库 / 换版本
    # ------------------------------------------------------------------

    def ingest(self, sample_id: str, person_id: str, version: object,
               features: Sequence[object], response: int | Fraction,
               windows: Sequence[str], *, authorized: bool = False,
               ) -> tuple[str, ...]:
        """接收一份带版本的观测。

        同一 ``sample_id`` 再次入库即“换版本”：先把旧版本贡献从其窗口
        移出，再按新特征的缺失模式重新归组。返回受影响的窗口（旧窗口
        与新窗口的并集，排序去重）。
        """
        _version_key(version)  # 提前拒绝不可比较的版本号
        normalized = validate_features(features)
        if len(normalized) != self.n_features:
            raise ValueError(
                f"特征列数应为 {self.n_features}，收到 {len(normalized)}"
            )
        response_f = _as_fraction(response)
        windows_t = tuple(dict.fromkeys(windows))  # 保序去重
        if not windows_t:
            raise ValueError("样本至少要归入一个模型窗口")
        if not isinstance(sample_id, str) or not sample_id:
            raise ValueError("sample_id 必须是非空字符串")
        if not isinstance(person_id, str) or not person_id:
            raise ValueError("person_id 必须是非空字符串")

        old = self._records.get(sample_id)
        if old is not None and _version_key(old.version) == _version_key(version):
            raise ValueError(
                f"样本 {sample_id} 版本 {version!r} 已入库，换版本请使用新版本号"
            )

        event = IngestEvent(
            sample_id=sample_id,
            person_id=person_id,
            version=version,
            features=normalized,
            response=response_f,
            windows=windows_t,
            seq=self._next_seq(),
        )
        self._log_and_apply(event)
        # 入库事件本身不携带授权位；新样本默认未授权。若调用方要求入库即
        # 授权，补一条 grant 事件，保证重放后授权状态一致。
        if authorized:
            self.grant(sample_id, version)
        affected = set(windows_t)
        if old is not None:
            affected.update(old.windows)
        return tuple(sorted(affected))

    def _apply_ingest(self, event: IngestEvent) -> None:
        old = self._records.get(event.sample_id)
        if old is not None:
            if _version_key(old.version) == _version_key(event.version):
                # 重放同一条入库事件：内存态已包含，幂等跳过。
                return
            # 换版本：先移出旧版本贡献（仅当旧版本仍获准）。
            if old.authorized:
                self._remove_contribution(old)
        mask = missing_mask(event.features)
        contribution = GroupStat.for_observation(
            mask, event.features, event.response
        )
        record = _VersionRecord(
            person_id=event.person_id,
            version=event.version,
            windows=tuple(event.windows),
            mask=mask,
            contribution=contribution,
            authorized=False,
            seq=event.seq,
        )
        self._records[event.sample_id] = record

    # ------------------------------------------------------------------
    # 授权 / 撤回
    # ------------------------------------------------------------------

    def grant(self, sample_id: str, version: object) -> tuple[str, ...]:
        """授予（或恢复）某样本某版本的采集许可。返回受影响窗口。"""
        _version_key(version)
        event = AuthorizationEvent(
            sample_id=sample_id, version=version,
            action=GRANT, seq=self._next_seq(),
        )
        self._log_and_apply(event)
        record = self._records.get(sample_id)
        if record is None:
            return ()
        return tuple(sorted(record.windows))

    def revoke(self, sample_id: str, version: object) -> tuple[str, ...]:
        """撤回某样本某版本的许可，幂等且可安全迟到/重放。

        只有当 ``version`` 等于该样本当前生效版本且当前确为获准状态时，
        才真正移出贡献；老版本的迟到撤回不会误删新版本样本。
        """
        _version_key(version)
        event = AuthorizationEvent(
            sample_id=sample_id, version=version,
            action=REVOKE, seq=self._next_seq(),
        )
        self._log_and_apply(event)
        record = self._records.get(sample_id)
        if record is None:
            return ()
        return tuple(sorted(record.windows))

    def _apply_auth(self, sample_id: str, version: object,
                    action: str) -> None:
        record = self._records.get(sample_id)
        if record is None:
            # 授权事件先于入库到达（或样本从未入库）：无事可做，
            # 事件仍保留在日志中，重放顺序保证最终状态一致。
            return
        if _version_key(record.version) != _version_key(version):
            # 关键保护：版本不匹配（典型为老版本撤回晚到），绝不触碰
            # 当前新版本样本的贡献。
            return
        if action == GRANT:
            if not record.authorized:
                record.authorized = True
                self._add_contribution(record)
        else:  # REVOKE
            if record.authorized:
                record.authorized = False
                self._remove_contribution(record)
            # 已撤回再撤回：幂等无操作，重放任意次结果相同。

    # ------------------------------------------------------------------
    # 分组贡献的可逆维护
    # ------------------------------------------------------------------

    def _window_groups(self, window: str) -> dict:
        return self._groups.setdefault(window, {})

    def _add_contribution(self, record: _VersionRecord) -> None:
        for window in record.windows:
            groups = self._window_groups(window)
            key = (record.person_id, record.mask)
            target = groups.get(key)
            if target is None:
                # 存入副本，保证各窗口分组与记录贡献互不共享可变状态。
                groups[key] = self._copy_stat(record.contribution)
            else:
                target.add(record.contribution)

    def _remove_contribution(self, record: _VersionRecord) -> None:
        for window in record.windows:
            groups = self._groups.get(window, {})
            key = (record.person_id, record.mask)
            target = groups.get(key)
            if target is None:
                # 状态一致时不会发生；保留防御性判断避免重复扣减。
                continue
            target.subtract(record.contribution)
            if target.n == 0:
                del groups[key]

    @staticmethod
    def _copy_stat(stat: GroupStat) -> GroupStat:
        return GroupStat(
            mask=stat.mask,
            n=stat.n,
            sums=dict(stat.sums),
            response_sum=stat.response_sum,
            quadratics=dict(stat.quadratics),
            cross_xy=dict(stat.cross_xy),
        )

    # ------------------------------------------------------------------
    # 查询与拟合
    # ------------------------------------------------------------------

    def windows(self) -> tuple[str, ...]:
        return tuple(sorted(self._groups.keys()))

    def is_authorized(self, sample_id: str) -> bool:
        record = self._records.get(sample_id)
        return bool(record and record.authorized)

    def active_version(self, sample_id: str) -> object | None:
        record = self._records.get(sample_id)
        return record.version if record is not None else None

    def active_observation_count(self, window: str) -> int:
        return sum(g.n for g in self._groups.get(window, {}).values())

    def group_stats(self, window: str) -> tuple[GroupStat, ...]:
        """运行态可见的归组充分统计量（按人 × 缺失模式，副本）。"""
        return tuple(
            self._copy_stat(g) for g in self._groups.get(window, {}).values()
        )

    def column_means(self, window: str) -> tuple[Fraction, ...]:
        """窗口内仍获准观测的各列均值；全缺列为零；空窗口抛异常。"""
        from .core import column_means

        groups = list(self._groups.get(window, {}).values())
        n_obs = sum(g.n for g in groups)
        if n_obs == 0:
            raise EmptyWindowError(f"窗口 {window!r} 内没有仍获准的观测")
        return column_means(groups, self.n_features, n_obs)

    def fit(self, window: str) -> RidgeModel:
        """拟合窗口模型：均值填补（全缺列补零）→ 含截距正惩罚岭回归。"""
        return fit_ridge(
            list(self._groups.get(window, {}).values()),
            self.n_features,
            self.penalty,
        )

    def predict(self, window: str, features: Sequence[object]) -> Fraction:
        """有理数预测：先拟合窗口模型，再按窗口均值填补缺失后预测。"""
        model = self.fit(window)
        normalized = validate_features(features)
        if len(normalized) != self.n_features:
            raise ValueError(
                f"特征列数应为 {self.n_features}，收到 {len(normalized)}"
            )
        return model.predict(normalized)

    def close(self) -> None:
        if self.journal is not None:
            self.journal.close()

    def __enter__(self) -> "RetractableStore":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
