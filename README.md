# 延迟公开服务的可验证延迟凭据（两阶段计算器）

对每次延迟计算附一份可快速复核的凭据（Wesolowski 风格 VDF）：

1. **阶段一（延迟计算）**：从与 N 互素的起始值 x 出发连续平方 T 次，得
   `y = x^(2^T) mod N`。
2. **挑战派生**：把 `N、x、T、y` 按“8 字节大端长度前缀 + 最短大端字节”的整数
   编码依次拼接，求 SHA-256；摘要视作大端整数对挑战素数表长度取余，选定素数 `l`。
3. **阶段二（凭据生成）**：凭据 `pi = x^floor(2^T / l) mod N`。实现用二进制长除法
   把商 `floor(2^T/l)` 的比特流（高位在前）与对 `pi` 的平方-乘同步推进，状态只有
   `pi`（mod N 剩余）和余数 `rem`（< l），**内存占用不随 T 线性增长**。
4. **复核**：`r = 2^T mod l`，检查 `pi^l * x^r ≡ y (mod N)`。复核只做
   `O(log T) + O(log l)` 次模运算，无需重走 T 次平方。

两个阶段都可随时暂停：进度以 JSON 检查点存盘，接续后得到同一凭据。检查点带
阶段标签与输入指纹，**另一组输入或另一阶段的检查点会被拒绝**（`CheckpointMismatch`）。

## 运行方法

```bash
python3 -m unittest discover -s tests -v
```

仅使用 Python 3.11 标准库，无需安装任何依赖。

## 公开 API（`vdf.py`）

| 名称 | 说明 |
| --- | --- |
| `encode_int(n)` | 长度前缀整数编码：8 字节大端长度 + 最短大端字节（0 编码为空载荷） |
| `transcript(N, x, T, y)` | 四个整数按序拼接的编码字节串 |
| `select_challenge_prime(N, x, T, y, primes)` | SHA-256 摘要大端整数对表长取余，选定挑战素数 `l` |
| `SquaringPhase(N, x, T, primes, counter=None)` | 阶段一：`step(n)` 推进、`run()` 跑完、`y` 取结果、`challenge_prime` 派生 `l`、`save(path)` / `SquaringPhase.load(path, N, x, T, primes)` 存盘接续 |
| `ProofPhase(N, x, T, l, counter=None)` | 阶段二：接口同上，`proof` 取凭据、`remainder` 取 `r = 2^T mod l` |
| `evaluate(N, x, T, primes, counter=None)` | 一次性跑完两阶段，返回 `(y, pi, l)` |
| `verify(N, x, T, y, pi, primes, counter=None)` | 复核凭据，返回 `bool` |
| `OpCounter` | 模平方 / 模乘计数器（`squares`、`muls`、`total`），用于运算量核对 |
| 异常 | `VDFError` 基类；`ValidationError`（参数不合法）；`CheckpointError`（检查点损坏）；`CheckpointMismatch`（另一组输入或另一阶段的检查点） |

### 最小示例

```python
from vdf import evaluate, verify, OpCounter

N = 101 * 113          # 测试模数
x, T = 37, 64          # 与 N 互素的起始值、轮数
primes = [2, 3, 5, 7, 11, 13, 17, 19, 23, 29, 31]

y, pi, l = evaluate(N, x, T, primes)
assert verify(N, x, T, y, pi, primes)
```

### 暂停与接续

```python
from vdf import SquaringPhase, ProofPhase

p1 = SquaringPhase(N, x, T, primes)
p1.step(500_000)
p1.save("phase1.json")                 # 暂停存盘
p1 = SquaringPhase.load("phase1.json", N, x, T, primes)  # 接续
p1.run()
y, l = p1.y, p1.challenge_prime

p2 = ProofPhase(N, x, T, l)
p2.step(300_000)
p2.save("phase2.json")
p2 = ProofPhase.load("phase2.json", N, x, T, l)
p2.run()
pi = p2.proof
```

## 验证范围（tests/test_vdf.py，33 个用例全部实测通过）

- **编码与挑战派生**：长度前缀编码字节级断言；挑战素数确定且在表内。
- **输入校验**：x 与 N 不互素、x 越界、T 为负、空表、表内含合数、l 非素数均被拒绝。
- **正常场景**：两组独立参数、T ∈ {0,1,2,3,8,33,128,…}，结果与 Python 大整数
  参考值 `pow(x, 2^T, N)` / `pow(x, (2^T)//l, N)` 完全一致，复核通过。
- **边界**：T=0（pi=1、r=1）；l=2（r=0）；x=1；篡改 pi / y / T 复核均判 False。
- **交错**：两个实例不规则步长交替推进并穿插存盘/接续，结果与各自单独运行一致；
  分块推进与一次性推进结果一致；步数超过剩余量时被截断。
- **存盘接续**：两阶段各自中途存盘、接续后得到同一 y / 凭据；另一组输入
  （N / x / T / 素数表 / l 任一不同）或另一阶段的检查点均抛 `CheckpointMismatch`；
  损坏文件抛 `CheckpointError`；检查点体积恒定（< 1 KiB），不随进度增长。
- **百万轮复核运算计数**（T = 1,000,000，约 512 位模数，实测）：
  - 生成端：`OpCounter(squares=2000000, muls=500002)`，即两阶段各 T 次平方；
  - 复核端：`OpCounter(squares=53, muls=27)`，共 80 次模运算即判通过，
    仅为生成端平方次数的 4×10⁻⁵，**无需重走百万次平方**；
  - 断言复核运算量 ≤ `2·(log2 T + 2·log2 l) + 4` 且 < 200；
  - 百万轮中途存盘接续（检查点 < 4 KiB）后结果与不间断参考值一致。

## 设计说明

- **阶段二为何内存恒定**：`2^T` 的二进制是 1 后面 T 个 0。长除法除以 l 时，吃掉
  最高位的 1 后余数 `rem = 1`，之后每步补 0（`rem *= 2`），若 `rem >= l` 则商比特
  为 1 并 `rem -= l`。商比特高位在前流出，同步驱动 `pi <- pi² · x^bit (mod N)`。
  T 步后 `pi = x^floor(2^T/l)`、`rem = 2^T mod l`，全程只需两个定长剩余量。
- **检查点指纹**：SHA-256 绑定阶段标签与全部输入参数（阶段一含素数表，阶段二含
  l），加载时先比对指纹再恢复状态，杜绝串用。
- **素数表校验**：对表内每个元素做确定性 Miller-Rabin（n < 2⁶⁴），非素数直接拒绝。
