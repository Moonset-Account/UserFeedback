"""Exact probability cross-check for small trees.

This module is the "精确概率核对入口": it enumerates **every branch** of
the block decoder's stochastic decision tree for two small rational trees
and weights each output sequence by its exact ``Fraction`` probability.

Two distributions are produced and compared:

* :func:`exact_decoder_distribution` -- the exact law of the implemented
  block algorithm (draft categorical -> ratio acceptance -> positive
  residual correction on first rejection -> target bonus after a full
  block -> next block), with early termination at the terminator and a
  hard ``max_len`` output cap;
* :func:`target_autoregressive_distribution` -- the reference law of the
  target tree alone, ``P(t_0..t_{n-1}) = prod p_target(t_i | t_<i)``, with
  the same terminator stopping rule and length cap.

The speculative-decoding theorem says the two are identical exactly (the
accept/reject/residual kernel preserves the target marginal at every emitted
position).  The comparison is done with :class:`fractions.Fraction` only.

Zero-probability branches are iterated explicitly (their weights are zero)
and early termination is represented by sequences ending in the terminator.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

from .rational import Fraction, ZERO, positive_residual, residual_mass
from .trees import TokenTree

Distribution = dict[tuple[int, ...], Fraction]


@dataclass
class DistributionReport:
    """Result of :func:`verify_small_tree`."""

    max_len: int
    terminator: int
    decoder_distribution: Distribution
    target_distribution: Distribution
    matches: bool
    total_decoder_mass: Fraction
    total_target_mass: Fraction
    only_in_decoder: dict[tuple[int, ...], Fraction] = field(default_factory=dict)
    only_in_target: dict[tuple[int, ...], Fraction] = field(default_factory=dict)
    differing: dict[tuple[int, ...], tuple[Fraction, Fraction]] = field(default_factory=dict)
    zero_target_entries: int = 0
    zero_draft_entries: int = 0

    def summary(self) -> str:
        lines = [
            f"max_len={self.max_len} terminator={self.terminator}",
            f"zero-prob entries in trees: target={self.zero_target_entries} "
            f"draft={self.zero_draft_entries}",
            f"decoder sequences={len(self.decoder_distribution)} "
            f"mass={self.total_decoder_mass}",
            f"target  sequences={len(self.target_distribution)} "
            f"mass={self.total_target_mass}",
            f"exact match: {self.matches}",
        ]
        if not self.matches:
            for seq, (d, t) in sorted(self.differing.items()):
                lines.append(f"  diff {seq}: decoder={d} target={t}")
            for seq, w in sorted(self.only_in_decoder.items()):
                lines.append(f"  only decoder {seq}: {w}")
            for seq, w in sorted(self.only_in_target.items()):
                lines.append(f"  only target {seq}: {w}")
        return "\n".join(lines)


# -- reference target law ---------------------------------------------------

def target_autoregressive_distribution(
    target: TokenTree,
    terminator: int,
    max_len: int,
) -> Distribution:
    """Exact distribution of target-only autoregressive output up to ``max_len``.

    Sequences ending in ``terminator`` are complete early-stopped outputs
    (the terminator token is included).  Sequences of length ``max_len``
    without a terminator are the capped prefixes.
    """
    if max_len < 1:
        raise ValueError("max_len must be >= 1")
    masses: dict[tuple[int, ...], Fraction] = defaultdict(lambda: ZERO)

    def walk(prefix: tuple[int, ...], weight: Fraction) -> None:
        dist = target.distribution(prefix)
        for token, prob in dist.items():
            p = Fraction(prob)
            if p == ZERO:
                # Explicit zero-probability branch: enumerated as a tree entry
                # but carries no mass and is never traversed.
                continue
            seq = prefix + (int(token),)
            w = weight * p
            if int(token) == int(terminator):
                masses[seq] += w
            elif len(seq) >= max_len:
                masses[seq] += w
            else:
                walk(seq, w)

    walk((), Fraction(1, 1))
    # Drop any accidentally zero-weight keys (defensive; with the skip above
    # there should be none).
    return {seq: w for seq, w in masses.items() if w != ZERO}


# -- exact law of the block decoder -----------------------------------------

def exact_decoder_distribution(
    target: TokenTree,
    draft: TokenTree,
    draft_len: int,
    terminator: int,
    max_len: int,
) -> Distribution:
    """Weighted branch enumeration of the exact block decoder up to ``max_len``.

    This mirrors :class:`~block_decoder.decoder.BlockDecoder`'s state machine
    but expands every random decision into branches carrying exact weights:

    * draft token ``t`` at context ``c`` has weight ``q_draft(t|c)``;
    * acceptance of ``t`` has weight ``min(1, p/q)`` (exact);
    * rejection has weight ``1 - min(1, p/q)``;
    * correction token ``c`` has conditional weight
      ``max(p(c)-q(c),0) / Z`` with ``Z = sum max(p-q,0)``;
    * full-block bonus token has weight ``p_target(c|prefix)``.

    Blocks chain on the emitted prefix; stopping rules match the decoder.
    """
    draft_len = int(draft_len)
    if draft_len < 1:
        raise ValueError("draft_len must be >= 1")
    if max_len < 1:
        raise ValueError("max_len must be >= 1")
    term = int(terminator)
    masses: dict[tuple[int, ...], Fraction] = defaultdict(lambda: ZERO)

    def record(seq: tuple[int, ...], weight: Fraction) -> None:
        masses[seq] += weight

    def emit(seq: tuple[int, ...], weight: Fraction, continue_fn) -> None:
        """Central emission rule: terminator / cap terminate, else continue."""
        if weight == ZERO:
            return
        if seq and seq[-1] == term:
            record(seq, weight)
        elif len(seq) >= max_len:
            record(seq, weight)
        else:
            continue_fn(seq, weight)

    def run_block(cur: tuple[int, ...], weight: Fraction) -> None:
        """Enumerate one block whose confirmed prefix so far is ``cur``."""

        def slot(i: int, cur_seq: tuple[int, ...], w: Fraction) -> None:
            q_dist = draft.distribution(cur_seq)
            for draft_token, q_raw in q_dist.items():
                q = Fraction(q_raw)
                dt = int(draft_token)
                if q == ZERO:
                    # Zero draft mass: this branch is never proposed.
                    continue
                p = target.prob(cur_seq, dt)
                # Exact accept/reject branch weights.
                if p >= q:
                    accept_w = Fraction(1, 1)
                    reject_w = ZERO
                else:
                    accept_w = p / q
                    reject_w = (q - p) / q
                proposed_w = w * q  # draft proposal weight

                # --- acceptance branch ---
                w_accept = proposed_w * accept_w
                if w_accept != ZERO:
                    seq_after = cur_seq + (dt,)

                    def after_accept(seq: tuple[int, ...], ww: Fraction, i=i, dt=dt) -> None:
                        if dt == term:
                            # emit() would also catch this; handled uniformly:
                            record(seq, ww)
                            return
                        if i + 1 >= draft_len:
                            # Whole block passed: one bonus target draw.
                            bonus_dist = target.distribution(seq)
                            for bonus_token, pb_raw in bonus_dist.items():
                                pb = Fraction(pb_raw)
                                bt = int(bonus_token)
                                bonus_seq = seq + (bt,)
                                emit(
                                    bonus_seq,
                                    ww * pb,
                                    lambda s, x: run_block(s, x),
                                )
                        else:
                            slot(i + 1, seq, ww)

                    emit(seq_after, w_accept, after_accept)

                # --- first-rejection branch -> positive residual correction ---
                w_reject = proposed_w * reject_w
                if w_reject != ZERO:
                    p_dist = target.distribution(cur_seq)
                    q_node = draft.distribution(cur_seq)
                    residual = positive_residual(p_dist, q_node)
                    z = residual_mass(residual)
                    if z == ZERO:
                        # Mathematically unreachable on a true rejection.
                        raise RuntimeError(
                            f"zero residual mass after rejection at prefix {cur_seq} token {dt}"
                        )
                    for corr_token, r_raw in residual.items():
                        r = Fraction(r_raw)
                        ct = int(corr_token)
                        corr_seq = cur_seq + (ct,)
                        corr_w = w_reject * (r / z)

                        def after_correct(seq: tuple[int, ...], ww: Fraction) -> None:
                            # Block ends after the correction; next block starts.
                            run_block(seq, ww)

                        emit(corr_seq, corr_w, after_correct)

        slot(0, cur, weight)

    run_block((), Fraction(1, 1))
    return {seq: w for seq, w in masses.items() if w != ZERO}


def _count_zero_entries(tree: TokenTree) -> int:
    return sum(
        1 for node in tree.tables.values() for p in node.values() if Fraction(p) == ZERO
    )


# -- comparison entry point --------------------------------------------------

def verify_small_tree(
    target: TokenTree,
    draft: TokenTree,
    draft_len: int,
    terminator: int,
    max_len: int,
) -> DistributionReport:
    """Compute both exact distributions and return a detailed comparison.

    This is the public "精确概率核对入口".  Use :func:`assert_matches` for a
    test-friendly assertion or :func:`main` for a command-line demo.
    """
    decoder_dist = {
        k: v for k, v in exact_decoder_distribution(
            target, draft, draft_len, terminator, max_len
        ).items() if v != ZERO
    }
    target_dist = {
        k: v for k, v in target_autoregressive_distribution(
            target, terminator, max_len
        ).items() if v != ZERO
    }

    d_keys = set(decoder_dist)
    t_keys = set(target_dist)
    only_decoder = {k: decoder_dist[k] for k in sorted(d_keys - t_keys)}
    only_target = {k: target_dist[k] for k in sorted(t_keys - d_keys)}
    differing: dict[tuple[int, ...], tuple[Fraction, Fraction]] = {}
    for key in sorted(d_keys & t_keys):
        if decoder_dist[key] != target_dist[key]:
            differing[key] = (decoder_dist[key], target_dist[key])

    matches = not only_decoder and not only_target and not differing
    return DistributionReport(
        max_len=max_len,
        terminator=int(terminator),
        decoder_distribution=decoder_dist,
        target_distribution=target_dist,
        matches=matches,
        total_decoder_mass=sum(decoder_dist.values(), ZERO),
        total_target_mass=sum(target_dist.values(), ZERO),
        only_in_decoder=only_decoder,
        only_in_target=only_target,
        differing=differing,
        zero_target_entries=_count_zero_entries(target),
        zero_draft_entries=_count_zero_entries(draft),
    )


def assert_distribution_matches(
    target: TokenTree,
    draft: TokenTree,
    draft_len: int,
    terminator: int,
    max_len: int,
) -> DistributionReport:
    """Like :func:`verify_small_tree` but raises :class:`AssertionError` on mismatch."""
    report = verify_small_tree(target, draft, draft_len, terminator, max_len)
    if not report.matches:
        raise AssertionError(
            "exact decoder distribution does not match target autoregressive distribution\n"
            + report.summary()
        )
    return report


# -- built-in demo / CLI entry ----------------------------------------------

def _demo_trees() -> tuple[TokenTree, TokenTree, int, int]:
    """Tiny synthetic fixture exercising zero branches and early termination.

    Vocabulary: 0=A, 1=B, 2=END (terminator).  Probabilities are exact
    sixths so every branch is easy to audit by hand.
    """
    target = TokenTree(
        "target-demo",
        {
            (): {0: Fraction(2, 6), 1: Fraction(2, 6), 2: Fraction(2, 6)},
            (0,): {0: Fraction(2, 6), 1: Fraction(2, 6), 2: Fraction(2, 6)},
            (1,): {0: Fraction(1, 6), 1: Fraction(4, 6), 2: Fraction(1, 6)},
            (2,): {2: Fraction(1, 1)},  # already terminated; node exists for completeness
            (0, 0): {0: Fraction(1, 3), 1: Fraction(1, 3), 2: Fraction(1, 3)},
            (0, 1): {0: Fraction(1, 3), 1: Fraction(1, 3), 2: Fraction(1, 3)},
            (1, 0): {0: Fraction(1, 3), 1: Fraction(1, 3), 2: Fraction(1, 3)},
            (1, 1): {0: Fraction(1, 6), 1: Fraction(4, 6), 2: Fraction(1, 6)},
        },
    )
    draft = TokenTree(
        "draft-demo",
        {
            (): {0: Fraction(3, 6), 1: Fraction(1, 6), 2: Fraction(2, 6)},
            (0,): {0: Fraction(2, 6), 1: Fraction(3, 6), 2: Fraction(1, 6)},
            (1,): {0: Fraction(2, 6), 1: Fraction(3, 6), 2: Fraction(1, 6)},
            (2,): {2: Fraction(1, 1)},
            (0, 0): {0: Fraction(1, 2), 1: Fraction(1, 3), 2: Fraction(1, 6)},
            (0, 1): {0: Fraction(1, 2), 1: Fraction(1, 3), 2: Fraction(1, 6)},
            (1, 0): {0: Fraction(1, 2), 1: Fraction(1, 3), 2: Fraction(1, 6)},
            (1, 1): {0: Fraction(2, 6), 1: Fraction(3, 6), 2: Fraction(1, 6)},
        },
    )
    return target, draft, 2, 2


def main(argv: list[str] | None = None) -> int:
    import argparse

    from .synthetic import paired_synthetic_trees

    parser = argparse.ArgumentParser(
        description="Exact branch-weighted probability check for the block decoder."
    )
    parser.add_argument("--max-len", type=int, default=4, help="maximum output length")
    parser.add_argument("--draft-len", type=int, default=2, help="draft block length")
    parser.add_argument("--vocab", type=int, default=3, help="vocabulary size")
    args = parser.parse_args(argv)

    # Complete deterministic trees are deep enough for every branch touched
    # within max_len + one block; terminator is the last token id.
    target, draft = paired_synthetic_trees(
        vocab_size=args.vocab, max_depth=args.max_len + args.draft_len + 2
    )
    terminator = args.vocab - 1
    report = verify_small_tree(
        target, draft, args.draft_len, terminator, args.max_len
    )
    print(report.summary())
    print("\nDecoder exact distribution:")
    for seq in sorted(report.decoder_distribution):
        print(f"  {seq!r:>14}  {report.decoder_distribution[seq]}")
    print("\nTarget autoregressive distribution:")
    for seq in sorted(report.target_distribution):
        print(f"  {seq!r:>14}  {report.target_distribution[seq]}")
    return 0 if report.matches else 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
