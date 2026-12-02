# line-adapter — 字节级同步帧接收库

样例线路适配器把固定长度容器装进连续的同步传输帧。本库实现接收侧：
从任意分块的字节流中解析定长帧，跟踪稳定指针，执行正/负调整，
在指针突变或显式丢帧后重新定界，并输出完整容器（每个字节带原帧
位置）与缺口范围。`LineEncoder` 是配套的样例发送端，用于构造合成
线路数据（测试与演示用）。

运行环境：Python 3.11.6，仅标准库，无第三方依赖。

## 帧格式（样例定义）

线序排列，每帧定长：

```
+--------+----------------------+----------+----------+
| 帧头   | 普通载荷槽 × N       | PJO 槽   | NJO 槽   |
+--------+----------------------+----------+----------+
```

- **帧头** 1 字节：bit 7-6 为本帧调整码（0 无 / 1 正调整 / 2 负调整，
  3 保留，收到即抛 `ValueError`）；bit 5-6…0 为本帧稳定指针
  （0 .. C-1，C 为循环容器长度，故 C ≤ 64）。
- **普通载荷槽**：始终承载载荷。
- **PJO（正调整机会槽）**：正常帧与负调整帧承载载荷；正调整帧跳过
  （填充）。
- **NJO（额外负调整槽）**：仅负调整帧额外读取；其余帧填充。

因此正常每帧取 `N+1` 个载荷字节，必须是容器长度 C 的整数倍
（构造 `FrameFormat` 时校验）。正调整少取 1 字节、负调整多取 1 字节，
分别使**后续**稳定指针 +1 / −1（mod C）。稳定指针表示本帧第一个
容器头相对普通载荷槽起点的循环偏移。

测试所用样例参数：`N=7, C=4`（正常帧 8 载荷字节 = 2 个容器，帧长
10 字节）。

## 定界与重定界规则

- 接收方按帧头指针校验连续性：本帧指针须等于上一帧指针按上一帧
  调整码 ±1（mod C）后的期望值。
- **指针突变到无关值**：收齐连续 3 帧一致的新指针才重新定界
  （`REQUIRED_CONSISTENT_FRAMES = 3`）；确认期间载荷只缓冲不输出；
  这三帧以前的未确认载荷（被打断的半个容器、确认失败候选的缓冲、
  首帧头前的引导字节）单独标为缺口。确认期间再遇不一致指针则
  重新开始计数。
- **显式丢帧**：`feed_frame_loss(count)` 由输入侧显式通报。丢失帧
  的整个槽位范围标为缺口；若恢复后首帧指针变化在 ±count（mod C）
  以内（可由丢失帧内的调整解释，包括"丢帧恰在调整处"），立即按新
  指针继续定界；变化更大则按无关指针走三帧确认流程。

## 公开 API

### `line_adapter.FrameFormat(normal_slots, container_len)`

帧格式描述。属性：`pjo_slot`、`njo_slot`、`slots_per_frame`、
`frame_len`、`normal_payload`；方法：`payload_count(code)`、
`payload_slots(code)`、`next_pointer(pointer, code)`、
`encode_header(code, pointer)`、`decode_header(byte)`。
调整码常量：`CODE_NONE` / `CODE_POSITIVE` / `CODE_NEGATIVE`。

### `line_adapter.LineReceiver(fmt)` — 接收方

- `feed(data: bytes)`：喂入任意大小的字节块（可逐字节）。
- `feed_frame_loss(count=1)`：显式通报丢失 `count` 个完整帧。
- `containers -> tuple[Container, ...]`：已输出的完整容器。
  `Container(index, data, positions)`，`positions[i]` 是
  `BytePos(frame, slot)`，即该字节的原帧位置。
- `gaps -> tuple[Gap, ...]`：缺口范围。`Gap(reason, positions)`，
  另有 `start` / `end` 便捷属性。`reason` 取值：
  - `frame-loss`：显式丢失帧的全部槽位；
  - `interrupted-by-frame-loss`：被丢帧打断的半个容器；
  - `unconfirmed-payload-before-remap`：突变/确认失败前未确认载荷；
  - `leading-unconfirmed-payload`：（重）定界帧中首个容器头之前的
    引导字节；
  - `truncated-frame-before-loss`：丢帧通报时缓冲区内无法归属帧号
    的残缺字节（positions 为空）。
- `aligned -> bool`、`stable_pointer -> int | None`：定界状态与当前
  稳定指针。
- `pending_confirmation -> int`：突变确认已收齐的一致帧数（0..3）。
- `frames_seen -> int`、`buffered_bytes -> int`：统计信息。

### `line_adapter.LineEncoder(fmt, initial_pointer=0)` — 样例发送端

- `push(data)`：追加容器字节流。
- `frame(action="none"|"positive"|"negative") -> bytes`：发出一帧。
- `jump(new_pointer) -> bytes`：滑码到无关指针（返回被丢弃的源字节），
  用于合成指针突变。
- `log`：每帧的 `(slot, byte)` 载荷映射记录，供测试独立推导期望值。

## 运行方法

```bash
cd <本工作区>
python3 -m unittest discover -s tests -v
```

## 验证范围（全部基于本地合成数据，实测断言通过：22 个用例 OK）

`tests/test_receiver.py`：

- 帧格式约束校验（正常载荷必须为容器长度整数倍、指针位宽等）；
- 无调整正常流：容器内容、逐字节原帧位置、指针稳定、无缺口；
- **跨帧头**：初始指针非 0 时容器跨帧边界，位置横跨两帧断言；
- **正负调整相邻**：正→负、负→正连续调整下容器完整还原，指针
  序列 0→1→0 与 0→3→0，PJO 跳过 / NJO 多读逐槽断言；
- 指针回绕（C−1 正调整到 0）；
- 全流逐字节位置与发送端日志逐一比对（无丢失、重复、乱序）；
- **任意输入分块**：同一码流按 [1]、[3,1,4,1,5,9,2,6]、[7,13]、
  [帧长] 等分块喂入，输出与一次性喂入完全一致；
- 损坏帧头（保留调整码、指针越界）抛 `ValueError`。

`tests/test_scenarios.py`：

- **指针突变**：无关指针须连续 3 帧一致才重新定界；第 1、2 帧时
  未对齐且不输出，第 3 帧后缓冲载荷成容器；突变处未确认的半个
  容器单独标缺口；确认期间遇不一致指针重新计数，失败候选的缓冲
  载荷标缺口；
- **显式丢帧且恰在调整处**：丢失正调整帧（指针 +1）与负调整帧
  （指针 −1 回绕）后，凭恢复帧指针立即继续定界，容器边界正确，
  丢失帧槽位范围与引导字节分别标缺口；跨两次调整的连续丢帧
  （指针 +2）；丢帧打断的半个容器标缺口；丢帧后出现无关指针仍
  需三帧确认；
- **混合场景任意分块**：正/负调整 + 丢帧（恰在正调整处）+ 指针
  突变组合的码流，按多种分块粒度喂入，容器与缺口输出逐位一致。

未覆盖（如实说明）：帧头无 CRC/-majority 保护，保留码与越界指针
直接报错而非纠错；丢帧通报要求发生在帧边界（否则残缺字节按
`truncated-frame-before-loss` 记缺口）；流末尾不足一个容器的残余
字节保留在内部缓冲，不自动标缺口。
