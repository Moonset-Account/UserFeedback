"""``stream_transcriber`` 的单元/属性测试。

既覆盖题面点名的边界（高位代理先行、成对低位、迟到的结束引号、
转义引号、跨片段 UTF-8），也用随题参考材料 ``P01.py`` 的生成器
作为独立 oracle，在多种种子、记录数与分片方式下比对完整事件序列
（含字节偏移）。

可直接运行：``/usr/local/bin/python3 -m unittest -v test_stream_transcriber``
或由项目根目录的 ``verify.py`` 统一调用；在 pytest 下同样可收集。
"""

import random
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import P01  # noqa: E402  随题公开参考材料（oracle / 夹具构造器）
import stream_transcriber as st  # noqa: E402


def reference_pairs(pack: P01.Pack):
    """把 P01.Pack.events 规范成普通 Python 列表。"""
    return [list(pair) for pair in pack.events]


def fragment(wire: bytes, strategy: str, rng: random.Random):
    """按指定策略把完整线流切成片段列表。"""
    n = len(wire)
    if strategy == "whole":
        return [wire]
    if strategy == "byte":
        return [bytes((b,)) for b in wire]
    if strategy.startswith("fixed:"):
        size = int(strategy.split(":", 1)[1])
        return [wire[i:i + size] for i in range(0, n, size)]
    if strategy == "random":
        cuts = sorted(rng.sample(range(1, n), rng.randrange(1, max(2, min(n, 12))))) if n > 1 else []
        bounds = [0] + cuts + [n]
        return [wire[a:b] for a, b in zip(bounds, bounds[1:])]
    if strategy == "adversarial":
        # 每个字节边界都单独切一次：先喂前缀再喂后缀。
        return None  # 由调用方按切点循环处理
    raise ValueError(strategy)


STRATEGIES = ["whole", "byte", "fixed:1", "fixed:2", "fixed:3",
              "fixed:5", "fixed:7", "fixed:13", "fixed:64", "random"]


class OracleMatrixTests(unittest.TestCase):
    """以 P01 生成器为 oracle 的全量一致性测试。"""

    def _assert_matches(self, pack, wire, fragments, label):
        parser = st.StreamingTranscriber()
        observed = []
        for chunk in fragments:
            observed.extend(e.pair() for e in parser.feed(chunk))
        parser.finish()
        expected = reference_pairs(pack)
        self.assertEqual(
            observed, expected,
            msg=f"[{label}] 事件序列/偏移不一致\n"
                f"expected={expected}\nobserved={observed}",
        )
        # 累加属性视图也应一致。
        self.assertEqual([e.pair() for e in parser.events], expected)
        self.assertEqual(parser.string_count,
                         sum(1 for _, ev in expected if ev[0] == "end"))

    def test_published_default_seed_all_strategies(self):
        pack = P01.json_chars(random.Random(17), 4)
        wire = bytes(pack.data)
        for strategy in STRATEGIES:
            rng = random.Random(1000 + len(strategy))
            frags = fragment(wire, strategy, rng)
            with self.subTest(strategy=strategy):
                self._assert_matches(pack, wire, frags, f"seed17/{strategy}")

    def test_exhaustive_single_cut_published_wire(self):
        pack = P01.json_chars(random.Random(17), 4)
        wire = bytes(pack.data)
        for cut in range(len(wire) + 1):
            with self.subTest(cut=cut):
                self._assert_matches(
                    pack, wire, [wire[:cut], wire[cut:]], f"cut={cut}"
                )

    def test_many_seeds_and_record_counts(self):
        for seed in (0, 1, 2, 3, 17, 42, 2026, 987654):
            for records in (0, 1, 3, 9):
                pack = P01.json_chars(random.Random(seed), records)
                wire = bytes(pack.data)
                rng = random.Random(seed * 7 + records)
                # 每种组合跑若干随机分片。
                for trial in range(6):
                    frags = fragment(wire, "random", rng)
                    with self.subTest(seed=seed, records=records, trial=trial):
                        self._assert_matches(
                            pack, wire, frags,
                            f"seed={seed} records={records} trial={trial}",
                        )
                # 逐字节是最强的定长分片，每个组合都覆盖。
                with self.subTest(seed=seed, records=records, strategy="byte"):
                    self._assert_matches(
                        pack, wire, [bytes((b,)) for b in wire],
                        f"seed={seed} records={records} byte",
                    )

    def test_large_corpus_random_fragmentation(self):
        pack = P01.json_chars(random.Random(20261212), 256)
        wire = bytes(pack.data)
        self.assertGreater(len(wire), 5000)
        rng = random.Random(555)
        for trial in range(20):
            frags = fragment(wire, "random", rng)
            self._assert_matches(pack, wire, frags, f"large/trial={trial}")


