# P13 字幕流式回放：解析、换读端与交接释放

本题的公开参考材料 `P13.py` 生成同一份 109 条字幕的回放线格式（seed=17 时
9081 字节），并给出每条字幕的 oracle 事件 `[封口偏移, ['cue', id, 时段, 正文行]]`。
本目录在**不修改、不移动 `P13.py`** 的前提下实现流式解析与读端交接，并用
`verify.py` 以真实运行结果核验全部题面指标。

## 核验入口

```bash
/usr/local/bin/python3 verify.py
```

- 仅使用 Python 标准库与本项目包；会以子进程真实运行 `P13.py 109 17` 与
  `python3 -m cue_replay`，并在本机回环口上做 TCP 交接。
- 每项断言打印 `[PASS]/[FAIL]`，观测值打印 `OBS key=value`。
- 全部通过时输出 `VERIFY OK` 且进程退出码为 0；任一失败输出 `VERIFY FAILED`
  并返回非零。最近一次完整运行：**135 项检查全部通过**，耗时约 11.5 s
  （其中 9081 个偏移的穷举续跑分析约 10.8 s）。

## 线格式（由 P13.py 真实生成）

每条记录由一个备注块和一个字幕块首尾相接组成：

```text
NOTE draft\n
00:01 --> 00:03\n        # 备注里“长得像时间轴”的诱饵行
label\n
\n                       # 备注块封口（空行）
cue-0\n                  # 字幕标识（块首行）
0:01 --> 0:03\n          # 真实时段（块第二行）
标注\n                    # 分行正文，正文里也可能有 -->（如 text --> word）
text --> word\n
text --> word\n
\n                       # 字幕块封口：消费到这个 \n 的当次 feed 即产出 cue
```

oracle 事件偏移正是封口空行换行符**之后**的字节偏移（cue-0 = 90，
cue-108 = 9081 = 总长）。

## 实现结构

| 文件 | 职责 |
| --- | --- |
| `cue_replay/parser.py` | `StreamingCueParser`：字节精确、UTF-8 安全的增量块解析器；在封口换行被消费的同一次 `feed()` 返回 cue；支持 `start_offset` 任意字节起读；统计与峰值缓冲 |
| `cue_replay/model.py` | `Cue`（id/时段/正文/起止偏移）与 `ParseStats` |
| `cue_replay/replay.py` | 载入 P13 fixture、字节/定长/随机切块计划、逐封口暂停回放、`resume_report` 全偏移续跑报告、备注中间交接点定位 |
| `cue_replay/handoff.py` | `ReadEnd` / `HandoffManager` / `mid_note_handoff_scenario`：换读端、关闭旧端并释放解析器与输入缓冲，仅以 weakref 留存旧连接 |
| `cue_replay/server.py` | 本机回环 TCP 回放服务（`START <offset>\n` 协议）、连接集合与线程跟踪、精确读取/读到 EOF 辅助 |
| `cue_replay/cli.py` / `__main__.py` | `python3 -m cue_replay [records] [seed] [--chunk N]` 输出 JSON 核验；`--serve` 启动回环回放服务 |
| `solution.py` | 对 `cue_replay` 公共 API 的薄封装，便于作为 `solution` 导入 |
| `verify.py` | 本地核验入口（测试 + 观测输出 + 非零退出） |

## 题面条款与实测证据（109 条 / seed 17）

| 题面要求 | 实现保证 | `verify.py` 中的观测 |
| --- | --- | --- |
| 备注中有一行像时间轴 | 只有“首行 `cue-<id>` + 次行合法时段”的封口块才是 cue；备注块整体归类为 NOTE，诱饵行永不提升为提示 | `note_decoy_blocks_in_wire=109`、`parser_note_blocks=109`、`resume_phantom_count=0` |
| 普通正文也有箭头 | 正文行只按顺序保留，不再做时间轴识别 | `parser_arrow_lines=331` 全部对账；79 条 cue 含箭头正文且逐字一致 |
| 109 条回放、空行处暂停、最后一条常等下一字节 | cue 在封口 `\n` 当次 feed 产出，不预读下一块；逐封口暂停计数恰为 1..109；撤掉最后封口字节时只有 108 条，补最后一字节立即得到 cue-108 | `emission_delay_bytes_max=0`、`pause_cues_at_last_seal=109`、`last_cue_emitted_at_offset=9081` |
| 每条标识/时段/分行正文与完整回放一致 | 与 P13 事件逐项比较 `(offset, id, timing, body)`；覆盖一次性、字节级、1/2/7/16/64/192/256/4096 定长、20 组随机切分及 6 组 seed/条数 | 全部 `[PASS]`，`mismatches=[]` |
| 备注中间换读端凭空多出提示 | 新解析器从任意偏移起读；行分隔符立即重新对齐，半行/残块只可能被忽略；交接点覆盖 cue-0/3/55/108 前的备注中部，并对全部 9081 个偏移穷举 | 四个场景 A+B 并集均为完整 109 条且无重复；`resume_suffix_exact_offsets=9081`、`resume_phantom_count=0` |
| 最多 192 字节足以从任意字节继续 | 到下一个块封口的最坏距离与解析器保留缓冲均远小于预算 | `resume_budget_bytes=192`、`resume_max_distance_to_seal=68`（最差点 8851）、`resume_max_retained_bytes=68` |
| 旧连接及其输入随交接释放 | `ReadEnd.close()` 清空接收缓冲并释放解析器；Manager 只持 weakref；TCP 处理线程结束、连接集合清零 | weakref+`gc` 后旧连接/旧解析器均为 `None`；`tcp_active_conns_after_A_close=0`；handler 线程全部退出；`tcp_handoff_verified=True` |

## 快速使用

```python
from cue_replay import load_fixture, StreamingCueParser, HandoffManager

wire, events = load_fixture(109, 17)

# 任意切块流式解析：cue 在封口时立即返回
parser = StreamingCueParser()
for i in range(0, len(wire), 192):
    cues = parser.feed(wire[i:i + 192])

# 从任意字节 k 交接给新读端
mgr = HandoffManager(wire)
old = mgr.open(0, "A"); old.receive(wire[:266])
new = mgr.handoff(266, "B"); new.receive(wire[266:])
```

手动起一个真实本机回放进程：

```bash
/usr/local/bin/python3 -m cue_replay 109 17 --serve --port 9013
# 另一终端：printf 'START 266\n' | nc 127.0.0.1 9013 | /usr/local/bin/python3 -c 'import sys,cue_replay; ...'
```

（`nc` 仅为可选手工检查；`verify.py` 已用 socket 完成等价的真实 TCP 交接核验。）
