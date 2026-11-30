"""行级触发器执行引擎。

执行模型（与题面一一对应）：

1. 只接受主键表的 INSERT / UPDATE / DELETE，一条外层语句可携带多行，
   按声明顺序逐行处理，每行是独立的行级触发单元。
2. 每行先跑 BEFORE 触发器，再把行变更应用到工作存储，最后跑 AFTER
   触发器；同表同事件同时机的触发器按稳定声明序号 ordinal 升序执行。
3. 触发器内部可用 ``ctx.exec(stmt)`` 发出嵌套子语句，嵌套深度由
   ``max_trigger_depth`` 限定，越界抛 :class:`TriggerDepthExceeded`。
4. 规则选择失败（:class:`RuleViolation`）按携带的策略处置：
   ROW 恢复行级快照（当前行连同全部派生写一起丢弃）继续下一行；
   STATEMENT 恢复语句级快照、丢弃整条外层语句（含已成功的行）；
   TRANSACTION 恢复事务快照、回滚整个事务并停止后续语句。
5. 回滚通过深拷贝工作存储快照实现，被丢弃的派生修改从工作存储移除，
   因此不会出现在任何后续触发器的读取视图中。
6. 所有记录节点按执行顺序分配稳定编号并保留 parent_id；同一份 Script
   重放产生完全相同的结果（:meth:`ExecutionResult.replay_signature`）。

帧结构：每条语句一个语句帧（语句快照），每行一个行帧（行快照）。
触发器不再单独持有快照——它的全部派生写都属于所在行帧，行回滚时
连同行变更一起撤销。异常只负责向上传播策略，恢复动作集中在
行 / 语句 / 事务三个收口处。
"""

from __future__ import annotations

import copy
from dataclasses import dataclass
from typing import Any, Dict, List, Mapping, Optional, Tuple

from trigger_engine.context import TriggerContext
from trigger_engine.errors import RuleViolation, TriggerDepthExceeded
from trigger_engine.model import (
    AFTER,
    BEFORE,
    DELETE,
    INSERT,
    Script,
    Statement,
    TableSpec,
    Trigger,
)
from trigger_engine.policies import Policy
from trigger_engine.records import (
    FAILED,
    FIRED,
    ROLLED_BACK,
    SKIPPED,
    ROW,
    STMT,
    TRIG,
    ExecRecord,
    ExecutionResult,
)


@dataclass
class _Frame:
    """语句 / 行回滚帧：保存进入该作用域时的工作存储快照。"""

    kind: str  # STMT / ROW / TRIG（TRIG 帧只用于定位父触发器记录）
    record: ExecRecord
    snapshot: Optional[Dict[str, Dict[Any, Dict[str, Any]]]] = None


