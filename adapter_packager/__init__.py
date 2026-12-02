"""Offline deployment packager for low-rank adapters sharing a base.

Public API::

    from adapter_packager import (
        Rational, Adapter, LayerSpec, SharedGroup,
        pack, Bundle, load_bundle, serve, reference_output,
        shared_dimension, diagnose_group,
        IndependentDirections, UnfitColumn, InsufficientSlots, PackingError,
    )
"""

from .rational import Rational
from .linalg import (
        ColumnBasis,
        IndependentDirections,
        InsufficientSlots,
        PackingError,
        UnfitColumn,
        linear_combination,
        rank,
        select_independent_columns,
        solve_in_span,
)
from .model import Adapter, LayerSpec, normalize_transpose
from .pack import (
        Bundle,
        GroupPlan,
        LayerPlan,
        SharedGroup,
        diagnose_group,
        pack,
        shared_dimension,
)
from .runtime import (
        AdapterOutput,
        LoadedBundle,
        load_bundle,
        reference_output,
        serve,
)
from .codec import (
        bundle_from_dict,
        bundle_from_json,
        bundle_to_dict,
        bundle_to_json,
)

__all__ = [
        "Rational",
        "ColumnBasis",
        "IndependentDirections",
        "InsufficientSlots",
        "PackingError",
        "UnfitColumn",
        "linear_combination",
        "rank",
        "select_independent_columns",
        "solve_in_span",
        "Adapter",
        "LayerSpec",
        "normalize_transpose",
        "Bundle",
        "GroupPlan",
        "LayerPlan",
        "SharedGroup",
        "diagnose_group",
        "pack",
        "shared_dimension",
        "AdapterOutput",
        "LoadedBundle",
        "load_bundle",
        "reference_output",
        "serve",
        "bundle_from_dict",
        "bundle_from_json",
        "bundle_to_dict",
        "bundle_to_json",
]
