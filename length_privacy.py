"""长度隐私核算库（精确有理数实现）。

协议模型
--------
一条记录属于某个消息类别 ``c``，先验为 ``P(c)``；类别 ``c`` 下原始长度 ``l``
服从离散分布 ``P(l|c)``；给定原长 ``l``，填充量 ``p >= 0`` 按填充概率表
``Q(p|l)`` 选取。填充后的总载荷为 ``S = l + p``，再按固定载荷容量 ``M``
分帧，每帧附加帧头开销 ``h``：

* ``S = 0``（空消息）：没有数据帧，观察只有记录结束标记；
* ``S > 0``：帧数 ``n = ceil(S / M)``，前 ``n-1`` 帧为满帧（线上长度
  ``h + M``），最后一帧线上长度 ``h + (S - (n-1) * M)``；
* 每条记录的观察元组末尾都带结束标记 ``END_MARKER``，因此恰好落在整帧
  边界（``S`` 为 ``M`` 的整数倍）的记录也能与更长的前缀记录区分开。

观察者只看到帧线上长度序列与结束标记。所有概率均以
:class:`fractions.Fraction` 精确表示，库拒绝 ``float`` 输入以避免隐式精度损失。

本库只处理调用者提供的小型合成概率表，不采集真实流量、不对接任何目标系统。
"""

from __future__ import annotations

import numbers
from dataclasses import dataclass
from fractions import Fraction
from typing import Any, Hashable, Mapping

__all__ = [
    "END_MARKER",
    "EndMarker",
    "Framing",
    "Configuration",
    "OptimalGuess",
    "Disagreement",
    "ComparisonReport",
    "frame_observation",
    "observation_likelihoods",
    "observation_joint_masses",
    "observation_probabilities",
    "posterior",
    "all_posteriors",
    "path_contributions",
    "optimal_guesses",
    "bayes_success_rate",
    "average_overhead",
    "expected_wire_length",
    "compare_configs",
]

Label = Hashable


class EndMarker:
    """记录结束标记的单例类型。

    帧线上长度都是整数，结束标记使用独立类型的单例，避免与任何帧长混淆。
    """

    _instance: "EndMarker | None" = None

    def __new__(cls) -> "EndMarker":
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __repr__(self) -> str:
        return "END_MARKER"

    def __hash__(self) -> int:
        return hash("length_privacy.EndMarker")

    def __eq__(self, other: object) -> bool:
        return isinstance(other, EndMarker)


END_MARKER = EndMarker()


# ---------------------------------------------------------------------------
# 输入校验工具
# ---------------------------------------------------------------------------

def _fraction(value: Any, where: str) -> Fraction:
    """把精确有理数转换为 Fraction，明确拒绝 float 与布尔值。"""
    if isinstance(value, bool) or not isinstance(value, numbers.Rational):
        raise TypeError(
            f"{where}: 需要精确有理数（int 或 Fraction），实际得到 "
            f"{type(value).__name__}"
        )
    return Fraction(value.numerator, value.denominator)


def _non_negative_int(value: Any, where: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{where}: 需要非负整数，实际得到 {type(value).__name__}")
    if value < 0:
        raise ValueError(f"{where}: 不允许为负数，实际得到 {value}")
    return value


def _positive_int(value: Any, where: str) -> int:
    _non_negative_int(value, where)
    if value <= 0:
        raise ValueError(f"{where}: 需要正整数，实际得到 {value}")
    return value


def _check_probability_map(
    mapping: Mapping[Any, Any], where: str
) -> dict[Any, Fraction]:
    converted = {
        key: _fraction(pr, f"{where}[{key!r}]") for key, pr in mapping.items()
    }
    if not converted:
        raise ValueError(f"{where}: 不能为空")
    for key, pr in converted.items():
        if pr < 0:
            raise ValueError(f"{where}[{key!r}]: 概率不能为负，实际为 {pr}")
    total = sum(converted.values(), Fraction(0))
    if total != 1:
        raise ValueError(f"{where}: 概率之和必须为 1，实际为 {total}")
    return converted


# ---------------------------------------------------------------------------
# 配置数据结构
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Framing:
    """固定分帧参数。

    ``payload_capacity`` 是每帧可承载的最大载荷字节数 ``M``；
    ``header_overhead`` 是每帧帧头开销字节数 ``h``。
    """

    payload_capacity: int
    header_overhead: int

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload_capacity",
            _positive_int(self.payload_capacity, "payload_capacity"),
        )
        object.__setattr__(
            self,
            "header_overhead",
            _non_negative_int(self.header_overhead, "header_overhead"),
        )


