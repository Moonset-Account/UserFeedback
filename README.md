# receipt-merge：多跳代理链回执归并模块

请求经过若干内嵌代理时，每跳把上游故障类别翻译成自己的契约，有时把一次故障
转入备用上游。本模块消费同一请求的各跳结果回执，输出**各层实际分类**和
**末端可观察的唯一结果**。

纯标准库实现，无第三方依赖，Python 3.11.6 验证通过。

## 公开 API

### 数据模型（`receipt_merge.model`）

| 名称 | 说明 |
| --- | --- |
| `Status` | 枚举：`SUCCESS` / `FAULT` / `TIMEOUT` |
| `HopConfig` | 单跳配置：`name`、`classification`（上游类别→本跳契约类别映射表）、`max_retries`（局部重试上限）、`retryable`（允许重试的本跳契约类别）、`backup`（备用上游标识，`None` 表示无） |
| `CallChain` | `hops` 元组，`hops[0]` 面向调用方，`hops[-1]` 紧邻源头；跳名须唯一 |
| `Receipt` | 回执：`hop`、`attempt`（从 1 递增）、`status`、`category`（故障/超时必填，成功禁填）、`terminal`、`via`（`"primary"`/`"backup"`） |

### 归并器（`receipt_merge.merger`）

- `ReceiptMerger(chain)`：一个请求一个实例。**构造时对各跳分类表做快照**——
  网关升级期间，已发出的调用仍按启动时采用的映射解释。
- `ingest(receipt)`：按到达顺序消费回执；不合法回执记为异常并丢弃。
- `finalize() -> MergeResult`：
  - `outcome`：`"success"` / `"failure"` / `"timeout"` / `"pending"`（末端唯一可观察结果）；
  - `category`：失败/超时时的调用方契约类别；
  - `diagnostics`：全链诊断来源；
  - `layers`：按链序的 `LayerReport`（`attempts`、`classification`、`retries_used`、`diagnostics`、`anomalies`）；
  - `anomalies`：链级异常。

## 归并语义

1. **分类翻译**：每跳用随请求固定的分类表翻译上游类别；未映射类别原样透传。
2. **重试授权**：某跳在某次尝试内给出终止性失败，且翻译后类别属于其
   `retryable` 且 `retries_used < max_retries` 时，该跳获得一次授权。
   下一尝试的首张回执必须来自被授权跳或其下游，否则记
   `unauthorized_retry` 并丢弃——**只有允许重试的那一级能发起下一尝试**。
3. **备用上游**：主上游失败后经备用成功时，保留先前错误作为诊断来源
   （`diagnostics`），面向调用方的成功只出现一次。
4. **唯一结果**：最外层跳的首张终止回执定案。此后：重复终止回执记
   `duplicate_terminal`；父代理已超时后迟到的成功记 `late_success`；
   其余迟到回执记 `receipt_after_terminal`。结果不被推翻。

异常标记还包括：`unknown_hop`、`skipped_attempt`、`unexpected_backup`。

## 运行方法

```bash
python3 -m unittest discover -s tests -v
```

## 验证范围

`tests/test_receipt_merge.py` 使用本地合成数据，共 18 个用例，全部实测通过：

- 正常场景：成功逐跳传播且只出现一次；故障逐跳翻译后末端输出调用方契约类别；
  未映射类别透传；无最外层终止回执时为 `pending`。
- 重试：授权级发起重试成功（`retries_used` 正确记账）；无授权重试被拒绝；
  越级（更外层）发起被拒绝；重试预算耗尽后再次尝试被拒绝；跳号被跳过记异常。
- 备用上游：备用成功保留主上游错误为诊断来源；未配置备用的跳收到备用回执记异常。
- 交错/边界：重复终止回执去重；父代理超时后迟到成功不改变结果；
  终局后迟到失败记异常；成功不被后续回执推翻。
- 快照语义：构造后修改原映射表（模拟网关升级），在途调用仍按启动时映射解释。
- 健壮性：未知跳记异常；`CallChain`/`HopConfig`/`Receipt` 的非法输入抛 `ValueError`。
