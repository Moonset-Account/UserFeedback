#!/usr/local/bin/python3
# -*- coding: utf-8 -*-
"""
verify.py —— 本题（P11 五位量化标签线格式 / 流式迁移回放）的本地核验入口。

运行方式（题面指定）：
    /usr/local/bin/python3 verify.py

本脚本：
  1. 以随题公开参考材料 P11.py 为生成器与事件预言机（oracle），不修改该材料；
  2. 调用项目实现 solution.py（增量解码器、会话迁移快照、分块 ACK 通道、CLI）；
  3. 用真实运行校核：
       - 默认样例与多组随机夹具的编号/数量/顺序/完成偏移逐项一致；
       - 4068 个标签的确定性回放（seed=36, records=101 恰好 4068 枚）；
       - 逐字节到达时“已收齐标签立即可读”，且完成时刻与 P11 events 偏移一致；
       - 4068 线流在全部 2786 个字节切点上的“切割 + 检查点迁移 + 续读”；
       - 切点落在组头 / 组头两字节之间 / 标签中间的分类覆盖；
       - 单会话迁移快照始终 <= 96 字节（实测最大值作为观测值输出）；
       - 多段分块、会话迁移、BlockChannel ACK / 旧块不可重读；
       - 题面所述“组尾剩余位迁移 + 相反位序组 => 多出一枚零标签”的反例模型，
         并断言正确实现不产生幻影标签；
       - 60 个随机种子/组数夹具的三种读法 fuzz 与空流/截断/非法值/损坏快照边界；
       - P11.py 与 solution.py 的命令行真实子进程运行。
  任何断言失败或异常都会使进程以非零码退出。
"""

from __future__ import annotations

import base64
import hashlib
import importlib.util
import json
import os
import random
import subprocess
import sys
import time
import traceback
import zlib
from typing import Any, Dict, List, Optional, Sequence, Tuple

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)

import solution  # noqa: E402  项目实现

# --------------------------------------------------------------------------- #
# 载入随题参考材料 P11.py（按绝对路径、唯一模块名载入，避免任何同名遮蔽）
# --------------------------------------------------------------------------- #
P11_PATH = os.path.join(ROOT, "P11.py")
_spec = importlib.util.spec_from_file_location("p11_reference_material", P11_PATH)
P11 = importlib.util.module_from_spec(_spec)  # type: ignore[union-attr]
_spec.loader.exec_module(P11)  # type: ignore[union-attr]

LABEL_LIMIT = solution.MIGRATION_LIMIT  # 96

# --------------------------------------------------------------------------- #
# 极简核验记录器
# --------------------------------------------------------------------------- #
class Report:
    def __init__(self) -> None:
        self.checks = 0
        self.failures: List[str] = []
        self.observations: Dict[str, Any] = {}
        self.section_times: Dict[str, float] = {}

    def section(self, title: str) -> "Section":
        return Section(self, title)

    def check(self, name: str, cond: bool, detail: str = "") -> None:
        self.checks += 1
        if cond:
            print(f"  [PASS] {name}" + (f" — {detail}" if detail else ""))
        else:
            msg = f"{name}" + (f" — {detail}" if detail else "")
            self.failures.append(msg)
            print(f"  [FAIL] {msg}")

    def observe(self, key: str, value: Any) -> None:
        self.observations[key] = value
        print(f"  [OBS] {key} = {value}")

    def finish(self) -> int:
        print("\n" + "=" * 78)
        print("观测值汇总 OBS_JSON " + json.dumps(self.observations,
                                                  ensure_ascii=False,
                                                  sort_keys=True))
        print(f"检查项 {self.checks}，失败 {len(self.failures)}，"
              f"各段耗时(秒) {json.dumps({k: round(v, 3) for k, v in self.section_times.items()}, ensure_ascii=False)}")
        if self.failures:
            print("VERIFY FAILED:")
            for f in self.failures:
                print("  - " + f)
            return 1
        print("VERIFY OK — 全部功能、边界与 4068 回放指标核验通过")
        return 0


class Section:
    def __init__(self, rep: Report, title: str) -> None:
        self.rep = rep
        self.title = title
        self.t0 = time.perf_counter()

    def __enter__(self) -> "Section":
        print("\n" + "-" * 78)
        print(f"== {self.title} ==")
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        dt = time.perf_counter() - self.t0
        self.rep.section_times[self.title] = dt
        if exc_type is not None:
            self.rep.failures.append(f"section {self.title} raised {exc_type.__name__}: {exc}")
            traceback.print_exc()
        return False  # 让异常继续传播到 main 的兜底


