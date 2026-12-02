# screen_replay — 屏幕可见性电子取证回放库

依据封存的浏览器生命周期事件与窗口管理器记录，重建每份**文档实例**在共享终端上
"确实有像素显示在屏幕上"的连续时段。所有结论只来自输入记录本身：能证明的给出整数
像素面积，不能证明的明确标注为无法判定，绝不猜测。

仅使用 Python 3.11 标准库，无第三方依赖。

## 取证语义（关键约定）

- 时间全部采用半开区间 `[start, end)`；事件之间状态恒定，因此时间线按事件时刻切帧。
- 文档实例以 `document_id` 唯一标识；同一 URL 的不同文档实例各自独立计时
  （例如一次普通浏览文档与一次预渲染文档）。
- 文档四态：`prerender`（预渲染，不上屏）、`active`（正式激活）、
  `bfcache`（前进后退缓存，不上屏）、`destroyed`（已销毁）。
  只有 `active` 且其标签页在当前窗口被选中、窗口位于当前虚拟桌面时才可能产生像素。
- 可见面积 = 窗口内容矩形先与**所有显示器矩形的并集**求交（落在任何屏幕之外、
  或落在显示器物理间隙中的部分没有像素），再扣除同虚拟桌面内、层级更高的
  **不透明**窗口遮挡。透明窗口、其他桌面的窗口不参与遮挡。面积为精确整数像素，
  采用坐标压缩网格计算，多个遮挡窗口按并集扣减、不重复计数。
- 三类结论：
  - **可见段（visible segment）**：极大连续可见区间，段内按面积变化拆出
    `area_intervals`，每个区间标注触发其状态的来源事件。
  - **可证不可见（invisible interval）**：可证明面积为 0，并给出原因
    （预渲染、bfcache、标签未选中、其他虚拟桌面、完全被遮挡或移出屏幕、已销毁）。
  - **无法判定（undeterminable interval）**：封存记录存在缺口或几何缺失，
    既不能证明有像素、也不能证明没有。来源包括显式 `recording_gap`、
    窗口缺少矩形、标签脱离窗口等。
- 记录结尾若无封口的缺口，最后已知状态视为持续，相关区间以 `end = null`
  （开放区间）表示，并由结果的 `open_ended: true` 标明；若最后一个事件是延伸到
  其后的 `recording_gap`，时间线在缺口末端封口，`open_ended: false`。

## 输入记录格式

顶层为一个对象：

```json
{
  "snapshot": {
    "time": 0.0,
    "current_desktop": 0,
    "monitors": [
      {"monitor_id": "m1", "rect": {"x": 0, "y": 0, "width": 1000, "height": 800}}
    ],
    "windows": [
      {"window_id": "w1", "rect": {"x": 0, "y": 0, "width": 100, "height": 100},
       "opaque": true, "desktop": 0, "z_order": 0}
    ],
    "tabs": [
      {"tab_id": "t1", "window_id": "w1", "selected": true}
    ],
    "documents": [
      {"document_id": "d1", "url": "https://example.test/a",
       "tab_id": "t1", "lifecycle": "active"}
    ]
  },
  "events": [
    {"type": "window_moved", "time": 10.0, "window_id": "w1",
     "rect": {"x": 0, "y": 0, "width": 50, "height": 50}},
    {"type": "recording_gap", "time": 30.0, "end": 45.0, "reason": "power-loss"}
  ]
}
```

矩形坐标为整数像素，`x/y` 为左上角，半开。窗口 `rect` 允许为 `null`，表示该窗口
几何在记录中缺失（其可见性判为无法判定）。

支持的事件类型（`screen_replay.model.EVENT_TYPES` 为权威清单）：

| 事件 | 含义 |
| --- | --- |
| `document_prerendered` | 新文档进入预渲染（携带 url、tab_id） |
| `document_activated` | 文档正式激活 |
| `document_entered_bfcache` | 文档退入前进后退缓存 |
| `document_restored_from_bfcache` | 文档从缓存恢复为激活 |
| `document_destroyed` | 文档销毁 |
| `tab_selected` / `tab_deselected` | 标签选中/取消（同窗口选中互斥） |
| `tab_attached` / `tab_detached` | 标签移入/移出窗口（标签页可跨窗口移动） |
| `window_opened` / `window_closed` | 窗口新建（可带初始 rect）/关闭 |
| `window_moved` | 窗口矩形变化（必须带 rect） |
| `window_raised` / `window_focused` | 窗口提到最前 |
| `window_opacity_changed` | 不透明性变化（携带布尔 opaque） |
| `window_desktop_changed` | 窗口所属虚拟桌面变化 |
| `desktop_switched` | 当前虚拟桌面切换 |
| `monitors_changed` | 显示器布局变化（携带新 monitors 列表） |
| `recording_gap` | 显式记录缺口，`end` 为缺口末端 |

