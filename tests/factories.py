"""测试用合成数据与场景构造（仅本地离线数据，无外部系统）。"""

from rollout_planner import MountMode, VolumeState


def basic_two_nodes():
    """old1(2 槽, 仅旧) + new1(2 槽, 仅新)，两卷各 p=1 w=1。"""
    nodes = [
        {"id": "old1", "slots": 2, "runs_old": True, "runs_new": False},
        {"id": "new1", "slots": 2, "runs_old": False, "runs_new": True},
    ]
    volumes = [
        {"id": "v1", "old_node": "old1", "preheat": 1, "switch": 1},
        {"id": "v2", "old_node": "old1", "preheat": 1, "switch": 1},
    ]
    return nodes, volumes


def zero_cost_volumes():
    """p=0/w=0：允许同拍启动并切换。"""
    nodes = [
        {"id": "old1", "slots": 2, "runs_old": True, "runs_new": False},
        {"id": "new1", "slots": 2, "runs_old": False, "runs_new": True},
    ]
    volumes = [
        {"id": "v1", "old_node": "old1", "preheat": 0, "switch": 0},
        {"id": "v2", "old_node": "old1", "preheat": 0, "switch": 0},
    ]
    return nodes, volumes


def slot_hold_during_wait():
    """两台新版节点各 1 槽、共 2 个副本：预热槽在 WARM+WAIT 期间不释放。
    第一卷在某节点预热后持续占槽，第二卷只能用另一节点；切换完成前
    任何节点都腾不出第二个槽。终态容量（2 槽）恰好满足。"""
    nodes = [
        {"id": "old1", "slots": 2, "runs_old": True, "runs_new": False},
        {"id": "new1", "slots": 1, "runs_old": False, "runs_new": True},
        {"id": "new2", "slots": 1, "runs_old": False, "runs_new": True},
    ]
    volumes = [
        {"id": "v1", "old_node": "old1", "preheat": 2, "switch": 1},
        {"id": "v2", "old_node": "old1", "preheat": 2, "switch": 1},
    ]
    return nodes, volumes


def insufficient_new_capacity():
    """新版节点总槽位 1 < 副本数 2：静态容量约束无解。"""
    nodes = [
        {"id": "old1", "slots": 2, "runs_old": True, "runs_new": False},
        {"id": "new1", "slots": 1, "runs_old": False, "runs_new": True},
    ]
    volumes = [
        {"id": "v1", "old_node": "old1", "preheat": 1, "switch": 1},
        {"id": "v2", "old_node": "old1", "preheat": 1, "switch": 1},
    ]
    return nodes, volumes


def no_room_for_first_preheat():
    """单节点单槽单卷、p>0：没有第二个槽可用于预热，且不能同拍切换，
    因此任何一拍都无法启动预热（动态 slots 约束无解）。"""
    nodes = [
        {"id": "n1", "slots": 1, "runs_old": True, "runs_new": True},
    ]
    volumes = [
        {"id": "v1", "old_node": "n1", "preheat": 1, "switch": 1},
    ]
    return nodes, volumes


def dual_capable_single_node():
    """单节点新旧都能跑、3 槽 2 卷：2 个旧副本占 2 槽，剩 1 个备用槽。
    一次只能预热一卷，展示同节点槽位“先借后还”的串行迁移；
    切换某卷时另一卷仍可服务，min_servable=1 始终满足。"""
    nodes = [
        {"id": "n1", "slots": 3, "runs_old": True, "runs_new": True},
    ]
    volumes = [
        {"id": "v1", "old_node": "n1", "preheat": 1, "switch": 1},
        {"id": "v2", "old_node": "n1", "preheat": 1, "switch": 1},
    ]
    return nodes, volumes


def min_servable_blocks_cutover():
    """两副本、最低可服务 2：任一切换都会破线 => 无解（交错约束）。"""
    nodes = [
        {"id": "old1", "slots": 2, "runs_old": True, "runs_new": False},
        {"id": "new1", "slots": 2, "runs_old": False, "runs_new": True},
    ]
    volumes = [
        {"id": "v1", "old_node": "old1", "preheat": 0, "switch": 1},
        {"id": "v2", "old_node": "old1", "preheat": 0, "switch": 1},
    ]
    return nodes, volumes


def three_replica_interleaving():
    """3 副本、最低可服务 2，两台新版节点各 2 槽：验证交错排程。"""
    nodes = [
        {"id": "old1", "slots": 3, "runs_old": True, "runs_new": False},
        {"id": "new1", "slots": 2, "runs_old": False, "runs_new": True},
        {"id": "new2", "slots": 2, "runs_old": False, "runs_new": True},
    ]
    volumes = [
        {"id": "v1", "old_node": "old1", "preheat": 2, "switch": 2},
        {"id": "v2", "old_node": "old1", "preheat": 1, "switch": 1},
        {"id": "v3", "old_node": "old1", "preheat": 3, "switch": 1},
    ]
    return nodes, volumes


def single_replica_full_outage():
    """单副本 min_servable=1：切换拍必然不可服务 => 无解。"""
    nodes = [
        {"id": "old1", "slots": 1, "runs_old": True, "runs_new": False},
        {"id": "new1", "slots": 1, "runs_old": False, "runs_new": True},
    ]
    volumes = [
        {"id": "v1", "old_node": "old1", "preheat": 1, "switch": 1},
    ]
    return nodes, volumes


def mounts_of(snapshot, volume_id):
    return [m for m in snapshot["mounts"] if m["volume"] == volume_id]


def rw_owner(snapshot, volume_id):
    owners = [
        m["node"] for m in mounts_of(snapshot, volume_id)
        if m["mode"] == MountMode.RW
    ]
    return owners[0] if owners else None


def states_of(result):
    """从时间线提取每拍每卷的 state，便于断言。"""
    out = []
    for snap in result["timeline"]:
        per_vol = {}
        for m in snap["mounts"]:
            # 同一卷可能有 RO+RW 两条；记录“新副本侧”状态优先
            per_vol.setdefault(m["volume"], m["state"])
        out.append((snap["tick"], per_vol))
    return out
