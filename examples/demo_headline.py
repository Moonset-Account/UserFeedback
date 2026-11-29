"""题面主场景演示：整排改名 → 追溯纠正其中一段 → 双时点账单解释。

运行（在工作区根目录）：

    python3 -m examples.demo_headline
"""

from datetime import date

from bitemporal import (
    BitemporalStore,
    Correct,
    Register,
    Rename,
    Submission,
)


def main() -> None:
    store = BitemporalStore()

    s1 = store.submit(
        Submission(
            declarations=(
                Register(
                    owner="城东运营",
                    lo=1,
                    hi=101,
                    valid_from=date(2026, 1, 1),
                    reason="年初首次登记",
                ),
            )
        )
    )
    s2 = store.submit(
        Submission(
            declarations=(
                Rename(
                    owner="市政停车集团",
                    lo=1,
                    hi=101,
                    valid_from=date(2026, 2, 1),
                    reason="2 月整排划转更名",
                ),
            )
        )
    )
    s3 = store.submit(
        Submission(
            declarations=(
                Correct(
                    owner="城东运营",
                    lo=31,
                    hi=61,
                    valid_from=date(2026, 2, 1),
                    reason="2 月划转合同未覆盖 31-60 号，追溯纠正",
                ),
            )
        )
    )

    bill_day = date(2026, 3, 15)
    print(f"提交高水位推进：#{s1} 登记 -> #{s2} 整排改名 -> #{s3} 追溯纠正\n")

    print("45 号车位在业务日期 2026-03-15 的双时点查询：")
    for hwm in (1, 2, 3):
        entry = store.lookup(45, bill_day, hwm=hwm)
        print(f"  高水位 {hwd(hwm)}：{entry.owner}（版本 {entry.kind}，原因：{entry.reason}）")

    print("\n同笔更正后，整排 1-100 号在高水位 3 的可见片段：")
    for e in store.as_of(bill_day, hwm=3).entries:
        src = ",".join(str(i) for i in e.source_ids)
        print(f"  车位 [{e.lo:>3},{e.hi:>3}) -> {e.owner:<8} kind={e.kind:<8} 来源版本=[{src}]")

    explanation = store.explain_bill(45, bill_day, old_hwm=2, new_hwm=3)
    print("\n账单解释：")
    print(" ", explanation.narrative)
    for reason in explanation.reasons:
        print("  -", reason)

    print("\n来源链（根 -> 当前）：")
    current = store.lookup(45, bill_day, hwm=3)
    for v in store.lineage(current.version_id):
        print(f"  版本#{v.version_id} {v.kind:<8} 归属={v.owner:<8} 提交水位=#{v.tx_from}")


def hwd(hwm: int) -> str:
    return f"{hwm}（{'最新' if hwm == 3 else '旧水位'}）"


if __name__ == "__main__":
    main()