@dataclass(frozen=True)
class Configuration:
    """一次长度隐私核算所需的完整配置。

    ``priors``：类别 -> 先验概率（总和为 1）。
    ``length_distributions``：类别 -> {原长: 条件概率}，每个类别内部总和为 1。
    ``padding_table``：原长 -> {填充量: 条件概率}，每个原长行内部总和为 1；
    所有在原长分布中出现的原长都必须有对应行。
    ``framing``：分帧参数。
    """

    name: str
    priors: Mapping[Label, numbers.Rational]
    length_distributions: Mapping[Label, Mapping[int, numbers.Rational]]
    padding_table: Mapping[int, Mapping[int, numbers.Rational]]
    framing: Framing

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name:
            raise TypeError("name 必须是非空字符串")
        if not isinstance(self.framing, Framing):
            raise TypeError("framing 必须是 Framing 实例")

        priors = _check_probability_map(self.priors, "priors")
        for label in priors:
            try:
                hash(label)
            except TypeError as exc:
                raise TypeError(f"类别标签必须可哈希: {label!r}") from exc
        labels = tuple(priors)

        if set(self.length_distributions) != set(labels):
            raise ValueError(
                "length_distributions 的类别集合必须与 priors 完全一致"
            )

        dists: dict[Label, dict[int, Fraction]] = {}
        used_lengths: set[int] = set()
        for label in labels:
            raw_row = self.length_distributions[label]
            row: dict[int, Fraction] = {}
            for length, pr in raw_row.items():
                length = _non_negative_int(length, f"类别 {label!r} 的原始长度")
                row[length] = _fraction(
                    pr, f"类别 {label!r} 原长 {length} 的概率"
                )
            _check_probability_map(row, f"类别 {label!r} 的原长分布")
            dists[label] = row
            used_lengths.update(row)

        table: dict[int, dict[int, Fraction]] = {}
        for length, raw_row in self.padding_table.items():
            length = _non_negative_int(length, "填充概率表的原长")
            row: dict[int, Fraction] = {}
            for pad, pr in raw_row.items():
                pad = _non_negative_int(pad, f"原长 {length} 的填充量")
                row[pad] = _fraction(pr, f"原长 {length} 填充 {pad} 的概率")
            _check_probability_map(row, f"原长 {length} 的填充概率行")
            table[length] = row

        missing = sorted(used_lengths - set(table))
        if missing:
            raise ValueError(f"填充概率表缺少原长行: {missing}")

        object.__setattr__(self, "priors", priors)
        object.__setattr__(self, "length_distributions", dists)
        object.__setattr__(self, "padding_table", table)


# ---------------------------------------------------------------------------
# 分帧与聚合
# ---------------------------------------------------------------------------

def _frame_count(total_payload: int, capacity: int) -> int:
    if total_payload == 0:
        return 0
    return (total_payload + capacity - 1) // capacity


def frame_observation(
    original_length: int, padding: int, framing: Framing
) -> tuple[Any, ...]:
    """返回单条（原长, 填充量）路径产生的可观察帧序列。

    元组元素为各帧线上长度（整数），末尾为 :data:`END_MARKER`；
    空消息返回仅含结束标记的元组。
    """
    original_length = _non_negative_int(original_length, "original_length")
    padding = _non_negative_int(padding, "padding")
    if not isinstance(framing, Framing):
        raise TypeError("framing 必须是 Framing 实例")

    total = original_length + padding
    if total == 0:
        return (END_MARKER,)

    capacity = framing.payload_capacity
    header = framing.header_overhead
    count = _frame_count(total, capacity)
    last_payload = total - (count - 1) * capacity
    full_wire_length = header + capacity
    lengths = [full_wire_length] * (count - 1)
    lengths.append(header + last_payload)
    return tuple(lengths) + (END_MARKER,)


