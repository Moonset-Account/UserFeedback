"""本地合成数据的内置演示与命令行入口（不访问网络、不读外部文件）。

运行::

    python3 -m cardjoin            # 三列等值联接 + 双侧过滤 + 显式零的完整场景
    python3 -m cardjoin null       # 三列联接中的 NULL 跳过 / 逐列空值相等
    python3 -m cardjoin --json     # 以 JSON 输出主场景的完整结果（含样表）
"""

from __future__ import annotations

import sys
from typing import Optional, Sequence

from .engine import analyze_join
from .model import (
    Column,
    JoinRequest,
    JoinSpec,
    Marginal,
    Predicate,
    TableStats,
)


def build_demo_request() -> JoinRequest:
    """构造 README/CLI 使用的主演示场景。

    手工可推导的结论（详见 tests 中的断言与独立预言机交叉校验）：
    左表恰有 3 个可行重数向量（参数 m0=0,1,2），右表恰有 2 个（n0=0,1）；
    加上双侧过滤后，联接基数在 8..14 之间，最小端点取左 m0=2、右 n0=0，
    最大端点取左 m0=0、右 n0=0。
    """
    left = TableStats(
        name="orders_l",
        total_rows=9,
        columns=(
            Column("c1", ("A", "B", "C")),
            Column("c2", ("x", "y", "z")),
            Column("c3", ("p", "q")),
            Column("tag", ("t", "u")),
        ),
        allowed_rows=(
            ("A", "x", "p", "t"),  # a0 键 K_A
            ("A", "x", "q", "t"),  # a1 键 K_B
            ("A", "y", "p", "u"),  # a2 键 K_C（被左过滤排除）
            ("B", "x", "p", "t"),  # a3 键 K_D
            ("B", "y", "q", "u"),  # a4 键 K_E（被左过滤排除）
            ("C", "z", "p", "t"),  # a5 键 K_F（显式零强制重数 0）
        ),
        marginals=(
            Marginal(("c1",), ("A",), 3),
            Marginal(("c1",), ("C",), 0),  # 显式零
            Marginal(("c2",), ("x",), 5),
            Marginal(("c1", "c3"), ("A", "p"), 2),
            Marginal(("c2", "c3"), ("x", "q"), 1),
        ),
    )

    right = TableStats(
        name="shipments_r",
        total_rows=9,
        columns=(
            Column("c1", ("A", "B", "C")),
            Column("c2", ("x", "y", "z")),
            Column("c3", ("p", "q")),
            Column("kind", ("r", "s")),
        ),
        allowed_rows=(
            ("A", "x", "p", "r"),  # b0 K_A
            ("A", "x", "q", "r"),  # b1 K_B
            ("A", "y", "p", "s"),  # b2 K_C（被右过滤排除）
            ("B", "x", "p", "r"),  # b3 K_D
            ("B", "y", "q", "s"),  # b4 K_E（被右过滤排除）
            ("C", "z", "p", "r"),  # b5 K_F（显式零强制重数 0）
        ),
        marginals=(
            Marginal(("c1",), ("A",), 3),
            Marginal(("c1",), ("C",), 0),  # 显式零
            Marginal(("c2",), ("x",), 5),
            Marginal(("c1", "c3"), ("A", "p"), 1),
            Marginal(("c1", "c3"), ("A", "q"), 2),
        ),
    )

    return JoinRequest(
        left=left,
        right=right,
        join=JoinSpec(
            left_columns=("c1", "c2", "c3"),
            right_columns=("c1", "c2", "c3"),
            null_equal=(False, False, False),
        ),
        left_filters=(Predicate("tag", "eq", "t"),),
        right_filters=(Predicate("kind", "eq", "r"),),
    )


def build_null_demo_request(
    null_equal: Sequence[bool] = (False, False, False),
) -> JoinRequest:
    """构造 NULL 联接语义演示：两张表各有一行第三联接键为 NULL。"""
    def make_table(name: str) -> TableStats:
        return TableStats(
            name=name,
            total_rows=2,
            columns=(
                Column("j1", (1, 2)),
                Column("j2", ("a", "b")),
                Column("j3", (1, 2)),
            ),
            allowed_rows=(
                (1, "a", None),  # 第三键 NULL
                (1, "b", 2),     # 正常键 (1,'b',2)
            ),
            marginals=(
                Marginal(("j1",), (1,), 2),
                Marginal(("j2",), ("a",), 1),
                Marginal(("j3",), (None,), 1),  # NULL 桶精确 1 行
            ),
        )

    return JoinRequest(
        left=make_table("null_left"),
        right=make_table("null_right"),
        join=JoinSpec(
            left_columns=("j1", "j2", "j3"),
            right_columns=("j1", "j2", "j3"),
            null_equal=tuple(null_equal),
        ),
    )


