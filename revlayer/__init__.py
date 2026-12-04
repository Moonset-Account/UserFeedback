"""revlayer — reversible runtime for paired integer activations.

The package implements the layer described in the task:

1. add an integer affine function of the right half to the left half
   (``left <- left + W @ right + b``);
2. floor-divide specified left components by positive divisors, keeping
   Python's floor-division convention for negative values and packing the
   non-negative remainders tightly by the divisor radix;
3. swap the two halves.

The runtime supports per-sample pause, batch reordering, layer-by-layer
reverse restoration, per-layer original-activation reporting and exact
cache byte accounting.  Truncated caches decode only the provable prefix and
are bounded to each sample's own record, so adjacent samples' remainders can
never be filled in.

Public API
----------
Core types:
    LayerSpec, DivisionSpec, ReversibleLayer, LayerCache, LayerForwardResult
Runtime:
    BatchRuntime, SampleState, CacheBundle, RuntimeReport
Packing:
    pack_remainders, unpack_remainders, UnpackedRemainders,
    CacheBuffer, CacheEntry, build_cache_buffer, radix_width
Synthetic validation data:
    build_demo_layers, make_batch, make_sample, reference_forward,
    reference_inverse
Errors:
    RevLayerError, SpecError, ShapeError, CacheError,
    TruncatedCacheError, SampleError, UnknownSampleError,
    SampleExistsError, PausedSampleError, ReorderError
"""
from __future__ import annotations

from .codec import (
    CacheBuffer,
    CacheEntry,
    UnpackedRemainders,
    build_cache_buffer,
    pack_remainders,
    radix_width,
    unpack_remainders,
)
from .errors import (
    CacheError,
    PausedSampleError,
    ReorderError,
    RevLayerError,
    SampleError,
    SampleExistsError,
    ShapeError,
    SpecError,
    TruncatedCacheError,
    UnknownSampleError,
)
from .layer import (
    LayerCache,
    LayerForwardResult,
    PartialInverse,
    ReversibleLayer,
)
from .runtime import BatchRuntime, CacheBundle, RuntimeReport, SampleState
from .spec import DivisionSpec, LayerSpec, Pair
from .synthetic import (
    build_demo_layers,
    make_batch,
    make_sample,
    reference_forward,
    reference_inverse,
)

__version__ = "0.1.0"

__all__ = [
    # spec
    "LayerSpec",
    "DivisionSpec",
    "Pair",
    # layer
    "ReversibleLayer",
    "LayerCache",
    "LayerForwardResult",
    "PartialInverse",
    # runtime
    "BatchRuntime",
    "SampleState",
    "CacheBundle",
    "RuntimeReport",
    # codec
    "pack_remainders",
    "unpack_remainders",
    "UnpackedRemainders",
    "CacheBuffer",
    "CacheEntry",
    "build_cache_buffer",
    "radix_width",
    # synthetic
    "build_demo_layers",
    "make_batch",
    "make_sample",
    "reference_forward",
    "reference_inverse",
    # errors
    "RevLayerError",
    "SpecError",
    "ShapeError",
    "CacheError",
    "TruncatedCacheError",
    "SampleError",
    "UnknownSampleError",
    "SampleExistsError",
    "PausedSampleError",
    "ReorderError",
    "__version__",
]