# --------------------------------------------------------------------------- #
# 预言机：从 P11 Pack 提取线字节、组结构与逐项期望
# --------------------------------------------------------------------------- #
def build_oracle(pack: P11.Pack) -> Tuple[bytes, List[Dict[str, int]], List[Tuple[int, int, int, int, int]]]:
    """返回 (wire, groups, expected)。

    expected[i] = (全局编号 seq, 组号 group, 组内序号 index, 标签值 value, 完成偏移 offset)，
    直接取自 P11 生成器自己的 events（偏移在 add 字节后记录，与线偏移一致）。
    """
    wire = bytes(pack.data)
    groups: List[Dict[str, int]] = []
    pos = 0
    while pos < len(wire):
        start = pos
        endian = wire[pos]
        size = wire[pos + 1]
        pos += 2
        nb = (5 * size + 7) // 8
        payload_start = pos
        end = pos + nb
        if end > len(wire):
            raise AssertionError("oracle group payload exceeds wire")
        groups.append(dict(start=start, endian=endian, size=size, nb=nb,
                           payload_start=payload_start, end=end))
        pos = end
    if pos != len(wire):
        raise AssertionError("oracle did not consume whole wire")

    events = list(pack.events)
    expected: List[Tuple[int, int, int, int, int]] = []
    ei = 0
    seq = 0
    for gi, g in enumerate(groups):
        # 独立位运算复核：按 P11 的拼位规则解出本组标签，必须与 events 同序同值。
        digits = "".join(format(b, "08b") for b in wire[g["payload_start"]:g["end"]])
        for k in range(g["size"]):
            off, pair = events[ei]
            ei += 1
            assert pair[0] == "label", f"unexpected event kind {pair!r}"
            ev_value = pair[1]
            slot = digits[5 * k:5 * k + 5]
            if g["endian"] == 1:
                slot = slot[::-1]
            bit_value = int(slot, 2)
            assert bit_value == ev_value, (
                f"oracle internal mismatch group={gi} k={k} "
                f"bit_decode={bit_value} event={ev_value}"
            )
            expected.append((seq, gi, k, ev_value, off))
            seq += 1
    assert ei == len(events), (ei, len(events))
    assert seq == sum(g["size"] for g in groups)
    return wire, groups, expected


def tuples_of(labels: Sequence[solution.Label]) -> List[Tuple[int, int, int, int, int]]:
    return [lab.as_tuple() for lab in labels]


def naive_migration_decode(wire: bytes) -> Tuple[List[int], List[Tuple[int, int, int, int]]]:
    """题面反例模型（仅用于回归对照，不是项目实现）。

    该朴素流式读法把每组尾端不足 8 位的填充残留 ``carry`` 跨组迁移；一旦遇到
    位序相反的新组，就把迁移残留“补零结算”成一枚标签。由于残留恒为 P11 的
    右侧补 0，结算出的幻影标签值恰好是 0 —— 即题面描述的
    “再接一个相反位序的组却多出一枚零标签”。

    返回 (标签值序列, 幻影标签记录[(输出位置, 值, 旧endian, 新endian), ...])。
    """
    pos = 0
    carry = ""
    out: List[int] = []
    phantoms: List[Tuple[int, int, int, int]] = []
    prev_endian: Optional[int] = None
    while pos < len(wire):
        endian = wire[pos]
        size = wire[pos + 1]
        pos += 2
        nb = (5 * size + 7) // 8
        payload = wire[pos:pos + nb]
        pos += nb
        digits = "".join(format(b, "08b") for b in payload)

        if prev_endian is not None and endian != prev_endian and carry:
            phantom_value = int(carry.ljust(solution.LABEL_BITS, "0")[:solution.LABEL_BITS], 2)
            phantoms.append((len(out), phantom_value, prev_endian, endian))
            out.append(phantom_value)  # <-- 多出的那枚零标签
            carry = ""

        q = carry + digits
        for _k in range(size):
            slot = q[:solution.LABEL_BITS]
            q = q[solution.LABEL_BITS:]
            out.append(int(slot[::-1] if endian == 1 else slot, 2))
        carry = q  # 组尾未消费位（实为字节填充 0）被错误迁移给下一组
        prev_endian = endian
    return out, phantoms


