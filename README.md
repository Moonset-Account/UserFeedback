# 机房换线规划器（cabinet_planner）

给出一间机房里多台**双电源设备**从起点接线换到目标接线的**最短安全操作序列**。
"安全"的含义是：施工的每一步（含起点本身）之后，**任意一路馈线突然失电**，
另一路电源端都能无缝接管，并且各馈线各相位的负载都不超过该相的保护容量。

只用 Python 3.11 标准库，无第三方依赖，无网络访问。

## 快速开始

```bash
# 求解并打印完整报告（含每个时隙的逐馈线故障负载）
python3 -m cabinet_planner.cli examples/swap_three_feeders.json

# 只看"最紧剩余容量在哪里"的逐时隙表
python3 -m cabinet_planner.cli examples/swap_three_feeders.json --table

# 机器可读输出
python3 -m cabinet_planner.cli examples/five_appliances.json --json
```

退出码：`0` 已求得序列，`1` 场景无法安全完成（起点/终点/中间不可达），`2` 输入非法。

运行测试：

```bash
python3 -m unittest discover -s tests -v
```

## 公开 API

```python
from cabinet_planner import parse_scenario, plan, SearchStatus

scenario = parse_scenario(json_dict)   # 校验并解析（也可用 load_scenario(path)）
result = plan(scenario)

result.status        # "ok" / "start_unsafe" / "target_unsafe" / "both_unsafe" / "unreachable"
result.ok            # status == "ok"
result.moves         # tuple[Move]：每一步（时隙、设备、移动的端、源插口、目标插口）
result.slots         # tuple[SlotLoad]：起点、每一步、落定后的每一时隙负载
result.explored      # 搜索展开的接线数（用于诊断规模）
result.diagnosis     # 失败原因（逐条）
result.tightest()    # 整个序列中剩余容量最小的一处（Headroom）
```

关键对象：

| 类型 | 含义 |
| --- | --- |
| `Move` | `slot`、`appliance`、`end`（`"main"`/`"standby"`）、`source`、`destination`、`switched` |
| `SlotLoad` | `slot`、`surging`（该时隙取浪涌的设备）、`nominal`（标称分相负载）、`faults`（逐馈线故障） |
| `FaultLoad` | `feeder`、`now`（故障当拍，接管端按浪涌计）、`next`（下一拍，按运行功率计） |
| `Headroom` | `spare`、`feeder`、`phase`、`situation`（`nominal`/`fault:<F>:now`/`fault:<F>:next`）、`slot` |

报告辅助函数：`format_plan`、`format_headroom_table`、`format_fault_replay`、`headroom_rows`。

## 输入格式

```json
{
  "feeders": [
    {"name": "A", "limits": {"0": 10, "1": 10}}
  ],
  "sockets": [
    {"name": "A1", "feeder": "A", "phase": 0}
  ],
  "appliances": [
    {
      "name": "srv",
      "power": {"run": 3, "surge": 5},
      "start": {"main": "A1", "standby": "B1"},
      "target": {"main": "B1", "standby": "A1"},
      "allowed": ["A1", "B1", "C1"]
    }
  ]
}
```

* `feeders[].limits`：该馈线**各相**的保护容量。只允许在确实有插口存在的相位上声明非零容量。
* `sockets[]`：每个插口属于一条馈线、一个相位（`0/1/2`）。
* `appliances[]`：`power.run` 运行功率、`power.surge` 切换后第一时隙的浪涌；`start`/`target`
  各给两端所在插口；`allowed` 是这台设备的电源端允许使用的插口（省略则等于全部插口）。
* 数值一律用**精确十进制**解析（`"1.1"` 就是 11/10，不经过二进制浮点），
  因此恰好在容量上限时判为合格、超一个千分之一即判超限。

## 模型与假设

1. **双电源设备 = 两个电源端**：`main`（平时载流）与 `standby`（备用）。两端各占一个插口。
   平时只有 main 导通；main 所在馈线失电时，转换开关把负载无缝交给 standby。
2. **一步 = 移动一个电源端**到一个不同的、属于该设备 `allowed` 的插口；另一端不动。
   每步间隔一个时隙。移动 main 端会改变载流路径 → 该拍计**浪涌**，下一拍回到运行功率；
   移动 standby 端只是预备，载流路径不变 → 仍按运行功率计。这对应题面的"切换后第一时隙的浪涌"。
3. **插口不消耗**：端离开后插口空出可再用；但一个插口同一时刻只容纳一个端。
4. **负载按相叠加**：设备全部功率落在其**导通端**所在插口的相位上。
5. **每时隙都要通过三关**：
   * 交织：同一设备两端不同馈线（否则单馈线故障同时打掉两端）；
   * 标称：各（馈线，相）负载 ≤ 该相容量；
   * 任意单馈线故障：故障馈线上所有导通设备改由 standby 承载，
     分别检查**当拍（接管按浪涌）**与**下一拍（按运行功率）**的分相负载。
6. 起点（slot 0）与落定后的目标（最后一个时隙）也各检查一次，且都按"若此刻故障"计入。

> 推论（已由测试固定）：**只有两条馈线时主备端无法对调**。因为任何安全接线都要求两端分属
> 不同馈线，"移动 main 端"必然落到 standby 所在馈线而被禁止；对调需要第三条馈线作过渡。
> 这类场景报 `unreachable`（起点、终点各自安全，但中间不可达）。

## 求解方法

* 状态 = 全房间接线（每台设备的 main/standby 插口）。
* 后继 = 移动一个端到合法且**该时隙安全**的位置；不安全的后继根本不进入搜索。
* 用 **A\*** 搜索，启发式 = 尚未到目标位置的端数（每步最多修正一个端，故可采纳），
  因此首次到达目标即最短序列。
* `unreachable` 只在起、终点各自安全、且所有可达安全接线被穷尽后才报出，
  从而把"起点不可行 / 终点不可行 / 中间不可达"三者分开。

## 验证范围（均有实际执行与断言支撑）

`python3 -m unittest discover -s tests -v` 共 50 项，全部通过（约 16 秒）。覆盖：

* **精确算术**：字符串/浮点解析、`0.1+0.2 == 0.3` 精确成立、恰好等于上限合格、
  超/欠一个千分之一的判定、非终止小数按分数显示。
* **输入校验**：未知馈线/插口、相位缺插口却声明容量、浪涌小于运行功率、
  主备同插口、`allowed` 不含起终点、重名设备、空设备列表等。
* **正常可达**：两设备经第三馈线对调主备，报告逐时隙安全、步数正确、确实用到第三馈线。
* **最短性**：与独立的无启发式 BFS 比对步数；另有 60 个随机小房间的属性测试
  证实 A\* 步数等于 BFS 最优。
* **失败三分类**：起点不安全、终点不安全、起终点都不安全、中间不可达（两馈线对调、
  或 `allowed` 封死了唯一过渡馈线）。
* **边界与交错**：同相多设备共享、故障当拍浪涌把某相推到恰好满容量、
  起终点相同（零步）、五设备房间。
* **五设备全故障回放**：五台设备经 C 馈线对调；逐时隙、逐馈线、当拍与下一拍全部
  由独立重算逐项核对；报告指出最小剩余容量出现在 **slot 0 / B 相 / A 故障当拍，剩余 0**。
* **负载报告一致性**：40 个随机可解房间，每个时隙的标称与全部故障负载都与
  "从接线出发的手工重算"逐项相等。
* **CLI**：退出码 0/1/2、`--json` 结构、`python3 -m cabinet_planner.cli` 子进程调用。

说明：全部数据均为本地合成，不含任何真实环境或凭据；未安装依赖、未联网。
