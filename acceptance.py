"""题面场景端到端验收（本地合成数据，可重复运行）。"""

from merkle_range import (
    ArchiveLibrary,
    CompositeKey,
    KeyRange,
    RootRegistry,
    Row,
    Verifier,
)

MAC = b"acceptance-mac-key-0123456789ab"
lib = ArchiveLibrary(MAC)
reg = RootRegistry()


def publish(version, rows, ts):
    seal = lib.publish(version, rows, ts)
    reg.seal(seal.version, seal.root, seal.issued_at)


verifier = Verifier(reg, MAC)

# 场景 1：空区间。
publish(1, [Row("k%d" % i, i, {"memo": "row-%d" % i}) for i in range(8)],
        "2026-12-03T00:00:00Z")
empty_query = KeyRange(
    lower=CompositeKey("k4", 4),
    upper=CompositeKey("k4", 4),
    lower_inclusive=False,
    upper_inclusive=False,
)
page = lib.first_page(1, empty_query, 4)
v = verifier.verify_page(page)
assert v.is_terminal and page.rows == ()
print("[1] 空区间: 终页=%s, 行数=%d, 独立复核通过" % (v.is_terminal, len(page.rows)))

# 场景 2：相同业务键横跨三页（同键 7 行，页大小 3）。
dup_rows = [Row("dup", 100 + i, {"memo": "dup-%d" % i}) for i in range(7)]
publish(2, dup_rows, "2026-12-03T01:00:00Z")
q2 = KeyRange(lower=CompositeKey("dup", 100), upper=CompositeKey("dup", 106))
pages = [lib.first_page(2, q2, 3)]
for p in pages:
    verifier.verify_page(p)  # 每页独立验证
while pages[-1].continuation is not None:
    pages.append(lib.next_page(2, q2, 3, pages[-1].continuation))
    verifier.verify_page(pages[-1])
stitched = verifier.stitch(pages)
assert len(pages) == 3
assert [r.key.row_number for r in stitched] == list(range(100, 107))
print("[2] 同业务键横跨三页: 页数=%d, 拼接行数=%d, 逐页+整段复核通过"
      % (len(pages), len(stitched)))

# 场景 3：翻页间发布新根（查询范围不覆盖新增行，两版命中一致）。
v1_rows = [Row("k%d" % i, i, {"memo": "v1-%d" % i}) for i in range(6)]
publish(3, v1_rows, "2026-12-03T02:00:00Z")
q3 = KeyRange(upper=CompositeKey("k5", 5))  # 不含后续新增的 zzz
p1 = lib.first_page(3, q3, 3)
verifier.verify_page(p1)
# 库在翻页间封存新根（新增一行查询范围外数据）。
publish(4, v1_rows + [Row("zzz", 99, {"memo": "new-row"})],
        "2026-12-03T03:00:00Z")
p2 = lib.next_page(4, q3, 3, p1.continuation)
verifier.verify_page(p1)
verifier.verify_page(p2)  # 不同版本根，各自独立通过
joined = verifier.stitch([p1, p2])
assert {p.version for p in (p1, p2)} == {3, 4}
assert len(joined) == 6
print("[3] 翻页间发布新根: 页版本=%s, 每页独立复核通过, 拼接行数=%d"
      % ([p.version for p in (p1, p2)], len(joined)))

# 场景 4：证明中不出现范围外行的正文字段。
secret_rows = [
    Row("hit", 1, {"secret": "VISIBLE-HIT"}),
    Row("miss", 2, {"secret": "HIDDEN-SECRET"}),
]
publish(5, secret_rows, "2026-12-03T04:00:00Z")
q4 = KeyRange(lower=CompositeKey("hit", 1), upper=CompositeKey("hit", 1))
page = lib.first_page(5, q4, 10)
verifier.verify_page(page)
raw = page.to_wire(MAC)
assert b"VISIBLE-HIT" in raw and b"HIDDEN-SECRET" not in raw
print("[4] 隐私: 命中正文在线格式中, 范围外秘密字符串缺席, 复核通过")

print("\n全部题面场景验收通过")
