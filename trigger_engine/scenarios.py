"""本地合成场景库：题面要求的两个回放场景及复用的触发器函数。

所有触发器函数都是无状态纯函数（只通过 ``ctx`` 与引擎交互），
保证同一份 :class:`Script` 可反复重放并得到一致结果。

场景一 ``build_row_failure_scenario``：
    一条多行 INSERT，第二行规则选择失败（ROW 策略），验证当前行连同
    派生写被丢弃，且被丢弃的派生写对后续触发器不可见。

场景二 ``build_nested_failure_scenario``：
    转账触发器内部发出嵌套子语句（审计日志 + 余额更新），嵌套语句
    规则选择失败，分别以 ROW / STATEMENT 策略回放，验证回滚范围。
"""

from __future__ import annotations

from typing import Dict, Mapping

from trigger_engine.context import TriggerContext
from trigger_engine.errors import RuleViolation
from trigger_engine.model import (
    AFTER,
    BEFORE,
    DELETE,
    INSERT,
    Schema,
    Script,
    TableSpec,
    Trigger,
    insert_row,
    update_row,
)
from trigger_engine.policies import Policy

# ============================ 触发器函数 ============================


def reject_negative_qty(ctx: TriggerContext) -> None:
    """BEFORE INSERT：数量为负即规则选择失败（ROW 策略）。"""
    if ctx.new is not None and ctx.new.get("qty", 0) < 0:
        raise RuleViolation(
            f"物料 {ctx.new['id']} 数量为负，禁止入库", Policy.ROW
        )


def stamp_default_status(ctx: TriggerContext) -> None:
    """BEFORE INSERT：缺省状态派生（条件派生写之前的数据整理）。"""
    if ctx.new is not None and not ctx.new.get("status"):
        ctx.new["status"] = "draft"


def derive_audit_on_insert(ctx: TriggerContext) -> None:
    """AFTER INSERT：每个入库行派生一条审计日志（嵌套子语句）。"""
    assert ctx.new is not None
    ctx.exec(
        insert_row(
            "item_log",
            {
                "id": f"log-{ctx.new['id']}",
                "item_id": ctx.new["id"],
                "note": f"qty={ctx.new['qty']} status={ctx.new['status']}",
            },
            label=f"派生审计:{ctx.new['id']}",
        )
    )


def probe_visibility(ctx: TriggerContext) -> None:
    """AFTER INSERT：把当前可见的 item_log 主键快照写入 read_probe。

    若某行的派生写已被 ROW 回滚丢弃，后续行的探针不应读到它。
    """
    assert ctx.new is not None
    visible = sorted(ctx.table_rows("item_log").keys())
    ctx.exec(
        insert_row(
            "read_probe",
            {
                "id": f"probe-{ctx.new['id']}",
                "item_id": ctx.new["id"],
                "visible_logs": ",".join(visible),
            },
        )
    )


def guard_log_note(ctx: TriggerContext) -> None:
    """AFTER INSERT on item_log：审计备注不允许出现 BLOCKED 标记。"""
    assert ctx.new is not None
    if "BLOCKED" in str(ctx.new.get("note", "")):
        raise RuleViolation(
            f"审计备注含禁用标记: {ctx.new['note']}", Policy.ROW
        )


def transfer_money(ctx: TriggerContext) -> None:
    """AFTER INSERT on transfers：执行转账的嵌套子语句序列。

    步骤：记审计 -> 扣款 -> 入账。任一步规则失败，异常按策略冒泡。
    """
    assert ctx.new is not None
    transfer_id = ctx.new["id"]
    amount = ctx.new["amount"]
    target = ctx.new["target_id"]

    # 1) 转账审计（嵌套语句 1）
    ctx.exec(
        insert_row(
            "audit_log",
            {
                "id": f"audit-{transfer_id}",
                "transfer_id": transfer_id,
                "note": f"transfer amount={amount}",
            },
            label="嵌套:转账审计",
        )
    )
    # 2) 从现金账户扣款（嵌套语句 2，更新）
    ctx.exec(
        update_row(
            "accounts",
            {"id": "cash", "balance": _cash_balance(ctx) - amount},
            label="嵌套:现金扣款",
        )
    )
    # 3) 给目标账户入账（嵌套语句 3）
    target_row = ctx.get_row("accounts", target)
    if target_row is None:
        # 目标账户不存在：按上下文携带的策略失败
        raise RuleViolation(
            f"目标账户 {target} 不存在", _nested_policy(ctx)
        )
    ctx.exec(
        update_row(
            "accounts",
            {"id": target,
             "balance": target_row["balance"] + amount},
            label="嵌套:目标入账",
        )
    )


def guard_transfer_limit(ctx: TriggerContext) -> None:
    """BEFORE INSERT on transfers：金额上限检查，策略可配置。"""
    assert ctx.new is not None
    if ctx.new.get("amount", 0) > 100:
        raise RuleViolation(
            f"转账金额 {ctx.new['amount']} 超过单笔上限 100",
            _nested_policy(ctx),
        )


def reject_deleted_account(ctx: TriggerContext) -> None:
    """BEFORE DELETE on accounts：受保护账户不允许删除。"""
    assert ctx.old is not None
    if ctx.old.get("protected"):
        raise RuleViolation(
            f"受保护账户 {ctx.old['id']} 禁止删除",
            _nested_policy(ctx),
        )


