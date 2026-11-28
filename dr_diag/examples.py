"""本地合成的离线诊断示例。

两个示例均为纯构造数据，不访问任何真实目标：

* :func:`build_cheapest_trap`：单独最便宜的检查反而使最坏耗时增加；
* :func:`build_interleaved_services`：并行相容、前置解锁与
  ``unknown`` 结果交错出现的示例。
"""

from __future__ import annotations

from .model import Check, Problem, Result, make_problem

# 为缩短表格而设的别名。
OK = Result.OK
BAD = Result.BAD
UNK = Result.UNKNOWN


def build_cheapest_trap() -> Problem:
    """最便宜检查反增最坏耗时的最小示例。

    四个候选故障组合::

        healthy      全部正常
        net_flap     网络抖动
        disk_slow    磁盘变慢
        dep_down     依赖服务宕机

    检查:

        quick_log  耗时 1，最便宜，但只能把 ``dep_down`` 分离出来，
                   剩下三个组合仍需耗时 4 的 ``deep_svc``；先做它的
                   最坏路径为 1 + 4 = 5。
        deep_svc   耗时 4，单独即可把四个组合分成三个结果组
                   （``dep_down`` 返回 unknown，而非 ok），最坏耗时 4。

    因此极小化最坏耗时的策略是直接做 ``deep_svc``；贪心地先挑最便宜
    的单检查会得到更差的最坏耗时 5。
    """

    checks = [
        Check("quick_log", duration=1),
        Check("deep_svc", duration=4),
    ]
    results = {
        "healthy": {"quick_log": OK, "deep_svc": OK},
        "net_flap": {"quick_log": OK, "deep_svc": BAD},
        "disk_slow": {"quick_log": OK, "deep_svc": BAD},
        "dep_down": {"quick_log": BAD, "deep_svc": UNK},
    }
    return make_problem(
        scenarios=["healthy", "net_flap", "disk_slow", "dep_down"],
        checks=checks,
        results=results,
    )


def build_interleaved_services() -> Problem:
    """并行、前置解锁与未知结果交错的示例。

    候选故障组合::

        healthy    全部正常
        quiet_twin / quiet_twin2
                   与 healthy 在所有检查上结果完全相同的静默组合，
                   任何检查都无法区分，最终形成共存歧义
        cache_bad  缓存层故障
        net_bad    网络分区
        net_bad_twin
                   与 net_bad 在并行批次上结果相同，只能靠解锁后的
                   deep_trace 区分
        port_bad   端口耗尽
        both_bad   网络与端口同时故障

    检查:

        cache_ping 耗时 6，昂贵的缓存层探测，依赖服务异常时可能返回
                   unknown；先做它会把坏分支的累计耗时显著拉长；
        net_probe  耗时 4；
        port_scan  耗时 3，与 ``net_probe`` 可并行（两两相容）；
        deep_trace 耗时 2，必须由 ``net_probe`` 解锁（上一步完成后
                   才能执行），用于在网络坏分支上复核共存故障。

    结果设计使根节点的并行批次 ``(net_probe, port_scan)``（按最大
    耗时 4 计费）严格优于任何单检查开局：先做昂贵的 ``cache_ping``
    最坏路径达到 10；单做 ``net_probe`` 或 ``port_scan`` 都会留下
    需另一检查（或解锁后的 deep_trace）才能切开的混合分区；并行
    批次一次性切开网络/端口组合，最坏仅 6。
    """

    checks = [
        Check("cache_ping", duration=6),
        Check(
            "net_probe",
            duration=4,
            parallel_with=frozenset({"port_scan"}),
        ),
        Check(
            "port_scan",
            duration=3,
            parallel_with=frozenset({"net_probe"}),
        ),
        Check("deep_trace", duration=2, requires=frozenset({"net_probe"})),
    ]
    results = {
        "healthy": {
            "cache_ping": OK,
            "net_probe": OK,
            "port_scan": OK,
            "deep_trace": OK,
        },
        "quiet_twin": {
            "cache_ping": OK,
            "net_probe": OK,
            "port_scan": OK,
            "deep_trace": OK,
        },
        "quiet_twin2": {
            "cache_ping": OK,
            "net_probe": OK,
            "port_scan": OK,
            "deep_trace": OK,
        },
        "cache_bad": {
            "cache_ping": UNK,
            "net_probe": OK,
            "port_scan": OK,
            "deep_trace": OK,
        },
        "net_bad": {
            "cache_ping": UNK,
            "net_probe": BAD,
            "port_scan": OK,
            "deep_trace": BAD,
        },
        "net_bad_twin": {
            "cache_ping": UNK,
            "net_probe": BAD,
            "port_scan": OK,
            "deep_trace": UNK,
        },
        "port_bad": {
            "cache_ping": UNK,
            "net_probe": OK,
            "port_scan": BAD,
            "deep_trace": OK,
        },
        "both_bad": {
            "cache_ping": UNK,
            "net_probe": BAD,
            "port_scan": BAD,
            "deep_trace": UNK,
        },
    }
    return make_problem(
        scenarios=[
            "healthy",
            "quiet_twin",
            "quiet_twin2",
            "cache_bad",
            "net_bad",
            "net_bad_twin",
            "port_bad",
            "both_bad",
        ],
        checks=checks,
        results=results,
    )


def build_locked_ambiguity() -> Problem:
    """前置解锁后仍无法区分、最终共存歧义的示例。

    ``deep_trace`` 必须等 ``net_probe`` 完成后解锁。``net_bad`` 与
    ``net_bad_twin`` 在 ``net_probe`` 上同为 bad，因此解锁后的
    ``deep_trace`` 仍会被执行；但二者在所有检查（含解锁后的检查）
    上结果完全相同，最终叶子必须标记为 ambiguous。第三个组合
    ``cfg_bad`` 使 ``net_probe`` 的 bad 分支在解锁前无法直接定论，
    保证 deep_trace 确实出现在路径上。
    """

    checks = [
        Check("net_probe", duration=3),
        Check("deep_trace", duration=6, requires=frozenset({"net_probe"})),
    ]
    results = {
        "healthy": {"net_probe": OK, "deep_trace": OK},
        "cfg_bad": {"net_probe": BAD, "deep_trace": BAD},
        "net_bad": {"net_probe": BAD, "deep_trace": UNK},
        "net_bad_twin": {"net_probe": BAD, "deep_trace": UNK},
    }
    return make_problem(
        scenarios=["healthy", "cfg_bad", "net_bad", "net_bad_twin"],
        checks=checks,
        results=results,
    )
