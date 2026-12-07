"""结果的文本渲染与 JSON 可序列化转换。"""

from __future__ import annotations

import json
from dataclasses import asdict
from typing import Any

from .solver import PlanResult


def _step_to_dict(step: Any) -> dict[str, Any]:
    return {
        "index": step.index,
        "layer_id": step.layer_id,
        "variant_id": step.variant_id,
        "kind": step.kind,
        "stored_bytes": step.stored,
        "output_bytes": step.output,
        "dictionary_id": step.dictionary_id,
        "dict_closure": list(step.dict_closure),
        "resident_dicts": list(step.resident_dicts),
        "resident_dict_bytes": step.resident_dict_bytes,
        "persistent_before_bytes": step.persistent_before,
        "input_bytes": step.input_bytes,
        "peak_bytes": step.peak,
        "capacity_bytes": step.capacity,
        "space_fits": step.space_fits,
        "excess_bytes": step.excess,
        "download_step_bytes": step.download_step_bytes,
        "download_cumulative_bytes": step.download_cumulative,
        "loaded_dicts": list(step.loaded_dicts),
        "released_dicts": list(step.released_dicts),
        "persistent_after_bytes": step.persistent_after,
        "settled_occupancy_bytes": step.settled_occupancy,
    }


def _result_to_dict(result: Any) -> dict[str, Any] | None:
    if result is None:
        return None
    return {
        "machine_id": result.machine_id,
        "assignment": [
            {"layer_id": lid, "variant_id": vid} for lid, vid in result.assignment
        ],
        "steps": [_step_to_dict(s) for s in result.steps],
        "used_dictionaries": sorted(result.used_dictionaries),
        "required_artifacts": [
            f"{k[0]}:{k[1]}" for k in sorted(result.required_artifacts)
        ],
        "total_download_bytes": result.total_download,
        "download_cap_bytes": result.download_cap,
        "download_fits": result.download_fits,
        "space_fits": result.space_fits,
        "feasible": result.feasible,
        "max_peak_bytes": result.max_peak,
        "min_headroom_bytes": result.min_headroom,
        "base_existing_bytes": result.base_existing_bytes,
        "first_failure": (
            asdict(result.first_failure) if result.first_failure is not None else None
        ),
    }


def plan_to_dict(result: PlanResult) -> dict[str, Any]:
    data: dict[str, Any] = {
        "instance_name": result.instance_name,
        "status": "optimal" if result.ok else "infeasible",
        "disk": None,
        "infeasible_machines": [
            {
                "machine_id": im.machine_id,
                "reason": im.reason,
                "message": im.message,
                "candidate_count": im.diagnosis.candidate_count,
                "space_best": _result_to_dict(im.diagnosis.space_best),
                "download_best": _result_to_dict(im.diagnosis.download_best),
            }
            for im in result.infeasible
        ],
        "machine_reports": {},
        "stats": asdict(result.stats),
    }
    if result.plan is not None:
        size_by_dict = dict(result.plan.dict_sizes)
        data["disk"] = {
            "total_bytes": result.plan.total_bytes,
            "variants": [
                {
                    "layer_id": e.layer_id,
                    "variant_id": e.variant.id,
                    "kind": e.variant.kind,
                    "stored_bytes": e.variant.stored,
                    "output_bytes": e.variant.output,
                    "dictionary_id": e.variant.dictionary,
                }
                for e in result.plan.variant_entries
            ],
            "dictionaries": [
                {"dict_id": did, "size_bytes": size_by_dict[did]}
                for did in result.plan.dictionary_ids
            ],
            "artifact_keys": [
                f"{k[0]}:{k[1]}" for k in sorted(result.plan.artifact_keys)
            ],
        }
    for mid, report in result.reports.items():
        data["machine_reports"][mid] = {
            "machine_id": mid,
            "temp_space": report.machine.temp_space,
            "download_cap": report.machine.download_cap,
            "existing": list(report.machine.existing),
            "order": list(report.machine.order),
            "selected_variant_ids": (
                list(report.option.variant_ids) if report.option else None
            ),
            "feasible": report.feasible,
            "result": _result_to_dict(report.result),
            "diagnosis_reason": report.diagnosis.reason if report.diagnosis else None,
            "diagnosis_message": (
                report.diagnosis.message if report.diagnosis else None
            ),
        }
    return data


def plan_to_json(result: PlanResult, *, indent: int = 2) -> str:
    return json.dumps(plan_to_dict(result), indent=indent, ensure_ascii=False)


