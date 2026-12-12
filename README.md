# P07 流式打包字段解码器

本目录按题面实现 P07 的任意切分流式解析，并提供本地核验入口。

## 文件

- `P07.py`：随题发布的公开参考生成器，保持原样（SHA-256 与初始清单一致）。
- `p07_decoder.py`：项目实现，包含增量状态机、事件形状和 ≤64 字节检查点。
- `verify.py`：本地核验入口，使用 `P07.py` 作为参考预言机并执行边界、迁移、性能观测。
- `README.md`：本说明。

## 运行核验

在项目根目录执行：

```bash
/usr/local/bin/python3 verify.py
```

也可以从其他目录通过绝对路径运行；`verify.py` 会自行把项目根目录加入
`sys.path`。全部检查通过时退出码为 `0`，任一检查或测试组异常时返回非零。

## 线格式与关键行为

`P07.py` 生成的每个记录包含：

1. `0x08 <varint>`：一个零散值，完成后产生
   `[end_offset, ["value", integer]]`。
2. `0x0a <length> <varint...>`：field 1 的打包 varint 体；每个 varint 的
   终止字节到达时立即产生一个事件，不必等整个打包体或后续大字段收完。
3. `0x12 <length> <opaque>`：元数据；严格按声明长度跳过，载荷中形似
   `0x08/0x0a/0x12/0xff` 的字节不会被误判为标签或值。

`StreamDecoder.feed(chunk)` 返回本次调用中恰好完成的事件。解析器只保存
当前 varint 的累加位和少量计数；大段不透明元数据按长度批量计数，不复制或
扫描其内容。

读者迁移使用：

```python
checkpoint = decoder.snapshot()      # bytes，长度 <= 64
new_decoder = StreamDecoder.restore(checkpoint)
# 新读者从 decoder.resume_offset / decoder.offset 指向的未确认字节开始
events += new_decoder.feed(next_chunk)
```

检查点包含模式、长度计数、绝对偏移和半枚 varint 的已收位，不包含已确认的
元数据或打包体输入。

## 最近一次本机观测

使用 `/usr/local/bin/python3`（Python 3.11.6）实际运行 `verify.py`：

- seed=17、327 项回放：`42978` 字节、`981` 个值事件，与 `P07.py` 事件完全一致。
- `verify.py`：`85 passed, 0 failed`，退出码 `0`。
- 327 回放每个字节边界的检查点最大为 `13` 字节；合成 64 位 varint 所有切分点的
  最大检查点为 `18` 字节，均满足 ≤64 字节。
- 4 项参考流的全部 `613` 个切分点、136 个 327 回放抽样迁移点、56 个合成
  varint 切分点以及 6140 次每 7 字节重复换端均精确复原。
- 327 回放连续解码平均约 `3.19 ms`，观测吞吐约 `12.84 MiB/s`（随机器负载变化；
  核验只对延迟/吞吐设置宽松下限）。
- 1 MiB 不透明元数据分 1024 字节块流式处理，`tracemalloc` 观测峰值约
  `1.4 KiB`，且不产生事件。

这些数值是本次本机运行的观测值；功能性结论以 `verify.py` 的断言和退出码为准。
