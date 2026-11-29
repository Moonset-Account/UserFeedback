"""异常类型。

只做题面规定的防御性判断：边界非法、意外重叠、更正找不到目标。
"""


class BitemporalError(Exception):
    """模块内所有异常的基类。"""


class InvalidBoundaryError(BitemporalError):
    """车位编号或日期区间边界非法。"""


class OverlapError(BitemporalError):
    """同一笔提交内的声明在车位 × 生效日矩形上意外重叠。

    出现该异常时整笔提交被拒绝，存储层保持提交前状态（原子性）。
    """


class NoTargetError(BitemporalError):
    """更名 / 更正 / 拆分 / 合并声明在指定区间内找不到可作用的既有记录。"""
