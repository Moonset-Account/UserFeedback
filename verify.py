#!/usr/local/bin/python3
"""P01「流式 JSON 字符串转写」本地核验入口。

按任务约定，在项目根目录执行::

    /usr/local/bin/python3 verify.py

本脚本会：

1. 运行项目测试模块 ``test_stream_transcriber``（unittest，亦可被 pytest 收集）；
2. 以随题公开参考材料 ``P01.py`` 的 ``json_chars`` 生成器为独立 oracle，
   在多种种子 / 记录数 / 分片策略（整段、逐字节、定长、随机切点、每个字节
   边界的两段切分）下，把项目实现 ``stream_transcriber.StreamingTranscriber``
   的事件流（含字节偏移）与 ``P01.Pack.events`` 做严格相等比对；
3. 单独核验题面边界：高位代理先到不产生占位事件、低位到齐整块发出、
   结束引号可在任意晚的片段到达、转义引号与反斜杠歧义、UTF-8 跨片段；
4. 以子进程方式核验命令行入口（``--demo`` 与 P01 bundle stdin 两种用法）；
5. 输出观测值（规模、事件数、耗时、吞吐）并在全部通过时打印
   ``VERIFY RESULT: PASS``，否则打印 ``VERIFY RESULT: FAIL`` 并返回非零。

仅使用本机工作区文件与本机进程，不访问网络。
"""

from __future__ import annotations

import base64
import json
import os
import random
import subprocess
import sys
import time
import unittest
from pathlib import Path
from typing import Any, Dict, List, Tuple

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# 被捕获输出可能被重定向到管道/文件，统一按 UTF-8 输出，保证中文与 emoji 可见。
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    except Exception:
        pass

import P01  # noqa: E402  随题参考材料 / oracle
import stream_transcriber as st  # noqa: E402
import test_stream_transcriber as tests  # noqa: E402

PUBLISHED_SEED = 17
PUBLISHED_RECORDS = 4

# 核验用的种子 / 记录数矩阵（含题面发布的默认用例）。
ORACLE_CASES: List[Tuple[int, int]] = [
    (17, 4),    # P01.py 命令行默认参数
    (17, 0),    # 空线流
    (1, 1),
    (2, 3),
    (3, 7),
    (11, 16),
    (42, 9),
    (2026, 32),
    (503, 24),
    (987654, 64),
]

FAILURE_MESSAGES: List[str] = []
OBSERVED: Dict[str, Any] = {
    "python": sys.version.split()[0],
    "executable": sys.executable,
    "root": str(ROOT),
    "oracle_cases": len(ORACLE_CASES),
}


def ok(condition: bool, name: str, detail: str = "") -> bool:
    """记录一条核验结果；失败时登记原因。"""
    mark = "PASS" if condition else "FAIL"
    line = f"[{mark}] {name}"
    if detail:
        line += f" — {detail}"
    print(line)
    if not condition:
        FAILURE_MESSAGES.append(f"{name}: {detail}")
    return condition


# ---------------------------------------------------------------------------
# 1) unittest 测试套件
# ---------------------------------------------------------------------------

def run_unittest_suite() -> bool:
    print("\n" + "=" * 78)
    print("STEP 1/4  运行项目测试 test_stream_transcriber（unittest）")
    print("=" * 78)
    loader = unittest.TestLoader()
    suite = loader.loadTestsFromModule(tests)
    runner = unittest.TextTestRunner(stream=sys.stdout, verbosity=2)
    result = runner.run(suite)
    OBSERVED["unittest"] = {
        "tests_run": result.testsRun,
        "failures": len(result.failures),
        "errors": len(result.errors),
        "subtests_note": "大量 subTest 在内部逐一切片核验",
    }
    return result.wasSuccessful()


# ---------------------------------------------------------------------------
# 2) P01 oracle 分片矩阵
# ---------------------------------------------------------------------------

