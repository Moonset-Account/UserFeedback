"""mtu_attribution —— 只走已登记路径的离线 MTU 故障归因库。

公开 API 见模块顶层导出。典型用法::

    from mtu_attribution import (
        AttributionInput, Edge, Path, ProbeRecord, Observation, analyze,
    )

    inp = AttributionInput(edges=[...], paths=[...], records=[...])
    result = analyze(inp)
    if result.consistent:
        for bounds in result.edge_bounds: ...
        for fault in result.faults: ...
    else:
        for contradiction in result.contradictions: ...
"""

from .models import (
    AttributionInput,
    AttributionResult,
    BoundEvidence,
    Contradiction,
    Edge,
    EdgeBounds,
    FaultAttribution,
    InvalidInput,
    Observation,
    Path,
    ProbeRecord,
)
from .solver import (
    CODE_BOUND_CONFLICT,
    CODE_NO_REJECTION_LITERAL,
    DEFAULT_NODE_CAP,
    SearchLimitExceeded,
    analyze,
    effective_wire_sizes,
)

__all__ = [
    "AttributionInput",
    "AttributionResult",
    "BoundEvidence",
    "CODE_BOUND_CONFLICT",
    "CODE_NO_REJECTION_LITERAL",
    "Contradiction",
    "DEFAULT_NODE_CAP",
    "Edge",
    "EdgeBounds",
    "FaultAttribution",
    "InvalidInput",
    "Observation",
    "Path",
    "ProbeRecord",
    "SearchLimitExceeded",
    "analyze",
    "effective_wire_sizes",
]
