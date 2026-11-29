# 本地镜像层容量预估模块（capacity_planner）

滚动替换一批计算作业时，机器上会同时保留旧版与新版镜像。本模块在**本地、纯
标准库、无网络**条件下，重放预取 / 容器切换 / 清理事件，给出每台节点随时间的
驻留用量与峰值，并在某次替换越限时定位仍在占用空间的层及其调用者。

## 建模与语义

### 输入对象（`capacity_planner.models`）

| 模型 | 含义 |
| --- | --- |
| `Layer(digest, size, archive_size=None)` | 按**内容摘要**标识的镜像层；`size` 为展开驻留尺寸，`archive_size` 为下载产物尺寸（默认等于 `size`） |
| `Image(name, layers)` | 由一组层摘要构成的镜像；两份镜像可引用同一摘要实现层共享 |
| `MountPoint(name, capacity=None)` | 节点上的挂载点，独立容量域；`None` 表示不限容 |
| `Node(name, mounts, capacity=None)` | 一台机器；节点容量为各挂载点聚合后的可选上限 |
| `LayerCopy(digest, node, mount, size)` | 某层在某挂载点上的已知**实际副本**（初始状态） |
| `Container(name, node, mount, image)` / `ContainerRef` | 容器当前引用（初始状态） |

### 事件（时间为离散整数时间点）

| 事件 | 含义 |
| --- | --- |
| `PrefetchImage(time, node, mount, image, download_start, download_end, extract_end, job)` | 预取镜像全部层：下载开始 → 下载结束 → 展开完成 |
| `StartContainer(time, container, node, mount, image, job)` | 启动引用某镜像的新容器 |
| `SwitchContainer(time, container, node, mount, image, job)` | 容器原子切换到新镜像 |
| `StopContainer(time, container, node, job)` | 停止容器，释放引用但不删副本 |
| `CleanupLayer(time, node, mount, digests, job)` | 清理零容器引用的层副本 |

### 关键计费与保留规则

1. **内容寻址去重**：层以摘要标识；同一挂载点上已驻留的层再次预取时整体跳过，
   不产生下载、临时空间或新采样。
2. **下载只占临时空间**：下载期间挂载点占用 `archive_size`，下载完成立即释放；
   **展开需要额外的 `size` 驻留空间**，二者分别计入 `temp` 与 `resident`。
3. **跨挂载点独立计费**：同一摘要在不同挂载点上的副本各自占空间；节点聚合视图
   中同名层按副本数各计一次。
4. **切换保留**：`SwitchContainer` 原子转移引用。旧层若仍被本机别的容器或预取
   作业引用则保留；失去全部引用的层成为无主驻留副本，等待显式清理。
5. **清理保护**：正在下载/展开中的层不可清理；仍被容器引用的层跳过并在
   `CleanupRecord.reason` 中说明调用者。
6. **同一时间点的确定性顺序**：清理 → 停止 → 启动 → 切换 → 下载开始 →
   下载结束 → 展开；同组预取内保持“下载开始→下载结束→展开”的相对顺序，
   保证交错场景可复现。
7. **越限判定**：挂载点或节点的 `used = resident + temp > capacity` 即越限；
   用量**恰好等于**容量不算越限。

## 公开 API

### 引擎

```python
from capacity_planner import (
    CapacityPlanner, Layer, Image, Node, MountPoint,
    LayerCopy, Container, PrefetchImage, SwitchContainer, CleanupLayer,
)

planner = CapacityPlanner(
    layers=[...], images=[...], nodes=[...],
    initial_copies=[...], initial_containers=[...],
)
report = planner.run(events)          # 可多次调用：状态累积，报告每次独立
planner.snapshot_occupants(node, mount=None)   # 当前占用者全景
```

### 报告（`capacity_planner.engine`）

* `CapacityReport.timeline(node, mount=None) -> tuple[Sample, ...]`：随时间采样；
* `CapacityReport.peak(node, mount=None)` / `resident_peak(...)`：总用量 / 驻留峰值
  （用量并列时取较晚采样）；
* `CapacityReport.breaches_for(node, mount=None)` / `first_breach(...)`：越限记录；
* `CapacityReport.occupants_at(time, node, mount=None)`：某次越限时仍在占用空间的
  层及调用者；
* `CapacityReport.cleanup_records`：每次清理的删除/跳过结果与释放字节数。

数据结构：

* `Sample(time, scope, resident, temp, capacity)`，属性 `used = resident + temp`、
  `exceeded`；
* `Breach(time, scope, node, mount, used, capacity, occupants, overage)`；
* `Occupant(digest, node, mount, resident_size, temp_size, prefetch, containers, jobs, total_size)`；
* `CleanupRecord(time, node, mount, digest, removed, reason, freed)`。

## 运行方法

```bash
python3 -m unittest discover -s tests -v
# 隔离模式（忽略环境变量与用户 site-packages）同样通过：
python3 -I -m unittest discover -s tests -v
```

仅依赖 Python 3.11 标准库（`dataclasses`、`typing`），无需安装任何依赖，
不发起任何网络访问，所有数据均为测试内合成数据。

## 验证范围

测试位于 `tests/`，共 17 个用例：

### `test_shared_layer_sample.py` —— 题面要求的核心样例

两份镜像 `img-v1=(S,A)`、`img-v2=(S,B)` 共用层 `S`，且 `S` 在同一节点的两个
挂载点 `a`、`b` 上各有一份实际副本；两容器分别在两个挂载点上运行 v1，随后在
`a` 上预取 v2 并滚动切换。断言：

* 初始布局下共享层在节点聚合中按两份计费（300×2 + 200×2 = 1000）；
* 预取下载的临时 250 与展开后的驻留分别在挂载点 `a`（容量 600）触发越限，
  `Breach.occupants` 能列出 S/A/B 三个占用者及其调用者（容器名、预取作业名），
  并区分 `resident_size` 与 `temp_size`；
* 切换后 S 仍被两节点侧作业引用，清理 S 被阻止；无主的 A 可清理并使越限解除；
  挂载点 `b` 全程不受影响；
* 节点级容量越限时，占用全景包含两个挂载点上的同名层副本。

### `test_capacity_scenarios.py` —— 正常、边界与交错

* 正常链路：预取（下载→释放→展开）→ 去重重放 → 启动 → 停止 → 清理，含清理被
  容器引用阻止；
* 边界：用量恰好等于容量不越限；跨挂载点同名副本独立计费；
* 交错：同一时间点旧容器停止与新镜像预取交织，验证同 tick 顺序与共享层去重；
* 下载临时空间：`archive_size < size` 时下载/展开分段计费，下载中的层清理被
  保护；
* 切换保留：两个容器共享旧镜像，仅一个切换后，旧独占层仍被另一容器引用而保留，
  停止该容器后才可清理；
* 参数与状态校验：未知挂载点/层/镜像、缺驻留副本即启动、重复启动、切换不存在
  的容器、非法预取时间线等均抛出 `ValueError`。

## 目录结构

```
capacity_planner/
  __init__.py     # 公开 API 导出
  models.py       # 层/镜像/节点/副本/容器/事件数据模型
  engine.py       # CapacityPlanner 重放引擎与报告结构
tests/
  test_capacity_scenarios.py    # 通用场景、边界、交错、校验
  test_shared_layer_sample.py   # 共享层 + 双挂载点核心样例与越限归因
README.md
```
