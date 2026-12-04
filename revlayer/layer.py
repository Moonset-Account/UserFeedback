"""Forward and inverse of one reversible paired-integer layer."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from .codec import UnpackedRemainders, pack_remainders, unpack_remainders
from .errors import ShapeError
from .spec import LayerSpec, Pair

__all__ = ["LayerCache", "LayerForwardResult", "PartialInverse", "ReversibleLayer"]


def _as_pair(pair: Pair | Sequence[Sequence[int]], *, name: str) -> tuple[tuple[int, ...], tuple[int, ...]]:
    try:
        left, right = pair  # type: ignore[misc]
    except (TypeError, ValueError) as exc:
        raise ShapeError(f"{name} must be a (left, right) pair of integer sequences") from exc
    left_t = tuple(int(v) for v in left)
    right_t = tuple(int(v) for v in right)
    return left_t, right_t


@dataclass(frozen=True)
class LayerCache:
    """Everything this layer needs to undo itself for one sample.

    The only information that is not recoverable from the activation pair
    alone is the floor-division remainder vector; ``packed`` is the tight
    cache blob actually stored.  The input/output activation copies are
    diagnostic records ("每层原激活") used by the runtime report and by
    tests; they are not part of the minimal reversal cache.
    """

    layer_index: int
    layer_name: str
    input_left: tuple[int, ...]
    input_right: tuple[int, ...]
    output_left: tuple[int, ...]
    output_right: tuple[int, ...]
    divided_indices: tuple[int, ...]
    divisors: tuple[int, ...]
    remainders: tuple[int, ...]
    packed: bytes

    @property
    def cache_bytes(self) -> int:
        """Actual number of bytes of the tight remainder cache."""
        return len(self.packed)

    @property
    def input_pair(self) -> Pair:
        return (self.input_left, self.input_right)

    @property
    def output_pair(self) -> Pair:
        return (self.output_left, self.output_right)


@dataclass(frozen=True)
class LayerForwardResult:
    output: Pair
    cache: LayerCache


@dataclass(frozen=True)
class PartialInverse:
    """Result of undoing a layer from a truncated remainder cache.

    ``left`` is the reconstructed pre-layer left half.  Components at
    provably recovered division positions are exact; untouched components
    are exact as well; divided components whose remainder digits were lost
    are represented by ``None`` (their quotient is known but the remainder
    is not).  ``recovered`` is the number of complete remainder digits
    available (a prefix of ``expected``).
    """

    left: tuple[int | None, ...]
    right: tuple[int, ...]
    recovered: int
    expected: int
    complete: bool
    recovered_indices: tuple[int, ...]
    lost_indices: tuple[int, ...]


class ReversibleLayer:
    """A single reversible layer bound to its :class:`LayerSpec`."""

    def __init__(self, spec: LayerSpec, index: int = -1) -> None:
        self.spec = spec
        self.index = index

    @property
    def name(self) -> str:
        return self.spec.name

    def _check_shapes(self, left: Sequence[int], right: Sequence[int]) -> None:
        if len(left) != self.spec.left_dim:
            raise ShapeError(
                f"layer {self.spec.name!r}: left half length {len(left)} != "
                f"left_dim {self.spec.left_dim}"
            )
        if len(right) != self.spec.right_dim:
            raise ShapeError(
                f"layer {self.spec.name!r}: right half length {len(right)} != "
                f"right_dim {self.spec.right_dim}"
            )

    def _check_output_shapes(
        self, output_left: Sequence[int], output_right: Sequence[int]
    ) -> None:
        """Validate a layer OUTPUT pair, whose halves have been swapped.

        After the swap the output left half is the untouched input right
        (length ``right_dim``) and the output right half is the transformed
        input left (length ``left_dim``).
        """
        if len(output_left) != self.spec.right_dim:
            raise ShapeError(
                f"layer {self.spec.name!r}: output left (swapped input right) "
                f"length {len(output_left)} != right_dim {self.spec.right_dim}"
            )
        if len(output_right) != self.spec.left_dim:
            raise ShapeError(
                f"layer {self.spec.name!r}: output right (swapped transformed "
                f"input left) length {len(output_right)} != "
                f"left_dim {self.spec.left_dim}"
            )

    def forward(self, pair: Pair | Sequence[Sequence[int]]) -> LayerForwardResult:
        """Apply affine-add -> specified floor divisions -> swap."""
        left, right = _as_pair(pair, name=f"layer {self.spec.name!r} input")
        self._check_shapes(left, right)
        spec = self.spec

        added = [
            left[i] + spec.affine_component(i, right)
            for i in range(spec.left_dim)
        ]

        transformed = list(added)
        remainders: list[int] = []
        for i, d in zip(spec.divided_indices, spec.divisors):
            # Python floor division: q = a // d, r = a % d, 0 <= r < d,
            # for negative a as well (e.g. -7 // 3 == -3, -7 % 3 == 2).
            q, r = divmod(added[i], d)
            transformed[i] = q
            remainders.append(r)

        packed = pack_remainders(remainders, spec.divisors) if remainders else b""
        output: Pair = (right, tuple(transformed))

        cache = LayerCache(
            layer_index=self.index,
            layer_name=spec.name,
            input_left=left,
            input_right=right,
            output_left=output[0],
            output_right=output[1],
            divided_indices=spec.divided_indices,
            divisors=spec.divisors,
            remainders=tuple(remainders),
            packed=packed,
        )
        return LayerForwardResult(output=output, cache=cache)

    def inverse(
        self,
        output_pair: Pair | Sequence[Sequence[int]],
        remainders: Sequence[int] | LayerCache | UnpackedRemainders,
    ) -> Pair:
        """Undo swap -> division (with remainders) -> affine addition.

        ``remainders`` may be the aligned digit sequence, a
        :class:`LayerCache`, or an :class:`UnpackedRemainders` result.
        """
        output_left, output_right = _as_pair(
            output_pair, name=f"layer {self.spec.name!r} output"
        )
        self._check_output_shapes(output_left, output_right)

        if isinstance(remainders, LayerCache):
            digits = remainders.remainders
        elif isinstance(remainders, UnpackedRemainders):
            if not remainders.complete:
                raise ValueError(
                    "cannot fully invert from a truncated UnpackedRemainders; "
                    "use partial_inverse or strict unpacking"
                )
            digits = remainders.digits
        else:
            digits = tuple(int(r) for r in remainders)

        spec = self.spec
        expected = len(spec.divided_indices)
        if len(digits) != expected:
            raise ShapeError(
                f"layer {spec.name!r}: got {len(digits)} remainders, expected {expected}"
            )

        # Undo the swap: original right half is the current left half;
        # the divided/transformed left half is the current right half.
        original_right = output_left
        transformed_left = list(output_right)

        # Undo floor divisions: added[i] = q_i * d_i + r_i.
        for i, d, r in zip(spec.divided_indices, spec.divisors, digits):
            q = transformed_left[i]
            transformed_left[i] = q * d + r

        # Undo the affine addition componentwise.
        original_left = [
            transformed_left[i] - spec.affine_component(i, original_right)
            for i in range(spec.left_dim)
        ]
        return (tuple(original_left), tuple(original_right))

    def inverse_from_packed(
        self,
        output_pair: Pair | Sequence[Sequence[int]],
        packed: bytes,
        *,
        strict: bool = True,
    ) -> Pair:
        """Unpack the tight cache and fully invert; raise if truncated."""
        decoded = unpack_remainders(
            packed, len(self.spec.divided_indices), self.spec.divisors, strict=strict
        )
        return self.inverse(output_pair, decoded)

    def partial_inverse(
        self,
        output_pair: Pair | Sequence[Sequence[int]],
        decoded: UnpackedRemainders,
    ) -> PartialInverse:
        """Reconstruct every component that a (possibly truncated) cache proves.

        The first ``decoded.recovered`` divided indices (sorted order) have
        their exact pre-division values restored; all non-divided components
        are exact; later divided components are ``None``.
        """
        output_left, output_right = _as_pair(
            output_pair, name=f"layer {self.spec.name!r} output"
        )
        self._check_output_shapes(output_left, output_right)
        spec = self.spec
        original_right = output_left
        transformed_left = list(output_right)

        recovered_indices = spec.divided_indices[: decoded.recovered]
        lost_indices = spec.divided_indices[decoded.recovered :]
        recovered_set = set(recovered_indices)

        restored_added: list[int | None] = list(transformed_left)
        for i, d, r in zip(
            spec.divided_indices[: decoded.recovered],
            spec.divisors[: decoded.recovered],
            decoded.digits,
        ):
            restored_added[i] = transformed_left[i] * d + r

        left: list[int | None] = []
        for i in range(spec.left_dim):
            if i in lost_indices:
                left.append(None)
            else:
                # For recovered divided indices restored_added[i] is exact;
                # for untouched indices it is the quotient (= added).
                assert restored_added[i] is not None
                left.append(restored_added[i] - spec.affine_component(i, original_right))

        return PartialInverse(
            left=tuple(left),
            right=tuple(original_right),
            recovered=decoded.recovered,
            expected=decoded.expected,
            complete=decoded.complete,
            recovered_indices=tuple(recovered_indices),
            lost_indices=tuple(lost_indices),
        )
