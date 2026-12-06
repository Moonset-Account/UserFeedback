"""命令行入口：

* ``python3 -m projector_verify.cli verify <case.json> [--json] [--out f]``
* ``python3 -m projector_verify.cli inspect <case.json> --candidate P10-K3
     [--phase clip_a=8 ...] [--json]``

也可作为库调用 ``main(argv)``（测试使用）。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from .engine import inspect_candidate, verify_case
from .model import CaseFormatError, load_case


def _render_report_text(report) -> str:
    lines: list[str] = []
    lines.append(f"案件: {report.case_name}")
    lines.append(
        f"候选周期范围: [{report.period_range.lo}, {report.period_range.hi}] µs  "
        f"扫描周期数: {report.periods_scanned}（余数冲突淘汰 "
        f"{report.periods_with_conflict}，无公共亮拍数淘汰 "
        f"{report.periods_without_common_beats}）"
    )
    lines.append(f"参与数据集: {', '.join(report.dataset_names)}")
    lines.append("")
    v = report.verdict
    lines.append(f"判定状态: {v.status}  同一台设备可能: {v.same_device_possible}")
    lines.append(f"结论: {v.message}")
    lines.append("")
    if not report.candidates:
        lines.append("（无候选）")
        return "\n".join(lines)

    lines.append(f"候选共 {len(report.candidates)} 个（全部残差=0 的精确解释；"
                 "完整清单用 --json；相位与逐行预测用 inspect）:")
    header = f"  {'candidate':<14} {'P(µs)':>8} {'k(拍)':>6}"
    lines.append(header)
    preview_limit = 15
    for cand in report.candidates[:preview_limit]:
        lines.append(
            f"  {cand.candidate_id:<14} {cand.period:>8} {cand.beats:>6}"
        )
    if len(report.candidates) > preview_limit:
        lines.append(
            f"  ... 其余 {len(report.candidates) - preview_limit} 个候选见 JSON 报告"
            "（或用 inspect 直接按候选 id 查看）"
        )
    lines.append("")
    lines.append("观测等价组（在全部现有已判定行上预测相同的候选）:")
    for group in report.equivalence_groups:
        shown_ids = group.candidate_ids[:8]
        id_text = ", ".join(shown_ids)
        if len(group.candidate_ids) > 8:
            id_text += f", ... 共 {len(group.candidate_ids)} 个"
        periods_text = (
            f"{group.periods[0]}..{group.periods[-1]}（{len(group.periods)} 个周期）"
            if len(group.periods) > 6
            else str(group.periods)
        )
        beats_text = (
            f"{group.beats[0]}..{group.beats[-1]}（{len(group.beats)} 个拍数）"
            if len(group.beats) > 6
            else str(group.beats)
        )
        lines.append(
            f"  {group.group_id}: 周期={periods_text} 亮拍={beats_text}"
        )
        lines.append(f"      候选: {id_text}")
        lines.append(f"      说明: {group.note}")
    lines.append("")
    lines.append("用 `inspect --candidate <id>` 查看某候选的各段可行相位与逐行预测。")
    return "\n".join(lines)


def _render_view_text(view) -> str:
    cand = view.candidate
    lines = [
        f"候选 {cand.candidate_id}: P={cand.period} µs, k={cand.beats} 拍",
        "相位约定: phase=s 为亮区在 r=t mod P 环上起点；"
        "预测亮 iff (r-s) mod P < k；亮区可跨周期零点。",
        "",
    ]
    for seg_view in view.segments:
        lines.append(
            f"== 段 {seg_view.name}（role={seg_view.role}）=="
        )
        runs = ", ".join(f"[{a},{b}]" if a != b else f"[{a}]" for a, b in seg_view.phase_runs)
        lines.append(
            f"可行相位 {len(seg_view.feasible_phases)} 个，连续区间: {runs}"
        )
        lines.append(f"当前展示相位: {seg_view.selected_phase}")
        lines.append(
            f"  {'#':>4} {'t(µs)':>9} {'r':>7} {'观测':>4} {'预测':>4} "
            f"{'一致':>4} {'遮挡':>4}"
        )
        for pred in seg_view.rows:
            obs = "亮" if pred.observed else "暗"
            pxd = "亮" if pred.predicted else "暗"
            if pred.occluded:
                match = "-"
            else:
                match = "✓" if pred.match else "✗"
            lines.append(
                f"  {pred.row_index:>4} {pred.time_us:>9} {pred.residue:>7} "
                f"{obs:>4} {pxd:>4} {match:>4} "
                f"{'是' if pred.occluded else '':>4}"
            )
        mismatches = sum(1 for r in seg_view.rows if r.match is False)
        judged = sum(1 for r in seg_view.rows if not r.occluded)
        lines.append(
            f"  未遮挡行 {judged}，不一致 {mismatches}（遮挡行不参与判定）"
        )
        lines.append("")
    return "\n".join(lines)


def _parse_phase_overrides(items: Sequence[str] | None) -> dict[str, int]:
    overrides: dict[str, int] = {}
    for item in items or []:
        if "=" not in item:
            raise argparse.ArgumentTypeError(
                f"--phase 参数格式应为 段名=相位，收到 {item!r}"
            )
        name, value = item.split("=", 1)
        try:
            overrides[name.strip()] = int(value.strip())
        except ValueError as exc:
            raise argparse.ArgumentTypeError(
                f"相位必须是整数，收到 {value!r}"
            ) from exc
    return overrides


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="projector_verify",
        description="定频投影机两段屏摄 + 标定片的周期/亮拍数联合校验",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_verify = sub.add_parser("verify", help="枚举全部联合可行候选并输出判定")
    p_verify.add_argument("case_file", help="案件 JSON 文件路径")
    p_verify.add_argument("--json", action="store_true", help="输出 JSON")
    p_verify.add_argument("--out", help="把 JSON 报告写入文件")
    p_verify.add_argument(
        "--max-candidates", type=int, default=None,
        help="候选总数安全上限（默认不限制，返回全部）",
    )

    p_inspect = sub.add_parser("inspect", help="查看某候选的可行相位与逐行预测")
    p_inspect.add_argument("case_file", help="案件 JSON 文件路径")
    p_inspect.add_argument("--candidate", required=True, help="候选 id，如 P16667-K4200")
    p_inspect.add_argument(
        "--phase", action="append", default=[],
        help="按段指定展示相位，格式 段名=整数相位；可重复",
    )
    p_inspect.add_argument("--json", action="store_true", help="输出 JSON")
    p_inspect.add_argument("--out", help="把 JSON 视图写入文件")

    p_demo = sub.add_parser("demo", help="运行内置本地合成演示（不读外部文件）")
    p_demo.add_argument("--json", action="store_true", help="输出演示案件的 JSON 报告")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        if args.command == "demo":
            from .synthetic import (
                narrative_alias_case,
                narrative_mismatch_case,
                narrative_same_device_case,
            )

            case, clips = narrative_same_device_case()
            report = verify_case(case)
            print(_render_report_text(report))
            true_ids = {f"P{c.true_period}-K{c.true_beats}" for c in clips}
            assert any(c.candidate_id in true_ids for c in report.candidates), (
                "演示正常场景未能恢复真实候选"
            )
            print(f"\n[demo] 真实参数 {sorted(true_ids)} 已在候选集合中 ✓")

            alias_case = narrative_alias_case()
            alias_report = verify_case(alias_case)
            print("\n" + "=" * 78)
            print(_render_report_text(alias_report))
            ids = {c.candidate_id for c in alias_report.candidates}
            assert "P10-K3" in ids and "P20-K3" in ids, "别名场景缺少设计的 P10/P20 候选"
            group_periods = {tuple(g.periods) for g in alias_report.equivalence_groups}
            assert any(10 in ps and 20 in ps for ps in group_periods), (
                "P10 与 P20 未被归入同一观测等价组"
            )
            print("\n[demo] 别名场景：P10-K3 与 P20-K3 同组报告，未按最小残差单选 ✓")

            mismatch_case = narrative_mismatch_case()
            mismatch_report = verify_case(mismatch_case)
            print("\n" + "=" * 78)
            print(_render_report_text(mismatch_report))
            assert mismatch_report.verdict.status == "no_explanation", (
                "反例场景应当无联合候选"
            )
            print("\n[demo] 反例场景：不存在共同解释，判定不支持同一设备 ✓")
            return 0

        case = load_case(args.case_file)

        if args.command == "verify":
            report = verify_case(case, max_candidates=args.max_candidates)
            if args.json:
                payload = report.to_json()
            else:
                payload = _render_report_text(report)
            if args.out:
                Path(args.out).write_text(payload + ("\n" if not args.json else ""),
                                        encoding="utf-8")
            print(payload)
            return 0

        if args.command == "inspect":
            overrides = _parse_phase_overrides(args.phase)
            report = verify_case(case)
            view = inspect_candidate(report, args.candidate, overrides)
            if args.json:
                payload = json.dumps(view.to_dict(), ensure_ascii=False, indent=2)
            else:
                payload = _render_view_text(view)
            if args.out:
                Path(args.out).write_text(payload + "\n", encoding="utf-8")
            print(payload)
            return 0

    except CaseFormatError as exc:
        print(f"输入错误: {exc}", file=sys.stderr)
        return 2
    except KeyError as exc:
        print(f"候选错误: {exc}", file=sys.stderr)
        return 2
    except ValueError as exc:
        print(f"参数错误: {exc}", file=sys.stderr)
        return 2

    parser.error(f"未知命令 {args.command!r}")
    return 2  # pragma: no cover


if __name__ == "__main__":
    raise SystemExit(main())
