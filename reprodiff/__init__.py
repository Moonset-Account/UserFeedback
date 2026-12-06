"""reprodiff — semantic comparison library for reproducible-build resource packs.

Public API::

    from reprodiff import (
        Package, Catalog, CatalogEntry, FieldSpec, FieldKind, Layout,
        CompareOptions, compare_packages,
    )

    report = compare_packages(left_package, right_package, layout)
    if report.equivalent:
        ...  # only permitted noise (alignment / padding / build time / layout)
    else:
        print(report.first.path_text)
"""

from __future__ import annotations

from .catalog import Catalog, catalog_from_json, load_catalog_file
from .engine import ComparisonEngine, compare, compare_packages
from .model import (
    CompareOptions,
    CycleInfo,
    DiffKind,
    DiffPath,
    DiffReport,
    FieldKind,
    FieldStep,
    FieldSpec,
    IgnoredField,
    Package,
    RootStep,
    SemanticDiff,
    TargetRef,
    TargetStep,
    CatalogEntry,
)
from .report import render_text
from .spec import Layout, field_spec_from_dict, layout_from_json, load_layout_file

__version__ = "1.0.0"

__all__ = [
    # main entry points
    "compare_packages",
    "compare",
    "ComparisonEngine",
    "render_text",
    # packages & catalog
    "Package",
    "Catalog",
    "CatalogEntry",
    "TargetRef",
    "catalog_from_json",
    "load_catalog_file",
    # fields & layouts
    "FieldSpec",
    "FieldKind",
    "Layout",
    "field_spec_from_dict",
    "layout_from_json",
    "load_layout_file",
    # options & reports
    "CompareOptions",
    "DiffReport",
    "SemanticDiff",
    "DiffPath",
    "DiffKind",
    "RootStep",
    "FieldStep",
    "TargetStep",
    "IgnoredField",
    "CycleInfo",
    "__version__",
]
