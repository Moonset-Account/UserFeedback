#!/usr/bin/env python3
"""题面固定场景的可运行复现脚本（纯本地合成数据，无外部依赖）。

运行：python3 scenario_demo.py
脚本末尾带断言；任一步骤与题面不符会以非零状态退出。
"""

from __future__ import annotations

from dictionary_index import DictionaryIndex


def main() -> int:
    print("=" * 72)
    print("词典前缀索引 —— 题面场景复现")
    print("=" * 72)

    # 1) 用题面给定的五行建表。
    seed = [(10, "CA"), (20, "ac"), (30, "AC"), (40, "abc"), (50, "cab")]
    index = DictionaryIndex(seed)
    print("\n[建表] 行号 -> 原词 -> 规范化检索键(casefold + NFC)")
    for row in index.rows():
        print(f"  行 {row.row_id:>3}: {row.word!r:6} -> {row.key!r}")
    print(f"  Trie 前缀节点总数（含根）: {index.prefix_count}")

    # 2) 查询 "ca"，距离上限 1，每页 2 行：首页应为 10、20。
    print("\n[查询] query='ca', max_distance=1, page_size=2")
    first_page = index.search("ca", 1, limit=2, offset=0)
    print("  首页行号:", first_page.row_ids)
    print("  首页明细:",
          [(m.row_id, m.key, m.distance) for m in first_page.matches])
    print(f"  本次实际展开前缀数: {first_page.expanded_prefixes}"
          f" / 前缀总数 {first_page.total_prefixes}")
    assert first_page.row_ids == [10, 20]

    full = index.search("ca", 1)
    print("  全量排序结果:",
          [(m.row_id, m.distance, m.key) for m in full.matches])
    assert full.row_ids == [10, 20, 30, 50]

    # 3) 打开分页游标（页大小 2），读完首页后再提交写事务。
    cursor = index.open_cursor("ca", 1, page_size=2)
    assert cursor.next_page().row_ids == [10, 20]
    print("\n[游标] 旧游标已读首页 [10, 20]，此时开启写事务：")
    print("  事务内: delete(30) + insert(15, 'CA')，退出时整体提交")

    with index.transaction() as txn:
        txn.delete(30)
        txn.insert(15, "CA")
    print(f"  提交完成，当前版本号 v{index.version}")
    print("  当前表:", [(r.row_id, r.word) for r in index.rows()])

    # 4) 旧游标继续翻页：仍读原版本的 30、50。
    old_page2 = cursor.next_page()
    print("\n[游标] 旧游标下一页:", old_page2.row_ids,
          [(m.row_id, m.word) for m in old_page2.matches])
    assert old_page2.row_ids == [30, 50]
    assert [m.word for m in old_page2.matches] == ["AC", "cab"]

    # 5) 新查询顺序应为 10、15、20、50。
    new_result = index.search("ca", 1)
    print("\n[新查询] query='ca', max_distance=1:")
    print("  顺序:", new_result.row_ids)
    print("  明细:",
          [(m.row_id, m.distance, m.key) for m in new_result.matches])
    print(f"  实际展开前缀数: {new_result.expanded_prefixes} / "
          f"{new_result.total_prefixes}")
    assert new_result.row_ids == [10, 15, 20, 50]

    # 6) 上限放宽到 2：行 40（abc）距离为 3，仍被排除。
    cap2 = index.search("ca", 2)
    print("\n[放宽上限] query='ca', max_distance=2:")
    print("  顺序:", cap2.row_ids)
    print(f"  行 40 'abc' 与 'ca' 的题面距离 = 3 (>2)，"
          f"是否命中: {40 in cap2.row_ids}")
    print(f"  实际展开前缀数: {cap2.expanded_prefixes} / "
          f"{cap2.total_prefixes}（cap=2 时叶支 abc 也被展开并在终端判距）")
    assert cap2.row_ids == [10, 15, 20, 50]
    assert 40 not in cap2.row_ids

    print("\n" + "=" * 72)
    print("全部题面断言通过 ✔")
    print("=" * 72)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
