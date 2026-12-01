"""Exact enumeration of the printed-card distributions.

All probabilities are exact ``fractions.Fraction`` values.  The enumeration
is exhaustive over the finite random choices of a generation rule:

* one independent candidate draw per secret pixel (weighted candidate table);
* the permutation draw(s): one shared permutation for the whole batch in
  ``"shared"`` mode, or one independent permutation per pixel in
  ``"independent"`` mode.

The returned observation for one custodian is the COMPLETE card: the
concatenation of every secret pixel's permuted ``m``-microcell block, in
row-major pixel order.  This is what makes the checker sensitive to
cross-pixel correlation induced by a shared permutation — single-cell
marginals can be identical while the whole-card joint distribution differs.
"""

from __future__ import annotations

import itertools
from fractions import Fraction
from typing import Iterator

from .model import GenerationRule, Observation

ZERO = Fraction(0, 1)
ONE = Fraction(1, 1)

# A joint distribution maps (card_a_observation, card_b_observation) to the
# exact probability of that printed pair.
JointDistribution = dict[tuple[Observation, Observation], Fraction]
CardDistribution = dict[Observation, Fraction]


def permute_block(block: Observation, perm: Observation) -> Observation:
    """Apply slot permutation ``perm``.

    The output slot ``j`` receives the pre-permutation slot ``perm[j]``
    (``printed[j] = block[perm[j]]``).  Since the permutation distribution is
    uniform over all permutations (or an explicit permutation list), the exact
    direction convention only matters for deterministic hand-built fixtures
    whose permutation list is given explicitly.
    """
    return tuple(block[j] for j in perm)


def _positive_options(rule: GenerationRule, pattern: Observation, pixel_index: int):
    color = pattern[pixel_index]
    table = rule.pixel_rules[pixel_index].tables[color]
    return [
        (cand.weight, cand.card_a, cand.card_b)
        for cand in table
        if cand.weight > 0
    ]


def _validate_pattern(rule: GenerationRule, pattern) -> Observation:
    pattern = tuple(int(b) for b in pattern)
    if any(b not in (0, 1) for b in pattern):
        raise ValueError("secret pattern may only contain 0/1 bits")
    if len(pattern) != rule.n_pixels:
        raise ValueError(
            f"pattern length {len(pattern)} != rule pixel count {rule.n_pixels}"
        )
    return pattern


def build_joint_card_distribution(
    rule: GenerationRule, pattern: Observation | Sequence[int]
) -> JointDistribution:
    """Enumerate the exact joint distribution of the two printed cards.

    Returns a dict keyed by ``(card_a_bits, card_b_bits)`` with exact
    probabilities (aggregated over random choices that yield the same pair).
    """
    pattern = _validate_pattern(rule, pattern)
    n = rule.n_pixels
    m = rule.microcells
    joint: JointDistribution = {}

    if rule.permutation_mode == "shared":
        # One global permutation for the whole batch; candidate choices are
        # independent across pixels.
        option_lists = [_positive_options(rule, pattern, i) for i in range(n)]
        for combo in itertools.product(*option_lists):
            candidate_prob = ONE
            a_blocks: list[Observation] = []
            b_blocks: list[Observation] = []
            for weight, a_block, b_block in combo:
                candidate_prob *= weight
                a_blocks.append(a_block)
                b_blocks.append(b_block)
            for perm_index, perm in enumerate(rule.permutations):
                perm_prob = rule.permutation_weights[perm_index]
                card_a = tuple(
                    bit
                    for block in a_blocks
                    for bit in permute_block(block, perm)
                )
                card_b = tuple(
                    bit
                    for block in b_blocks
                    for bit in permute_block(block, perm)
                )
                key = (card_a, card_b)
                joint[key] = joint.get(key, ZERO) + candidate_prob * perm_prob
        return joint

    # independent mode: each pixel draws its own candidate and its own
    # permutation; build the per-pixel joint block distribution and
    # convolve the independent pixels.
    pixel_block_dists: list[list[tuple[tuple[Observation, Observation], Fraction]]] = []
    for i in range(n):
        block_dist: dict[tuple[Observation, Observation], Fraction] = {}
        for weight, a_block, b_block in _positive_options(rule, pattern, i):
            for perm_index, perm in enumerate(rule.permutations):
                perm_prob = rule.permutation_weights[perm_index]
                key = (permute_block(a_block, perm), permute_block(b_block, perm))
                contribution = weight * perm_prob
                block_dist[key] = block_dist.get(key, ZERO) + contribution
        pixel_block_dists.append(list(block_dist.items()))

    joint = {}

    def _convolve(
        pixel_index: int,
        acc_a: list[int],
        acc_b: list[int],
        probability: Fraction,
    ) -> None:
        if pixel_index == n:
            key = (tuple(acc_a), tuple(acc_b))
            joint[key] = joint.get(key, ZERO) + probability
            return
        for (block_a, block_b), block_prob in pixel_block_dists[pixel_index]:
            _convolve(
                pixel_index + 1,
                acc_a + list(block_a),
                acc_b + list(block_b),
                probability * block_prob,
            )

    _convolve(0, [], [], ONE)
    return joint


def build_card_distribution(
    rule: GenerationRule,
    pattern: Observation | Sequence[int],
    custodian: str = "A",
) -> CardDistribution:
    """Exact whole-card distribution observed by one custodian.

    ``custodian`` is ``"A"`` (first share / card one) or ``"B"``.
    """
    if custodian not in ("A", "B"):
        raise ValueError(f"custodian must be 'A' or 'B', got {custodian!r}")
    joint = build_joint_card_distribution(rule, pattern)
    slot = 0 if custodian == "A" else 1
    dist: CardDistribution = {}
    for (card_a, card_b), probability in joint.items():
        observation = card_a if slot == 0 else card_b
        dist[observation] = dist.get(observation, ZERO) + probability
    return dist


def iter_distribution(dist: CardDistribution) -> Iterator[tuple[Observation, Fraction]]:
    """Deterministically ordered ``(observation, probability)`` items."""
    for observation in sorted(dist):
        yield observation, dist[observation]


def position_marginals(dist: CardDistribution, total_cells: int) -> list[Fraction]:
    """Marginal probability ``P(cell_k == black/1)`` for every card cell.

    This is the "single-cell edge distribution" used in the mandated
    cross-check: two secret patterns can have identical marginals at every
    microcell while their whole-card joint distributions differ because of a
    shared batch permutation.
    """
    if total_cells < 0:
        raise ValueError("total_cells must be non-negative")
    marginals = [ZERO for _ in range(total_cells)]
    for observation, probability in dist.items():
        if len(observation) != total_cells:
            raise ValueError(
                f"observation length {len(observation)} != total_cells {total_cells}"
            )
        for k, bit in enumerate(observation):
            if bit == 1:
                marginals[k] += probability
    return marginals


def distribution_mass(dist: CardDistribution) -> Fraction:
    """Sum of all probabilities (should be exactly 1 for a valid rule)."""
    return sum(dist.values(), ZERO)
