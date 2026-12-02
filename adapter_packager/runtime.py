"""Server-side loading and serving from a packed bundle.

The server loads shared bases plus each layer's narrow coefficients and never
merges the base model weights.  For a batch of input vectors expressed as
``X`` (``input_dim x m``, one column per example) it computes
``base @ coefficients @ X`` exactly; this equals the sum of the individual
adapter outputs computed the ordinary way.
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from typing import Dict, List, Sequence, Tuple

from .linalg import Matrix, matrix, multiply, shape, zeros
from .model import LayerSpec
from .pack import Bundle, LayerPlan
from .rational import NumberLike


@dataclass(frozen=True)
class AdapterOutput:
    """Served output for one layer plus provenance used by tests."""

    layer: str
    group: str
    slots: int
    input_dim: int
    output: Tuple[Tuple[Fraction, ...], ...]

    def matrix(self) -> Matrix:
        return [list(row) for row in self.output]


class LoadedBundle:
    """A bundle materialised into server load order, ready for serving."""

    def __init__(self, bundle: Bundle) -> None:
        self._bundle = bundle
        self._bases: Dict[str, Matrix] = {}
        self._coefficients: Dict[str, Matrix] = {}
        self._layer_meta: Dict[str, LayerPlan] = {}
        self._load_log: List[Tuple[str, str, int]] = []
        for group in bundle.groups:
            self._bases[group.name] = group.base_matrix()
            self._load_log.append(("group", group.name, group.dimension))
            for layer in group.layers:
                self._coefficients[layer.name] = layer.coefficient_matrix()
                self._layer_meta[layer.name] = layer
                self._load_log.append(("layer", layer.name, layer.input_dim))

    # -- introspection -----------------------------------------------------
    @property
    def bundle(self) -> Bundle:
        return self._bundle

    @property
    def load_order(self) -> Tuple[Tuple[str, str, int], ...]:
        """Chronological load sequence as ``(kind, name, size)`` entries."""
        return tuple(self._load_log)

    @property
    def layer_names(self) -> Tuple[str, ...]:
        return self._bundle.layer_order

    def base(self, group_name: str) -> Matrix:
        return self._bases[group_name]

    def coefficients(self, layer_name: str) -> Matrix:
        return self._coefficients[layer_name]

    def plan(self, layer_name: str) -> LayerPlan:
        return self._layer_meta[layer_name]

    # -- serving -----------------------------------------------------------
    def serve(
            self,
            layer_name: str,
            inputs: Sequence[Sequence[NumberLike]],
    ) -> AdapterOutput:
        """Serve one layer.

        ``inputs`` is ``input_dim x m``: each row is one feature, each column
        one input vector.  This matches factor orientation so that every
        adapter computes ``A @ B @ X`` in the reference path as well.
        """
        plan = self._layer_meta[layer_name]
        x = matrix(inputs)
        if shape(x)[0] != plan.input_dim:
            raise ValueError(
                    f"layer {layer_name!r} expects {plan.input_dim} feature "
                    f"row(s), got shape {shape(x)}"
            )
        base = self._bases[plan.group]
        coefficients = self._coefficients[layer_name]
        if not base:
            # Zero-dimensional shared base: every layer difference is exactly
            # zero, so serving must produce a zero output of the same shape.
            output = zeros(plan.width, shape(x)[1])
        else:
            output = multiply(base, multiply(coefficients, x))
        return AdapterOutput(
                layer=layer_name,
                group=plan.group,
                slots=len(plan.slot_coefficients),
                input_dim=plan.input_dim,
                output=tuple(tuple(v for v in row) for row in output),
        )

    def serve_batch(
            self,
            inputs: Sequence[Sequence[NumberLike]],
    ) -> Dict[str, AdapterOutput]:
        """Serve every loaded layer against the same input batch."""
        return {name: self.serve(name, inputs) for name in self.layer_names}


def load_bundle(bundle: Bundle) -> LoadedBundle:
    if not isinstance(bundle, Bundle):
        raise TypeError("load_bundle expects a Bundle produced by pack()")
    return LoadedBundle(bundle)


def serve(
        bundle: Bundle,
        layer_name: str,
        inputs: Sequence[Sequence[NumberLike]],
) -> AdapterOutput:
    """Convenience: load a bundle once and serve a single layer."""
    return load_bundle(bundle).serve(layer_name, inputs)


def reference_output(
        layers: Sequence[LayerSpec],
        layer_name: str,
        inputs: Sequence[Sequence[NumberLike]],
) -> Matrix:
    """Reference path: sum each adapter's own output on the same batch."""
    if not layers:
        raise ValueError("at least one layer is required")
    x = matrix(inputs)
    for layer in layers:
        if layer.name == layer_name:
            return layer.stacked_difference(x)
    raise KeyError(f"unknown layer {layer_name!r}")
