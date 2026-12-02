"""随机化属性测试（本地合成数据）。

对多组随机树、随机区间与随机页大小，断言：

1. 出证页面全部通过单页复核与整段拼接；
2. 拼接命中集合与直接对原始行做区间过滤的结果完全一致；
3. 线格式往返后复核结论不变。
"""

import random
import unittest

from merkle_range import KeyRange, Page
from tests.factories import MAC_KEY, build_setup, key, make_row, row_keys


def naive_filter(rows, query):
    return sorted(
        (r for r in rows if query.contains(r.key)),
        key=lambda r: r.key,
    )


class RandomizedPropertyTests(unittest.TestCase):
    def test_many_random_trees_ranges_and_page_sizes(self):
        rng = random.Random(20261203)
        for trial in range(40):
            n = rng.randint(0, 40)
            business_keys = ["bk%03d" % rng.randint(0, 9) for _ in range(n)]
            rows = [
                make_row(business_keys[i], i, trial=trial, idx=i)
                for i in range(n)
            ]
            version = trial + 1
            library, registry, verifier = build_setup(rows, version=version)

            # 随机区间端点。
            all_keys = sorted(r.key for r in rows)
            if all_keys and rng.random() < 0.8:
                lo = rng.choice(all_keys)
                hi = rng.choice(all_keys)
                if hi < lo:
                    lo, hi = hi, lo
                query = KeyRange(
                    lower=lo,
                    upper=hi,
                    lower_inclusive=rng.random() < 0.8,
                    upper_inclusive=rng.random() < 0.8,
                )
            else:
                query = KeyRange()

            page_size = rng.randint(1, 7)
            pages = [library.first_page(version, query, page_size)]
            verifier.verify_page(pages[0])
            # 线格式往返。
            pages[0] = Page.from_wire(pages[0].to_wire(MAC_KEY), MAC_KEY)
            while pages[-1].continuation is not None:
                nxt = library.next_page(
                    version, query, page_size, pages[-1].continuation
                )
                verifier.verify_page(nxt)
                pages.append(
                    Page.from_wire(nxt.to_wire(MAC_KEY), MAC_KEY)
                )

            stitched = verifier.stitch(pages)
            expected = naive_filter(rows, query)
            self.assertEqual(
                row_keys(stitched),
                row_keys(expected),
                msg=f"trial {trial} 命中结果与朴素过滤不一致",
            )
            # 每页行数不超过页大小。
            for page in pages:
                self.assertLessEqual(len(page.rows), page_size)

    def test_random_same_business_key_clusters(self):
        rng = random.Random(424242)
        for trial in range(20):
            rows = []
            counter = 0
            for _ in range(rng.randint(1, 6)):
                bk = "cluster-%d" % rng.randint(0, 3)
                cluster_size = rng.randint(1, 6)
                for _ in range(cluster_size):
                    rows.append(make_row(bk, counter, n=counter))
                    counter += 1
            version = trial + 100
            library, registry, verifier = build_setup(rows, version=version)
            page_size = rng.randint(1, 4)
            pages = [library.first_page(version, KeyRange(), page_size)]
            while pages[-1].continuation is not None:
                pages.append(
                    library.next_page(
                        version,
                        KeyRange(),
                        page_size,
                        pages[-1].continuation,
                    )
                )
            stitched = verifier.stitch(pages)
            self.assertEqual(
                row_keys(stitched),
                row_keys(sorted(rows, key=lambda r: r.key)),
            )


if __name__ == "__main__":
    unittest.main()