def _bar(width: int = 90) -> str:
    return "=" * width


def render_machine_report(report: Any) -> str:
    m = report.machine
    lines: list[str] = []
    verdict = "可行" if report.feasible else "不可行"
    lines.append(
        f"--- 机器 {m.id}  [{verdict}]  "
        f"临时空间={m.temp_space}B  下载上限={m.download_cap}B"
    )
    if m.existing:
        lines.append(f"    原有不可删除层: {', '.join(m.existing)}")
    lines.append(f"    安装顺序: {' -> '.join(m.order) if m.order else '(空)'}")

    res = report.result
    if res is None:
        lines.append("    （无账本）")
        return "\n".join(lines)

    if report.option is not None:
        lines.append(f"    选用版本序列: {', '.join(report.option.variant_ids)}")

    lines.append(
        "  #  层:版本                    类型   输入   输出    峰值(容量)   "
        "驻留字典(字节)             事件"
    )
    for s in res.steps:
        fit = "OK" if s.space_fits else "!!"
        name = f"{s.layer_id}:{s.variant_id}"
        dicts = ",".join(s.resident_dicts) or "-"
        events = []
        if s.loaded_dicts:
            events.append("加载[" + ",".join(s.loaded_dicts) + "]")
        if s.released_dicts:
            events.append("释放[" + ",".join(s.released_dicts) + "]")
        event_str = " ".join(events) or "-"
        lines.append(
            f" {fit} {s.index + 1:>2} {name:<26} {s.kind:<5} "
            f"{s.stored:>5} {s.output:>6} {s.peak:>6}({s.capacity:<7}) "
            f"{dicts:<20} {s.resident_dict_bytes:>5}  {event_str}"
        )
        if not s.space_fits:
            lines.append(
                f"        ↑ 空间违约: 峰值超出 {s.excess}B；"
                f"该步持续占用前={s.persistent_before}B"
            )

    lines.append(
        f"    最大展开峰值={res.max_peak}B（最小余量 {res.min_headroom}B）；"
        f"总下载={res.total_download}B / 上限 {res.download_cap}B"
        f"（{'满足' if res.download_fits else '超出'}）"
    )
    if res.first_failure is not None and not report.feasible:
        lines.append(f"    首个违约: [{res.first_failure.code}] {res.first_failure.message}")
    if report.diagnosis is not None:
        lines.append(f"    诊断: {report.diagnosis.message}")
    return "\n".join(lines)


def render_plan(result: PlanResult) -> str:
    lines: list[str] = []
    title = "离线安装盘装箱规划结果" + (
        f"（实例: {result.instance_name}）" if result.instance_name else ""
    )
    lines.append(_bar())
    lines.append(title)
    lines.append(_bar())

    if result.plan is not None:
        p = result.plan
        lines.append(f"单盘分发内容：盘上总字节 = {p.total_bytes} B")
        lines.append("  层版本：")
        for e in p.variant_entries:
            v = e.variant
            dep = f"  字典={v.dictionary}" if v.dictionary else ""
            lines.append(
                f"    - 层 {e.layer_id:<10} 版本 {v.id:<18} "
                f"[{v.kind}] 盘上 {v.stored}B / 展开 {v.output}B{dep}"
            )
        if p.dictionary_ids:
            lines.append("  字典（含依赖闭包）：")
            for did, size in p.dict_sizes:
                lines.append(f"    - 字典 {did:<12}  {size}B")
        lines.append(
            f"  制品键数={len(p.artifact_keys)}；"
            f"枚举序列总数={result.stats.sequences_evaluated}；"
            f"DFS 节点={result.stats.dfs_nodes}（叶 {result.stats.dfs_leaves}，"
            f"剪枝 {result.stats.dfs_pruned}）"
        )
    else:
        lines.append("不存在可构造的共享盘：没有任何机器具备可行版本序列。")

    lines.append("")
    for mid in result.reports:
        lines.append(render_machine_report(result.reports[mid]))
        lines.append("")

    if result.infeasible:
        lines.append(_bar())
        lines.append("不可行的机器：")
        for im in result.infeasible:
            lines.append(f"  - {im.machine_id} [{im.reason}]: {im.message}")
        lines.append(_bar())
        lines.append(
            "结论：所有机器均能装完的方案不存在（上述机器即使使用全部目录制品也不可行）。"
        )
    else:
        lines.append(_bar())
        lines.append("结论：所有机器均可按各自顺序装完，上方盘内容为枚举得到的最小总字节方案。")
        lines.append(_bar())
    return "\n".join(lines)
