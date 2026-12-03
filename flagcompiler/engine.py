"""Deterministic first-match evaluation and rule-walk explanation.

Evaluation semantics (the heart of the compiler):

* For a requested flag, its ordered rules are walked from first to last.
* Each rule's condition is evaluated against one concrete context.  Base
  predicates inspect attributes; flag predicates recursively evaluate the
  referenced flag's *final variant* with the same context.
* The first rule whose condition is true decides the variant.  If none
  matches and the flag declares ``default``, the default is used; otherwise
  :class:`NoMatchingRuleError` is raised.
* A reference cycle is detected lazily via the live evaluation stack: if a
  flag is re-entered while it is already being evaluated,
  :class:`ReferenceCycleError` is raised with the exact walked chain.  Cyclic
  graphs that are never reached for this context do not error.

Every evaluation records a full :class:`EvaluationTrace` tree, which powers
the ``explain`` API and its human-readable rendering.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .conditions import (
    AllCond,
    AnyCond,
    AttrCond,
    Cond,
    ConstCond,
    FlagCond,
    NotCond,
    attr_predicate_holds,
    describe_condition,
    describe_attr_predicate,
    describe_flag_predicate,
    flag_variant_matches,
)
from .context import Context, normalize_context
from .errors import NoMatchingRuleError, ReferenceCycleError
from .model import Version


@dataclass
class CondTrace:
    """Trace of evaluating one condition node."""

    kind: str  # const | attr | flag | all | any | not
    ok: bool
    label: str
    detail: dict[str, Any] = field(default_factory=dict)
    children: list["CondTrace"] = field(default_factory=list)
    evaluated: bool = True
    reference: "EvaluationTrace | None" = None

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {
            "kind": self.kind,
            "ok": self.ok,
            "label": self.label,
            "evaluated": self.evaluated,
        }
        if self.detail:
            d["detail"] = _json_safe(self.detail)
        if self.children:
            d["children"] = [c.to_dict() for c in self.children]
        if self.reference is not None:
            d["reference"] = self.reference.to_dict()
        return d


@dataclass
class RuleTrace:
    """Trace of one rule being considered."""

    index: int
    name: str | None
    matched: bool
    condition: CondTrace

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "name": self.name,
            "matched": self.matched,
            "condition": self.condition.to_dict(),
        }


@dataclass
class EvaluationTrace:
    """Full explanation of evaluating one flag for one context."""

    flag: str
    context: Context
    variant: str | None
    matched_rule_index: int | None
    matched_rule_name: str | None
    used_default: bool
    rules: list[RuleTrace] = field(default_factory=list)
    error: str | None = None
    cycle_path: tuple[str, ...] | None = None

    @property
    def matched(self) -> bool:
        return self.variant is not None

    def to_dict(self) -> dict[str, Any]:
        return {
            "flag": self.flag,
            "context": _json_safe(self.context),
            "variant": self.variant,
            "matched_rule_index": self.matched_rule_index,
            "matched_rule_name": self.matched_rule_name,
            "used_default": self.used_default,
            "rules": [r.to_dict() for r in self.rules],
            "error": self.error,
            "cycle_path": list(self.cycle_path) if self.cycle_path else None,
        }

    def render_text(self) -> str:
        return render_evaluation(self)


class _Runtime:
    """Per-context evaluation state: the live flag-evaluation stack."""

    def __init__(self, version: Version, context: Context):
        self.version = version
        self.context = context
        self.stack: list[str] = []

    def eval_flag(self, flag_name: str) -> EvaluationTrace:
        spec = self.version.flag(flag_name)  # ConfigError if unknown
        if flag_name in self.stack:
            first = self.stack.index(flag_name)
            path = tuple(self.stack[first:]) + (flag_name,)
            raise ReferenceCycleError(path, self.context)

        self.stack.append(flag_name)
        rule_traces: list[RuleTrace] = []
        try:
            for index, rule in enumerate(spec.rules):
                cond_trace = self.eval_condition(rule.when)
                rule_trace = RuleTrace(
                    index=index,
                    name=rule.name,
                    matched=cond_trace.ok,
                    condition=cond_trace,
                )
                rule_traces.append(rule_trace)
                if cond_trace.ok:
                    return EvaluationTrace(
                        flag=flag_name,
                        context=dict(self.context),
                        variant=rule.variant,
                        matched_rule_index=index,
                        matched_rule_name=rule.name,
                        used_default=False,
                        rules=rule_traces,
                    )
            if spec.default is not None:
                return EvaluationTrace(
                    flag=flag_name,
                    context=dict(self.context),
                    variant=spec.default,
                    matched_rule_index=None,
                    matched_rule_name=None,
                    used_default=True,
                    rules=rule_traces,
                )
            raise NoMatchingRuleError(flag_name, self.context, len(spec.rules))
        finally:
            self.stack.pop()

    def eval_condition(self, cond: Cond) -> CondTrace:
        if isinstance(cond, ConstCond):
            return CondTrace(
                kind="const",
                ok=cond.value,
                label="true" if cond.value else "false",
                detail={"value": cond.value},
            )

        if isinstance(cond, AttrCond):
            actual = self.context.get(cond.attr)
            ok = attr_predicate_holds(cond, actual)
            return CondTrace(
                kind="attr",
                ok=ok,
                label=describe_attr_predicate(cond, actual),
                detail={
                    "attr": cond.attr,
                    "op": cond.op,
                    "actual": actual,
                    "expected": _predicate_expected(cond),
                },
            )

        if isinstance(cond, FlagCond):
            nested = self.eval_flag(cond.flag)
            ok = flag_variant_matches(nested.variant, cond)  # type: ignore[arg-type]
            return CondTrace(
                kind="flag",
                ok=ok,
                label=describe_flag_predicate(cond, nested.variant),  # type: ignore[arg-type]
                detail={
                    "flag": cond.flag,
                    "op": cond.op,
                    "expected": _flag_expected(cond),
                    "actual_variant": nested.variant,
                },
                reference=nested,
            )

        if isinstance(cond, AllCond):
            return self._eval_combinator(cond.children, "all", all)
        if isinstance(cond, AnyCond):
            return self._eval_combinator(cond.children, "any", any)
        if isinstance(cond, NotCond):
            child = self.eval_condition(cond.child)
            return CondTrace(
                kind="not",
                ok=not child.ok,
                label=f"NOT({describe_condition(cond.child)})",
                children=[child],
            )
        raise TypeError(f"unsupported condition node {cond!r}")

    def _eval_combinator(self, children: tuple[Cond, ...], kind: str, combine) -> CondTrace:
        traces: list[CondTrace] = []
        outcomes: list[bool] = []
        short_circuit_value = False if kind == "all" else True
        stopped = False
        for child in children:
            if stopped:
                traces.append(
                    CondTrace(
                        kind="skipped",
                        ok=short_circuit_value,
                        label=describe_condition(child),
                        evaluated=False,
                    )
                )
                outcomes.append(short_circuit_value)
                continue
            trace = self.eval_condition(child)
            traces.append(trace)
            outcomes.append(trace.ok)
            if trace.ok == short_circuit_value:
                stopped = True
        ok = combine(outcomes) if outcomes else (kind == "all")
        return CondTrace(
            kind=kind,
            ok=ok,
            label=f"{kind.upper()}({len(children)} condition(s))",
            children=traces,
        )


class Engine:
    """Stateless-per-call evaluator bound to one :class:`Version`."""

    def __init__(self, version: Version):
        version.validate()
        self.version = version

    def evaluate(self, flag_name: str, context: Context | None = None) -> EvaluationTrace:
        """Evaluate ``flag_name`` for ``context`` and return the full trace.

        Raises :class:`ReferenceCycleError` when a cycle is actually reached
        and :class:`NoMatchingRuleError` when no rule/default decides.
        """
        ctx = normalize_context(self.version, context)
        runtime = _Runtime(self.version, ctx)
        return runtime.eval_flag(flag_name)

    def explain(self, flag_name: str, context: Context | None = None) -> EvaluationTrace:
        """Alias of :meth:`evaluate` — the returned trace explains the walk.

        Call :meth:`EvaluationTrace.render_text` for a human-readable report
        or :meth:`EvaluationTrace.to_dict` for structured output.
        """
        return self.evaluate(flag_name, context)


def evaluate(version: Version, flag_name: str, context: Context | None = None) -> EvaluationTrace:
    """Convenience functional entry point."""
    return Engine(version).evaluate(flag_name, context)


def explain(version: Version, flag_name: str, context: Context | None = None) -> EvaluationTrace:
    """Convenience functional entry point for the explanation interface."""
    return Engine(version).explain(flag_name, context)


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------

def render_evaluation(ev: EvaluationTrace) -> str:
    lines: list[str] = []
    ctx = ", ".join(
        f"{k}={'<missing>' if v is None else repr(v)}"
        for k, v in ev.context.items()
    )
    lines.append(f"开关 {ev.flag!r}  上下文: {{{ctx}}}")
    if ev.variant is None:
        lines.append("  结果: 求值失败")
        if ev.cycle_path:
            lines.append("  引用环: " + " -> ".join(ev.cycle_path))
        if ev.error:
            lines.append(f"  错误: {ev.error}")
        return "\n".join(lines)

    if ev.used_default:
        lines.append(f"  => 最终变体 {ev.variant!r}（无规则命中，使用 default）")
    else:
        rule = ev.rules[ev.matched_rule_index] if ev.matched_rule_index is not None else None
        name_part = f" {rule.name!r}" if rule and rule.name else ""
        lines.append(
            f"  => 最终变体 {ev.variant!r}（命中规则 #{ev.matched_rule_index}{name_part}）"
        )
    lines.append("  规则走过的路径:")
    for rule_trace in ev.rules:
        prefix = "  *" if rule_trace.matched else "   "
        label = f"#{rule_trace.index}"
        if rule_trace.name:
            label += f" {rule_trace.name!r}"
        verdict = "命中" if rule_trace.matched else "未命中"
        lines.append(f"{prefix} 规则 {label}: {verdict}")
        lines.extend(render_cond_tree(rule_trace.condition, indent=4))
    return "\n".join(lines)


def render_cond_tree(trace: CondTrace, indent: int) -> list[str]:
    pad = " " * indent
    if trace.kind == "flag" and trace.reference is not None:
        mark = "[OK]" if trace.ok else "[X] "
        lines = [f"{pad}{mark} 引用开关 {trace.label}"]
        lines.extend(render_evaluation_nested(trace.reference, indent + 4))
        return lines
    if trace.kind in ("all", "any", "not"):
        mark = "[OK]" if trace.ok else "[X] "
        lines = [f"{pad}{mark} {trace.label}"]
        for child in trace.children:
            if not child.evaluated:
                lines.append(" " * (indent + 2) + f"[--] 短路未求值: {child.label}")
            else:
                lines.extend(render_cond_tree(child, indent + 2))
        return lines
    if trace.kind == "skipped":
        return [f"{pad}[--] 短路未求值: {trace.label}"]
    mark = "[OK]" if trace.ok else "[X] "
    return [f"{pad}{mark} {trace.label}"]


def render_evaluation_nested(ev: EvaluationTrace, indent: int) -> list[str]:
    pad = " " * indent
    if ev.variant is None:
        return [f"{pad}=> {ev.flag!r} 求值失败: {ev.error or ev.cycle_path}"]
    if ev.used_default:
        head = f"{pad}=> {ev.flag!r} -> {ev.variant!r} (default)"
    else:
        head = (
            f"{pad}=> {ev.flag!r} -> {ev.variant!r} "
            f"(规则 #{ev.matched_rule_index})"
        )
    lines = [head]
    for rule_trace in ev.rules:
        if rule_trace.matched:
            lines.extend(render_cond_tree(rule_trace.condition, indent + 2))
    return lines


def _predicate_expected(pred: AttrCond) -> Any:
    if pred.op == "between":
        return [pred.lo, pred.hi]
    if pred.op == "in":
        return list(pred.values or ())
    if pred.op in ("is_missing", "not_missing"):
        return True if pred.op == "is_missing" else False
    return pred.value


def _flag_expected(pred: FlagCond) -> Any:
    if pred.op == "in":
        return list(pred.values or ())
    return pred.value


def _json_safe(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    return value
