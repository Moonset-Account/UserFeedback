# 厂区广播 / 临时调度席 开通前授权验证器

厂区广播支持中心对各区单向喊话；接入临时调度席时，受批准的一组区域可以回话。
本仓库实现开通前的授权验证器：在给定语音线路、混音器配置、半双工对讲状态与
各状态批准范围的前提下，检查新增调度席是否会让不相关的区域听到回话，并列出
产生影响的混音配置项；同时验证对讲许可过期后中心广播仍然可达、回话方向已经
失效。

纯 Python 3.11 标准库实现，无第三方依赖；全部验证使用本地合成数据。

## 模型

- **语音线路 `VoiceLine`**：按话筒（`MICROPHONE`，源）与扬声器（`SPEAKER`，
  宿）建模。`zone` 为所属区域，`zone=None` 表示广播中心 / 调度席。话筒声明
  通话类型 `CallType`：`BROADCAST`（中心喊话）或 `TALKBACK`（区域回话）。
- **混音器**：带命名的输入 / 输出端口（`Direction`）。混音配置项
  **`MixerRoute`** 表示“某输入端口在某组状态下馈入某输出端口”。
- **支线**：`Feed`（话筒→输入端口）、`Tap`（输出端口→扬声器）、
  `Cascade`（输出端口→下一台混音器输入端口，即混音器串接）。
- **半双工状态 `IntercomState`**：`HANDSET`（听筒）/ `HANDS_FREE`（免提）。
  每条支线与每个混音配置项都带状态集合——同一条支线在听筒与免提状态下可以
  按不同方式参与路由。
- **许可门控**：`requires_permit=True` 的支线 / 配置项仅在对讲许可有效期间
  参与路由；许可过期（`permit_active=False`）后自动失效。

## 公开 API（`pa_validator.py`）

| 名称 | 说明 |
| --- | --- |
| `VoiceLine(name, kind, zone=None, call_type=None)` | 语音线路 |
| `Network` | 拓扑容器 |
| `Network.add_line / add_mixer` | 登记线路与混音器端口 |
| `Network.add_route(mixer, in, out, states=..., requires_permit=...)` | 增加混音配置项 |
| `Network.feed / tap / cascade(...)` | 增加支线（均可按状态门控、按许可门控） |
| `Policy` / `Policy.allow(...)` | 批准范围：各类通话的可听区域、各状态获准回话区域、广播与回话的覆盖要求 |
| `validate(network, policy, permit_active=True)` | 执行验证，返回 `ValidationReport` |
| `ValidationReport` | `.ok`、`.leaks`、`.missing_coverage`、`.findings` |
| `Finding` | 单条发现：状态、通话类型、源/宿线路与区域、原因（`reasons`）、归因的混音配置项（`routes`） |

`Finding.kind` 为 `LEAK`（越权收听）或 `MISSING_COVERAGE`（应有覆盖缺失）。
越权原因：`REASON_UNAUTHORIZED_LISTENER`（不该听到的区域听到了）、
`REASON_UNAPPROVED_TALKBACK_SOURCE`（未获准区域发起了回话）。

许可过期语义：`validate(..., permit_active=False)` 会移除所有
`requires_permit` 支路与配置项、作废全部回话批准；此时中心广播的覆盖要求
（`expect_broadcast_to`）仍会检查，任何残留的回话通路都会被报为 LEAK。

## 运行方法

```sh
python3 -m unittest discover -s tests -v
```

## 验证范围（tests/test_pa_validator.py，本地合成数据）

- 正常场景：纯广播拓扑干净；获批区域回话仅到达调度席，验证通过。
- 越权收听：回话监听总线被并进广播总线时，按“源话筒 × 受害扬声器 × 状态”
  报告 LEAK，并精确列出处于传声链上的混音配置项。
- 未获准回话源：未批准区域的话筒被误接进回话混音器时被标记。
- 覆盖缺失：某区域听不到中心广播、获批区域回话到不了调度席，均按状态报告。
- 状态相关路由：支线仅在免提状态参与时，泄漏只出现在免提状态；半双工交错
  （听筒回话 / 免提听广播）下，听筒态的误接只在听筒态报出。
- 混音器串接：三级混音器链上的泄漏归因覆盖链上全部混音配置项。
- 许可过期：门控正确时过期后广播仍在、回话全断（验证通过）；回话支路漏标
  `requires_permit` 时，过期后仍通向后被报为 LEAK。
- 边界：扬声器作馈源、话筒作收听端、端口方向不符、未知混音器/端口、空状态
  集、线路重名、话筒缺通话类型等非法拓扑均被拒绝（`ValueError`）。
