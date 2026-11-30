"""规则选择失败的三种处置策略。"""

from __future__ import annotations

import enum


class Policy(enum.Enum):
    """失败处置策略。

    * ROW：丢弃当前行及其全部派生写，外层语句继续处理后续行；
    * STATEMENT：丢弃整条外层语句（含已成功的行与所有派生写），
      事务继续执行后续语句；
    * TRANSACTION：回滚整个事务的全部写入并结束事务，后续语句不再执行。
    """

    ROW = "ROW"
    STATEMENT = "STATEMENT"
    TRANSACTION = "TRANSACTION"