def cut_classification(groups: Sequence[Dict[str, int]], wire_len: int) -> Tuple[set, set, set]:
    """返回 (组头区域切点集, 落在标签中间的切点集, 其余载荷切点集)。切点 c 表示前缀 wire[:c]。"""
    header_cuts: set = set()
    mid_label_cuts: set = set()
    payload_other: set = set()
    for g in groups:
        header_cuts.add(g["start"])          # 正好在组头 endian 字节之前
        header_cuts.add(g["start"] + 1)     # 切在 endian 与 size 两个头字节之间
        ps = g["payload_start"]
        for t in range(1, g["nb"]):
            c = ps + t  # 第 t 个载荷字节之前的字节边界
            if not (1 <= c < wire_len):
                continue
            crosses = any(5 * k < 8 * t < 5 * k + 5 for k in range(g["size"]))
            if crosses:
                mid_label_cuts.add(c)
            else:
                payload_other.add(c)
    return header_cuts, mid_label_cuts, payload_other


# --------------------------------------------------------------------------- #
# 各核验段
# --------------------------------------------------------------------------- #
def section_reference_cli(rep: Report) -> Tuple[bytes, List[Any], List[Tuple]]:
    with rep.section("1. 随题参考材料 P11.py 真实运行与默认样例"):
        rep.observe("python", sys.executable)
        rep.observe("p11_path", P11_PATH)
        rep.check("P11.py 保留且可导入", os.path.isfile(P11_PATH))

        # 真实子进程运行题面发布的 CLI（/usr/local/bin/python3 verify.py 时 sys.executable 即该解释器）
        proc = subprocess.run(
            [sys.executable, P11_PATH, "4", "17"],
            capture_output=True, text=True, timeout=60,
        )
        rep.check("P11.py CLI 退出码为 0", proc.returncode == 0,
                  proc.stderr.strip()[:200])
        cli_obj = json.loads(proc.stdout)
        cli_wire = base64.b64decode(cli_obj["wire_base64"])

        pack = P11.packed_bits(random.Random(17), 4)
        wire, groups, expected = build_oracle(pack)
        rep.check("CLI 输出与导入生成器逐字节一致", cli_wire == wire,
                  f"cli={len(cli_wire)}B generator={len(wire)}B")
        rep.check("CLI events 与导入生成器一致", list(cli_obj["events"]) == list(pack.events))
        rep.observe("default_records", len(groups))
        rep.observe("default_wire_bytes", len(wire))
        rep.observe("default_labels", len(expected))
        rep.check("默认样例标签数为 125", len(expected) == 125)
        return wire, groups, expected


def section_headline_4068(rep: Report) -> Tuple[bytes, List[Dict[str, int]], List[Tuple]]:
    with rep.section("2. 题面运行指标：4068 个标签的确定性回放（编号/数量/顺序逐项相同）"):
        # seed=36、101 组恰好使各组建模 size 之和 = 4068（由 P11 同一 RNG 过程决定）。
        pack = P11.packed_bits(random.Random(36), 101)
        wire, groups, expected = build_oracle(pack)
        rep.observe("headline_seed", 36)
        rep.observe("headline_records", len(groups))
        rep.observe("headline_wire_bytes", len(wire))
        rep.observe("headline_labels", len(expected))
        rep.check("回放标签总数恰为 4068", len(expected) == 4068, f"actual={len(expected)}")
        rep.check("P11 events 数恰为 4068", len(pack.events) == 4068)

        got = solution.decode_wire(wire)
        rep.check("一次性解码返回 4068 枚 Label", len(got) == 4068)
        rep.check("全字段 (seq,group,index,value,offset) 与预言机逐项相同",
                  tuples_of(got) == expected)

        values = [e[3] for e in expected]
        fingerprint = hashlib.sha256(",".join(map(str, values)).encode("ascii")).hexdigest()[:16]
        rep.observe("headline_values_sha256_16", fingerprint)
        rep.observe("headline_first_8", [f"{e[0]}:g{e[1]}/k{e[2]}={e[3]}@off{e[4]}"
                                          for e in expected[:8]])
        rep.observe("headline_last_8", [f"{e[0]}:g{e[1]}/k{e[2]}={e[3]}@off{e[4]}"
                                         for e in expected[-8:]])
        rep.check("所有标签值均在 0..31", all(0 <= v <= 31 for v in values))
        rep.check("全局编号连续 0..4067",
                  [l.seq for l in got] == list(range(4068)))
        rep.check("偏移单调不减且首事件偏移=3",
                  all(expected[i][4] <= expected[i + 1][4] for i in range(4067))
                  and expected[0][4] == 3)

        # 另一组同样 4068 标签的确定性夹具（seed=61, 109 组），排除单一参数侥幸。
        pack2 = P11.packed_bits(random.Random(61), 109)
        w2, g2, e2 = build_oracle(pack2)
        rep.check("第二组 4068 夹具 (seed=61) 也全字段一致",
                  tuples_of(solution.decode_wire(w2)) == e2,
                  f"labels={len(e2)} wire={len(w2)}")
        return wire, groups, expected


