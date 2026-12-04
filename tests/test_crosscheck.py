"""用独立的朴素全排列枚举器交叉验证记忆化 DP 的聚合结论。

朴素枚举器与生产代码不共享任何求解逻辑：它对"单元（单页/整束）"做全排列，
按张数切点分配给封套，再逐条核对页签、同文件页序与应有页序。
"""

from __future__ import annotations

import itertools
import unittest

from sealing_audit import (
    ALL_CORRECT,
    ALL_MISINSERTED,
    CONFLICT,
    INSUFFICIENT_EVIDENCE,
    audit_problem,
    problem_from_dict,
)

from tests._builders import PAGES_4, make_problem


def _brute_force(data: dict):
    problem = problem_from_dict(data)
    page_by_id = {p.page_id: p for p in problem.pages}

    bundled: set[str] = set()
    units: list[tuple[str, ...]] = []
    for bundle in problem.bundles:
        units.append(bundle.page_ids)
        bundled.update(bundle.page_ids)
    for page in problem.pages:
        if page.page_id not in bundled:
            units.append((page.page_id,))

    tab_pages = {
        tab: set(candidates) for tab, candidates in problem.tab_candidates.items()
    }
    expected = [list(plan.expected_page_ids) for plan in problem.recipients]
    scans = problem.envelopes

    def doc_order_ok(part: list[str]) -> bool:
        # 同一份文件的页只要求在"同一个封套内部"保持页序
        last: dict[str, int] = {}
        for pid in part:
            page = page_by_id[pid]
            if page.document_id in last and page.doc_index <= last[page.document_id]:
                return False
            last[page.document_id] = page.doc_index
        return True

    valid: list[list[list[str]]] = []
    # 同文件有序的单元排列才可能合法，朴素枚举仍遍历全部排列后过滤
    for perm in itertools.permutations(units):
        flat = [pid for unit in perm for pid in unit]
        cuts: list[int] = []
        cursor = 0
        ok = True
        for scan in scans:
            end = cursor + scan.sheet_count
            if end > len(flat):
                ok = False
                break
            cuts.append(end)
            cursor = end
        if not ok or cursor != len(flat):
            continue
        packing: list[list[str]] = []
        start = 0
        feasible = True
        for scan, end in zip(scans, cuts):
            part = flat[start:end]
            if not doc_order_ok(part):
                feasible = False
                break
            if part[0] not in tab_pages[scan.front_tab]:
                feasible = False
                break
            if part[-1] not in tab_pages[scan.back_tab]:
                feasible = False
                break
            packing.append(part)
            start = end
        if feasible:
            valid.append(packing)

    exact = sum(1 for packing in valid if packing == expected)
    possible: dict[str, dict[int, set[str]]] = {
        scan.envelope_id: {} for scan in scans
    }
    for packing in valid:
        for scan, part in zip(scans, packing):
            for pos, pid in enumerate(part):
                possible[scan.envelope_id].setdefault(pos, set()).add(pid)
    return valid, exact, possible


def _assert_matches_brute_force(testcase: unittest.TestCase, data: dict) -> None:
    valid, exact, possible = _brute_force(data)
    result = audit_problem(problem_from_dict(data))
    testcase.assertEqual(result.compatible_packing_count, len(valid))
    testcase.assertEqual(result.correct_packing_count, exact)
    testcase.assertEqual(
        result.misinserted_packing_count, len(valid) - exact
    )
    if not valid:
        testcase.assertEqual(result.verdict, CONFLICT)
        testcase.assertIsNotNone(result.conflict)
        return
    if exact == len(valid):
        testcase.assertEqual(result.verdict, ALL_CORRECT)
    elif exact == 0:
        testcase.assertEqual(result.verdict, ALL_MISINSERTED)
    else:
        testcase.assertEqual(result.verdict, INSUFFICIENT_EVIDENCE)
    for envelope_id, positions in possible.items():
        for pos, page_set in positions.items():
            item = result.envelope_positions[envelope_id][pos]
            testcase.assertEqual(set(item.possible_page_ids), page_set)
    # 补扫位置 = 内部（非首尾）且可能页不唯一
    for scan in problem_from_dict(data).envelopes:
        want = tuple(
            pos + 1
            for pos, page_set in possible[scan.envelope_id].items()
            if 0 < pos < scan.sheet_count - 1 and len(page_set) > 1
        )
        if result.verdict == INSUFFICIENT_EVIDENCE:
            testcase.assertEqual(result.rescan_positions[scan.envelope_id], want)
        else:
            testcase.assertEqual(result.rescan_positions[scan.envelope_id], ())


