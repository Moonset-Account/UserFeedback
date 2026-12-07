"""本项目所有异常的基类与细分类型。

所有模块只依赖 Python 标准库；本包实现的是题面要求的防御性
线性关系核验协议，不包含任何攻击或利用代码。
"""

from __future__ import annotations


class AuditRelationError(Exception):
    """audit_relation 包内所有可预期错误的基类。"""


class GroupParamsError(AuditRelationError):
    """调用方提供的素数阶群参数不合法。"""


class TableFormatError(AuditRelationError):
    """公开表/承诺矩阵的形状或元素类型不合法。"""


class SpecError(AuditRelationError):
    """线性关系规格（列下标、系数、常数）不合法。"""


class RowBindingError(AuditRelationError):
    """行对应关系（审核编号 + 逐行序号/下标）不满足一一对应。"""


class RelationNotSatisfied(AuditRelationError):
    """待证明的线性关系在给定秘密值下按群阶规约后不成立。"""


class ProofGenerationError(AuditRelationError):
    """证明生成过程中盲因子差与组合承诺不一致等内部错误。"""


class ProofVerificationError(AuditRelationError):
    """核验报告存在未通过的行时，调用 assert_ok() 抛出的异常。"""
