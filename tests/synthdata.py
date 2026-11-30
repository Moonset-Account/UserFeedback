"""测试用合成数据（本地文件，不读取任何外部时区数据库）。

两个机场都包含春令时缺口与秋令时折返：

* XNY（类纽约规则）：UTC-5（冬）/ UTC-4（夏）
* XLN（类伦敦规则）：UTC+0（冬）/ UTC+1（夏）
"""

from datetime import datetime, timedelta

from flight_scan.model import FoldPolicy, OffsetSchedule, Transition
from flight_scan.planner import Bounds, Partition, PartitionKind
from flight_scan.verify import FlightRow

H = timedelta(hours=1)
M = timedelta(minutes=1)


def xny_schedule() -> OffsetSchedule:
    """XNY：2026 年春跳、秋折各一次。"""
    spring = Transition(
        at_utc=datetime(2026, 3, 8, 7, 0),
        offset_before=-5 * H,
        offset_after=-4 * H,
    )
    fall = Transition(
        at_utc=datetime(2026, 11, 1, 6, 0),
        offset_before=-4 * H,
        offset_after=-5 * H,
    )
    return OffsetSchedule([spring, fall], initial_offset=-5 * H)


def xln_schedule() -> OffsetSchedule:
    """XLN：2026 年春跳、秋折各一次。"""
    spring = Transition(
        at_utc=datetime(2026, 3, 29, 1, 0),
        offset_before=0 * H,
        offset_after=1 * H,
    )
    fall = Transition(
        at_utc=datetime(2026, 10, 25, 1, 0),
        offset_before=1 * H,
        offset_after=0 * H,
    )
    return OffsetSchedule([spring, fall], initial_offset=0 * H)


# --------------------------------------------------------------------- #
# XNY 秋折当天的分区：部分精确、部分只给宽边界
# --------------------------------------------------------------------- #
def xny_partitions() -> list[Partition]:
    day = datetime(2026, 11, 1)
    nxt = datetime(2026, 11, 2)
    hour = lambda h: day + h * H  # noqa: E731
    return [
        # 宽分区覆盖 [09:00, 17:00)，元数据不精确
        Partition("p-wide", Bounds(hour(9), hour(17)), PartitionKind.WIDE),
        # 宽分区之前的精确小时分区
        Partition("p04", Bounds(hour(4), hour(5)), PartitionKind.PRECISE),
        Partition("p05", Bounds(hour(5), hour(6)), PartitionKind.PRECISE),
        Partition("p06", Bounds(hour(6), hour(7)), PartitionKind.PRECISE),
        Partition("p07", Bounds(hour(7), hour(8)), PartitionKind.PRECISE),
        Partition("p08", Bounds(hour(8), hour(9)), PartitionKind.PRECISE),
        # 宽分区之后的精确小时分区
        Partition("p17", Bounds(hour(17), hour(18)), PartitionKind.PRECISE),
        Partition("p18", Bounds(hour(18), hour(19)), PartitionKind.PRECISE),
        # 前一天的宽分区（与查询完全不相交，应被保守剪枝）
        Partition(
            "p-prev-wide",
            Bounds(day - 24 * H, day),
            PartitionKind.WIDE,
        ),
        # 次日的精确分区
        Partition("p-next", Bounds(nxt, nxt + H), PartitionKind.PRECISE),
    ]


def xny_rows() -> list[FlightRow]:
    """XNY 秋折当天 05:00-11:00 UTC 之间，每 11 分钟一条，外加边界点。"""
    start = datetime(2026, 11, 1, 5, 0)
    end = datetime(2026, 11, 1, 11, 0)
    rows: list[FlightRow] = []
    t = start
    n = 0
    while t < end:
        rows.append(FlightRow(f"X{n:04d}", t))
        t += 11 * M
        n += 1
    # 显式补上关键边界瞬间（去重）
    extras = [
        datetime(2026, 11, 1, 6, 0),   # 折返开始（本地 02:00 第一次）
        datetime(2026, 11, 1, 7, 0),   # 折返结束（本地 02:00 第二次）
        datetime(2026, 11, 1, 9, 0),   # 宽分区左边界
        datetime(2026, 11, 1, 17, 0),  # 宽分区右边界
    ]
    existing = {r.utc_time for r in rows}
    for e in extras:
        if e not in existing and start <= e < end:
            rows.append(FlightRow(f"XB{e:%H%M}", e))
    return rows


# --------------------------------------------------------------------- #
# XLN 秋折当天的分区（UTC 跨日边界）
# --------------------------------------------------------------------- #
def xln_partitions() -> list[Partition]:
    day = datetime(2026, 10, 25)
    hour = lambda h: day + h * H  # noqa: E731
    return [
        # 宽分区覆盖 [00:00, 04:00)
        Partition("l-wide", Bounds(hour(0), hour(4)), PartitionKind.WIDE),
        Partition("l04", Bounds(hour(4), hour(5)), PartitionKind.PRECISE),
        Partition("l05", Bounds(hour(5), hour(6)), PartitionKind.PRECISE),
        Partition("l06", Bounds(hour(6), hour(7)), PartitionKind.PRECISE),
        # 前一天宽分区，右边界 23:00 早于查询最早 UTC（23:30），真正不相交
        Partition(
            "l-prev-wide",
            Bounds(day - 24 * H, day - H),
            PartitionKind.WIDE,
        ),
    ]


def xln_rows() -> list[FlightRow]:
    start = datetime(2026, 10, 25, 0, 0)
    end = datetime(2026, 10, 25, 7, 0)
    rows: list[FlightRow] = []
    t = start
    n = 0
    while t < end:
        rows.append(FlightRow(f"L{n:04d}", t))
        t += 13 * M
        n += 1
    extras = [
        datetime(2026, 10, 25, 1, 0),  # 折返开始
        datetime(2026, 10, 25, 2, 0),  # 折返结束
    ]
    existing = {r.utc_time for r in rows}
    for e in extras:
        if e not in existing:
            rows.append(FlightRow(f"LB{e:%H%M}", e))
    return rows


# XNY 春跳当天的精确分区（缺口测试）
def xny_spring_partitions() -> list[Partition]:
    day = datetime(2026, 3, 8)
    hour = lambda h: day + h * H  # noqa: E731
    return [
        Partition("s10", Bounds(hour(10), hour(11)), PartitionKind.PRECISE),
        Partition("s11", Bounds(hour(11), hour(12)), PartitionKind.PRECISE),
        Partition("s12", Bounds(hour(12), hour(13)), PartitionKind.PRECISE),
        Partition(
            "s-wide",
            Bounds(hour(11), hour(13)),
            PartitionKind.WIDE,
        ),
    ]


ALL_POLICIES = [FoldPolicy.FIRST, FoldPolicy.SECOND, FoldPolicy.BOTH]
