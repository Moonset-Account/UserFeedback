"""两个手工构造的本地合成场景，用于文档、CLI 演示与测试。

1. :func:`group_sum_spec` —— 正常场景：8 槽环形密文，两组各占两个相邻槽，
   委托方要在槽 4/5 读出两个分组总和，其余槽全零。标准电路需 4 次轮换。
2. :func:`sharing_spec` —— 交错/共享/可选实现场景：两个公开输出（不同命名
   结果向量、同一读槽 2）共享同一个“a 移到槽 2”的轮换中间项；同一目标
   ``ra`` 有直接 1 次轮换与经 ``ma_step`` 两轮换两种实现；另有错误替代
   与死分支诱饵。最优计划轮换数为 2，且共享轮换只计一次。
"""

from __future__ import annotations

from .model import Spec, spec_from_dict

#: group_sum 场景的默认合成明文（槽 0..7）。
GROUP_PLAINTEXT = [10, 20, 30, 40, 50, 60, 70, 80]

#: sharing 场景的默认合成明文。
SHARING_PLAINTEXT = [100, 200, 300, 400]


def group_sum_spec() -> Spec:
    """8 槽分组求和场景（11 个候选产生式，最优轮换 4 次）。"""
    spec_dict = {
        "name": "group-sum-n8",
        "n_slots": 8,
        "input": "ct",
        "rotation_keys": [
            {"name": "P1", "shift": 1},
            {"name": "P2", "shift": 2},
            {"name": "P3", "shift": 3},
            {"name": "P4", "shift": 4},
        ],
        "productions": [
            {"id": "mask_a0", "target": "slot_a0", "op": "mask", "refs": ["ct"],
             "mask": [1, 0, 0, 0, 0, 0, 0, 0], "note": "只保留槽0(x0)"},
            {"id": "mask_a1", "target": "slot_a1", "op": "mask", "refs": ["ct"],
             "mask": [0, 1, 0, 0, 0, 0, 0, 0], "note": "只保留槽1(x1)"},
            {"id": "mask_b2", "target": "slot_b2", "op": "mask", "refs": ["ct"],
             "mask": [0, 0, 1, 0, 0, 0, 0, 0], "note": "只保留槽2(x2)"},
            {"id": "mask_b3", "target": "slot_b3", "op": "mask", "refs": ["ct"],
             "mask": [0, 0, 0, 1, 0, 0, 0, 0], "note": "只保留槽3(x3)"},
            {"id": "rot_a0_p4", "target": "sum_a0", "op": "rotate",
             "refs": ["slot_a0"], "key": "P4",
             "note": "x0: 槽0 -> 槽4"},
            {"id": "rot_a1_p3", "target": "sum_a1", "op": "rotate",
             "refs": ["slot_a1"], "key": "P3",
             "note": "x1: 槽1 -> 槽4"},
            {"id": "rot_b2_p3", "target": "sum_b2", "op": "rotate",
             "refs": ["slot_b2"], "key": "P3",
             "note": "x2: 槽2 -> 槽5"},
            {"id": "rot_b3_p2", "target": "sum_b3", "op": "rotate",
             "refs": ["slot_b3"], "key": "P2",
             "note": "x3: 槽3 -> 槽5"},
            {"id": "add_group_a", "target": "group_a", "op": "add",
             "refs": ["sum_a0", "sum_a1"], "note": "槽4 = x0+x1"},
            {"id": "add_group_b", "target": "group_b", "op": "add",
             "refs": ["sum_b2", "sum_b3"], "note": "槽5 = x2+x3"},
            {"id": "add_result", "target": "result", "op": "add",
             "refs": ["group_a", "group_b"], "note": "合并为最终结果向量"},
        ],
        "outputs": [
            {"target": "result", "slot": 4,
             "coefficients": [1, 1, 0, 0, 0, 0, 0, 0]},
            {"target": "result", "slot": 5,
             "coefficients": [0, 0, 1, 1, 0, 0, 0, 0]},
        ],
    }
    return spec_from_dict(spec_dict)


def sharing_spec() -> Spec:
    """共享中间项 + 同目标可选实现场景（11 个候选，最优轮换 2 次）。

    契约：
      * ``out_a[2] = x0 + x1``，``out_a`` 其余槽为 0；
      * ``out_b[2] = x0 + x2``，``out_b`` 其余槽为 0。
    """
    spec_dict = {
        "name": "shared-alternatives-n4",
        "n_slots": 4,
        "input": "ct",
        "rotation_keys": [
            {"name": "P1", "shift": 1},
            {"name": "P2", "shift": 2},
            {"name": "M1", "shift": -1},
        ],
        "productions": [
            {"id": "m_a", "target": "ma", "op": "mask", "refs": ["ct"],
             "mask": [1, 0, 0, 0]},
            {"id": "m_b", "target": "mb", "op": "mask", "refs": ["ct"],
             "mask": [0, 1, 0, 0]},
            {"id": "m_c", "target": "mc", "op": "mask", "refs": ["ct"],
             "mask": [0, 0, 1, 0]},
            {"id": "r_ma_step", "target": "ma_step", "op": "rotate",
             "refs": ["ma"], "key": "P1",
             "note": "替代路线的中间步：a 槽0->槽1"},
            {"id": "r_ra_direct", "target": "ra", "op": "rotate",
             "refs": ["ma"], "key": "P2",
             "note": "廉价实现：a 槽0->槽2（被 out_a/out_b 共享）"},
            {"id": "r_ra_via", "target": "ra", "op": "rotate",
             "refs": ["ma_step"], "key": "P1",
             "note": "同目标 ra 的昂贵实现：两次轮换才到槽2"},
            {"id": "r_rb", "target": "rb", "op": "rotate",
             "refs": ["mb"], "key": "P1",
             "note": "b 槽1->槽2"},
            {"id": "add_oa", "target": "out_a", "op": "add",
             "refs": ["ra", "rb"], "note": "out_a[2] = a+b"},
            {"id": "add_ob", "target": "out_b", "op": "add",
             "refs": ["ra", "mc"], "note": "out_b[2] = a+c"},
            {"id": "add_ob_bad", "target": "out_b", "op": "add",
             "refs": ["rb", "mc"],
             "note": "同目标 out_b 的错误实现：得到 b+c，符号核对应拒绝"},
            {"id": "decoy_dead", "target": "dead", "op": "rotate",
             "refs": ["ct"], "key": "P2",
             "note": "无人引用的死分支诱饵"},
        ],
        "outputs": [
            {"target": "out_a", "slot": 2, "coefficients": [1, 1, 0, 0]},
            {"target": "out_b", "slot": 2, "coefficients": [1, 0, 1, 0]},
        ],
    }
    return spec_from_dict(spec_dict)
