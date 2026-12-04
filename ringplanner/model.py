"""规格数据模型、JSON 解析与严格校验。

所有输入都是纯数据（dict/list/int/str），本模块不执行任何外部代码。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

#: 题面规定的候选中间项数量上限。
MAX_CANDIDATE_ITEMS = 12

_OPS = ("rotate", "mask", "add")


class PlanSpecError(ValueError):
    """输入规格不合法（结构、取值或引用错误）。"""


class CandidateLimitExceeded(PlanSpecError):
    """候选产生式数量超过题面允许的 12 个。"""


def _as_int(value: Any, what: str) -> int:
    """把 JSON 整数（含布尔，布尔按 0/1）转为 ``int``；拒绝浮点/字符串。"""
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    raise PlanSpecError(f"{what} 必须是整数，收到 {type(value).__name__}: {value!r}")


def _as_nonempty_str(value: Any, what: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise PlanSpecError(f"{what} 必须是非空字符串，收到 {value!r}")
    return value


@dataclass(frozen=True)
class RotationKey:
    """一个已授权轮换钥。

    ``shift`` 是有符号槽位移；约定 ``rotate(v, shift)[i] = v[(i-shift) mod n]``，
    即下标 ``j`` 的值移动到 ``(j + shift) mod n`` 槽。
    """

    name: str
    shift: int

    def effective_shift(self, n_slots: int) -> int:
        return self.shift % n_slots


@dataclass(frozen=True)
class Production:
    """一条候选产生式（一个候选中间项的一种实现）。

    * ``kind == "rotate"``：``refs`` 恰有一项，引用 ``key`` 指向的授权轮换钥；
    * ``kind == "mask"``：``refs`` 恰有一项，``mask`` 是长度 ``n_slots`` 的 0/1 序列；
    * ``kind == "add"``：``refs`` 至少一项，逐槽求和。
    """

    pid: str
    target: str
    kind: str
    refs: tuple[str, ...]
    key: str | None = None
    mask: tuple[int, ...] | None = None
    stated_shift: int | None = None
    note: str = ""

    @property
    def rotation_count(self) -> int:
        """该产生式执行一次所使用的轮换次数。

        每个 rotate 产生式恰好应用一个授权轮换钥，计 1 次；mask/add 计 0。
        同一目标在一个计划中只选一个实现、只执行一次，因此共享中间项不会
        重复计轮换。
        """
        return 1 if self.kind == "rotate" else 0

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {
            "id": self.pid,
            "target": self.target,
            "op": self.kind,
            "refs": list(self.refs),
        }
        if self.kind == "rotate":
            d["key"] = self.key
            if self.stated_shift is not None:
                d["shift"] = self.stated_shift
        if self.kind == "mask":
            d["mask"] = list(self.mask or ())
        if self.note:
            d["note"] = self.note
        return d


@dataclass(frozen=True)
class OutputCheck:
    """一条公开输出契约：命名结果向量 ``target`` 的 ``slot`` 槽必须等于
    以输入槽变量为基的整数线性和 ``coefficients``（长度 n_slots）。"""

    target: str
    slot: int
    coefficients: tuple[int, ...]


@dataclass(frozen=True)
class Spec:
    """完整规划规格。"""

    n_slots: int
    input_name: str
    rotation_keys: tuple[RotationKey, ...]
    productions: tuple[Production, ...]
    outputs: tuple[OutputCheck, ...]
    name: str = "spec"

    @property
    def key_by_name(self) -> dict[str, RotationKey]:
        return {k.name: k for k in self.rotation_keys}

    @property
    def target_names(self) -> frozenset[str]:
        return frozenset(p.target for p in self.productions)

    def to_dict(self) -> dict[str, Any]:
        return spec_to_dict(self)


def spec_from_dict(data: Mapping[str, Any]) -> Spec:
    """从纯数据字典构造并校验 :class:`Spec`。

    校验失败一律抛 :class:`PlanSpecError`；本函数不做任何代码执行。
    """
    if not isinstance(data, Mapping):
        raise PlanSpecError("规格顶层必须是 JSON 对象")

    name = str(data.get("name", "spec"))
    n_slots = _as_int(data.get("n_slots"), "n_slots")
    if n_slots < 1:
        raise PlanSpecError("n_slots 必须 >= 1")

    input_name = _as_nonempty_str(
        data.get("input_name", data.get("input", "ct")), "input/input_name"
    )

    raw_keys = data.get("rotation_keys", [])
    if not isinstance(raw_keys, list):
        raise PlanSpecError("rotation_keys 必须是列表")
    keys: list[RotationKey] = []
    seen_key_names: set[str] = set()
    for i, kd in enumerate(raw_keys):
        if not isinstance(kd, Mapping):
            raise PlanSpecError(f"rotation_keys[{i}] 必须是对象")
        kname = _as_nonempty_str(kd.get("name"), f"rotation_keys[{i}].name")
        if kname in seen_key_names:
            raise PlanSpecError(f"轮换钥名称重复: {kname!r}")
        seen_key_names.add(kname)
        kshift = _as_int(kd.get("shift"), f"rotation_keys[{i}].shift")
        keys.append(RotationKey(name=kname, shift=kshift))
    key_map = {k.name: k for k in keys}

    raw_prods = data.get("productions", [])
    if not isinstance(raw_prods, list):
        raise PlanSpecError("productions 必须是列表")
    productions: list[Production] = []
    seen_pids: set[str] = set()
    target_names: set[str] = set()
    for i, pd_ in enumerate(raw_prods):
        if not isinstance(pd_, Mapping):
            raise PlanSpecError(f"productions[{i}] 必须是对象")
        pid = _as_nonempty_str(pd_.get("id", pd_.get("pid")), f"productions[{i}].id")
        if pid in seen_pids:
            raise PlanSpecError(f"产生式 id 重复: {pid!r}")
        seen_pids.add(pid)

        target = _as_nonempty_str(pd_.get("target"), f"产生式 {pid}.target")
        if target == input_name:
            raise PlanSpecError(
                f"产生式 {pid} 的目标 {target!r} 与根输入名 {input_name!r} 冲突；"
                "根向量不可被重新定义"
            )
        target_names.add(target)

        kind = str(pd_.get("op", pd_.get("kind", "")))
        if kind not in _OPS:
            raise PlanSpecError(
                f"产生式 {pid} 的 op={kind!r} 非法，只允许 {_OPS}"
            )

        raw_refs = pd_.get("refs")
        if raw_refs is None and "ref" in pd_:
            raw_refs = [pd_["ref"]]
        if not isinstance(raw_refs, list) or not raw_refs:
            raise PlanSpecError(f"产生式 {pid} 必须提供非空 refs 列表")
        refs = tuple(
            _as_nonempty_str(r, f"产生式 {pid} 的 ref[{j}]")
            for j, r in enumerate(raw_refs)
        )

        key_name: str | None = None
        mask: tuple[int, ...] | None = None
        stated_shift: int | None = None

        if kind == "rotate":
            if len(refs) != 1:
                raise PlanSpecError(f"rotate 产生式 {pid} 必须恰好引用 1 个命名项")
            key_name = pd_.get("key", pd_.get("rotation_key"))
            key_name = _as_nonempty_str(key_name, f"rotate 产生式 {pid}.key")
            if key_name not in key_map:
                raise PlanSpecError(
                    f"产生式 {pid} 引用了未授权/不存在的轮换钥 {key_name!r}；"
                    f"已授权钥: {sorted(key_map)}"
                )
            if "shift" in pd_ and pd_["shift"] is not None:
                stated_shift = _as_int(pd_["shift"], f"产生式 {pid}.shift")
                if stated_shift % n_slots != key_map[key_name].effective_shift(n_slots):
                    raise PlanSpecError(
                        f"产生式 {pid} 声明 shift={stated_shift} 与钥 "
                        f"{key_name!r} 的 shift={key_map[key_name].shift} 不一致"
                    )
            if "mask" in pd_:
                raise PlanSpecError(f"rotate 产生式 {pid} 不允许携带 mask")
        elif kind == "mask":
            if len(refs) != 1:
                raise PlanSpecError(f"mask 产生式 {pid} 必须恰好引用 1 个命名项")
            raw_mask = pd_.get("mask")
            if not isinstance(raw_mask, list) or len(raw_mask) != n_slots:
                raise PlanSpecError(
                    f"mask 产生式 {pid} 的 mask 必须是长度 {n_slots} 的列表"
                )
            bits: list[int] = []
            for j, b in enumerate(raw_mask):
                bi = _as_int(b, f"mask {pid}[{j}]")
                if bi not in (0, 1):
                    raise PlanSpecError(
                        f"mask 产生式 {pid} 的第 {j} 位={bi} 不是 0/1"
                    )
                bits.append(bi)
            mask = tuple(bits)
            if "key" in pd_ or "shift" in pd_:
                raise PlanSpecError(f"mask 产生式 {pid} 不允许携带轮换参数")
        else:  # add
            if "mask" in pd_ or "key" in pd_ or "shift" in pd_:
                raise PlanSpecError(f"add 产生式 {pid} 不允许携带 mask/轮换参数")

        note = str(pd_.get("note", ""))
        productions.append(
            Production(
                pid=pid,
                target=target,
                kind=kind,
                refs=refs,
                key=key_name,
                mask=mask,
                stated_shift=stated_shift,
                note=note,
            )
        )

    # 引用名必须是根输入或某个候选目标（依赖无环由规划时拓扑排序/环检测保证）。
    known_names = {input_name} | target_names
    for p in productions:
        for r in p.refs:
            if r not in known_names:
                raise PlanSpecError(
                    f"产生式 {p.pid} 引用了未命名/未提供的中间项 {r!r}；"
                    "每一步只能引用根输入或已定义的候选目标"
                )

    raw_outputs = data.get("outputs", [])
    if not isinstance(raw_outputs, list) or not raw_outputs:
        raise PlanSpecError("outputs 必须是非空列表")
    outputs: list[OutputCheck] = []
    seen_slots: dict[str, set[int]] = {}
    for i, od in enumerate(raw_outputs):
        if not isinstance(od, Mapping):
            raise PlanSpecError(f"outputs[{i}] 必须是对象")
        target = _as_nonempty_str(od.get("target"), f"outputs[{i}].target")
        if target not in known_names:
            raise PlanSpecError(
                f"公开输出 {i} 的目标 {target!r} 既不是根输入也不是候选产生式目标"
            )
        slot = _as_int(od.get("slot"), f"outputs[{i}].slot")
        if not 0 <= slot < n_slots:
            raise PlanSpecError(
                f"outputs[{i}] 的 slot={slot} 越界（n_slots={n_slots}）"
            )
        coeff_raw = od.get("coefficients", od.get("sum"))
        if not isinstance(coeff_raw, list) or len(coeff_raw) != n_slots:
            raise PlanSpecError(
                f"outputs[{i}] (target={target}, slot={slot}) 的 coefficients "
                f"必须是长度 {n_slots} 的整数列表"
            )
        coeff = tuple(_as_int(c, f"outputs[{i}].coefficients[{j}]")
                      for j, c in enumerate(coeff_raw))
        slots = seen_slots.setdefault(target, set())
        if slot in slots:
            raise PlanSpecError(
                f"同一目标 {target!r} 的槽位 {slot} 出现了多个公开输出契约"
            )
        slots.add(slot)
        outputs.append(OutputCheck(target=target, slot=slot, coefficients=coeff))

    return Spec(
        n_slots=n_slots,
        input_name=input_name,
        rotation_keys=tuple(keys),
        productions=tuple(productions),
        outputs=tuple(outputs),
        name=name,
    )


def spec_to_dict(spec: Spec) -> dict[str, Any]:
    """把 :class:`Spec` 序列化为可 JSON 化的纯数据字典。"""
    return {
        "name": spec.name,
        "n_slots": spec.n_slots,
        "input": spec.input_name,
        "rotation_keys": [
            {"name": k.name, "shift": k.shift} for k in spec.rotation_keys
        ],
        "productions": [p.to_dict() for p in spec.productions],
        "outputs": [
            {
                "target": o.target,
                "slot": o.slot,
                "coefficients": list(o.coefficients),
            }
            for o in spec.outputs
        ],
    }


def load_spec(path: str | Path) -> Spec:
    """从 UTF-8 JSON 文件读取规格；读取/解析错误包装为 :class:`PlanSpecError`。"""
    p = Path(path)
    try:
        text = p.read_text(encoding="utf-8")
    except OSError as exc:
        raise PlanSpecError(f"无法读取规格文件 {p}: {exc}") from exc
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise PlanSpecError(f"规格 JSON 解析失败（{p}）: {exc}") from exc
    return spec_from_dict(data)