class BoundaryScenarioTests(unittest.TestCase):
    """题面点名的边界情形，使用 P01.Pack 构造带精确偏移的夹具。"""

    def test_high_surrogate_emits_nothing_until_low_arrives(self):
        # 直接驱动解析器检查“高位先到”的中间态（题面核心要求）。
        parser = st.StreamingTranscriber()
        high_escape = b'"\\uD83D'  # 含起始引号与完整高位转义，共 7 字节
        new_events = parser.feed(high_escape)
        self.assertEqual(new_events, [])
        self.assertEqual(parser.events, [])
        self.assertEqual(parser.pending_high_surrogate, 0xD83D)
        self.assertTrue(parser.is_inside_string)

        # 低位在任意晚的片段到达。
        new_events = parser.feed(b"\\uDE03")
        self.assertEqual([e.pair() for e in new_events],
                         [[13, ["char", "\U0001F603"]]])
        self.assertIsNone(parser.pending_high_surrogate)
        # 结束引号还没到：不应有 end。
        self.assertEqual([e.kind for e in parser.events], ["char"])
        parser.feed(b'"')
        parser.finish()
        self.assertEqual([e.pair() for e in parser.events],
                         [[13, ["char", "\U0001F603"]], [14, ["end"]]])

    def test_surrogate_pair_split_at_every_inside_position(self):
        wire = b'"\\uD83D\\uDE03"'
        expected = [[13, ["char", "\U0001F603"]], [14, ["end"]]]
        for cut in range(1, len(wire)):
            parser = st.StreamingTranscriber()
            parser.feed(wire[:cut])
            # 在高位已完整但低位未到的切点上，必须没有任何字符事件。
            if cut == 7:
                self.assertEqual(parser.events, [])
                self.assertEqual(parser.pending_high_surrogate, 0xD83D)
            parser.feed(wire[cut:])
            parser.finish()
            with self.subTest(cut=cut):
                self.assertEqual([e.pair() for e in parser.events], expected)

    def test_closing_quote_can_arrive_arbitrarily_late(self):
        # 先把除结束引号外的全部字节喂完，再模拟“任意晚”到达引号。
        pack = P01.json_chars(random.Random(7), 3)
        wire = bytes(pack.data)
        # 找到最后一个字节（必为某字符串的结束引号；整个线流末尾）。
        self.assertEqual(wire[-1], ord('"'))
        parser = st.StreamingTranscriber()
        parser.feed(wire[:-1])
        # 此时最后一个字符串尚未结束：参考事件去掉最后一个 end。
        expected_without_last_end = [p for p in reference_pairs(pack)
                                     if p != [len(wire), ["end"]]]
        self.assertEqual([e.pair() for e in parser.events],
                         expected_without_last_end)
        self.assertTrue(parser.is_inside_string)
        parser.feed(wire[-1:])
        parser.finish()
        self.assertEqual([e.pair() for e in parser.events],
                         reference_pairs(pack))

    def test_escaped_quote_does_not_close_string(self):
        pack = P01.Pack()
        pack.add('"')
        pack.add("a", ["char", "a"])
        pack.add(r'\"', ["char", '"'])
        pack.add("b", ["char", "b"])
        pack.add('"', ["end"])
        wire = bytes(pack.data)
        # 逐字节分片也必须得到同一结果。
        parser2 = st.StreamingTranscriber()
        parser2.feed_chunks(bytes((b,)) for b in wire)
        parser2.finish()
        self.assertEqual([e.pair() for e in parser2.events],
                         reference_pairs(pack))
        # 直接的手工断言（偏移按构造）。
        self.assertEqual(wire, b'"a\\"b"')
        self.assertEqual([e.pair() for e in parser2.events],
                         [[2, ["char", "a"]],
                          [4, ["char", '"']],
                          [5, ["char", "b"]],
                          [6, ["end"]]])

    def test_escaped_backslash_then_quote_ambiguity(self):
        pack = P01.Pack()
        pack.add('"')
        pack.add(r"\\", ["char", "\\"])   # JSON 转义的反斜杠
        pack.add(r'\"', ["char", '"'])    # JSON 转义的引号
        pack.add('"', ["end"])            # 真正的结束引号
        parser = st.StreamingTranscriber()
        parser.feed(bytes(pack.data))
        parser.finish()
        self.assertEqual([e.pair() for e in parser.events],
                         reference_pairs(pack))
        self.assertEqual([e.pair() for e in parser.events],
                         [[3, ["char", "\\"]],
                          [5, ["char", '"']],
                          [6, ["end"]]])

    def test_raw_utf8_split_bytewise_has_no_placeholder(self):
        wire = '"'.encode() + "馆".encode("utf-8") + b'"'
        parser = st.StreamingTranscriber()
        seen_char_offsets = []
        for b in wire:
            for ev in parser.feed(bytes((b,))):
                if ev.kind == "char":
                    seen_char_offsets.append((ev.offset, ev.value))
        parser.finish()
        # 多字节序列未齐前不得发字符；完成时只发一个正确标量。
        self.assertEqual(seen_char_offsets, [(4, "馆")])
        self.assertEqual([e.pair() for e in parser.events],
                         [[4, ["char", "馆"]], [5, ["end"]]])

    def test_empty_and_concatenated_strings(self):
        parser = st.StreamingTranscriber()
        parser.feed(b'""')
        parser.finish()
        self.assertEqual([e.pair() for e in parser.events],
                         [[2, ["end"]]])

        parser2 = st.StreamingTranscriber()
        parser2.feed(b'"a""b"')
        parser2.finish()
        self.assertEqual([e.pair() for e in parser2.events],
                         [[2, ["char", "a"]],
                          [3, ["end"]],
                          [5, ["char", "b"]],
                          [6, ["end"]]])

    def test_all_simple_escapes_and_bmp_unicode(self):
        wire = b'"\\b\\f\\n\\r\\t\\/\\\\\\"\\u0041\\u00e9"'
        parser = st.StreamingTranscriber()
        parser.feed(wire)
        parser.finish()
        values = [e.value for e in parser.events if e.kind == "char"]
        self.assertEqual(values,
                         ["\b", "\f", "\n", "\r", "\t", "/", "\\", '"',
                          "A", "é"])
        self.assertEqual(parser.string_count, 1)
        self.assertEqual(parser.events[-1].pair(),
                         [len(wire), ["end"]])

    def test_str_input_is_utf8_encoded(self):
        events = st.transcribe_bytes('"馆😃"')
        self.assertEqual([e.value for e in events if e.kind == "char"],
                         ["馆", "\U0001F603"])
        self.assertEqual(events[-1].offset, len('"馆😃"'.encode("utf-8")))


