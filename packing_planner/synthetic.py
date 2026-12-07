"""本地合成数据： curated 边界/交错场景 + 固定种子随机小实例生成器。

所有数据均为人工构造的离线整数字节模型，不接触任何真实系统。
测试与 ``python -m packing_planner.demo`` 都使用这里的构造器。
"""

from __future__ import annotations

import random

from .model import (
    DICT_COMPRESSED,
    ORIGINAL,
    Dictionary,
    Instance,
    LayerCatalog,
    Machine,
    Variant,
)


def build_standard_catalog() -> LayerCatalog:
    """三层层目录：两个字典，其中 DB 传递依赖 DA（依赖链）。

    手工核对用的固定数字（字节）：

    * DA=50；DB=90 且 requires=(DA,)，所以用到 DB 的版本其字典闭包为 {DA,DB}=140。
    * L1 output=300：orig stored=100；L1-dA stored=40（用 DA）。
    * L2 output=500：orig stored=200；L2-dA stored=80（用 DA）；
      L2-dB stored=60（用 DB）。
    * L3 output=400：orig stored=150；L3-dB stored=70（用 DB）。
    """
    dictionaries = {
        "DA": Dictionary("DA", size=50),
        "DB": Dictionary("DB", size=90, requires=("DA",)),
    }
    variants = {
        "L1": (
            Variant("L1-orig", "L1", ORIGINAL, stored=100, output=300),
            Variant("L1-dA", "L1", DICT_COMPRESSED, stored=40, output=300, dictionary="DA"),
        ),
        "L2": (
            Variant("L2-orig", "L2", ORIGINAL, stored=200, output=500),
            Variant("L2-dA", "L2", DICT_COMPRESSED, stored=80, output=500, dictionary="DA"),
            Variant("L2-dB", "L2", DICT_COMPRESSED, stored=60, output=500, dictionary="DB"),
        ),
        "L3": (
            Variant("L3-orig", "L3", ORIGINAL, stored=150, output=400),
            Variant("L3-dB", "L3", DICT_COMPRESSED, stored=70, output=400, dictionary="DB"),
        ),
    }
    return LayerCatalog(variants, dictionaries)


def scenario_interleave_ledger() -> Instance:
    """单机器固定序列 [L1-dA, L2-dB, L3-dB]：DA 贯穿三步、DB 在第 2 步加入。

    该场景主要供 :func:`packing_planner.simulator.simulate_machine` 的
    逐步账本断言使用（交错驻留/释放）。
    """
    catalog = build_standard_catalog()
    machine = Machine(
        id="inter",
        order=("L1", "L2", "L3"),
        temp_space=5000,
        download_cap=10_000,
    )
    return Instance(catalog=catalog, machines=(machine,), name="interleave-ledger")


def scenario_interleave_pressure() -> Instance:
    """交错压力边界：D_A 用于第 0、2 步，大字典 D_B 只在第 1 步与 D_A 同时驻留。

    强制全压缩序列的峰值（手工计算，单位 B）：

    * 第 0 步 [la-CA]：峰值 305；
    * 第 1 步 [lb-CB]：持续占用 200 + 驻留(DA100+DB400) + 输入 5 + 输出 200 = 905；
    * 第 2 步 [lc-CC]：持续占用 400 + DA100 + 5 + 200 = 705。

    因此临时空间=905 恰好可行，=904 时第 1 步违约（交错双字典峰值）。
    """
    dictionaries = {
        "DA": Dictionary("DA", size=100),
        "DB": Dictionary("DB", size=400),
    }
    variants = {
        "la": (
            Variant("la-O", "la", ORIGINAL, stored=50, output=200),
            Variant("la-CA", "la", DICT_COMPRESSED, stored=5, output=200, dictionary="DA"),
        ),
        "lb": (
            Variant("lb-O", "lb", ORIGINAL, stored=50, output=200),
            Variant("lb-CB", "lb", DICT_COMPRESSED, stored=5, output=200, dictionary="DB"),
        ),
        "lc": (
            Variant("lc-O", "lc", ORIGINAL, stored=50, output=200),
            Variant("lc-CC", "lc", DICT_COMPRESSED, stored=5, output=200, dictionary="DA"),
        ),
    }
    catalog = LayerCatalog(variants, dictionaries)
    machine = Machine(
        id="press",
        order=("la", "lb", "lc"),
        temp_space=905,
        download_cap=10_000,
    )
    return Instance(catalog=catalog, machines=(machine,), name="interleave-pressure")