def section_immediate_timing(rep: Report,
                             default_wire: bytes, default_expected: Sequence[Tuple],
                             wire: bytes, groups: Sequence[Dict[str, int]],
                             expected: Sequence[Tuple]) -> None:
    with rep.section("3. 逐字节到达：完成时刻精确 + 空闲立即可读"):
        for tag, w, exp in (("default", default_wire, default_expected),
                           ("4068", wire, expected)):
            dec = solution.StreamDecoder()
            emitted: List[solution.Label] = []
            ptr = 0
            mismatches = 0
            for i in range(1, len(w) + 1):
                emitted.extend(dec.feed(bytes([w[i - 1]])))
                while ptr < len(exp) and exp[ptr][4] <= i:
                    ptr += 1
                if tuples_of(emitted) != list(exp[:ptr]):
                    mismatches += 1
                    if mismatches <= 2:
                        rep.check(f"[{tag}] 字节步 {i} 的已收齐前缀", False,
                                  f"emitted={len(emitted)} oracle_prefix={ptr}")
            rep.check(f"[{tag}] {len(w)} 个字节步上，每步已产出标签与 "
                     f"offset<=i 的事件前缀逐项一致", mismatches == 0,
                     f"mismatches={mismatches}")
            rep.check(f"[{tag}] 全部字节喂完后解码器处于组边界 complete", dec.complete)

        # 显式“连接空闲”场景：只喂到第一枚标签完成字节（4068 夹具前 3 字节），
        # 之后不再有任何数据；标签必须已经可读，read() 队列语义正确。
        dec = solution.StreamDecoder()
        first = dec.feed(wire[:3])
        rep.check("喂入前 3 字节即收齐首枚标签（无需等组结束/连接关闭）",
                  len(first) == 1 and first[0].value == expected[0][3]
                  and first[0].offset == expected[0][4],
                  f"got={[(l.seq, l.value, l.offset) for l in first]} "
                  f"want={(expected[0][0], expected[0][3], expected[0][4])}")
        rep.check("read() 立即取走已收齐标签",
                  [l.value for l in dec.read()] == [expected[0][3]])
        rep.check("空闲后再次 read() 为空但全量历史仍在",
                  dec.read() == [] and len(dec.labels) == 1)


