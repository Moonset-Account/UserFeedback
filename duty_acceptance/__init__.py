"""协议验收库：带弃权的有限份额公开协议与班次概率界。

本库对一个至多四方、一到两轮公开、其中指定一方可以在看到此前公开
结果后弃权的协议建模，并以精确分数（:class:`fractions.Fraction`）返回
指定班次发生概率的下界与上界，以及两套可按观察历史重放的确定性策略。

公开 API：

* :class:`Action` —— 策略动作（开启 / 弃权）。
* :class:`Publication` —— 一次公开（值与弃权标记）。
* :class:`Observation` —— 指定方在决策点可见的信息（自身份额与历史）。
* :class:`WorldRun` —— 一个份额世界及其公开逐轨迹。
* :class:`ProtocolSpec` —— 协议输入（联合分布、轮次顺序、替代值、班次表）。
* :class:`Bounds` / :class:`Strategy` / :class:`ReplayResult` —— 结果类型。
* :func:`solve` —— 求解最小/最大班次概率与两套策略。
* :func:`replay` —— 用给定策略在全部世界上重放。

设计约束（对应题面）：

1. 诚实方总是照实开启，公开自身份额、``abstained=False``。
2. 指定方在每个公开点依据（自身份额，此前已公开的值与弃权标记）决定
   开启或弃权；同一可见历史必须做同一决定 —— 策略以 :class:`Observation`
   为键，天然保证该一致性。
3. 弃权时只公布替代值并置 ``abstained=True``，份额不公开、不改变。
4. 跨轮沿用同一份额，即同一方在每一轮公开的真实份额相同。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from fractions import Fraction
from typing import (
    Any,
    Callable,
    Mapping,
    Sequence,
    TypeAlias,
)

__all__ = [
    "Action",
    "Publication",
    "Observation",
    "WorldRun",
    "ProtocolSpec",
    "Bounds",
    "Strategy",
    "ReplayResult",
    "solve",
    "replay",
]

Share: TypeAlias = Any
Party: TypeAlias = Any


class Action(Enum):
    """指定方在一个决策点可采取的动作。"""

    OPEN = "open"
    ABSTAIN = "abstain"


@dataclass(frozen=True)
class Publication:
    """一次公开的内容。

    :param party: 公开方。
    :param value: 公开数值（弃权时为替代值）。
    :param abstained: 是否为弃权公开。
    """

    party: Party
    value: Any
    abstained: bool


@dataclass(frozen=True)
class Observation:
    """指定方在决策点掌握的全部信息。

    :param own_share: 指定方在该份额世界中的自身份额（跨轮不变）。
    :param history: 此前所有公开（含值与弃权标记），按公开顺序。
    """

    own_share: Any
    history: tuple[Publication, ...] = ()


@dataclass(frozen=True)
class WorldRun:
    """单个份额世界上的一次完整重放。

    :param shares: 该世界中各方份额。
    :param probability: 该世界的联合概率（精确分数）。
    :param transcript: 全部公开（按轮次与轮内顺序）。
    :param shift: 班次表在完整公开轨迹上的判定结果。
    """

    shares: Mapping[Party, Share]
    probability: Fraction
    transcript: tuple[Publication, ...]
    shift: Any


@dataclass(frozen=True)
class Strategy:
    """一套确定性观察策略。

    :param name: 策略名（如 ``"max"`` / ``"min"``）。
    :param policy: 观察历史到动作的映射；相同 :class:`Observation`
        键必然得到相同动作，满足“同一可见历史同一决定”。
    """

    name: str
    policy: Mapping[Observation, Action]

    def action_at(self, observation: Observation) -> Action:
        try:
            return self.policy[observation]
        except KeyError:
            raise KeyError(
                "策略未覆盖该观察历史，无法重放；该历史在求解时不可达。"
            ) from None


@dataclass(frozen=True)
class Bounds:
    """指定班次概率的精确分数上下界与重放结果。"""

    target_shift: Any
    minimum_probability: Fraction
    maximum_probability: Fraction
    min_strategy: Strategy
    max_strategy: Strategy
    min_replay: tuple[WorldRun, ...]
    max_replay: tuple[WorldRun, ...]

    @property
    def lower_bound(self) -> Fraction:
        return self.minimum_probability

    @property
    def upper_bound(self) -> Fraction:
        return self.maximum_probability


@dataclass(frozen=True)
class ReplayResult:
    """重放聚合结果。"""

    runs: tuple[WorldRun, ...]
    target_shift: Any
    target_probability: Fraction


@dataclass(frozen=True)
class ProtocolSpec:
    """协议的完整输入描述。

    :param joint_distribution: 份额联合分布，键为按 ``parties`` 顺序排列的
        份额元组，值为非负精确分数概率；零概率项可省略，总概率必须为 1。
    :param parties: 参与方名称（1–4 个）。
    :param rounds: 一到两轮，每轮是 ``parties`` 的一个排列，给出公开顺序。
    :param abstaining_party: 唯一可弃权的指定方。
    :param replacement_value: 弃权时公布的替代值。
    :param shift_table: 输入完整公开轨迹，返回班次判定结果的函数。
    :param target_shift: 需要统计概率的班次。
    """

    joint_distribution: Mapping[tuple[Any, ...], Fraction]
    parties: tuple[Party, ...]
    rounds: tuple[tuple[Party, ...], ...]
    abstaining_party: Party
    replacement_value: Any
    shift_table: Callable[[tuple[Publication, ...]], Any]
    target_shift: Any

    @classmethod
    def create(
        cls,
        joint_distribution: Mapping[tuple[Any, ...], Fraction],
        parties: Sequence[Party],
        rounds: Sequence[Sequence[Party]],
        abstaining_party: Party,
        replacement_value: Any,
        shift_table: Callable[[tuple[Publication, ...]], Any],
        target_shift: Any,
    ) -> "ProtocolSpec":
        """带完整校验地构造协议规格。"""
        parties = tuple(parties)
        if not (1 <= len(parties) <= 4):
            raise ValueError("参与方数量必须在 1 到 4 之间。")
        if len(set(parties)) != len(parties):
            raise ValueError("参与方名称必须互不相同。")
        if not (1 <= len(rounds) <= 2):
            raise ValueError("轮次数量必须为 1 或 2。")
        round_tuples: list[tuple[Party, ...]] = []
        for rnd in rounds:
            r = tuple(rnd)
            if sorted(r, key=lambda p: parties.index(p)) != sorted(
                parties, key=lambda p: parties.index(p)
            ) or len(r) != len(parties) or set(r) != set(parties):
                raise ValueError("每一轮都必须是全部参与方的一个排列。")
            round_tuples.append(r)
        if abstaining_party not in parties:
            raise ValueError("弃权指定方必须是参与方之一。")
        if not callable(shift_table):
            raise TypeError("shift_table 必须可调用。")
        _ensure_hashable(replacement_value, "replacement_value")
        for p in parties:
            _ensure_hashable(p, "参与方名称")

        total = Fraction(0)
        normalized: dict[tuple[Any, ...], Fraction] = {}
        if not isinstance(joint_distribution, Mapping):
            raise TypeError("joint_distribution 必须为映射。")
        for shares, prob in joint_distribution.items():
            if isinstance(shares, str) or not isinstance(shares, tuple):
                raise TypeError("联合分布的键必须是份额元组。")
            if len(shares) != len(parties):
                raise ValueError("每个份额元组的长度必须与参与方数量一致。")
            if isinstance(prob, float):
                raise TypeError(
                    "概率必须是精确有理数（int 或 Fraction），不接受 float。"
                )
            if not isinstance(prob, (int, Fraction)):
                raise TypeError("概率必须是非负的 int 或 Fraction。")
            prob_f = Fraction(prob)
            if prob_f < 0:
                raise ValueError("概率不能为负。")
            for s in shares:
                _ensure_hashable(s, "份额")
            if prob_f > 0:
                normalized[shares] = prob_f
                total += prob_f
        if total != 1:
            raise ValueError(f"联合分布概率之和必须为 1，当前为 {total}。")

        return cls(
            joint_distribution=normalized,
            parties=parties,
            rounds=tuple(round_tuples),
            abstaining_party=abstaining_party,
            replacement_value=replacement_value,
            shift_table=shift_table,
            target_shift=target_shift,
        )


def _ensure_hashable(value: Any, what: str) -> None:
    try:
        hash(value)
    except TypeError as exc:
        raise TypeError(f"{what} 必须可哈希。") from exc


# --------------------------------------------------------------------------- #
# 求解
# --------------------------------------------------------------------------- #


def _flat_steps(
    spec: ProtocolSpec,
) -> tuple[tuple[int, Party], ...]:
    """把轮次顺序展平为 ``(轮号, 公开方)`` 序列。"""
    return tuple(
        (round_index, party)
        for round_index, rnd in enumerate(spec.rounds)
        for party in rnd
    )


def _select_candidate(
    candidates: Sequence[tuple[Fraction, Action, dict[Observation, Action]]],
    mode: str,
) -> tuple[Fraction, Action, dict[Observation, Action]]:
    """在 (命中概率, 动作, 子树策略) 候选中按模式选优。

    只比较标量概率，不依赖候选容器（含 dict）的可比较性；
    概率相等时确定性地优先 :data:`Action.OPEN`。
    """
    chosen = candidates[0]
    for cand in candidates[1:]:
        cand_value, cand_action, _ = cand
        chosen_value, chosen_action, _ = chosen
        if cand_value == chosen_value:
            # 平局：OPEN 优先。两者同为 OPEN/ABSTAIN 时保留先选者。
            if cand_action is Action.OPEN and chosen_action is Action.ABSTAIN:
                chosen = cand
        elif mode == "max" and cand_value > chosen_value:
            chosen = cand
        elif mode == "min" and cand_value < chosen_value:
            chosen = cand
    return chosen


def solve(spec: ProtocolSpec) -> Bounds:
    """求解指定班次概率的精确分数上下界及两套策略。

    算法：把协议展开成决策树。指定方在每个决策点按
    （自身份额，此前公开的值与弃权标记）分组，每组只做一个决定，
    从而强制“同一可见历史同一决定”。对每组枚举开启 / 弃权，
    以期望命中班次的概率为目标，分别取最小与最大（后向递推）。
    """
    if not isinstance(spec, ProtocolSpec):
        raise TypeError("solve 接收 ProtocolSpec。")

    steps = _flat_steps(spec)
    worlds: list[tuple[Fraction, dict[Party, Any]]] = []
    for shares, prob in spec.joint_distribution.items():
        worlds.append((prob, dict(zip(spec.parties, shares))))

    def evaluate(mode: str) -> tuple[Fraction, dict[Observation, Action]]:
        def recurse(
            bucket: list[tuple[Fraction, dict[Party, Any], tuple[Publication, ...]]],
            step_index: int,
        ) -> tuple[Fraction, dict[Observation, Action]]:
            if step_index == len(steps):
                hit = Fraction(0)
                for prob, shares, transcript in bucket:
                    if spec.shift_table(transcript) == spec.target_shift:
                        hit += prob
                return hit, {}

            _round_index, party = steps[step_index]
            if party != spec.abstaining_party:
                # 诚实方：照实开启。
                advanced = [
                    (
                        prob,
                        shares,
                        transcript
                        + (
                            Publication(
                                party=party,
                                value=shares[party],
                                abstained=False,
                            ),
                        ),
                    )
                    for prob, shares, transcript in bucket
                ]
                return recurse(advanced, step_index + 1)

            # 指定方决策点：按可见历史分组。
            groups: dict[
                tuple[Any, tuple[Publication, ...]],
                list[tuple[Fraction, dict[Party, Any], tuple[Publication, ...]]],
            ] = {}
            for prob, shares, transcript in bucket:
                key = (shares[spec.abstaining_party], transcript)
                groups.setdefault(key, []).append((prob, shares, transcript))

            total = Fraction(0)
            # 各观察分支的局部策略向上合并；不同分支的 Observation 键
            # 因历史不同而互不冲突，绝不能互相覆写。
            merged_policy: dict[Observation, Action] = {}
            for (own_share, history), members in groups.items():
                candidates: list[tuple[Fraction, Action, dict[Observation, Action]]] = []
                for action in (Action.OPEN, Action.ABSTAIN):
                    advanced: list[
                        tuple[Fraction, dict[Party, Any], tuple[Publication, ...]]
                    ] = []
                    for prob, shares, transcript in members:
                        if action is Action.OPEN:
                            pub = Publication(
                                party=party,
                                value=shares[party],
                                abstained=False,
                            )
                        else:
                            pub = Publication(
                                party=party,
                                value=spec.replacement_value,
                                abstained=True,
                            )
                        advanced.append((prob, shares, transcript + (pub,)))
                    value, child_policy = recurse(advanced, step_index + 1)
                    candidates.append((value, action, child_policy))
                best_value, best_action, best_child = _select_candidate(
                    candidates, mode
                )
                observation = Observation(own_share=own_share, history=history)
                # 子树策略先并入，再写入当前节点：同层兄弟组的
                # Observation 键互不相同，而当前节点键不可能出现在子树中
                # （子树历史必然更长）。冲突即说明分组不变量被破坏。
                for child_obs, child_action in best_child.items():
                    if child_obs in merged_policy:
                        if merged_policy[child_obs] != child_action:
                            raise AssertionError(  # pragma: no cover
                                "策略键冲突：同一观察历史出现不同决定。"
                            )
                    else:
                        merged_policy[child_obs] = child_action
                merged_policy[observation] = best_action
                total += best_value
            return total, merged_policy

        initial = [(prob, shares, ()) for prob, shares in worlds]
        return recurse(initial, 0)

    max_value, max_policy = evaluate("max")
    min_value, min_policy = evaluate("min")

    max_strategy = Strategy(name="max", policy=dict(max_policy))
    min_strategy = Strategy(name="min", policy=dict(min_policy))
    max_replay = replay(spec, max_strategy).runs
    min_replay = replay(spec, min_strategy).runs

    return Bounds(
        target_shift=spec.target_shift,
        minimum_probability=min_value,
        maximum_probability=max_value,
        min_strategy=min_strategy,
        max_strategy=max_strategy,
        min_replay=min_replay,
        max_replay=max_replay,
    )


def replay(spec: ProtocolSpec, strategy: Strategy) -> ReplayResult:
    """用给定策略在全部份额世界上确定性重放。

    :raises KeyError: 策略缺少某个可达观察历史时抛出。
    """
    if not isinstance(spec, ProtocolSpec):
        raise TypeError("replay 接收 ProtocolSpec。")
    if not isinstance(strategy, Strategy):
        raise TypeError("strategy 必须是 Strategy。")

    runs: list[WorldRun] = []
    hit = Fraction(0)
    for shares_tuple, prob in spec.joint_distribution.items():
        shares = dict(zip(spec.parties, shares_tuple))
        transcript: list[Publication] = []
        for rnd in spec.rounds:
            for party in rnd:
                if party == spec.abstaining_party:
                    obs = Observation(
                        own_share=shares[spec.abstaining_party],
                        history=tuple(transcript),
                    )
                    action = strategy.action_at(obs)
                    if action is Action.OPEN:
                        pub = Publication(
                            party=party,
                            value=shares[party],
                            abstained=False,
                        )
                    elif action is Action.ABSTAIN:
                        pub = Publication(
                            party=party,
                            value=spec.replacement_value,
                            abstained=True,
                        )
                    else:  # pragma: no cover - 防御性分支
                        raise ValueError(f"未知动作：{action!r}")
                else:
                    pub = Publication(
                        party=party,
                        value=shares[party],
                        abstained=False,
                    )
                transcript.append(pub)
        transcript_tuple = tuple(transcript)
        shift = spec.shift_table(transcript_tuple)
        if shift == spec.target_shift:
            hit += prob
        runs.append(
            WorldRun(
                shares=shares,
                probability=prob,
                transcript=transcript_tuple,
                shift=shift,
            )
        )

    return ReplayResult(
        runs=tuple(runs),
        target_shift=spec.target_shift,
        target_probability=hit,
    )