def strategies_for(wire: bytes, rng: random.Random):
    """生成 (策略名, 片段列表)；片段均为 bytes。"""
    yield "whole", [wire]
    yield "byte-at-a-time", [bytes((b,)) for b in wire]
    for size in (1, 2, 3, 5, 8, 16, 32, 64):
        yield f"fixed-{size}", [wire[i:i + size] for i in range(0, len(wire), size)]
    for trial in range(8):
        if len(wire) <= 1:
            yield f"random-{trial}", [wire]
            continue
        max_cuts = min(len(wire) - 1, 24)
        n_cuts = rng.randrange(1, max_cuts + 1)
        cuts = sorted(rng.sample(range(1, len(wire)), n_cuts))
        bounds = [0] + cuts + [len(wire)]
        chunks = [wire[a:b] for a, b in zip(bounds, bounds[1:])]
        yield f"random-{trial}", chunks


def assert_valid_scalars(events: List[st.Event], case_label: str) -> None:
    """不变量：合法线流上不得出现替换符/孤立代理等占位字符。"""
    for ev in events:
        if ev.kind != "char" or ev.value is None:
            continue
        if "�" in ev.value:
            raise AssertionError(f"{case_label}: 出现 U+FFFD 占位字符: {ev.value!r}")
        for ch in ev.value:
            if 0xD800 <= ord(ch) <= 0xDFFF:
                raise AssertionError(
                    f"{case_label}: 发出了孤立代理码元 U+{ord(ch):04X}"
                )