class Engine:
    """触发器执行引擎。

    :param max_trigger_depth: 触发器嵌套深度界限（0 表示禁止任何触发器
        发出子语句），默认 8
    :param depth_policy: 深度越界时的处置策略，默认 TRANSACTION
    :param integrity_policy: 内置完整性错误（主键冲突 / 行不存在 /
        未知列等）的处置策略，默认 ROW
    """

    def __init__(
        self,
        max_trigger_depth: int = 8,
        depth_policy: Policy = Policy.TRANSACTION,
        integrity_policy: Policy = Policy.ROW,
    ) -> None:
        if not isinstance(max_trigger_depth, int) or max_trigger_depth < 0:
            raise ValueError("max_trigger_depth 必须是非负整数")
        for p in (depth_policy, integrity_policy):
            if not isinstance(p, Policy):
                raise TypeError("策略参数必须是 Policy 成员")
        self.max_trigger_depth = max_trigger_depth
        self.depth_policy = depth_policy
        self.integrity_policy = integrity_policy
        self._frames: List[_Frame] = []

    # ================= 对外入口 =================
    def run(self, script: Script) -> ExecutionResult:
        """执行一份完整脚本（事务）。"""
        if not isinstance(script, Script):
            raise TypeError("run 只接受 Script 对象")
        self._bind(script)
        tx_snapshot = self._snapshot()
        top_records: List[ExecRecord] = []
        aborted = False
        abort_message: Optional[str] = None

        for index, stmt in enumerate(self.script.statements):
            rec = self._run_statement(
                stmt, parent_record=None, depth=0
            )
            top_records.append(rec)
            if rec.status == FAILED:
                # 仅 TRANSACTION 会让顶层语句以 failed 终止
                aborted = True
                abort_message = rec.message
                for skipped in self.script.statements[index + 1:]:
                    top_records.append(
                        self._new_record(
                            STMT,
                            self._stmt_name(skipped),
                            None,
                            status=SKIPPED,
                            message="事务已中止，语句未执行",
                            detail=self._stmt_detail(skipped, 0),
                        )
                    )
                break

        if aborted:
            self._restore(tx_snapshot)
            return ExecutionResult(
                final_tables=self._snapshot(),
                records=top_records,
                outcome="aborted",
                abort_message=abort_message,
            )
        return ExecutionResult(
            final_tables=self._snapshot(),
            records=top_records,
            outcome="committed",
        )

    # ================= 绑定与存储 =================
    def _bind(self, script: Script) -> None:
        self.script = script
        self.schema = script.schema
        self._next_id = 0
        self._frames = []
        self._store: Dict[str, Dict[Any, Dict[str, Any]]] = {}
        for spec_name in script.schema.table_names:
            self._store[spec_name] = {}
        # 初始数据的结构校验已在 Script 构造期完成，这里只做深拷贝入库
        for table, rows in script.initial_data.items():
            spec = self.schema.get(table)
            for key, row in rows.items():
                self._store[table][key] = dict(row)

    def _snapshot(self) -> Dict[str, Dict[Any, Dict[str, Any]]]:
        return copy.deepcopy(self._store)

    def _restore(self,
                 snapshot: Dict[str, Dict[Any, Dict[str, Any]]]) -> None:
        self._store = copy.deepcopy(snapshot)

    def read_view(self, table: str) -> Mapping[Any, Mapping[str, Any]]:
        """返回某表当前工作视图的深拷贝；调用方无法改写工作存储。"""
        spec = self.schema.get(table)
        return copy.deepcopy(self._store[spec.name])

    # ================= 记录 =================
    def _new_record(self, kind: str, name: str,
                    parent: Optional[ExecRecord], *,
                    status: str = FIRED, message: Optional[str] = None,
                    detail: Optional[Mapping[str, Any]] = None
                    ) -> ExecRecord:
        rec = ExecRecord(
            node_id=self._next_id,
            kind=kind,
            name=name,
            parent_id=parent.node_id if parent is not None else None,
            detail=dict(detail or {}),
            status=status,
            message=message,
        )
        self._next_id += 1
        if parent is not None:
            parent.children.append(rec)
        return rec

    # ================= 语句执行 =================
    def run_nested_statement(self, stmt: Statement,
                             ctx: TriggerContext) -> int:
        """触发器上下文调用的嵌套语句入口。"""
        # 深度界限在"发出嵌套语句"这一刻检查：顶层触发器 depth=0，
        # 它发出的子语句位于 depth+1；超限则按配置策略失败。
        next_depth = ctx.depth + 1
        if next_depth > self.max_trigger_depth:
            self._raise_depth_failure(next_depth)
        parent_trigger = self._nearest_trigger_record()
        rec = self._run_statement(
            stmt, parent_record=parent_trigger, depth=next_depth
        )
        if rec.status == FAILED:
            # TRANSACTION 失败：语句帧已恢复语句快照，这里把同一失败
            # 原因继续向上抛给触发器 / 行 / 顶层收口（消息不叠加前缀）。
            raise RuleViolation(rec.message, Policy.TRANSACTION)
        if rec.status == ROLLED_BACK:
            # 嵌套语句被自身 STATEMENT 策略整体丢弃：父触发器继续运行
            return 0
        return rec.detail.get("applied_rows", 0)

    def _raise_depth_failure(self, next_depth: int) -> None:
        """深度越界收口：标记当前行帧后按策略抛出，恢复交给行级收口。"""
        violation = TriggerDepthExceeded(
            next_depth, self.max_trigger_depth, self.depth_policy
        )
        if self.depth_policy is Policy.ROW:
            row_rec = self._nearest_row_frame().record
            row_rec.status = FAILED
            row_rec.message = violation.message
            row_rec.detail = dict(row_rec.detail)
            row_rec.detail["policy"] = Policy.ROW.name
        raise violation

    def _nearest_row_frame(self) -> _Frame:
        for frame in reversed(self._frames):
            if frame.kind == ROW:
                return frame
        raise RuntimeError("找不到行帧")  # pragma: no cover

    def _nearest_trigger_record(self) -> ExecRecord:
        for frame in reversed(self._frames):
            if frame.kind == TRIG:
                return frame.record
        raise RuntimeError(  # pragma: no cover
            "嵌套语句找不到父触发器帧"
        )

    def _run_statement(self, stmt: Statement, *,
                       parent_record: Optional[ExecRecord],
                       depth: int) -> ExecRecord:
        spec = self.schema.get(stmt.table)  # 未知表属于输入错误，直接抛
        rec = self._new_record(
            STMT, self._stmt_name(stmt), parent_record,
            detail=self._stmt_detail(stmt, depth),
        )
        stmt_snapshot = self._snapshot()
        self._frames.append(_Frame(STMT, rec, stmt_snapshot))
        applied = 0
        try:
            for index, raw_row in enumerate(stmt.rows):
                try:
                    row_rec = self._run_row(stmt, spec, raw_row, index,
                                            rec, depth)
                except RuleViolation as violation:
                    # 行级收口已恢复 ROW 快照；能到这里的只剩
                    # STATEMENT / TRANSACTION，需要语句帧接管。
                    reason = violation.message
                    self._restore(stmt_snapshot)
                    rec.mark_descendants_rolled_back(
                        f"语句级回滚：{reason}"
                    )
                    if violation.policy is Policy.STATEMENT:
                        rec.status = ROLLED_BACK
                        rec.message = f"整条语句被丢弃：{reason}"
                    else:
                        # 保留原始消息，嵌套层级不会叠加前缀
                        rec.status = FAILED
                        rec.message = reason
                    rec.detail["applied_rows"] = 0
                    return rec
                if row_rec.status == FIRED:
                    applied += 1
                    continue
                # ROW 策略已在行内恢复快照并返回 failed 行记录
                continue
            rec.detail["applied_rows"] = applied
            return rec
        finally:
            self._frames.pop()

    # ================= 行执行 =================
    def _run_row(self, stmt: Statement, spec: TableSpec,
                 raw_row: Mapping[str, Any], index: int,
                 stmt_rec: ExecRecord, depth: int) -> ExecRecord:
        key_col = spec.key_column
        key = raw_row.get(key_col)
        row_rec = self._new_record(
            ROW,
            f"{stmt.op} row#{index} {spec.name}({key_col}={key!r})",
            stmt_rec,
            detail={
                "op": stmt.op,
                "table": spec.name,
                "index": index,
                "key": key,
                "depth": depth,
                "policy": None,
            },
        )
        row_snapshot = self._snapshot()
        self._frames.append(_Frame(ROW, row_rec, row_snapshot))
        try:
            try:
                old, new = self._prepare_row(stmt, spec, raw_row)
                new = self._fire_triggers(stmt, spec, BEFORE, old, new,
                                          row_rec, depth)
                # BEFORE 触发器可在 new 上补默认值；之后再要求列完整
                if stmt.op == INSERT:
                    assert new is not None
                    self._validate_columns(spec, new, allow_missing=False)
                self._apply_row(stmt, spec, old, new, row_rec)
                self._fire_triggers(stmt, spec, AFTER, old, new,
                                    row_rec, depth)
            except RuleViolation as violation:
                # 行级收口：任何来源（触发器 / 嵌套语句 / 完整性）的
                # 规则失败都在这里决定行记录状态与快照恢复。
                row_rec.status = FAILED
                row_rec.message = violation.message
                row_rec.detail["policy"] = violation.policy.name
                if violation.policy is Policy.ROW:
                    # 当前行连同其全部派生写一起丢弃，后续行继续
                    self._restore(row_snapshot)
                    row_rec.mark_descendants_rolled_back(
                        f"行级回滚：{violation.message}"
                    )
                    return row_rec
                # STATEMENT / TRANSACTION：异常继续向上抛，由语句帧
                # 恢复语句快照（事务帧最终再恢复事务快照）。
                raise
            return row_rec
        finally:
            self._frames.pop()

    def _prepare_row(self, stmt: Statement, spec: TableSpec,
                     raw_row: Mapping[str, Any]
                     ) -> Tuple[Optional[dict], Optional[dict]]:
        """构造 OLD/NEW，并完成存在性 / 列名检查。"""
        key_col = spec.key_column
        table_store = self._store[spec.name]
        existing = table_store.get(raw_row.get(key_col))

        if stmt.op == INSERT:
            if key_col not in raw_row:
                raise RuleViolation(
                    f"INSERT 缺少主键列 {key_col}", self.integrity_policy
                )
            if existing is not None:
                raise RuleViolation(
                    f"主键冲突：{spec.name}.{key_col}="
                    f"{raw_row[key_col]!r} 已存在",
                    self.integrity_policy,
                )
            # 准备阶段只拒绝未知列；缺列允许 BEFORE 触发器补默认值，
            # 完整性检查推迟到 BEFORE 触发器全部跑完之后。
            self._validate_columns(spec, raw_row, allow_missing=True)
            return None, dict(raw_row)

        if stmt.op == DELETE:
            if key_col not in raw_row:
                raise RuleViolation(
                    f"DELETE 缺少主键列 {key_col}", self.integrity_policy
                )
            if existing is None:
                raise RuleViolation(
                    f"删除目标不存在：{spec.name}.{key_col}="
                    f"{raw_row[key_col]!r}",
                    self.integrity_policy,
                )
            return dict(existing), None

        # UPDATE
        if key_col not in raw_row:
            raise RuleViolation(
                f"UPDATE 缺少主键列 {key_col}", self.integrity_policy
            )
        if existing is None:
            raise RuleViolation(
                f"更新目标不存在：{spec.name}.{key_col}="
                f"{raw_row[key_col]!r}",
                self.integrity_policy,
            )
        changes = dict(raw_row)
        changes.pop(key_col, None)
        self._validate_columns(spec, changes, allow_missing=True)
        old = dict(existing)
        new = dict(existing)
        new.update(changes)
        return old, new

    def _apply_row(self, stmt: Statement, spec: TableSpec,
                   old: Optional[dict], new: Optional[dict],
                   row_rec: ExecRecord) -> None:
        key_col = spec.key_column
        table_store = self._store[spec.name]
        if stmt.op == INSERT:
            assert new is not None
            key = new[key_col]
            # BEFORE 触发器的派生写可能已抢先插入同键
            if key in table_store:
                raise RuleViolation(
                    f"主键冲突：{spec.name}.{key_col}={key!r} 已存在",
                    self.integrity_policy,
                )
            table_store[key] = dict(new)
            row_rec.detail["applied"] = dict(new)
        elif stmt.op == DELETE:
            assert old is not None
            table_store.pop(old[key_col], None)
            row_rec.detail["applied"] = {"deleted_key": old[key_col]}
        else:
            assert old is not None and new is not None
            key = old[key_col]
            if key not in table_store:
                raise RuleViolation(
                    f"更新目标已被派生写删除：{spec.name}.{key_col}="
                    f"{key!r}",
                    self.integrity_policy,
                )
            table_store[key] = dict(new)
            row_rec.detail["applied"] = dict(new)

    # ================= 触发器 =================
    def _fire_triggers(self, stmt: Statement, spec: TableSpec,
                       timing: str, old: Optional[dict],
                       new: Optional[dict],
                       row_rec: ExecRecord, depth: int
                       ) -> Optional[dict]:
        """触发同表同事件同时机的全部触发器，返回（可能被 BEFORE
        触发器改写后的）new。"""
        current_new = new
        for trig in self.script.triggers_for(spec.name, stmt.op, timing):
            ctx = TriggerContext(
                self,
                table=spec.name,
                event=stmt.op,
                timing=timing,
                old=dict(old) if old is not None else None,
                new=current_new,  # BEFORE 阶段允许触发器原地改写
                depth=depth,
                trigger_name=trig.name,  # type: ignore[arg-type]
                statement_label=stmt.label,
            )
            if trig.when is not None and not trig.when(ctx):
                self._new_record(
                    TRIG, trig.name, row_rec, status=SKIPPED,
                    message="when 条件不满足",
                    detail=self._trig_detail(trig, timing, depth),
                )
                continue
            self._fire(trig, ctx, row_rec)
            # 触发器可能整体替换 ctx.new，逐触发器回传保证不丢改写
            current_new = ctx.new
        return current_new

    def _fire(self, trig: Trigger, ctx: TriggerContext,
              row_rec: ExecRecord) -> None:
        rec = self._new_record(
            TRIG, trig.name, row_rec,
            detail=self._trig_detail(trig, ctx.timing, ctx.depth),
        )
        self._frames.append(_Frame(TRIG, rec))
        try:
            trig.fn(ctx)
        except RuleViolation as violation:
            rec.status = FAILED
            rec.message = violation.message
            rec.detail = dict(rec.detail)
            rec.detail["policy"] = violation.policy.name
            rec.mark_descendants_rolled_back(
                f"触发器失败回滚：{violation.message}"
            )
            raise  # 交给行级收口统一恢复快照
        finally:
            self._frames.pop()

    # ================= 工具 =================
    def _validate_columns(self, spec: TableSpec,
                          row: Mapping[str, Any],
                          allow_missing: bool = False) -> None:
        unknown = set(row) - set(spec.columns)
        if unknown:
            raise RuleViolation(
                f"表 {spec.name} 存在未知列: {sorted(unknown)}",
                self.integrity_policy,
            )
        if not allow_missing:
            missing = set(spec.columns) - set(row)
            if missing:
                raise RuleViolation(
                    f"表 {spec.name} 缺少列: {sorted(missing)}",
                    self.integrity_policy,
                )

    @staticmethod
    def _stmt_name(stmt: Statement) -> str:
        base = f"{stmt.op} {stmt.table}({len(stmt.rows)}行)"
        return f"{stmt.label}: {base}" if stmt.label else base

    @staticmethod
    def _stmt_detail(stmt: Statement, depth: int = 0) -> Dict[str, Any]:
        return {
            "op": stmt.op,
            "table": stmt.table,
            "row_count": len(stmt.rows),
            "depth": depth,
        }

    @staticmethod
    def _trig_detail(trig: Trigger, timing: str,
                     depth: int) -> Dict[str, Any]:
        return {
            "ordinal": trig.ordinal,
            "event": trig.event,
            "timing": timing,
            "table": trig.table,
            "depth": depth,
        }
