"""端到端冒烟演示：共享页、锁页、活跃叶约束、组节点与各级剩余叶。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from memory_reclaim import ReclaimPlanner

SPEC = {
    "node_id": 1,
    "min_active_leaves": 1,
    "children": [
        {
            "node_id": 2,
            "abort_cost": 10,
            "children": [
                {
                    "node_id": 3,
                    "abort_cost": 3,
                    "processes": [
                        {
                            "pid": "p3",
                            "mappings": [
                                {"page_id": "A", "generation": 1},
                                {"page_id": "S", "generation": 1},
                            ],
                        }
                    ],
                },
                {
                    "node_id": 4,
                    "abort_cost": 4,
                    "processes": [
                        {
                            "pid": "p4",
                            "mappings": [
                                {"page_id": "B", "generation": 1, "locked": True}
                            ],
                        }
                    ],
                },
            ],
        },
        {
            "node_id": 5,
            "children": [
                {
                    "node_id": 6,
                    "abort_cost": 6,
                    "processes": [
                        {
                            "pid": "p6",
                            "mappings": [
                                {"page_id": "C", "generation": 1},
                                {"page_id": "S", "generation": 1},
                            ],
                        }
                    ],
                }
            ],
        },
    ],
}


def main() -> None:
    planner = ReclaimPlanner.from_spec(SPEC)
    plan = planner.plan(2)
    print("选中节点:", plan.selected_node_ids, "业务损失:", plan.business_loss)
    print("实际释放物理页:", plan.freed_page_ids, "数量:", plan.freed_count)
    print("活跃叶数:", plan.active_leaf_count, "/", plan.total_leaves)
    print("各节点剩余叶数:", plan.remaining_leaves_by_node)
    print("各级剩余叶数:", plan.remaining_leaves_by_level)
    print("快照世代:", plan.snapshot_generation)


if __name__ == "__main__":
    main()
