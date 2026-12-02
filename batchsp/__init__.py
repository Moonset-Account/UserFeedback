"""按超步推进的图批处理引擎：有符号整数边权上的单源最短代价。

公开 API 概览::

    from batchsp import (
        Graph, Edge, PartitionMap,
        Message, DefaultArrivalPolicy, ScriptedArrivalPolicy,
        BarrierSnapshot, Engine,
        solve, Solution,
        FINITE, UNREACHABLE, UNBOUNDED,
    )

模块划分：

* :mod:`batchsp.graph`      不可变图与分片映射
* :mod:`batchsp.transport`  跨超步消息、到达次序策略（含重复投递）
* :mod:`batchsp.engine`     BSP 超步引擎与屏障快照/重新分片
* :mod:`batchsp.shortest_path` 三分类结算、负环见证、有限点最短路
"""

from .graph import Edge, Graph, PartitionMap
from .transport import (
    ArrivalPolicy,
    DefaultArrivalPolicy,
    Message,
    ScriptedArrivalPolicy,
)
from .engine import BarrierSnapshot, Engine
from .shortest_path import (
    FINITE,
    UNBOUNDED,
    UNREACHABLE,
    NegativeCycleWitness,
    Solution,
    VertexResult,
    classify,
    solve,
)

__all__ = [
    "Edge",
    "Graph",
    "PartitionMap",
    "Message",
    "ArrivalPolicy",
    "DefaultArrivalPolicy",
    "ScriptedArrivalPolicy",
    "BarrierSnapshot",
    "Engine",
    "solve",
    "classify",
    "Solution",
    "VertexResult",
    "NegativeCycleWitness",
    "FINITE",
    "UNREACHABLE",
    "UNBOUNDED",
]
