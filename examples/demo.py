#!/usr/bin/env python3
"""端到端合成数据演示：规划 -> 物化封套链 -> 回放 -> 签发凭证 -> 故障拒签。

运行（在仓库根目录）::

    python3 examples/demo.py

仅使用本地合成数据与标准库，不联网、不读取凭据。输出中的拒绝码由库的
真实回放校验产生。
"""

from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
TESTS = os.path.join(ROOT, "tests")
for p in (ROOT, TESTS):
    if p not in sys.path:
        sys.path.insert(0, p)

import support as fault  # noqa: E402  复用测试中的故障注入工具
import migration_lib as ml  # noqa: E402


def line(char: str = "=", n: int = 78) -> None:
    print(char * n)


def print_plan(plan: ml.MigrationPlan) -> None:
    print(f"[规划] feasible={plan.feasible}  总代价={plan.total_cost}  跳数={plan.hop_count}")
    print(f"[规划] 源对象: {plan.source_ref}")
    header = f"{'跳':>2} {'路径':<28} {'通道':<22} {'代价':>4}  收紧后用途 / 绑定模板"
    print(header)
    print("-" * 78)
    for h in plan.hops:
        attrs = h.provable_attributes
        print(
            f"{h.seq:>2} {h.from_device_id + '->' + h.to_device_id:<28} "
            f"{h.channel_id:<22} {h.cost:>4}  "
            f"{','.join(sorted(h.carried_usages)):<32} "
            f"tpl={h.template_id}  ref={attrs['binding']['source_name']}"
            f"@v{attrs['binding']['source_version']}"
        )
        print(f"     逐跳可证属性: {', '.join(attrs['provable_attributes'])}")
        print(f"     继承证明: {', '.join(attrs['proofs_inherited'])}")
    if plan.diagnostics:
        print("[规划] 诊断/说明:", "; ".join(plan.diagnostics))


def show_refusals(title: str, report: ml.ReplayReport) -> None:
    print(f"[回放] {title}: ok={report.ok}")
    for r in report.refusals:
        print(f"    - seq={r.seq} code={r.code.value}  {r.message}")
    if not report.refusals:
        print("    （无拒绝项）")


def main() -> int:
    line()
    print("密钥托管平台离线迁移库 —— 本地合成数据验证演示")
    line()

    world = ml.build_default_world()
    request = world.build_request(chain_id="demo-migration")
    print("合成拓扑:")
    for d in world.devices:
        print(f"  设备 {d.device_id:<13} 域={d.domain_id:<14} 模板={d.template_id}")
    print("互认域对:", world.trust.mutual_pairs())
    print("目标应用必需用途:", sorted(request.required_usages))
    print("源对象当前权限:", sorted(request.source.usages))
    print("两项历史证明:", [p.proof_id for p in request.source.proofs])
    print()

    # 1) 规划
    plan = ml.plan_migration(request)
    if not plan.feasible:
        print("规划失败:", plan.diagnostics)
        return 1
    print_plan(plan)
    print()

    # 2) 物化 + 回放 + 签发
    chain = plan.materialize(world.build_builder())
    authority = world.build_authority()
    report = authority.replay(chain)
    show_refusals("正常迁移链", report)
    for hop in report.hops:
        print(f"  跳{hop.seq}: {hop.from_device_id} -> {hop.to_device_id} "
              f"校验全部通过={all(hop.checks.values())} "
              f"已验证声明 {len(hop.provable_attributes['verified_claims'])} 项")
    credential = authority.issue_credential(chain)
    print(f"[凭证] 已签发 {credential.credential_id} "
          f"MAC校验={authority.verify_credential(credential)}")
    print(f"[凭证] 目标设备={credential.target_device_id} 最终用途={credential.final_usages}")
    print(f"[凭证] 已验证历史证明={credential.proof_ids}")
    print()

    # 3) 边界/故障场景
    line("-")
    print("故障场景 A：旧封套重放（同一已签发放行的链再次提交）")
    try:
        authority.issue_credential(chain)
        print("  异常：重放链竟然签发成功！")
        return 2
    except ml.CredentialRefused as exc:
        codes = [r.code.value for r in exc.refusals]
        print(f"  已拒绝签出，原因码={codes}")
    print()

    line("-")
    print("故障场景 B：同名不同版本（封套绑定 v2，链上对象为 v1，MAC 合法）")
    bad_b = fault.inject_version_mismatch(chain, world, seq=1, new_version=2)
    rep_b = world.build_authority().replay(bad_b)
    show_refusals("同名不同版本", rep_b)
    try:
        world.build_authority().issue_credential(bad_b)
        print("  异常：版本不符链竟然签发成功！")
        return 2
    except ml.CredentialRefused as exc:
        print(f"  签发闸门拒绝，原因码={[r.code.value for r in exc.refusals]}")
    print()

    line("-")
    print("故障场景 C：中途收紧掉必需用途（第 3 跳丢失 decrypt）")
    bad_c = fault.inject_usage_drop(chain, world, seq=3, dropped=("decrypt",))
    rep_c = world.build_authority().replay(bad_c)
    show_refusals("必需用途丢失", rep_c)
    try:
        world.build_authority().issue_credential(bad_c)
        print("  异常：用途丢失链竟然签发成功！")
        return 2
    except ml.CredentialRefused as exc:
        print(f"  签发闸门拒绝，原因码={[r.code.value for r in exc.refusals]}")
    print()

    line("-")
    print("故障场景 D：普通导入（sensitive 标记自填为 True，但证明不继承）")
    bad_d = fault.inject_ordinary_import(chain, seq=2, sensitive_flag=True)
    print(f"  第2跳落地副本 sensitive={bad_d.steps[1].replica.sensitive} "
          f"继承证明数={len(bad_d.steps[1].replica.proofs)}")
    rep_d = world.build_authority().replay(bad_d)
    show_refusals("普通导入", rep_d)
    try:
        world.build_authority().issue_credential(bad_d)
        print("  异常：普通导入链竟然签发成功！")
        return 2
    except ml.CredentialRefused as exc:
        print(f"  签发闸门拒绝，原因码={[r.code.value for r in exc.refusals]}")
    print()

    line("-")
    print("交错场景 E：重放台账命中 + 同名不同版本同时出现")
    auth_e = world.build_authority()
    auth_e.issue_credential(chain)  # 消费原始封套
    bad_e = fault.inject_version_mismatch(chain, world, seq=1, new_version=7)
    rep_e = auth_e.replay(bad_e)
    print(f"  报告共 {len(rep_e.refusals)} 条拒绝；原因码="
          f"{sorted(set(rep_e.codes()))}")
    assert rep_e.has_code(ml.RefusalCode.ENVELOPE_REPLAYED)
    assert rep_e.has_code(ml.RefusalCode.VERSION_MISMATCH)
    print("  断言通过：两类交错故障均被同一份回放报告捕获")
    print()

    line("=")
    print("演示完成：正常链签发成功；A-E 故障/交错场景均被防御性拦截。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