def _format_value(value: object) -> str:
    if value is None:
        return "NULL"
    return str(value)


def _render_sample_table(sample: object, indent: str = "    ") -> list[str]:
    lines: list[str] = []
    lines.append(
        f"{indent}[{sample.side}] 样表 {sample.table_name!r} "
        f"列={list(sample.columns)} 总行数={sample.total_rows} "
        f"（{len(sample.rows)} 种带重数组合）"
    )
    header = " | ".join(f"{c:>6}" for c in sample.columns) + " |  multiplicity"
    lines.append(f"{indent}{header}")
    lines.append(f"{indent}{'-' * len(header)}")
    for row in sample.rows:
        cells = " | ".join(f"{_format_value(v):>6}" for v in row.values)
        lines.append(f"{indent}{cells} | {row.multiplicity:>14}")
    return lines


def _render_endpoint(endpoint: object) -> list[str]:
    lines: list[str] = []
    tag = "最小端点(min)" if endpoint.kind == "min" else "最大端点(max)"
    lines.append(f"  -- {tag}: 联接结果行数 = {endpoint.join_rows}")
    lines.extend(_render_sample_table(endpoint.left_sample))
    lines.extend(_render_sample_table(endpoint.right_sample))
    if endpoint.groups:
        lines.append("    联接键贡献明细（仅匹配键）:")
        for g in endpoint.groups:
            key = "(" + ", ".join(_format_value(v) for v in g.key) + ")"
            lines.append(
                f"      {key}: 左 {g.left_count} x 右 {g.right_count} "
                f"= {g.result_count} 行"
            )
    else:
        lines.append("    联接键贡献明细: 无匹配键（结果 0 行）")
    return lines


def render_report(result: object, request: Optional[JoinRequest] = None) -> str:
    """把 :class:`~cardjoin.model.JoinResult` 渲染成可读文本报告。"""
    lines: list[str] = []
    lines.append("=" * 72)
    lines.append("cardjoin 离线基数校验报告（本地合成统计，无外部数据）")
    lines.append("=" * 72)
    if request is not None:
        j = request.join
        lines.append(
            f"左表 {request.left.name!r}: total_rows={request.left.total_rows}, "
            f"列数={len(request.left.columns)}, 允许整行组合={len(request.left.allowed_rows)}, "
            f"频数约束={len(request.left.marginals)}"
        )
        lines.append(
            f"右表 {request.right.name!r}: total_rows={request.right.total_rows}, "
            f"列数={len(request.right.columns)}, 允许整行组合={len(request.right.allowed_rows)}, "
            f"频数约束={len(request.right.marginals)}"
        )
        lines.append(
            "联接列(左 = 右, 按位置): "
            + ", ".join(f"{l}={r}" for l, r in zip(j.left_columns, j.right_columns))
        )
        if any(j.null_equal):
            rule = "True 的列上 NULL=NULL 参与匹配；其余列含 NULL 仍跳过"
        else:
            rule = "全 False = 普通等值联接，含 NULL 联接键的行跳过"
        lines.append("逐列 NULL 可相等声明 null_equal = "
                     + "(" + ", ".join(str(x) for x in j.null_equal) + f")  {rule}")
        if request.left_filters:
            lines.append(
                "左过滤: " + " AND ".join(
                    f"{p.column} {p.op} {_format_value(p.value)}"
                    for p in request.left_filters
                )
            )
        if request.right_filters:
            lines.append(
                "右过滤: " + " AND ".join(
                    f"{p.column} {p.op} {_format_value(p.value)}"
                    for p in request.right_filters
                )
            )
    lines.append(
        f"可行实例数: 左 {result.left_solution_count} / 右 {result.right_solution_count}; "
        f"去重联接签名: 左 {result.left_signature_count} / "
        f"右 {result.right_signature_count}; 评估签名对 {result.evaluated_signature_pairs}"
    )
    lines.append("-" * 72)
    lines.append(f"★ 最小结果行数 min = {result.min_rows}")
    lines.append(f"★ 最大结果行数 max = {result.max_rows}")
    lines.append("-" * 72)
    lines.extend(_render_endpoint(result.minimum))
    lines.append("-" * 72)
    lines.extend(_render_endpoint(result.maximum))
    lines.append("=" * 72)
    return "\n".join(lines)


def main(argv: Optional[Sequence[str]] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    as_json = "--json" in argv
    mode = "null" if "null" in argv else "bounds"

    if mode == "null":
        # 依次演示普通规则与逐列声明空值相等，便于直接观察差异。
        for flags in ((False, False, False), (True, True, True)):
            req = build_null_demo_request(null_equal=flags)
            result = analyze_join(req)
            if as_json:
                print(result.json())
            else:
                print(render_report(result, req))
        return 0

    request = build_demo_request()
    result = analyze_join(request)
    if as_json:
        print(result.json())
    else:
        print(render_report(result, request))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