def section_exhaustive_cuts(rep: Report, wire: bytes, groups: Sequence[Dict[str, int]],
                            expected: Sequence[Tuple]) -> None:
    with rep.section("4. 4068 线流全部字节切点：切割 → 会话迁移快照 → 续读"):
        header_cuts, mid_cuts, other_cuts = cut_classification(groups, len(wire))
        valid_cuts = set(range(1, len(wire)))
        hc = header_cuts & valid_cuts
        mc = mid_cuts & valid_cuts
        oc = other_cuts & valid_cuts
        max_group_span = max(g["end"] - g["start"] for g in groups)
        max_group_size = max(g["size"] for g in groups)
        rep.observe("exhaustive_cut_positions", len(wire) - 1)
        rep.observe("cuts_at_group_header_region", len(hc))
        rep.observe("cuts_mid_label", len(mc))
        rep.observe("cuts_other_payload", len(oc))
        rep.observe("max_group_span_bytes_raw", max_group_span)
        rep.observe("max_group_size", max_group_size)
        rep.check("存在落在组头区域的切点", len(hc) > 0)
        rep.check("存在落在一个标签中间（跨载荷字节）的切点", len(mc) > 0)
        # 即便按“单个未完成组的原始字节”理解迁移数据，最大组跨度（头2+载荷<=44）
        # 也远小于 96；而实际检查点快照实测最大仅十余字节。
        rep.check(f"最大组原始跨度 {max_group_span}B <= 迁移上限 {LABEL_LIMIT}B",
                  max_group_span <= LABEL_LIMIT)

        max_blob = 0
        max_blob_cut = -1
        max_blob_phase = ""
        mismatches = 0
        over_limit = 0
        t0 = time.perf_counter()

        # 每个切点 c（前缀 wire[:c]）允许的已完成标签数由事件偏移精确给出，O(1) 对齐。
        prefix_count_at_cut = [0] * (len(wire) + 1)
        for _seq, _g, _k, _v, off in expected:
            prefix_count_at_cut[off] += 1
        for i in range(1, len(wire) + 1):
            prefix_count_at_cut[i] += prefix_count_at_cut[i - 1]

        # 一个前向解码器走完全线；在每个内部切点取检查点，恢复到全新解码器后只
        # 精确比较后缀。前缀路径的逐字节正确性已在第 3 段按全部字节步核验，这里再
        # 用事件偏移计数对齐，并在走完后做一次全量相等兜底。
        forward = solution.StreamDecoder()
        prefix_tuples: List[Tuple] = []
        for c in range(1, len(wire) + 1):
            prefix_tuples.extend(lab.as_tuple()
                                 for lab in forward.feed(bytes([wire[c - 1]])))
            npref = len(prefix_tuples)
            if npref != prefix_count_at_cut[c]:
                mismatches += 1
                if mismatches <= 3:
                    rep.check(f"切点 c={c} 前缀标签计数对齐", False,
                              f"decoder={npref} oracle={prefix_count_at_cut[c]}")
            if c == len(wire):
                if prefix_tuples != list(expected):
                    mismatches += 1
                    rep.check("前向解码器走完全线后全字段等于 4068 预言机", False)
                break

            blob = forward.checkpoint()
            if len(blob) > max_blob:
                max_blob = len(blob)
                max_blob_cut = c
                max_blob_phase = "header" if forward.phase == solution._PHASE_HEADER else "payload"
            if len(blob) > LABEL_LIMIT:
                over_limit += 1

            resumed = solution.StreamDecoder.from_checkpoint(blob)
            tail_tuples = tuples_of(resumed.feed(wire[c:]))
            if tail_tuples != list(expected[npref:]):
                mismatches += 1
                if mismatches <= 3:
                    rep.check(f"切点 c={c} 迁移续读后缀", False,
                              f"tail_n={len(tail_tuples)} want={len(expected) - npref} "
                              f"blob={len(blob)}B phase={forward.phase}")
        dt = time.perf_counter() - t0
        rep.observe("exhaustive_cut_loop_seconds", round(dt, 2))
        rep.observe("max_migration_blob_bytes", max_blob)
        rep.observe("max_migration_blob_at_cut", max_blob_cut)
        rep.observe("max_migration_blob_phase", max_blob_phase)
        rep.check(f"全部 {len(wire) - 1} 个切点的检查点迁移+后缀续读与 4068 预言机逐项相同",
                  mismatches == 0, f"mismatches={mismatches}")
        rep.check(f"所有切点迁移快照 <= {LABEL_LIMIT} 字节", over_limit == 0,
                  f"max={max_blob}B at cut={max_blob_cut} phase={max_blob_phase}")
        rep.check("迁移上限常量与题面一致（96）", solution.MIGRATION_LIMIT == 96)


def chunk_plans(wire: bytes, groups: Sequence[Dict[str, int]],
                rng_seed: int) -> List[Tuple[str, List[bytes]]]:
    plans: List[Tuple[str, List[bytes]]] = []

    def fixed(n: int) -> List[bytes]:
        return [wire[i:i + n] for i in range(0, len(wire), n)]

    plans.append((f"fixed-{5}", fixed(5)))
    plans.append((f"fixed-{8}", fixed(8)))
    plans.append((f"fixed-{45}", fixed(45)))
    plans.append((f"fixed-{96}", fixed(96)))
    plans.append(("whole-groups", [wire[g["start"]:g["end"]] for g in groups]))

    rng = random.Random(rng_seed)
    chunks: List[bytes] = []
    i = 0
    while i < len(wire):
        n = rng.randrange(1, 121)
        chunks.append(wire[i:i + n])
        i += n
    plans.append((f"random-{rng_seed}", chunks))

    # 混合计划：先在若干组边界切，再在组内随机切。
    rng2 = random.Random(rng_seed + 9000)
    cuts = {0, len(wire)}
    for g in groups:
        cuts.add(g["start"])
        for _ in range(2):
            cuts.add(rng2.randrange(g["payload_start"], g["end"] + 1))
    cuts = sorted(c for c in cuts if 0 <= c <= len(wire))
    mixed = [wire[cuts[i]:cuts[i + 1]] for i in range(len(cuts) - 1)]
    plans.append((f"mixed-boundaries-{rng_seed}", mixed))
    return plans