class ApiAndErrorTests(unittest.TestCase):
    def test_convenience_functions_agree(self):
        wire = bytes(P01.json_chars(random.Random(3), 2).data)
        a = st.transcribe_bytes(wire)
        b = st.transcribe_chunks([wire[i:i + 4] for i in range(0, len(wire), 4)])
        c = st.transcribe(wire)
        d = st.transcribe([bytes((x,)) for x in wire])  # 逐字节片段序列
        self.assertEqual([e.pair() for e in a], [e.pair() for e in b])
        self.assertEqual([e.pair() for e in a], [e.pair() for e in c])
        self.assertEqual([e.pair() for e in a], [e.pair() for e in d])

    def test_feed_returns_only_new_events(self):
        p = st.StreamingTranscriber()
        first = p.feed(b'"a')  # 起始引号无事件；'a' 在本片段内完成 -> char@2
        self.assertEqual([e.pair() for e in first], [[2, ["char", "a"]]])
        second = p.feed(b'"')
        self.assertEqual([e.pair() for e in second], [[3, ["end"]]])
        p.finish()
        with self.assertRaises(st.StreamParseError):
            p.feed(b'"')  # finish 后不允许再喂

    def test_incomplete_streams_raise_on_finish(self):
        for bad in (b'"abc', b'"abc\\', b'"abc\\u12', b'"\xe9\xa6',
                    b'"\\uD83D'):
            p = st.StreamingTranscriber()
            p.feed(bad)
            with self.subTest(bad=bad):
                with self.assertRaises(st.IncompleteStreamError):
                    p.finish()

    def test_invalid_escape_and_hex_raise(self):
        for bad in (b'"\\x"', b'"\\u12G4"', b'not-a-string'):
            p = st.StreamingTranscriber()
            with self.subTest(bad=bad):
                with self.assertRaises(st.StreamParseError):
                    p.feed(bad)

    def test_solution_shim_exports_same_class(self):
        import solution
        self.assertIs(solution.StreamingTranscriber, st.StreamingTranscriber)
        self.assertIs(solution.transcribe_bytes, st.transcribe_bytes)


if __name__ == "__main__":
    unittest.main(verbosity=2)
