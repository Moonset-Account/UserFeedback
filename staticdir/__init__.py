"""staticdir —— 归档库静态对象目录的构建与查询模块。

基于 3-均匀超图剥离（peeling）的最小完美目录：

* 每个对象键经给定规则映射到三个顶点（一条边）；
* 逐条删除度数为 1 的顶点所关联的边，记录删除顺序；
* 逆序给顶点赋值，使每条边三个顶点值之和模 n 恰好指向该键的槽位；
* 剥离后仍成环的 2-核边无法被赋值，放入有容量上限的旁表；
* 主表与旁表合计恰好占用等于键数 n 的结果槽；
* 多个候选种子中选择旁表（核心）最小的可行种子，全部不可行时保留旧目录；
* 磁盘格式可重新装载，查找时核对槽中存储的原键，未收录键一律返回缺失。
"""

from .builder import (
    BuildResult,
    DirectoryEntry,
    NoFeasibleSeedError,
    build_directory,
)
from .graph import assign_g_values, peel_hypergraph
from .hashing import TripartiteRule, make_tripartite_rule
from .persist import Directory, MissingKeyError, load_directory, save_directory

__all__ = [
    "BuildResult",
    "Directory",
    "DirectoryEntry",
    "MissingKeyError",
    "NoFeasibleSeedError",
    "TripartiteRule",
    "assign_g_values",
    "build_directory",
    "load_directory",
    "make_tripartite_rule",
    "peel_hypergraph",
    "save_directory",
]