def section_chunk_session_block(rep: Report, fixtures: Sequence[Tuple[str, bytes, List[Dict[str, int]], List[Tuple]]]) -> None:
    with rep.section("5. 多段分块 / 会话迁移 / 块 ACK 与旧块不可重读"):
        global_max_blob = 0
        total_session_migrations = 0
        total_blocks = 0

        for tag, wire, groups, expected in fixtures:
            # 用确定性 CRC 派生计划种子，保证每次核验的分块序列可复现。
            plan_seed = zlib.crc32(tag.encode("utf-8")) % 100000
            plans = chunk_plans(wire, groups, rng_seed=plan_seed)
            for plan_name, chunks in plans:
                # (a) 普通增量分块
                plain = solution.decode_chunks(chunks)
                rep.check(f"[{tag}/{plan_name}] 普通分块解码一致",
                          tuples_of(plain) == list(expected))

                # (b) 每段之间做会话迁移（快照 -> 新会话续读，编号续接）
                sess = solution.Session()
                out: List[solution.Label] = []
                plan_max = 0
                for ch in chunks:
                    out.extend(sess.feed(ch))
                    mig = sess.migrate()
                    plan_max = max(plan_max, mig.size)
                    mig.assert_within_limit(LABEL_LIMIT)
                    global_max_blob = max(global_max_blob, mig.size)
                    total_session_migrations += 1
                    sess = solution.Session.resume(mig)
                rep.check(f"[{tag}/{plan_name}] 会话迁移续读一致且快照<=96B",
                          tuples_of(out) == list(expected),
                          f"max_blob={plan_max}B migrations={len(chunks)}")

                # (c) 编号块通道：投递即解码、立即 ACK；已确认块不可重读/重投
                channel = solution.BlockChannel()
                for bid, data in enumerate(chunks):
                    channel.deliver(bid, data)
                    channel.ack(bid)
                    total_blocks += 1
                rep.check(f"[{tag}/{plan_name}] BlockChannel 逐块 ACK 后一致",
                          tuples_of(channel.labels) == list(expected),
                          f"blocks={len(chunks)} acked={channel.acked_count}")
                stale_fetch = stale_redeliver = False
                try:
                    channel.fetch(0)
                except solution.StaleBlockError:
                    stale_fetch = True
                try:
                    channel.deliver(0, b"old-block")
                except solution.StaleBlockError:
                    stale_redeliver = True
                rep.check(f"[{tag}/{plan_name}] 已确认旧块 fetch/重投均被拒绝",
                          stale_fetch and stale_redeliver)

            # 延迟 ACK 路径：ACK 前可重读块，ACK 后不可。
            ch = solution.BlockChannel()
            first_chunk = chunks[0]
            ch.deliver(0, first_chunk)
            rep.check(f"[{tag}] 未 ACK 块可 fetch 且内容原样", ch.fetch(0) == first_chunk)
            ch.ack(0)
            try:
                ch.fetch(0)
                rep.check(f"[{tag}] ACK 后 fetch 抛 StaleBlockError", False)
            except solution.StaleBlockError:
                rep.check(f"[{tag}] ACK 后 fetch 抛 StaleBlockError", True)

        rep.observe("total_session_migration_checkpoints", total_session_migrations)
        rep.observe("total_blocks_delivered_acked", total_blocks)
        rep.observe("max_migration_blob_all_plans_bytes", global_max_blob)