def _validate_observation(observation: Any) -> tuple[Any, ...]:
    if not isinstance(observation, tuple) or not observation:
        raise ValueError("观察必须是非空元组，且以 END_MARKER 结尾")
    if observation[-1] is not END_MARKER:
        raise ValueError("观察的最后一个元素必须是 END_MARKER")
    for wire_length in observation[:-1]:
        if isinstance(wire_length, bool) or not isinstance(wire_length, int):
            raise ValueError("观察中的帧长度必须是整数")
        if wire_length < 0:
            raise ValueError("观察中的帧长度不能为负")
    return observation


def _engine(
    config: Configuration,
) -> tuple[
    dict[tuple[Any, ...], dict[Label, Fraction]],
    dict[tuple[Any, ...], dict[Label, list[tuple[int, int, Fraction]]]],
]:
    """聚合所有路径。

    返回：
      1. 观察 -> 类别 -> 似然 ``P(obs|c)``（同观察的不同路径已合并求和）；
      2. 观察 -> 类别 -> [(原长, 填充量, 路径概率 P(l|c)*Q(p|l)), ...]，
         用于核对路径合并过程。
    """
    labels = tuple(config.priors)
    likelihood: dict[tuple[Any, ...], dict[Label, Fraction]] = {}
    contributions: dict[
        tuple[Any, ...], dict[Label, list[tuple[int, int, Fraction]]]
    ] = {}

    for label in labels:
        for length, length_prob in config.length_distributions[label].items():
            if length_prob == 0:
                continue
            for padding, pad_prob in config.padding_table[length].items():
                if pad_prob == 0:
                    continue
                observation = frame_observation(length, padding, config.framing)
                path_mass = length_prob * pad_prob
                bucket = likelihood.setdefault(
                    observation, {c: Fraction(0) for c in labels}
                )
                bucket[label] += path_mass
                contrib = contributions.setdefault(
                    observation, {c: [] for c in labels}
                )
                contrib[label].append((length, padding, path_mass))

    return likelihood, contributions


# ---------------------------------------------------------------------------
# 概率核算
# ---------------------------------------------------------------------------

def observation_likelihoods(
    config: Configuration,
) -> dict[tuple[Any, ...], dict[Label, Fraction]]:
    """返回每个观察下各类别的似然 ``P(obs|c)``（路径已合并）。"""
    likelihood, _ = _engine(config)
    return {
        obs: {label: dict(per)[label] for label in config.priors}
        for obs, per in likelihood.items()
    }


def observation_joint_masses(
    config: Configuration,
) -> dict[tuple[Any, ...], dict[Label, Fraction]]:
    """返回观察与类别的联合质量 ``P(c) * P(obs|c)``（未归一化）。"""
    likelihood, _ = _engine(config)
    return {
        obs: {
            label: config.priors[label] * per[label]
            for label in config.priors
        }
        for obs, per in likelihood.items()
    }


def observation_probabilities(
    config: Configuration,
) -> dict[tuple[Any, ...], Fraction]:
    """返回每个观察的边缘概率 ``P(obs)``。"""
    joints = observation_joint_masses(config)
    return {
        obs: sum(per.values(), Fraction(0)) for obs, per in joints.items()
    }


def posterior(
    config: Configuration, observation: tuple[Any, ...]
) -> dict[Label, Fraction]:
    """返回给定观察下各类别的后验 ``P(c|obs)``（精确分数，总和为 1）。

    观察在该配置下概率为零时抛出 ``ValueError``。
    """
    _validate_observation(observation)
    likelihood, _ = _engine(config)
    if observation not in likelihood:
        raise ValueError("该观察在此配置下概率为零，无法定义后验")

    joints = {
        label: config.priors[label] * likelihood[observation][label]
        for label in config.priors
    }
    total = sum(joints.values(), Fraction(0))
    return {label: joints[label] / total for label in config.priors}


