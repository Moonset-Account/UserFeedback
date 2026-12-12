# B17 批量传输打分（batch transport scoring）

随题公开参考材料 `B17.py` 保持原样未修改。本目录在其基础上提供向量化批量实现与本地核验入口。

## 文件

- `B17.py` —— 随题参考实现（逐条矩阵、固定 28 轮掩码 Sinkhorn 迭代），仅作校核基准。
- `transport_batch.py` —— 项目实现：
  - `batch_transport_scores(C, A, B, rounds=28)`：一次性对整批 `(N, m, m)` 代价矩阵与 `(N, m)` 两侧归一化份额打分，float64 / CPU，公式与 `B17.fixture` 的 `ref` 完全一致；
  - `batch_sinkhorn_states(...)`：返回 28 轮后的 `(a, u, v)`，用于核验零份额掩码；
  - `sequential_reference_scores(...)`：任意输入上的逐条独立对照预言机。
- `test_transport_batch.py` —— 12 个单元/边界测试（多 seed/tier 对拍 B17 闭包与 CLI、零项与不相交支撑、`m=1` 零分、`rounds=0/1/28/60`、numpy/float32/非连续输入、非法参数）。
- `verify.py` —— 本地核验入口：运行测试套件、端到端对拍 `B17.py 1 17 --all`、记录全部观测误差、执行 270×30 整批相对逐条参考的 ≤1/4 耗时闸门；打印 JSON 观测报告，任一核验失败返回非零。

## 运行

```bash
/usr/local/bin/python3 verify.py
```

仅使用本机 `/usr/local/bin/python3`（Python 3.11、torch 2.2.2、numpy 1.26.3）与本机进程。最近一次实测（本机）：

- 270 个 30×30 矩阵、seed=17：与 `B17.py` 输出逐分对拍，最大绝对/相对误差约 `4.4e-16`（限值 `1e-8`）；
- 计时中位数：逐条参考约 `332 ms`，批量实现约 `14.6 ms`，加速约 `22.7×`，满足批量耗时 ≤ 逐条参考 1/4（预算约 `83 ms`）。

也可单独运行测试：

```bash
/usr/local/bin/python3 -m unittest test_transport_batch -v
```

## 语义要点

- 迭代顺序与参考一致：每轮先用当前 `v` 更新 `u`，再用新 `u` 更新 `v`，共 28 轮后读数。
- 零份额通过 `torch.where(margin > 0, margin / denom, 0)` 精确置零，`u`/`v` 在对应位置严格为 0，零份额不分走任何质量。
- 批量实现仅把逐矩阵的小矩阵乘合并为 `torch.bmm`，并保持相同 dtype、相同算子顺序与广播方向（`u` 缩放行、`v` 缩放列）。