def section_bug_regression(rep: Report, default_wire: bytes, default_expected: Sequence[Tuple],
                           wire4068: bytes, expected4068: Sequence[Tuple]) -> None:
    with rep.section("6. 题面缺陷回归：尾部位迁移 + 相反位序组 => 多出一枚零标签"):
        # 最小两组合成线（直接按 P11 的拼位规则手工构造，保留 P11 材料不动）：
        #   组0 endian=0 size=1 value=7  -> 槽位 00111 + 填充 000 -> 字节 0x38=56
        #   组1 endian=1 size=1 value=13 -> 标准位 01101 反序 10110 + 000 -> 0xB0=176
        mini = bytes([0, 1, 0x38, 1, 1, 0xB0])
        bug_vals, phantoms = naive_migration_decode(mini)
        correct_vals = solution.decode_values(mini)
        rep.observe("mini_buggy_output", bug_vals)
        rep.observe("mini_correct_output", correct_vals)
        rep.observe("mini_phantoms", phantoms)
        rep.check("反例模型在相反位序衔接处多出一枚值为 0 的幻影标签",
                  bug_vals == [7, 0, 13] and phantoms == [(1, 0, 0, 1)],
                  f"buggy={bug_vals} phantoms={phantoms}")
        rep.check("项目实现对同一线流严格输出 [7,13]，无多余零标签",
                  correct_vals == [7, 13])

        # 发布的 4 记录 seed=17 夹具：3 次位序翻转（0->1->0->1），朴素模型各插一枚零。
        bug_default, ph_default = naive_migration_decode(default_wire)
        rep.observe("default_oracle_labels", len(default_expected))
        rep.observe("default_buggy_labels", len(bug_default))
        rep.observe("default_buggy_phantom_count", len(ph_default))
        rep.observe("default_buggy_phantoms", ph_default)
        rep.check("发布夹具上反例模型确实多 3 枚零标签（125 -> 128）",
                  len(default_expected) == 125 and len(bug_default) == 128
                  and len(ph_default) == 3
                  and all(p[1] == 0 for p in ph_default),
                  f"buggy_n={len(bug_default)} phantoms={ph_default}")
        # 把幻影位置剔除后，朴素模型的其余序列必须等于预言机（说明病灶仅在尾位迁移结算）。
        remove_at = sorted(p[0] for p in ph_default)
        cleaned = [v for i, v in enumerate(bug_default) if i not in set(remove_at)]
        rep.check("剔除幻影零后反例模型其余标签与 P11 预言机完全相同",
                  cleaned == [e[3] for e in default_expected])
        rep.check("项目实现在发布夹具上仍为精确 125 枚",
                  solution.decode_values(default_wire) == [e[3] for e in default_expected])

        # 4068 大回放同样跑一次反例模型，记录病灶规模作为运行指标对照。
        bug_4068, ph_4068 = naive_migration_decode(wire4068)
        rep.observe("replay4068_buggy_labels", len(bug_4068))
        rep.observe("replay4068_buggy_phantom_count", len(ph_4068))
        rep.check("项目实现 4068 回放不受尾位迁移缺陷影响",
                  solution.decode_values(wire4068) == [e[3] for e in expected4068])


def section_fuzz(rep: Report) -> None:
    with rep.section("7. 随机化 fuzz（多种子/多组数 × 三种读法）与异常边界"):
        rng = random.Random(20261212)
        cases = 60
        max_blob = 0
        for _case in range(cases):
            seed = rng.randrange(1 << 30)
            recs = rng.randrange(1, 121)
            pack = P11.packed_bits(random.Random(seed), recs)
            wire, _groups, expected = build_oracle(pack)

            # 读法一：一次性全字段解码。
            assert tuples_of(solution.decode_wire(wire)) == list(expected), (seed, recs)

            # 读法二：随机切点分块，且每段之间做检查点会话迁移。
            cut_set = {0, len(wire)}
            cut_set.update(rng.randrange(1, len(wire)) for _ in range(rng.randrange(1, 40)))
            cuts = sorted(cut_set)
            chunks = [wire[cuts[i]:cuts[i + 1]] for i in range(len(cuts) - 1)]
            sess = solution.Session()
            out: List[solution.Label] = []
            for ch in chunks:
                out.extend(sess.feed(ch))
                mig = sess.migrate()
                max_blob = max(max_blob, mig.size)
                assert mig.size <= LABEL_LIMIT, (seed, mig.size)
                sess = solution.Session.resume(mig)
            assert tuples_of(out) == list(expected), ("session", seed, recs)

            # 读法三：BlockChannel 先全部投递（延迟 ACK）再统一确认。
            channel = solution.BlockChannel()
            for bid, data in enumerate(chunks):
                channel.deliver(bid, data)
            assert tuples_of(channel.labels) == list(expected), ("block", seed, recs)
            channel.ack_all()
            try:
                channel.fetch(0)
                raise AssertionError("acknowledged block fetch must fail")
            except solution.StaleBlockError:
                pass

        rep.observe("fuzz_cases", cases)
        rep.observe("fuzz_max_migration_blob_bytes", max_blob)
        rep.check(f"{cases} 个随机夹具在一次性/会话迁移/延迟ACK 三种读法下全字段一致",
                  True, f"max_blob={max_blob}B")

        # 异常与边界输入
        rep.check("空线流解码为空列表", solution.decode_values(b"") == [])
        for bad, name in ((bytes([0]), "截断组头"),
                          (bytes([9, 1, 0]), "非法 endian"),
                          (b"not-a-checkpoint", "损坏迁移快照")):
            try:
                if name == "损坏迁移快照":
                    solution.StreamDecoder.from_checkpoint(bad)
                else:
                    solution.decode_wire(bad)
                rep.check(f"异常输入被拒绝：{name}", False, "未抛出异常")
            except solution.LabelStreamError:
                rep.check(f"异常输入被拒绝：{name}", True)

        dec = solution.StreamDecoder()
        dec.feed(bytes([0, 3, 0x18]))  # endian0 size3，首个载荷字节（合法线片段）
        b1, b2 = dec.checkpoint(), dec.checkpoint()
        rep.check("同一状态两次检查点序列化确定且相等", b1 == b2 and len(b1) <= LABEL_LIMIT)
        valid_block = bytes([0, 1, 0x38])  # 合法的单标签组：endian0 size1 value7
        ch = solution.BlockChannel()
        ch.deliver(0, valid_block)
        rep.check("合法块投递后解码器产出首枚标签 value=7",
                  [l.value for l in ch.labels] == [7])
        try:
            ch.deliver(0, valid_block)
            rep.check("未 ACK 重复投递抛 DuplicateBlockError", False)
        except solution.DuplicateBlockError:
            rep.check("未 ACK 重复投递抛 DuplicateBlockError", True)