def run_oracle_matrix() -> bool:
    print("\n" + "=" * 78)
    print("STEP 2/4  P01 oracle 分片矩阵（事件序列 + 字节偏移严格比对）")
    print("=" * 78)

    all_passed = True
    total_runs = 0
    total_bytes_through_runs = 0
    total_events_compared = 0
    matrix_started = time.perf_counter()
    byte_bench_bytes = 0
    byte_bench_seconds = 0.0

    for seed, records in ORACLE_CASES:
        pack = P01.json_chars(random.Random(seed), records)
        wire = bytes(pack.data)
        expected: List[List[Any]] = [list(pair) for pair in pack.events]
        case_events = len(expected)
        rng = random.Random((seed * 1_000_003 + records * 97 + 17) & 0xFFFFFFFF)

        case_ok = True
        case_runs = 0
        for name, chunks in strategies_for(wire, rng):
            started = time.perf_counter()
            parser = st.StreamingTranscriber()
            observed_events: List[st.Event] = []
            for chunk in chunks:
                observed_events.extend(parser.feed(chunk))
            parser.finish()
            elapsed = time.perf_counter() - started

            observed_pairs = [e.pair() for e in observed_events]
            case_runs += 1
            total_runs += 1
            total_bytes_through_runs += len(wire)
            total_events_compared += case_events

            if name == "byte-at-a-time":
                byte_bench_bytes += len(wire)
                byte_bench_seconds += elapsed

            try:
                assert_valid_scalars(observed_events, f"seed={seed} rec={records} {name}")
                if observed_pairs != expected:
                    # 找出首个差异，便于定位。
                    first = next(
                        (i for i, (a, b) in enumerate(zip(expected, observed_pairs)) if a != b),
                        min(len(expected), len(observed_pairs)),
                    )
                    raise AssertionError(
                        f"事件不一致（首个差异索引 {first}）: "
                        f"expected={expected[first:first + 2]} "
                        f"observed={observed_pairs[first:first + 2]} "
                        f"lens={len(expected)}/{len(observed_pairs)}"
                    )
            except AssertionError as exc:
                case_ok = False
                all_passed = False
                ok(False, f"oracle seed={seed} records={records} [{name}]", str(exc))
                break  # 该用例已失败，继续下一种子

        # 额外：对发布默认线流做“每个字节边界两段切分”的穷举核验。
        if (seed, records) == (PUBLISHED_SEED, PUBLISHED_RECORDS):
            for cut in range(len(wire) + 1):
                parser = st.StreamingTranscriber()
                parser.feed(wire[:cut])
                parser.feed(wire[cut:])
                parser.finish()
                total_runs += 1
                total_bytes_through_runs += len(wire)
                total_events_compared += case_events
                if [e.pair() for e in parser.events] != expected:
                    case_ok = False
                    all_passed = False
                    ok(False, f"exhaustive-cut seed={seed} cut={cut}", "事件不一致")
                    break
            else:
                ok(True, "exhaustive two-cut (published wire)",
                   f"{len(wire) + 1} 个切点全部一致")

        if case_ok:
            n_char = sum(1 for _, ev in expected if ev[0] == "char")
            n_end = sum(1 for _, ev in expected if ev[0] == "end")
            print(f"[PASS] oracle seed={seed:<6} records={records:<3} "
                  f"wire={len(wire):<5}B events={case_events:<3} "
                  f"(char={n_char}, end={n_end}) runs={case_runs}")

    matrix_seconds = time.perf_counter() - matrix_started

    # 大规模性能/指标观测：1000 条记录 + 逐字节喂入。
    big_pack = P01.json_chars(random.Random(20261212), 1000)
    big_wire = bytes(big_pack.data)
    big_expected = [list(pair) for pair in big_pack.events]
    bench_started = time.perf_counter()
    big_parser = st.StreamingTranscriber()
    for b in big_wire:
        big_parser.feed(bytes((b,)))
    big_parser.finish()
    big_seconds = time.perf_counter() - bench_started
    big_match = [e.pair() for e in big_parser.events] == big_expected

    big_rng = random.Random(4242)
    chunked_started = time.perf_counter()
    big_chunk_ok = True
    big_random_runs = 0
    for name, chunks in strategies_for(big_wire, big_rng):
        if not name.startswith("random-"):
            continue
        big_random_runs += 1
        big_parser2 = st.StreamingTranscriber()
        for c in chunks:
            big_parser2.feed(c)
        big_parser2.finish()
        if [e.pair() for e in big_parser2.events] != big_expected:
            big_chunk_ok = False
            ok(False, f"large corpus {name}", "随机分片事件不一致")
            break
    big_chunk_seconds = time.perf_counter() - chunked_started
    big_chunk_match = big_chunk_ok

    ok(big_match, "large corpus (1000 records) byte-at-a-time",
       f"wire={len(big_wire)}B events={len(big_expected)} "
       f"time={big_seconds * 1000:.1f}ms throughput={len(big_wire) / max(big_seconds, 1e-9) / 1024:.1f} KiB/s")
    ok(big_chunk_match, "large corpus random chunks",
       f"time={big_chunk_seconds * 1000:.1f}ms")

    OBSERVED["oracle_matrix"] = {
        "parser_runs": total_runs,
        "sum_wire_bytes_per_run": total_bytes_through_runs,
        "events_compared": total_events_compared,
        "matrix_wall_seconds": round(matrix_seconds, 4),
        "byte_at_a_time_bytes": byte_bench_bytes,
        "byte_at_a_time_seconds": round(byte_bench_seconds, 4),
        "byte_at_a_time_KiB_per_s": round(
            byte_bench_bytes / max(byte_bench_seconds, 1e-9) / 1024, 1
        ),
        "large_corpus": {
            "records": 1000,
            "wire_bytes": len(big_wire),
            "events": len(big_expected),
            "byte_at_a_time_ms": round(big_seconds * 1000, 1),
            "byte_at_a_time_KiB_per_s": round(
                len(big_wire) / max(big_seconds, 1e-9) / 1024, 1
            ),
            "random_chunks_ms": round(big_chunk_seconds * 1000, 1),
        },
    }
    print("\n观测指标（oracle 矩阵）:")
    print(json.dumps(OBSERVED["oracle_matrix"], ensure_ascii=False, indent=2))
    return all_passed and big_match and big_chunk_match


# ---------------------------------------------------------------------------
# 3) 题面边界的确定性场景（含中间态断言）
# ---------------------------------------------------------------------------