class CrossCheckTests(unittest.TestCase):
    def test_two_documents_four_pages_ambiguous_tabs(self):
        data = make_problem(
            pages=PAGES_4,
            tab_candidates={
                "tA": ["p1", "p3"],
                "tB": ["p2", "p4"],
            },
            recipients=[
                ("r1", ["p1", "p2"]),
                ("r2", ["p3", "p4"]),
            ],
            envelopes=[
                ("E1", "tA", "tB", 2),
                ("E2", "tA", "tB", 2),
            ],
        )
        _assert_matches_brute_force(self, data)

    def test_single_envelope_interleavings(self):
        data = make_problem(
            pages=PAGES_4,
            tab_candidates={
                "tFront": ["p1", "p3"],
                "tBack": ["p2", "p4"],
            },
            recipients=[("r1", ["p1", "p2", "p3", "p4"])],
            envelopes=[("E1", "tFront", "tBack", 4)],
        )
        _assert_matches_brute_force(self, data)

    def test_bundles_cross_check(self):
        data = make_problem(
            pages=PAGES_4,
            tab_candidates={
                "tA": ["p1", "p3"],
                "t2": ["p2"],
                "t4": ["p4"],
            },
            recipients=[
                ("r1", ["p1", "p2"]),
                ("r2", ["p3", "p4"]),
            ],
            envelopes=[
                ("E1", "tA", "t2", 2),
                ("E2", "tA", "t4", 2),
            ],
            bundles=[
                ("b1", ["p1", "p2"]),
                ("b2", ["p3", "p4"]),
            ],
        )
        _assert_matches_brute_force(self, data)

    def test_conflict_cross_check(self):
        data = make_problem(
            pages=[("p1", "D1", 1), ("p2", "D1", 2)],
            tab_candidates={"t1": ["p1"], "t2": ["p2"]},
            recipients=[("r1", ["p1", "p2"])],
            envelopes=[("E1", "t2", "t1", 2)],
        )
        _assert_matches_brute_force(self, data)

    def test_three_envelopes_single_sheets(self):
        pages = [
            ("p1", "D1", 1),
            ("p2", "D2", 1),
            ("p3", "D3", 1),
        ]
        data = make_problem(
            pages=pages,
            tab_candidates={"tX": ["p1", "p2", "p3"]},
            recipients=[
                ("r1", ["p1"]),
                ("r2", ["p2"]),
                ("r3", ["p3"]),
            ],
            envelopes=[
                ("E1", "tX", "tX", 1),
                ("E2", "tX", "tX", 1),
                ("E3", "tX", "tX", 1),
            ],
        )
        _assert_matches_brute_force(self, data)

    def test_mixed_sheet_counts_with_interleaving(self):
        pages = [
            ("p1", "D1", 1),
            ("p2", "D1", 2),
            ("p3", "D2", 1),
            ("p4", "D2", 2),
            ("p5", "D3", 1),
        ]
        data = make_problem(
            pages=pages,
            tab_candidates={
                "tF": ["p1", "p3", "p5"],
                "tM": ["p2", "p4"],
                "tL": ["p2", "p4", "p5"],
            },
            recipients=[
                ("r1", ["p1", "p2", "p3"]),
                ("r2", ["p4", "p5"]),
            ],
            envelopes=[
                ("E1", "tF", "tM", 3),
                ("E2", "tF", "tL", 2),
            ],
        )
        _assert_matches_brute_force(self, data)

    def test_randomized_small_cases_match_brute_force(self):
        import random

        rng = random.Random(20261204)
        for case_id in range(40):
            n_docs = rng.randint(1, 3)
            pages: list[tuple[str, str, int]] = []
            page_ids: list[str] = []
            for d in range(n_docs):
                length = rng.randint(1, 3)
                for i in range(1, length + 1):
                    pid = f"c{case_id}_p{d}_{i}"
                    pages.append((pid, f"D{d}", i))
                    page_ids.append(pid)
            # 随机把同文件连续页组成不重叠的折页束
            bundles: list[tuple[str, list[str]]] = []
            for d in range(n_docs):
                doc_pages = [
                    pid for pid in page_ids if pid.startswith(f"c{case_id}_p{d}_")
                ]
                i = 0
                while i < len(doc_pages) - 1:
                    if rng.random() < 0.5:
                        span = rng.randint(2, min(3, len(doc_pages) - i))
                        chunk = doc_pages[i : i + span]
                        bundles.append((f"b{case_id}_{d}_{i}", chunk))
                        i += span
                    else:
                        i += 1
            # 随机页签：每个页签 1~2 个候选页
            tab_candidates: dict[str, list[str]] = {}
            for idx, pid in enumerate(page_ids):
                tab_candidates[f"tab{idx}"] = [pid]
            for _ in range(rng.randint(0, 2)):
                if len(page_ids) < 2:
                    break
                a, b = rng.sample(page_ids, 2)
                tab_candidates[f"amb{len(tab_candidates)}"] = [a, b]
            tab_ids = list(tab_candidates)
            # 随机切成 1~2 个封套
            n_envelopes = rng.randint(1, min(2, len(page_ids)))
            cuts = sorted(rng.sample(range(1, len(page_ids)), n_envelopes - 1))
            sizes = [cuts[0]] if cuts else [len(page_ids)]
            if cuts:
                sizes += [b - a for a, b in zip(cuts, cuts[1:])] + [
                    len(page_ids) - cuts[-1]
                ]
            # 随机生成保持各文件页序的全局页序（合法输入前提）
            doc_queues: dict[str, list[str]] = {}
            for pid, doc, _idx in pages:
                doc_queues.setdefault(doc, []).append(pid)
            ordered: list[str] = []
            while any(doc_queues.values()):
                available = [doc for doc, queue in doc_queues.items() if queue]
                doc = rng.choice(available)
                ordered.append(doc_queues[doc].pop(0))
            plans: list[list[str]] = [[] for _ in range(n_envelopes)]
            cursor = 0
            for env_idx, size in enumerate(sizes):
                plans[env_idx] = ordered[cursor : cursor + size]
                cursor += size
            envelopes = []
            for env_idx, size in enumerate(sizes):
                front = rng.choice(tab_ids)
                back = rng.choice(tab_ids)
                envelopes.append((f"E{env_idx}", front, back, size))
            data = make_problem(
                pages=pages,
                tab_candidates=tab_candidates,
                recipients=[
                    (f"r{env_idx}", plan) for env_idx, plan in enumerate(plans)
                ],
                envelopes=envelopes,
                bundles=bundles,
            )
            with self.subTest(case_id=case_id):
                _assert_matches_brute_force(self, data)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