def all_posteriors(config: Configuration) -> dict[
    tuple[Any, ...], dict[Label, Fraction]
]:
    """返回配置支持的全部观察及其后验分布。"""
    return {
        obs: posterior(config, obs)
        for obs in observation_probabilities(config)
    }


def path_contributions(
    config: Configuration,
    observation: tuple[Any, ...],
    label: Label,
) -> tuple[tuple[int, int, Fraction], ...]:
    """返回某类别下产生指定观察的全部路径贡献。

    每个元素为 ``(原长, 填充量, 路径概率 P(l|c)*Q(p|l))``；
    不同原长或填充但帧序列相同的路径分别列出，其概率之和即合并后的似然。
    """
    _validate_observation(observation)
    if label not in config.priors:
        raise ValueError(f"未知类别: {label!r}")
    _, contributions = _engine(config)
    if observation not in contributions:
        raise ValueError("该观察在此配置下概率为零")
    return tuple(contributions[observation][label])


@dataclass(frozen=True)
class OptimalGuess:
    """单个观察下的贝叶斯最优猜测结果。"""

    observation: tuple[Any, ...]
    guess: Label
    tied_classes: tuple[Label, ...]
    observation_probability: Fraction
    posterior_distribution: dict[Label, Fraction]


def optimal_guesses(
    config: Configuration,
) -> dict[tuple[Any, ...], OptimalGuess]:
    """对每个观察返回后验最大类别（贝叶斯最优单次猜测）。

    并列时按 ``priors`` 的声明顺序确定性地取第一个，全部并列类别记录在
    ``tied_classes`` 中。
    """
    likelihood, _ = _engine(config)
    result: dict[tuple[Any, ...], OptimalGuess] = {}
    for obs, per in likelihood.items():
        joints = {
            label: config.priors[label] * per[label]
            for label in config.priors
        }
        obs_prob = sum(joints.values(), Fraction(0))
        posterior_dist = {
            label: joints[label] / obs_prob for label in config.priors
        }
        best = max(joints.values())
        tied = tuple(label for label in config.priors if joints[label] == best)
        result[obs] = OptimalGuess(
            observation=obs,
            guess=tied[0],
            tied_classes=tied,
            observation_probability=obs_prob,
            posterior_distribution=posterior_dist,
        )
    return result


def bayes_success_rate(config: Configuration) -> Fraction:
    """单次观察猜中类别的整体最优成功率。

    ``sum_obs P(obs) * max_c P(c|obs) = sum_obs max_c P(c) P(obs|c)``，
    以精确分数返回。
    """
    total = Fraction(0)
    for decision in optimal_guesses(config).values():
        total += (
            decision.observation_probability
            * decision.posterior_distribution[decision.guess]
        )
    return total


# ---------------------------------------------------------------------------
# 开销核算
# ---------------------------------------------------------------------------

def average_overhead(config: Configuration) -> Fraction:
    """平均开销期望：填充字节与帧头字节之和 ``E[p + h*n]``。"""
    capacity = config.framing.payload_capacity
    header = config.framing.header_overhead
    total = Fraction(0)
    for label, prior in config.priors.items():
        for length, length_prob in config.length_distributions[label].items():
            for padding, pad_prob in config.padding_table[length].items():
                frames = _frame_count(length + padding, capacity)
                overhead = padding + header * frames
                total += prior * length_prob * pad_prob * overhead
    return total


def expected_wire_length(config: Configuration) -> Fraction:
    """记录线上总字节数期望 ``E[l + p + h*n]``。"""
    capacity = config.framing.payload_capacity
    header = config.framing.header_overhead
    total = Fraction(0)
    for label, prior in config.priors.items():
        for length, length_prob in config.length_distributions[label].items():
            for padding, pad_prob in config.padding_table[length].items():
                frames = _frame_count(length + padding, capacity)
                wire = length + padding + header * frames
                total += prior * length_prob * pad_prob * wire
    return total