def run_boundary_scenarios() -> bool:
    print("\n" + "=" * 78)
    print("STEP 3/4  题面边界场景（代理对先行 / 迟到引号 / 跨片段 UTF-8 等）")
    print("=" * 78)
    passed = True

    # 3.1 高位代理先到：无任何事件与占位；低位到齐整块发出；引号可极晚到达。
    try:
        wire = b'"\\uD83D\\uDE03"'
        p = st.StreamingTranscriber()
        assert p.feed(wire[:7]) == []                 # 开引号 + 完整高位转义
        assert p.events == []
        assert p.pending_high_surrogate == 0xD83D
        assert p.feed(wire[7:13]) == [st.Event(13, "char", "\U0001F603")]
        assert p.pending_high_surrogate is None
        assert [e.kind for e in p.events] == ["char"]  # 结束引号仍未到
        p.feed(wire[13:])
        p.finish()
        assert [e.pair() for e in p.events] == [
            [13, ["char", "\U0001F603"]], [14, ["end"]]
        ]
        ok(True, "high-surrogate-first -> block emit after low; late quote",
           "中间态 events=[]，最终偏移 13/14")
    except AssertionError as exc:
        passed = False
        ok(False, "surrogate/late-quote scenario", repr(exc))

    # 3.2 发布默认线流中所有含 emoji 的记录：在每一处高位转义结束位置切一刀，
    #     前缀的事件必须恰好等于 oracle 中 offset <= 切点 的事件（高位自身
    #     不产生事件），且解析器处于 pending-high 状态；补全剩余字节后全等。
    try:
        pack = P01.json_chars(random.Random(PUBLISHED_SEED), PUBLISHED_RECORDS)
        wire = bytes(pack.data)
        expected_all = [list(pair) for pair in pack.events]
        marker = b"\\uD83D"
        pos = 0
        checked = 0
        while True:
            idx = wire.find(marker, pos)
            if idx < 0:
                break
            high_end = idx + len(marker)  # 高位转义最后字节的 1 基结束偏移
            p = st.StreamingTranscriber()
            p.feed(wire[:high_end])
            assert p.pending_high_surrogate == 0xD83D
            prefix_expected = [pair for pair in expected_all if pair[0] <= high_end]
            assert [e.pair() for e in p.events] == prefix_expected, (
                f"high cut@{high_end}: prefix events mismatch"
            )
            p.feed(wire[high_end:])
            p.finish()
            assert [e.pair() for e in p.events] == expected_all
            checked += 1
            pos = idx + len(marker)
        assert checked >= 1, "发布用例中应至少包含一个代理对"
        ok(True, "all high-surrogate cut points in published wire",
           f"{checked} 处高位代理切点：前缀无占位且与 oracle 前缀一致，补全后全等")
        OBSERVED["surrogate_cut_points_checked"] = checked
    except AssertionError as exc:
        passed = False
        ok(False, "published surrogate cut points", repr(exc))

    # 3.3 逐字节喂入一条含原始 UTF-8 馆字与转义引号的手工线流。
    try:
        p = P01.Pack()
        p.add('"')
        p.add("馆", ["char", "馆"])
        p.add(r'\"', ["char", '"'])
        p.add('"', ["end"])
        parser = st.StreamingTranscriber()
        for b in bytes(p.data):
            parser.feed(bytes((b,)))
        parser.finish()
        assert [e.pair() for e in parser.events] == [list(x) for x in p.events]
        # 馆字事件偏移必须是其 UTF-8 第三字节位置 4。
        assert parser.events[0] == st.Event(4, "char", "馆")
        ok(True, "raw UTF-8 + escaped quote bytewise",
           f"wire={len(p.data)}B, events={len(p.events)}")
    except AssertionError as exc:
        passed = False
        ok(False, "utf8/escaped-quote fixture", repr(exc))

    # 3.4 空线流 / 空字符串 / 多字符串首尾相接。
    try:
        assert st.transcribe_bytes(b"") == []
        assert [e.pair() for e in st.transcribe_bytes(b'""')] == [[2, ["end"]]]
        assert [e.pair() for e in st.transcribe_bytes(b'"a""b"')] == [
            [2, ["char", "a"]], [3, ["end"]],
            [5, ["char", "b"]], [6, ["end"]],
        ]
        ok(True, "empty wire / empty string / concatenated strings")
    except AssertionError as exc:
        passed = False
        ok(False, "empty/concat fixtures", repr(exc))

    # 3.5 未完成流必须被 finish() 识别为失败（而不是静默产出占位）。
    try:
        for bad in (b'"abc', b'"abc\\', b'"\\u12', b'"\xe9\xa6', b'"\\uD83D'):
            parser = st.StreamingTranscriber()
            parser.feed(bad)
            try:
                parser.finish()
            except st.IncompleteStreamError:
                continue
            raise AssertionError(f"半截流未被拒绝: {bad!r}")
        ok(True, "truncated streams raise IncompleteStreamError", "5 种半截形态")
    except AssertionError as exc:
        passed = False
        ok(False, "truncated-stream handling", repr(exc))

    return passed


