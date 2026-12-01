"""prepmats - 隐私计算一次性预处理材料的分配与恢复模块.

领域模型
--------
每个私密乘法 (Mul) 消耗一份一次性预处理材料 (乘法三元组), 同一份材料在
所有参与方处使用相同的编号 (material_id), 但每方独立维护自己的材料状态。

材料生命周期::

    AVAILABLE --reserve--> RESERVED --lock--> LOCKED --consume--> CONSUMED
    RESERVED --release (全部确认尚未发出时撤销) --> AVAILABLE

关键规则
--------
* 公开分支 (PublicBranch) 只执行被选中的一侧; 私密选择 (PrivateSelect)
  两侧的乘法都要占材。
* 同一乘法实例被下游多次引用只消费一次 (按实例编号去重)。
* 内容相同但实例编号不同的两个 Mul 必须分配不同材料。
* 任一方对外发出某轮次消息后, 该材料在所有参与方处锁定, 不能改派;
  只有全部确认尚未发出时才能撤销预留。
* 掉电恢复后可重发 (同一实例, 同一材料, 同一载荷) 的原消息;
  跨实例重用同一份材料会被拒绝。
"""

from prepmats.allocator import Allocator, MaterialState
from prepmats.engine import (
    EarliestOp,
    PartyAgent,
    PartyStatus,
    Receipt,
    ReceiptBook,
    SendJournal,
    Workbench,
)
from prepmats.exceptions import (
    CommitmentMismatchError,
    GraphError,
    ReplayError,
    RevocationError,
    UnknownInstanceError,
    WorkbenchError,
)
from prepmats.graph import (
    Graph,
    Join,
    Mul,
    Node,
    PrivateSelect,
    PublicBranch,
)
from prepmats.store import BatchCommitment, MaterialRange, PartyStore

__all__ = [
    "Allocator",
    "MaterialState",
    "EarliestOp",
    "PartyAgent",
    "PartyStatus",
    "Receipt",
    "ReceiptBook",
    "SendJournal",
    "Workbench",
    "CommitmentMismatchError",
    "GraphError",
    "ReplayError",
    "RevocationError",
    "UnknownInstanceError",
    "WorkbenchError",
    "Graph",
    "Join",
    "Mul",
    "Node",
    "PrivateSelect",
    "PublicBranch",
    "BatchCommitment",
    "MaterialRange",
    "PartyStore",
]