def section_cli(rep: Report) -> None:
    with rep.section("8. 命令行入口真实子进程运行"):
        mini_b64 = base64.b64encode(bytes([0, 1, 0x38, 1, 1, 0xB0])).decode("ascii")
        proc = subprocess.run(
            [sys.executable, os.path.join(ROOT, "solution.py"), "--wire-base64", mini_b64],
            capture_output=True, text=True, timeout=60,
        )
        rep.check("solution.py CLI 退出码 0", proc.returncode == 0, proc.stderr.strip()[:200])
        lines = proc.stdout.strip().splitlines()
        rep.observe("solution_cli_output", lines)
        rep.check("CLI 输出两行且含正确编号/值/偏移",
                  len(lines) == 2
                  and lines[0].startswith("0\t") and "value=7" in lines[0] and "offset=3" in lines[0]
                  and lines[1].startswith("1\t") and "value=13" in lines[1] and "offset=6" in lines[1],
                  f"stdout={proc.stdout!r}")


def main() -> int:
    rep = Report()
    t_start = time.perf_counter()
    try:
        default_wire, default_groups, default_expected = section_reference_cli(rep)

        wire4068, groups4068, expected4068 = section_headline_4068(rep)

        section_immediate_timing(rep, default_wire, default_expected,
                                 wire4068, groups4068, expected4068)

        section_exhaustive_cuts(rep, wire4068, groups4068, expected4068)

        # 分块/会话/ACK 矩阵：默认夹具 + 4068 + 多组随机种子夹具
        fixtures: List[Tuple[str, bytes, List[Dict[str, int]], List[Tuple]]] = [
            ("default17-records4", default_wire, default_groups, default_expected),
            ("replay4068-seed36", wire4068, groups4068, expected4068),
        ]
        for seed, recs in ((7, 1), (11, 2), (23, 3), (99, 10), (123, 30), (2024, 60)):
            pk = P11.packed_bits(random.Random(seed), recs)
            w, gs, ex = build_oracle(pk)
            fixtures.append((f"rand-seed{seed}-r{recs}", w, gs, ex))
        section_chunk_session_block(rep, fixtures)

        section_bug_regression(rep, default_wire, default_expected, wire4068, expected4068)
        section_fuzz(rep)
        section_cli(rep)

    except Exception as exc:  # noqa: BLE001 —— 核验入口需要把任何失败转成非零退出
        print("\n[FATAL] verify 运行异常：")
        traceback.print_exc()
        rep.failures.append(f"fatal exception: {exc!r}")

    rep.observations["total_wall_seconds"] = round(time.perf_counter() - t_start, 2)
    return rep.finish()


if __name__ == "__main__":
    raise SystemExit(main())
