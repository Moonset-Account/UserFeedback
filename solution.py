"""向量化实现的延迟入组 Kaplan-Meier 生存曲线与受限平均生存时间汇总。

与随题参考 S15.py 的语义完全一致:
  - 事件时刻 t 的风险集 = #{entry <= t 且 stop >= t}
  - 生存曲线 s = cumprod(1 - c / risk)
  - 汇总末项 = 在 [0, horizon] 上对生存曲线阶跃函数积分 (RMST)

由于 stop 恒大于 entry, 满足 stop < t 的个体必然满足 entry <= t, 因此
  risk(t) = #{entry <= t} - #{stop < t}
两个计数都可用排序数组上的二分查找得到, 将参考实现 O(n * #events)
的逐时刻扫描降为 O(n log n + #events * log n)。
"""

import numpy as np


def survival_summary(entry, stop, event, c, horizon):
    """返回 [各事件时刻生存值..., 时限 horizon 内的受限平均生存时间]。"""
    entry = np.asarray(entry)
    stop = np.asarray(stop)
    event = np.asarray(event)
    c = np.asarray(c)

    sorted_entry = np.sort(entry)
    sorted_stop = np.sort(stop)
    # 同刻规则: entry == t 计入风险集 (side='right'),
    #           stop == t 仍视为在组 (side='left', 即只减去 stop < t 的)。
    risk = (np.searchsorted(sorted_entry, event, side="right")
            - np.searchsorted(sorted_stop, event, side="left"))

    s = np.cumprod(1 - c / risk)
    rmst = np.dot(np.diff(np.r_[0, event, horizon]), np.r_[1.0, s])
    return np.r_[s, rmst]


def solve(data):
    """以 S15.fixture 返回的数据字典为输入的便捷封装。"""
    return survival_summary(data["entry"], data["stop"],
                            data["event"], data["c"], data["horizon"])