def _cash_balance(ctx: TriggerContext) -> int:
    row = ctx.get_row("accounts", "cash")
    assert row is not None, "现金账户必须存在"
    return row["balance"]


def _nested_policy(ctx: TriggerContext) -> Policy:
    """从触发器名约定读取策略：名称以 STATEMENT/TRANSACTION 结尾。"""
    name = ctx.trigger_name or ""
    if name.endswith(Policy.STATEMENT.name):
        return Policy.STATEMENT
    if name.endswith(Policy.TRANSACTION.name):
        return Policy.TRANSACTION
    return Policy.ROW


# ============================ 场景一：第二行失败 ============================


def build_row_failure_scenario() -> Script:
    """多行 INSERT，第二行 ROW 失败；派生写丢弃且对后续不可见。"""
    schema = Schema(
        [
            TableSpec("items", ("id", "name", "qty", "status")),
            TableSpec("item_log", ("id", "item_id", "note")),
            TableSpec("read_probe", ("id", "item_id", "visible_logs")),
        ]
    )
    triggers = (
        Trigger(10, "items", INSERT, BEFORE, stamp_default_status,
                name="T10-items-default-status"),
        Trigger(11, "items", INSERT, BEFORE, reject_negative_qty,
                name="T11-items-reject-negative"),
        Trigger(12, "items", INSERT, AFTER, derive_audit_on_insert,
                name="T12-items-derive-audit"),
        Trigger(13, "items", INSERT, AFTER, probe_visibility,
                name="T13-items-probe-visibility"),
        Trigger(20, "item_log", INSERT, AFTER, guard_log_note,
                name="T20-itemlog-guard"),
    )
    statements = (
        insert_row(
            "items",
            {"id": "A", "name": "bolt", "qty": 10, "status": "ok"},
            {"id": "B", "name": "bad-part", "qty": -5, "status": "ok"},
            {"id": "C", "name": "nut", "qty": 3, "status": "ok"},
            label="外层:多行入库",
        ),
    )
    return Script(schema=schema, triggers=triggers,
                  statements=statements, initial_data={})


# ========================== 场景二：嵌套语句失败 ==========================


def build_nested_failure_scenario(policy: Policy = Policy.ROW) -> Script:
    """转账触发器的嵌套子语句失败；policy 选择 ROW / STATEMENT 回放。

    数据：cash=100，bonus=50。语句先成功一笔 50 元转账，第二笔 150 元
    转账超过单笔上限而失败——失败发生在外层行的 BEFORE 触发器中，
    用于对比 ROW（保留第一行、丢弃第二行）与 STATEMENT（整条语句
    连同第一行的派生写全部丢弃）的回滚范围。
    """
    if policy not in (Policy.ROW, Policy.STATEMENT, Policy.TRANSACTION):
        raise ValueError("场景二只支持 ROW / STATEMENT / TRANSACTION")
    schema = Schema(
        [
            TableSpec("accounts",
                      ("id", "owner", "balance", "protected")),
            TableSpec("transfers",
                      ("id", "target_id", "amount")),
            TableSpec("audit_log",
                      ("id", "transfer_id", "note")),
        ]
    )
    suffix = policy.name
    triggers = (
        Trigger(30, "transfers", INSERT, BEFORE, guard_transfer_limit,
                name=f"T30-transfer-limit-{suffix}"),
        Trigger(31, "transfers", INSERT, AFTER, transfer_money,
                name=f"T31-transfer-run-{suffix}"),
        Trigger(40, "accounts", DELETE, BEFORE, reject_deleted_account,
                name=f"T40-account-delete-guard-{suffix}"),
    )
    statements = (
        insert_row(
            "transfers",
            {"id": "tx1", "target_id": "bonus", "amount": 50},
            {"id": "tx2", "target_id": "bonus", "amount": 150},
            label="外层:两笔转账",
        ),
    )
    initial_data: Dict[str, Mapping[object, Mapping[str, object]]] = {
        "accounts": {
            "cash": {"id": "cash", "owner": "house",
                     "balance": 100, "protected": True},
            "bonus": {"id": "bonus", "owner": "team",
                      "balance": 50, "protected": False},
        }
    }
    return Script(schema=schema, triggers=triggers,
                  statements=statements, initial_data=initial_data)


def build_depth_scenario(max_depth: int = 2) -> Script:
    """递归自触发场景：after-audit 再写下一条日志，直至深度越界。"""
    schema = Schema(
        [
            TableSpec("chain", ("id", "level")),
        ]
    )

    def chain_next(ctx: TriggerContext) -> None:
        assert ctx.new is not None
        level = ctx.new["level"]
        ctx.exec(
            insert_row(
                "chain",
                {"id": f"n{level + 1}", "level": level + 1},
                label=f"递归:level={level + 1}",
            )
        )

    triggers = (
        Trigger(50, "chain", INSERT, AFTER, chain_next,
                name="T50-chain-recurse"),
    )
    statements = (
        insert_row("chain", {"id": "n0", "level": 0},
                   label="外层:递归起点"),
    )
    return Script(schema=schema, triggers=triggers,
                  statements=statements, initial_data={})
