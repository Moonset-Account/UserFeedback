"""Offline acceptance library for redacted documents across projections.

Typical use::

    from redact_accept import load_json_file, evaluate

    scene = load_json_file("fixtures/kitchen_sink.json")
    report = evaluate(scene)
    for page in report.pages:
        print(page.page_id, page.projection, page.boundary)

See ``README.md`` for the dataset schema.
"""

from .engine import (
    Chain,
    ChainStep,
    PageReport,
    Report,
    build_chain,
    evaluate,
    evaluate_page,
    layer_page_matrix,
    page_to_projection,
    projection_space_covers,
    visible_region,
)
from .geometry import (
    Affine,
    GeometryError,
    Rect,
    is_integral,
    subtract,
    subtract_many,
    total_area,
)
from .model import (
    PREVIEW,
    PRINT,
    PROJECTIONS,
    TEXT,
    Cover,
    Field,
    Layer,
    Notice,
    Page,
    SchemaError,
    Scene,
    TextItem,
    load_dataset,
    load_json_file,
)

__all__ = [
    "PREVIEW",
    "PRINT",
    "TEXT",
    "PROJECTIONS",
    "Affine",
    "Rect",
    "GeometryError",
    "SchemaError",
    "is_integral",
    "subtract",
    "subtract_many",
    "total_area",
    "Cover",
    "Field",
    "Layer",
    "Notice",
    "Page",
    "Scene",
    "TextItem",
    "load_dataset",
    "load_json_file",
    "Chain",
    "ChainStep",
    "Report",
    "PageReport",
    "build_chain",
    "evaluate",
    "evaluate_page",
    "layer_page_matrix",
    "page_to_projection",
    "projection_space_covers",
    "visible_region",
]

__version__ = "1.0.0"
