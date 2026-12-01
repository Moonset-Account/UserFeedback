"""模块内统一的异常层级 (全部为防御性的本地一致性判断)。"""


class WorkbenchError(Exception):
    """所有 prepmats 领域错误的基类。"""


class GraphError(WorkbenchError):
    """运算图结构非法 (重复实例编号、未知节点引用、环等)。"""


class UnknownInstanceError(WorkbenchError):
    """引用了图中不存在或当前轨迹下不活跃的乘法实例。"""


class CommitmentMismatchError(WorkbenchError):
    """材料编号没有对应的批次承诺, 或承诺值与登记值不一致。"""


class ReplayError(WorkbenchError):
    """重放非法: 跨实例重用材料, 或同实例同材料重放了不同载荷。"""


class RevocationError(WorkbenchError):
    """撤销条件不满足: 已有任一方对外发出该轮次消息。"""
