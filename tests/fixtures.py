"""本地合成发布包数据（测试夹具）。

包含两种硬件架构，刻意构造了「同编号不同语义」的冲突编号 12，
以及继承链、清除、模式条件授权、未知父服务、父链环和未声明编号。
"""

from __future__ import annotations

from capaudit import Package, load_package
from capaudit.models import ArchitectureSpec, ServiceSpec

# aa64 与 armv7 上编号 12 的语义不同 —— 裸编号不可跨架构等价看待。
AA64_CAP_MAP = {
    12: "net_raw",
    7: "setuid",
    3: "sys_time",
    9: "dac_override",
    20: "audit_write",
}

ARMV7_CAP_MAP = {
    12: "setuid",   # 与 aa64 的 12=net_raw 冲突
    7: "setuid",
    5: "net_raw",
}


def build_aa64_services() -> dict[str, ServiceSpec]:
    return {
        # 根进程：直接授权 net_raw，boot 模式额外条件授权 audit_write
        "initd": ServiceSpec(
            name="initd",
            parent=None,
            grants=(12,),
            mode_grants=(("boot", (20,)),),
            minimum=(12,),
        ),
        # 继承 initd；自身直接授权 sys_time
        "logd": ServiceSpec(
            name="logd",
            parent="initd",
            grants=(3,),
            minimum=(3, 12),
        ),
        # 继承 logd；清除继承来的 net_raw；maint 模式条件授权 dac_override
        "netd": ServiceSpec(
            name="netd",
            parent="logd",
            clears=(12,),
            mode_grants=(("maint", (9,)),),
            minimum=(3,),
        ),
        # 仅 normal 模式运行的进程，父服务不存在
        "agent": ServiceSpec(
            name="agent",
            parent="ghost",
            grants=(7,),
            minimum=(),
            modes=("normal",),
        ),
        # 仅 boot 模式运行的旧祖先进程
        "bootonly": ServiceSpec(
            name="bootonly",
            parent="initd",
            minimum=(),
            modes=("boot",),
        ),
        # 全模式运行，但父进程 bootonly 只在 boot 模式存在
        "collector": ServiceSpec(
            name="collector",
            parent="bootonly",
            minimum=(),
        ),
        # 对继承来的 sys_time 再次直接授权：溯源链应在本服务重置
        "regranted": ServiceSpec(
            name="regranted",
            parent="logd",
            grants=(3,),
            minimum=(),
        ),
        # 清除一个自身并未持有的能力：不应产生实际撤去记录
        "clearer": ServiceSpec(
            name="clearer",
            parent="initd",
            clears=(3,),
            minimum=(),
        ),
        # 全部编号均未在 aa64 映射中声明
        "badsvc": ServiceSpec(
            name="badsvc",
            parent="initd",
            grants=(99,),
            mode_grants=(("normal", (66,)),),
            clears=(88,),
            minimum=(77,),
        ),
        # 父链环成员
        "cyc_a": ServiceSpec(name="cyc_a", parent="cyc_b"),
        "cyc_b": ServiceSpec(name="cyc_b", parent="cyc_a"),
    }


def build_package() -> Package:
    aa64 = ArchitectureSpec(
        name="aa64",
        capability_map=dict(AA64_CAP_MAP),
        services=build_aa64_services(),
    )
    armv7 = ArchitectureSpec(
        name="armv7",
        capability_map=dict(ARMV7_CAP_MAP),
        services={
            "root7": ServiceSpec(name="root7", grants=(12, 7), minimum=(12,)),
        },
    )
    return Package(architectures={"aa64": aa64, "armv7": armv7})


def build_package_dict() -> dict:
    """与 build_package 等价的原始字典，供装载器测试使用。"""
    return {
        "architectures": {
            "aa64": {
                "capability_map": {str(k): v for k, v in AA64_CAP_MAP.items()},
                "services": {
                    name: {
                        "parent": svc.parent,
                        "grants": list(svc.grants),
                        "mode_grants": [[m, list(nums)] for m, nums in svc.mode_grants],
                        "clears": list(svc.clears),
                        "minimum": list(svc.minimum),
                        "modes": None if svc.modes is None else list(svc.modes),
                    }
                    for name, svc in build_aa64_services().items()
                },
            },
            "armv7": {
                "capability_map": {str(k): v for k, v in ARMV7_CAP_MAP.items()},
                "services": {
                    "root7": {
                        "parent": None,
                        "grants": [12, 7],
                        "mode_grants": [],
                        "clears": [],
                        "minimum": [12],
                        "modes": None,
                    }
                },
            },
        }
    }


def build_loaded_package() -> Package:
    return load_package(build_package_dict())