# ---------------------------------------------------------------------------
# 4) 命令行端到端 + 参考材料完整性
# ---------------------------------------------------------------------------

def run_cli_and_material_checks() -> bool:
    print("\n" + "=" * 78)
    print("STEP 4/4  命令行端到端核验与 P01.py 参考材料完整性")
    print("=" * 78)
    passed = True
    py = sys.executable
    cli = ROOT / "stream_transcriber.py"

    # 4.1 P01.py 保持原样且可运行：直接执行其 CLI，解析输出 bundle。
    try:
        proc = subprocess.run(
            [py, str(ROOT / "P01.py"), str(PUBLISHED_RECORDS), str(PUBLISHED_SEED)],
            cwd=str(ROOT), capture_output=True, text=True, timeout=60,
        )
        assert proc.returncode == 0, proc.stderr
        bundle = json.loads(proc.stdout)
        wire = base64.b64decode(bundle["wire_base64"])
        assert bundle["events"] == P01.json_chars(
            random.Random(PUBLISHED_SEED), PUBLISHED_RECORDS
        ).events
        ok(True, "P01.py reference material intact and runnable",
           f"stdout bundle wire={len(wire)}B events={len(bundle['events'])}")
        OBSERVED["p01_published"] = {"wire_bytes": len(wire),
                                     "events": len(bundle["events"])}
    except Exception as exc:  # noqa: BLE001
        passed = False
        ok(False, "P01.py run", f"{type(exc).__name__}: {exc}")

    # 4.2 CLI --demo：进程内实现经脚本入口运行，并自报 match_reference。
    try:
        proc = subprocess.run(
            [py, str(cli), "--demo", str(PUBLISHED_RECORDS), str(PUBLISHED_SEED)],
            cwd=str(ROOT), capture_output=True, text=True, timeout=60,
        )
        assert proc.returncode == 0, f"rc={proc.returncode} stderr={proc.stderr}"
        demo = json.loads(proc.stdout)
        assert demo["match_reference"] is True
        assert demo["wire_bytes"] == 96 and demo["count"] == 28
        ok(True, "CLI --demo matches P01 oracle",
           f"wire={demo['wire_bytes']}B events={demo['count']}")
    except Exception as exc:  # noqa: BLE001
        passed = False
        ok(False, "CLI --demo", f"{type(exc).__name__}: {exc}\n{getattr(exc, 'stdout', '')}")

    # 4.3 CLI 从 stdin 读取 P01 风格 bundle（任意分片由库调用覆盖，这里验管道）。
    try:
        pack = P01.json_chars(random.Random(31337), 12)
        bundle_obj = {
            "wire_base64": base64.b64encode(bytes(pack.data)).decode("ascii"),
            "events": pack.events,
        }
        proc = subprocess.run(
            [py, str(cli)], cwd=str(ROOT),
            input=json.dumps(bundle_obj, ensure_ascii=False),
            capture_output=True, text=True, timeout=60,
        )
        assert proc.returncode == 0, f"rc={proc.returncode} stderr={proc.stderr}"
        out = json.loads(proc.stdout)
        assert out["events"] == [list(p) for p in pack.events]
        ok(True, "CLI stdin bundle transcription matches oracle",
           f"seed=31337 records=12 events={out['count']}")
    except Exception as exc:  # noqa: BLE001
        passed = False
        ok(False, "CLI stdin bundle", f"{type(exc).__name__}: {exc}")

    # 4.4 solution.py 兼容入口可导入且指向同一实现。
    try:
        env = dict(os.environ)
        code = (
            "import sys; sys.path.insert(0, %r);"
            "import solution, stream_transcriber as s;"
            "assert solution.StreamingTranscriber is s.StreamingTranscriber;"
            "assert solution.transcribe_bytes(b'\"x\\\\uD83D\\\\uDE03\"')[-1].kind == 'end';"
            "print('solution-shim-ok')" % str(ROOT)
        )
        proc = subprocess.run([py, "-c", code], cwd=str(ROOT),
                              capture_output=True, text=True, timeout=60, env=env)
        assert proc.returncode == 0 and "solution-shim-ok" in proc.stdout, proc.stderr
        ok(True, "solution.py compatibility shim")
    except Exception as exc:  # noqa: BLE001
        passed = False
        ok(False, "solution shim subprocess", f"{type(exc).__name__}: {exc}")

    return passed