def scenario_multi_variant_disk() -> Instance:
    """两台机器的唯一可行选择互相冲突，迫使单盘同时携带同层的原版与压缩版。

    数字见 tests/test_solver.py 中的手算注释；最优盘字节数恰为 340：

    * cap-machine 下载上限 150、临时 2200：只有两个字典版 [L1-dict,L2-dict] 可行
      （下载 140；峰值 1130/2130）。
    * space-machine 临时 2100、下载 200：只有两个原版 [L1-orig,L2-orig] 可行
      （第 2 步峰值恰为 2100；下载恰为 200）。
    * 共享盘并集 = 4 个版本 + 1 个字典，成本 10+10+120+100+100 = 340。
    """
    dictionaries = {"D": Dictionary("D", size=120)}
    variants = {
        "L1": (
            Variant("L1-orig", "L1", ORIGINAL, stored=100, output=1000),
            Variant("L1-dict", "L1", DICT_COMPRESSED, stored=10, output=1000, dictionary="D"),
        ),
        "L2": (
            Variant("L2-orig", "L2", ORIGINAL, stored=100, output=1000),
            Variant("L2-dict", "L2", DICT_COMPRESSED, stored=10, output=1000, dictionary="D"),
        ),
    }
    catalog = LayerCatalog(variants, dictionaries)
    machines = (
        Machine(id="cap-machine", order=("L1", "L2"), temp_space=2200, download_cap=150),
        Machine(id="space-machine", order=("L1", "L2"), temp_space=2100, download_cap=200),
    )
    return Instance(catalog=catalog, machines=machines, name="multi-variant-disk")


def scenario_infeasible_machines() -> Instance:
    """包含两类不可行机器 + 一台可行机器。

    * bad-space：既有 base 占 1500，app 任意版本峰值都 >2000（最优原版峰值 2600）。
    * bad-baseline：既有 base 占 1500 本身就超过临时空间 1000。
    * good：无既有层、容量宽松，最小盘选择为 app-orig（100B）。
    """
    dictionaries = {"bigd": Dictionary("bigd", size=500)}
    variants = {
        "base": (Variant("base-orig", "base", ORIGINAL, stored=400, output=1500),),
        "app": (
            Variant("app-orig", "app", ORIGINAL, stored=100, output=1000),
            Variant("app-dict", "app", DICT_COMPRESSED, stored=10, output=1000, dictionary="bigd"),
        ),
    }
    catalog = LayerCatalog(variants, dictionaries)
    machines = (
        Machine(
            id="bad-space",
            order=("app",),
            existing=("base",),
            temp_space=2000,
            download_cap=10_000,
        ),
        Machine(
            id="bad-baseline",
            order=("app",),
            existing=("base",),
            temp_space=1000,
            download_cap=10_000,
        ),
        Machine(id="good", order=("app",), temp_space=5000, download_cap=10_000),
    )
    return Instance(catalog=catalog, machines=machines, name="infeasible-machines")


def scenario_demo() -> Instance:
    """README/CLI 演示用的两台机器共享目录场景（标准目录 + 差异化约束）。"""
    catalog = build_standard_catalog()
    machines = (
        Machine(
            id="edge-a",
            order=("L1", "L2", "L3"),
            temp_space=3000,
            download_cap=800,
            existing=(),
        ),
        Machine(
            id="edge-b",
            order=("L3", "L2", "L1"),
            temp_space=1500,
            download_cap=700,
            existing=(),
        ),
    )
    return Instance(catalog=catalog, machines=machines, name="demo-shared-disk")


def random_instance(seed: int) -> Instance:
    """生成一个有界的随机小实例（用于与独立暴力枚举对拍最优性）。"""
    rng = random.Random(seed)
    n_layers = rng.randint(1, 3)
    layer_ids = [f"L{i}" for i in range(n_layers)]

    n_dicts = rng.randint(0, 3)
    dictionaries: dict[str, Dictionary] = {}
    for i in range(n_dicts):
        did = f"D{i}"
        requires: tuple[str, ...] = ()
        if i > 0 and rng.random() < 0.6:
            k = rng.randint(1, i)
            requires = tuple(rng.sample([f"D{j}" for j in range(i)], k=k))
        dictionaries[did] = Dictionary(did, size=rng.randint(10, 80), requires=requires)

    variants_by_layer: dict[str, tuple[Variant, ...]] = {}
    for li, lid in enumerate(layer_ids):
        output = rng.choice([100, 200, 300, 500])
        orig_stored = rng.randint(40, 140)
        variants: list[Variant] = [
            Variant(f"{lid}-orig", lid, ORIGINAL, stored=orig_stored, output=output)
        ]
        n_comp = rng.randint(0, 2)
        for k in range(n_comp):
            if not dictionaries:
                break
            did = rng.choice(tuple(dictionaries))
            stored = rng.randint(5, max(6, orig_stored - 10))
            variants.append(
                Variant(
                    f"{lid}-d{k}-{did}",
                    lid,
                    DICT_COMPRESSED,
                    stored=stored,
                    output=output,
                    dictionary=did,
                )
            )
        variants_by_layer[lid] = tuple(variants)

    catalog = LayerCatalog(variants_by_layer, dictionaries)

    n_machines = rng.randint(1, 3)
    machines: list[Machine] = []
    for mi in range(n_machines):
        order = tuple(rng.sample(layer_ids, k=rng.randint(1, n_layers)))
        remaining = [lid for lid in layer_ids if lid not in order]
        existing = tuple(rng.sample(remaining, k=rng.randint(0, len(remaining)))) if remaining else ()
        machines.append(
            Machine(
                id=f"M{mi}",
                order=order,
                existing=existing,
                temp_space=rng.randint(200, 2600),
                download_cap=rng.randint(100, 2500),
            )
        )
    return Instance(catalog=catalog, machines=tuple(machines), name=f"random-{seed}")
