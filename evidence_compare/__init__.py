"""电子存证比对模块（本地离线、纯标准库实现）。

公开入口::

    from evidence_compare import Scenario, compare, compare_dict

    report = compare(scenario)
    data = compare_dict(raw_dict)
"""

from .model import (
    Anchor,
    Block,
    ComparisonOptions,
    Declaration,
    Edge,
    FootnoteFragment,
    Locator,
    Scenario,
    ScenarioError,
)
from .matcher import ComparisonReport, compare, compare_dict
from .render import render_html, render_markdown, report_to_json

__all__ = [
    "Anchor",
    "Block",
    "ComparisonOptions",
    "Declaration",
    "Edge",
    "FootnoteFragment",
    "Locator",
    "Scenario",
    "ScenarioError",
    "ComparisonReport",
    "compare",
    "compare_dict",
    "render_html",
    "render_markdown",
    "report_to_json",
]

__version__ = "1.0.0"