# ---------------------------------------------------------------------------
# 主入口
# ---------------------------------------------------------------------------

def main() -> int:
    started = time.perf_counter()
    print("#" * 78)
    print("# verify.py — 流式 JSON 字符串转写（P01）本地核验")
    print(f"# interpreter : {sys.executable} ({sys.version.split()[0]})")
    print(f"# root        : {ROOT}")
    print(f"# time        : {time.strftime('%Y-%m-%d %H:%M:%S')}")
    print("#" * 78)

    suite_ok = run_unittest_suite()
    matrix_ok = run_oracle_matrix()
    boundary_ok = run_boundary_scenarios()
    cli_ok = run_cli_and_material_checks()

    step_flags = {
        "unittest 测试套件": suite_ok,
        "P01 oracle 分片矩阵": matrix_ok,
        "题面边界场景": boundary_ok,
        "CLI 端到端与参考材料": cli_ok,
    }
    failed_steps = [name for name, flag in step_flags.items() if not flag]
    # 某些步骤（如 unittest）的失败细节由测试运行器直接输出；这里补登步骤级原因，
    # 保证失败汇总与退出码完整。
    for name in failed_steps:
        if not any(name.split()[0] in msg or name in msg for msg in FAILURE_MESSAGES):
            FAILURE_MESSAGES.append(f"核验步骤未通过：{name}（见上方对应输出）")

    wall = time.perf_counter() - started
    OBSERVED["verify_wall_seconds"] = round(wall, 3)
    OBSERVED["checks_passed"] = not failed_steps
    OBSERVED["failed_steps"] = failed_steps
    OBSERVED["failure_count"] = len(FAILURE_MESSAGES)

    print("\n" + "=" * 78)
    print("OBSERVED_JSON " + json.dumps(OBSERVED, ensure_ascii=False, sort_keys=True))
    print("=" * 78)
    if not failed_steps:
        print(f"VERIFY RESULT: PASS  (unittest + oracle matrix + boundary + CLI; "
              f"wall={wall:.2f}s)")
        return 0
    print(f"VERIFY RESULT: FAIL  (失败步骤={failed_steps}; "
          f"{len(FAILURE_MESSAGES)} 条原因, wall={wall:.2f}s)")
    for msg in FAILURE_MESSAGES:
        print("  - " + msg)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