# ---------------------------------------------------------------------------
# 两配置对比
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Disagreement:
    """两配置下后验裁决不同的一个具体观察。"""

    observation: tuple[Any, ...]
    guess_a: Label
    guess_b: Label
    tied_classes_a: tuple[Label, ...]
    tied_classes_b: tuple[Label, ...]
    observation_probability_a: Fraction
    observation_probability_b: Fraction
    posterior_a: dict[Label, Fraction]
    posterior_b: dict[Label, Fraction]


@dataclass(frozen=True)
class ComparisonReport:
    """等平均开销两配置的对比报告。"""

    config_a_name: str
    config_b_name: str
    average_overhead_a: Fraction
    average_overhead_b: Fraction
    equal_overhead: bool
    success_rate_a: Fraction
    success_rate_b: Fraction
    disagreements: tuple[Disagreement, ...]
    only_in_a: tuple[tuple[tuple[Any, ...], Fraction], ...]
    only_in_b: tuple[tuple[tuple[Any, ...], Fraction], ...]


def _observation_sort_key(observation: tuple[Any, ...]) -> tuple[str, ...]:
    return tuple(
        f"{type(element).__name__}:{element!r}" for element in observation
    )


def compare_configs(
    config_a: Configuration,
    config_b: Configuration,
    *,
    check_equal_overhead: bool = True,
) -> ComparisonReport:
    """比较两个配置，返回后验裁决不同的具体观察与两边的精确概率。

    两配置必须使用相同的类别集合与相同分帧参数；默认还要求平均开销相等，
    否则抛出 ``ValueError``（可用 ``check_equal_overhead=False`` 显式放宽，
    此时报告中的 ``equal_overhead`` 为 ``False``）。
    """
    if not isinstance(config_a, Configuration) or not isinstance(
        config_b, Configuration
    ):
        raise TypeError("两个参数都必须是 Configuration 实例")
    if set(config_a.priors) != set(config_b.priors):
        raise ValueError("两个配置的类别集合必须一致才能比较后验裁决")
    if config_a.framing != config_b.framing:
        raise ValueError("两个配置必须使用相同的分帧参数才能比较观察")

    overhead_a = average_overhead(config_a)
    overhead_b = average_overhead(config_b)
    if check_equal_overhead and overhead_a != overhead_b:
        raise ValueError(
            "两个配置的平均开销不同: "
            f"{config_a.name}={overhead_a}, {config_b.name}={overhead_b}"
        )

    guesses_a = optimal_guesses(config_a)
    guesses_b = optimal_guesses(config_b)
    obs_a = set(guesses_a)
    obs_b = set(guesses_b)

    disagreements: list[Disagreement] = []
    for obs in sorted(obs_a & obs_b, key=_observation_sort_key):
        decision_a = guesses_a[obs]
        decision_b = guesses_b[obs]
        if decision_a.guess != decision_b.guess:
            disagreements.append(
                Disagreement(
                    observation=obs,
                    guess_a=decision_a.guess,
                    guess_b=decision_b.guess,
                    tied_classes_a=decision_a.tied_classes,
                    tied_classes_b=decision_b.tied_classes,
                    observation_probability_a=decision_a.observation_probability,
                    observation_probability_b=decision_b.observation_probability,
                    posterior_a=dict(decision_a.posterior_distribution),
                    posterior_b=dict(decision_b.posterior_distribution),
                )
            )

    only_in_a = tuple(
        (obs, guesses_a[obs].observation_probability)
        for obs in sorted(obs_a - obs_b, key=_observation_sort_key)
    )
    only_in_b = tuple(
        (obs, guesses_b[obs].observation_probability)
        for obs in sorted(obs_b - obs_a, key=_observation_sort_key)
    )

    return ComparisonReport(
        config_a_name=config_a.name,
        config_b_name=config_b.name,
        average_overhead_a=overhead_a,
        average_overhead_b=overhead_b,
        equal_overhead=(overhead_a == overhead_b),
        success_rate_a=bayes_success_rate(config_a),
        success_rate_b=bayes_success_rate(config_b),
        disagreements=tuple(disagreements),
        only_in_a=only_in_a,
        only_in_b=only_in_b,
    )
