"""端到端手工演示脚本（非测试）：python3 demo.py。"""

from fractions import Fraction

from revocable import RetractableStore


def main() -> None:
    store = RetractableStore(3, Fraction(3, 7))
    store.ingest("s1", "p-a", 1, (1, 2, 1), 3, ["w"], authorized=True)
    store.ingest("s2", "p-a", 1, (3, 6, 2), 5, ["w"], authorized=True)
    store.ingest("s3", "p-b", 1, (5, None, 3), 7, ["w"], authorized=True)
    store.ingest("s4", "p-b", 1, (7, None, 4), 9, ["w"], authorized=True)

    m1 = store.fit("w")
    print("撤回前 均值:        ", m1.means)
    print("撤回前 截距/斜率:   ", m1.intercept, m1.coef)
    print("撤回前 全缺失预测:  ", store.predict("w", (None, None, None)))

    store.revoke("s1", 1)
    store.revoke("s2", 1)
    m2 = store.fit("w")
    print("撤回后 均值:        ", m2.means,
          "（列1全缺 → 补 0，p-b 的填补值联动变化）")
    print("撤回后 截距/斜率:   ", m2.intercept, m2.coef)
    print("撤回 s3 受影响窗口: ", store.revoke("s3", 1))
    print("剩余获准观测数:     ", store.active_observation_count("w"))
    store.close()


if __name__ == "__main__":
    main()
