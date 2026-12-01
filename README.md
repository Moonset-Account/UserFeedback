# 串行链路接收模型（serial_rx）

把调试器导出的离散观测单元（高电平、低电平、缺采标记）恢复为字节的纯
Python 模型，仅使用标准库（`fractions`、`dataclasses`），无第三方依赖。

## 帧格式与判定规则

一帧 10 位，一帧共用一套（位宽，逐位累计漂移）参数：

| 位序号 | 含义 |
| --- | --- |
| 0 | 起始位，必须为低电平 |
| 1..7 | 7 个数据位，低位在前（LSB first） |
| 8 | 偶校验位（数据位 + 校验位中 1 的个数为偶数） |
| 9 | 停止位，必须为高电平 |

- 位 `k` 的中心时刻：
  `edge + (k + 1/2) * width + k * drift`，全程精确有理数运算。
- 每个位在中心及配置的左、右偏移各采样一次，采样时刻取**整数下界**
  （`Fraction.__floor__`）定位观测单元，三次取值按多数判决。
- 缺采单元是一个变量：同一个单元即使被相邻位的采样多次命中，也只代表
  **同一个电平**。模型把所有缺采变量做全局一致性枚举（带回剪的 DFS），
  只输出存在合法赋值支持的帧。
- 未锁定区域内、长度**严格大于** `reset_bound` 的连续低电平为线路复位；
  已成功锁定为帧的区域豁免复位判定（合法零数据位形成的长低电平不会被误判）。
  复位后必须先看到连续整整一个位宽的高电平空闲，才允许重新锁定。

## 公开 API

```python
from serial_rx import (
    LOW, HIGH, MISSING,          # 观测单元状态：0 / 1 / -1
    Candidate,                   # Candidate(width, drift=0)，有理数
    RxConfig,                    # RxConfig(candidates, offsets, reset_bound)
    decode_observation,          # 一次读取：decode_observation(cells, config)
    SerialReceiver,              # 分段喂入：feed()/read()/finish()
    stable_horizon,              # 增长观测下的稳定视界
    naive_independent_fill_decode,  # 对照用：故意错误的逐位独立补值解码器
    FrameEntry, CandidateEvaluation, BitSample, ResetEvent,
    Diagnostic, DecodeResult,
)
```

### 关键类型

- `RxConfig(candidates, offsets=(-1/2, +1/2), reset_bound=20)`
  - `candidates`：`(width, drift)` 有理数候选表，每个下降沿逐个试探。
  - `offsets`：`(left, right)`，要求 `left <= 0 <= right`。
  - `reset_bound`：低电平复位门限，严格大于才触发。
- `decode_observation(cells, config) -> DecodeResult`
  - `DecodeResult.frames`：`FrameEntry` 序列。
  - `FrameEntry.byte_values`：观测支持的全部字节；单值即确定字节
    （`frame.byte`），多值即歧义范围（`frame.ambiguous=True`）。
  - `FrameEntry.candidates[*].samples`：该帧实际选用的 30 个采样点
    （有理时刻、定位单元、电平），满足“记录所选采样点”。
  - `DecodeResult.resets`：检测到的线路复位；`diagnostics` 记录每个候选
    被拒原因（`truncated` / `no_idle` / `constraint`）。
  - `DecodeResult.bytes` 仅返回确定字节；`render()` 把歧义渲染为
    `[0x00..0x03]` 形式。
- `SerialReceiver`：`feed(segment)` 任意分段喂入，`read()` 读取当前已稳定
  的帧，`finish()` 结束并发布全部结果。分段喂入与一次性解码结果一致；
  尾低电平可能在未来被扩展为复位，因此其覆盖的帧在稳定前不会提前发布。
- `naive_independent_fill_decode(...)`：题面要求对照的错误实现，把每个
  缺采采样当作私有变量逐位补值，可虚构出全局证据不支持的“合法校验”帧，
  仅用于测试对比，不是接收路径的一部分。

## 运行方法

```bash
python3 -m unittest discover -s tests -v
```

要求 Python 3.11+，无需安装依赖。所有时间运算基于 `fractions.Fraction`，
支持字符串、`int`、`float`、`Fraction` 形式的有理参数。

## 验证范围（tests/，共 33 个用例）

- `test_roundtrip.py`：全 0 / 全 1 字节、LSB 顺序、偶校验位电平、多字节
  背靠背、采样点时刻与 `floor` 定位记录。
- `test_majority_and_drift.py`：两票具体值压过第三票、三不同单元的分裂
  投票产生真歧义范围、单自由位被偶校验收敛、同一缺采单元两次采样只算一个
  变量、有理漂移移动后段采样格、多候选表中错误位宽被拒而正确者被选。
- `test_missing_reuse_trap.py`：题面重点。构造一个被起始位和 d0 共用的
  缺采单元，令其在帧约束下被强制取相反电平——全局共享变量求解拒绝该帧
  （`constraint`），而逐位独立补值解码器仍虚构出带合法起始/停止/偶校验的
  字节；同一布局把该单元换成具体电平后即可正常成帧。
- `test_reset.py`：复位严格大于门限（等于门限不触发）、未锁定长低电平复位、
  复位后不足一个位宽空闲拒绝重锁、整位高电平空闲后成功重锁、缺采打断空闲、
  两帧被复位分隔。
- `test_streaming_and_boundary.py`：多种分段（含逐单元）喂入与一次性读取
  一致、已发布帧不回退、尾低电平延迟发布、截断帧不输出、稳定视界规则、
  非法单元状态报错、整数采样时刻精确定位。

此外开发期还以随机化方式核对过：全部 128 个字节值往返、40 组随机分段的
前缀一致性、复位边界、随机缺采观测的显式处理；这些一次性检查已并入上述
固定单测，仓库中不保留临时脚本。

## 安全说明

本实现仅包含题面规定的接收侧防御性判断（帧结构、偶校验、缺采一致性、
复位/重锁），不生成、不执行任何利用或攻击载荷，也不进行任何网络访问。
