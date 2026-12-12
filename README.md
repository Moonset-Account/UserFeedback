# P01 — 流式 JSON 字符串转写

连续到达的线流由若干个首尾相接的 JSON 字符串字面量组成。本项目实现一个
**任意字节分片下均可增量工作**的转写器，按 Unicode 标量顺序发出事件：

- 普通字符（含原始 UTF-8 多字节字符，如 `馆`）；
- 转义序列：`\"`（转义引号，不会结束字符串）、`\\`、`\t`、`\n`、`\r`、
  `\b`、`\f`、`\/` 与 `\uXXXX`；
- 跨两个 `\uXXXX` 转义的补充字符（如 `😃` → `😃`）：高位代理
  先到时**不发出任何占位字符**（无 U+FFFD、无孤立代理），成对低位到齐后
  作为一个标量整块发出；
- 每个字符串的未转义结束引号产生一个 `end` 事件；结束引号可以在任意晚的
  片段才到达，状态在实例上持续保留。

事件格式与随题参考材料 `P01.py` 的 `Pack.events` 完全同构：

```text
[byte_offset, ["char", "<Unicode 标量>"]]
[byte_offset, ["end"]]
```

`byte_offset` 是触发事件的词法单元最后一个字节在**完整线流**中的 1 基
结束偏移，因此与分片方式无关。

## 文件

| 文件 | 作用 |
| --- | --- |
| `P01.py` | 随题发布的公开参考材料 / oracle 生成器（**保持原样，未修改**） |
| `stream_transcriber.py` | 核心实现：`StreamingTranscriber` 状态机、便捷函数与 CLI |
| `solution.py` | 兼容入口，重新导出核心 API（`import solution` 可用） |
| `test_stream_transcriber.py` | unittest/pytest 测试：oracle 矩阵、边界场景、错误处理 |
| `verify.py` | 本地核验入口（任务约定命令） |
| `.gitignore` | 忽略缓存与系统文件 |

## 核验

```bash
/usr/local/bin/python3 verify.py
```

`verify.py` 会：

1. 运行 `test_stream_transcriber.py` 全部 18 个测试（含 350+ 个
   subTest 分片核验）；
2. 以 `P01.json_chars` 为 oracle，在 10 组种子/记录数 × 18 种分片策略
   （整段、逐字节、定长 1/2/3/5/8/16/32/64、8 组随机切点）下严格比对
   事件序列与字节偏移，并对发布默认线流做全部 97 个字节边界的两段切分；
3. 核验题面边界：高位代理先行的中间态、4 处高位切点的前缀 oracle、
   迟到的结束引号、跨片段 UTF-8、转义引号/反斜杠歧义、空流与半截流；
4. 以子进程核验 CLI（`--demo` 与 stdin bundle）和 `solution.py` 入口；
5. 打印 `OBSERVED_JSON {...}` 观测指标（规模、事件数、耗时、吞吐）与
   `VERIFY RESULT: PASS/FAIL`；任一核验失败时退出码为 `1`。

也可以单独运行测试：

```bash
/usr/local/bin/python3 -m unittest -v test_stream_transcriber
/usr/local/bin/python3 -m pytest -q
```

## 编程接口

```python
from stream_transcriber import StreamingTranscriber, transcribe_chunks

# 增量驱动：每个片段可以是任意长度的 bytes（也接受 str，按 UTF-8 编码）
parser = StreamingTranscriber()
for fragment in fragments:
    new_events = parser.feed(fragment)   # 本次新产生的 Event
parser.finish()                          # 校验流完整；半截状态抛 IncompleteStreamError
for event in parser.events:
    print(event.offset, event.kind, event.value)
    print(event.pair())                  # 与 P01 参考格式同构

# 或一步到位
events = transcribe_chunks(fragments)
```

CLI：

```bash
# 转写 P01 生成的 bundle（{"wire_base64": ..., "events": ...}）
/usr/local/bin/python3 stream_transcriber.py bundle.json
cat bundle.json | /usr/local/bin/python3 stream_transcriber.py -
# 用 P01 生成器跑发布默认用例并自比对
/usr/local/bin/python3 stream_transcriber.py --demo 4 17
```

## 实现要点

- 字节级状态机，状态全部保存在实例上：顶层/字符串内、转义引导、
  `\uXXXX` 十六进制收集进度、原始 UTF-8 半截序列、待配对高位代理；
- 事件只在词法单元最后一个字节被消费时产生，偏移取累计字节计数，
  与切分边界彻底解耦；
- 代理对按 UTF-16 码元公式合并为单个补充标量
  `0x10000 + ((H-0xD800)<<10) + (L-0xDC00)`，且仅在低位到齐时发出一次；
- 对非法转义、非法十六进制、非法 UTF-8、孤立代理、未闭合流等情况抛出
  明确的 `StreamParseError` / `IncompleteStreamError`。