同一时刻的多个事件按输入数组顺序生效；事件时刻不得早于快照时刻；缺口之间不得
重叠，且普通事件不得落在缺口内部，否则抛出 `ReplayError`。

## 公开 API

```python
from screen_replay import (
    Rect,              # 整数像素、半开轴对齐矩形，含 intersection/contains/area
    ReplayError,       # 输入格式或状态一致性错误
    Lifecycle,         # PRERENDER / ACTIVE / BFCACHE / DESTROYED
    load_records,      # dict 或 JSON 文本/字节 -> Recording（含结构校验）
    build_recording,   # 由内存 snapshot + 事件构造 Recording
    ReplayEngine,      # 状态机回放引擎，.run() -> ReplayResult
    replay,            # 便捷函数：replay(recording) -> ReplayResult
    visible_area,      # 独立几何函数：内容矩形∩显示器并集−遮挡 的面积
)
```

典型用法：

```python
from screen_replay import load_records, replay

with open("sealed.json", "rb") as fh:
    recording = load_records(fh.read())

result = replay(recording)
for doc_id, report in result.documents.items():
    for segment in report.visible_segments:
        print(doc_id, segment.start, segment.end,
              [(a.area_px, a.sources) for a in segment.area_intervals])
    for hole in report.undeterminable_intervals:
        print(doc_id, "UNDETERMINABLE", hole.start, hole.end, hole.reason)

# 所有报告对象都提供 to_dict()，整体可直接 json.dumps(result.to_dict())。
```

`ReplayResult` 字段：`documents`（`document_id -> DocumentReport`）、`events`、
`gaps`、`log_start`、`log_end`、`open_ended`。

`DocumentReport` 字段：`document_id`、`url`、`created_at`、`destroyed_at`、
`lifecycle`、`lifecycle_events`（完整状态迁移链）、`visible_segments`、
`undeterminable_intervals`、`invisible_intervals`、
`total_visible_pixel_seconds`（仅累计可证可见部分，缺口不计）。

## 运行方法

```bash
# 运行全部测试（标准库 unittest，无需安装任何依赖）
python3 -m unittest discover -s tests -v
```

## 验证范围

测试使用本地合成数据，不访问任何真实目标、不联网、不读取凭据。共 68 个用例，
分布在 6 个测试模块：

- `tests/test_geometry.py`（17 项）：矩形半开包含/相交、显示器边缘裁剪、
  窗口跨双屏、窗口落在显示器物理间隙、单/双遮挡窗口并集扣减、完全遮挡、
  屏外遮挡不计、无显示器归零、不相交显示器集合。
- `tests/test_lifecycle.py`（7 项）：预渲染不可见→激活、bfcache 退入/恢复
  切分可见段、销毁封口、同 URL 两个文档实例独立计时、标签跨窗口移动保持文档、
  标签取消选中、非法 bfcache 迁移被拒。
- `tests/test_windows_desktops.py`（13 项）：后窗只盖一半的面积变化、层级提升
  反转遮挡、透明窗口不遮挡、关窗释放遮挡、跨双屏、物理间隙、移出屏幕再回来、
  显示器布局变化、虚拟桌面切换与窗口桌面归属、其他桌面遮挡被忽略、窗口几何缺失
  判无法判定、缺失几何恢复后封口、标签脱离窗口判无法判定。
- `tests/test_gaps_interleaving.py`（9 项）：缺口中段变无法判定且切断可见段、
  尾缺口封口、缺口对之后才创建的文档无影响、bfcache 中遇缺口仍无法判定、
  事件落入缺口/缺口重叠被拒、多文档多窗口多标签交错、像素·秒手算核对、
  同刻事件按输入顺序。
- `tests/test_loader.py`（12 项）：dict/JSON 文本/字节加载、端到端回放、
  `to_dict()` 可 JSON 序列化、各类缺字段/非法生命周期/非法事件/坏 JSON/
  悬挂引用/负缺口等校验。
- `tests/test_integration.py`（10 项）：开窗与聚焦遮挡、同窗口标签互斥、
  中途预渲染继承当前几何、报告结构完整性、等面积相邻区间合并、多个缺口、
  非尾缺口保持开放时间线、移动缺矩形/事件早于快照/重复开窗等校验。

### 题面重点场景的对应证据

- **窗口跨两屏**：`test_window_spanning_two_monitors`、
  `test_window_partly_in_physical_monitor_gap`（后者还覆盖两屏之间的物理间隙）。
- **后一窗口只盖住一半**：`test_occluder_covers_half`（几何层）与
  `test_second_window_covers_half`（回放层，含面积变化与来源事件）。
- **记录明确缺失一段**：`test_gap_inside_visible_timeline_becomes_undeterminable`、
  `test_trailing_gap_extends_timeline`、`test_multiple_gaps_each_become_undeterminable`，
  缺口两侧分别给出可证面积与 `[start, end)` 无法判定区间。

所有断言均基于实际执行结果；未覆盖的情形不会在报告中臆测，而是落入对应的
无法判定区间。
