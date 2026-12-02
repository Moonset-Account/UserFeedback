"""延迟公开服务的可验证延迟凭据（Wesolowski 风格）两阶段计算器。

流程（与题面一致）：
  1. 阶段一（延迟计算）：从与 N 互素的 x 出发连续平方 T 次，得 y = x^(2^T) mod N。
  2. 挑战派生：把 N、x、T、y 按“8 字节大端长度前缀 + 大端字节”的整数编码依次
     拼接，求 SHA-256；摘要视作大端整数对挑战素数表长度取余，选定素数 l。
  3. 阶段二（凭据生成）：凭据 pi = x^floor(2^T / l) mod N。实现上不保存任何
     随 T 增长的状态：用二进制长除法把商 floor(2^T/l) 的比特流（高位在前）
     与对 pi 的平方-乘累加同步推进，状态只有 pi（mod N 剩余）和余数 rem（< l），
     内存占用不随 T 线性增长。
  4. 复核：r = 2^T mod l，检查 pi^l * x^r ≡ y (mod N)。复核只做 O(log l) 与
     O(log T) 次模乘，无需重走 T 次平方。

两个阶段都可暂停：任意时刻可把进度存盘（JSON 检查点），之后接续得到同一结果。
检查点带有阶段标签与输入指纹，另一组输入或另一阶段的检查点会被拒绝。
"""

from __future__ import annotations

import hashlib
import json
import os

__all__ = [
    "VDFError",
    "ValidationError",
    "CheckpointError",
    "CheckpointMismatch",
    "OpCounter",
    "encode_int",
    "transcript",
    "select_challenge_prime",
    "SquaringPhase",
    "ProofPhase",
    "evaluate",
    "verify",
]

_CHECKPOINT_MAGIC = "vdf-checkpoint"
_CHECKPOINT_VERSION = 1


# ---------------------------------------------------------------------------
# 异常
# ---------------------------------------------------------------------------


class VDFError(Exception):
    """本模块所有异常的基类。"""


class ValidationError(VDFError, ValueError):
    """输入参数不合法（如 x 与 N 不互素、挑战表含非素数）。"""


class CheckpointError(VDFError):
    """检查点文件损坏或格式不符。"""


class CheckpointMismatch(CheckpointError):
    """检查点属于另一组输入或另一阶段。"""


# ---------------------------------------------------------------------------
# 运算计数
# ---------------------------------------------------------------------------


class OpCounter:
    """模平方 / 模乘计数器，用于证明复核无需重走 T 次平方。"""

    def __init__(self) -> None:
        self.squares = 0
        self.muls = 0

    def count_square(self, n: int = 1) -> None:
        self.squares += n

    def count_mul(self, n: int = 1) -> None:
        self.muls += n

    @property
    def total(self) -> int:
        return self.squares + self.muls

    def __repr__(self) -> str:  # pragma: no cover - 便于调试
        return f"OpCounter(squares={self.squares}, muls={self.muls})"


def _noop_counter() -> OpCounter:
    return OpCounter()


# ---------------------------------------------------------------------------
# 编码与挑战派生
# ---------------------------------------------------------------------------


def encode_int(n: int) -> bytes:
    """长度前缀整数编码：8 字节大端长度 + n 的最短大端字节（0 编码为空载荷）。"""
    if not isinstance(n, int) or n < 0:
        raise ValidationError(f"只能编码非负整数，收到 {n!r}")
    body = n.to_bytes((n.bit_length() + 7) // 8, "big") if n else b""
    return len(body).to_bytes(8, "big") + body


def transcript(N: int, x: int, T: int, y: int) -> bytes:
    """把 N、x、T、y 按输入指定的长度前缀整数编码依次拼接。"""
    return b"".join(encode_int(v) for v in (N, x, T, y))


def select_challenge_prime(N: int, x: int, T: int, y: int, primes: list[int]) -> int:
    """SHA-256(N‖x‖T‖y) 视作大端整数，对表长取余选定挑战素数 l。"""
    _validate_primes(primes)
    digest = hashlib.sha256(transcript(N, x, T, y)).digest()
    idx = int.from_bytes(digest, "big") % len(primes)
    return primes[idx]


# ---------------------------------------------------------------------------
# 输入校验
# ---------------------------------------------------------------------------

# n < 2^64 的确定性 Miller-Rabin 基底。
_MR_BASES_64 = (2, 325, 9375, 28178, 450775, 9780504, 1795265022)


def _is_prime(n: int) -> bool:
    if n < 2:
        return False
    for p in (2, 3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37):
        if n == p:
            return True
        if n % p == 0:
            return False
    if n >= 1 << 64:
        raise ValidationError(f"挑战素数过大（>= 2^64），无法确定性校验: {n}")
    d = n - 1
    s = 0
    while d % 2 == 0:
        d //= 2
        s += 1
    for a in _MR_BASES_64:
        a %= n
        if a == 0:
            continue
        v = pow(a, d, n)
        if v == 1 or v == n - 1:
            continue
        for _ in range(s - 1):
            v = v * v % n
            if v == n - 1:
                break
        else:
            return False
    return True


def _validate_primes(primes) -> None:
    if not isinstance(primes, (list, tuple)) or len(primes) == 0:
        raise ValidationError("挑战素数表不能为空")
    for p in primes:
        if not isinstance(p, int) or isinstance(p, bool) or not _is_prime(p):
            raise ValidationError(f"挑战表中含有非素数: {p!r}")


def _validate_params(N: int, x: int, T: int) -> None:
    import math

    if not isinstance(N, int) or N < 2:
        raise ValidationError(f"模数 N 必须是 >= 2 的整数，收到 {N!r}")
    if not isinstance(x, int) or not (1 <= x < N):
        raise ValidationError(f"起始值 x 必须满足 1 <= x < N，收到 {x!r}")
    if math.gcd(x, N) != 1:
        raise ValidationError(f"起始值 x={x} 与模数 N 不互素")
    if not isinstance(T, int) or T < 0:
        raise ValidationError(f"轮数 T 必须是非负整数，收到 {T!r}")


def _fingerprint(phase: str, values: tuple[int, ...]) -> str:
    """检查点指纹：绑定阶段标签与全部输入参数。"""
    h = hashlib.sha256()
    h.update(b"vdf-checkpoint-v1\x00")
    h.update(phase.encode("ascii"))
    h.update(b"\x00")
    for v in values:
        h.update(encode_int(v))
    return h.hexdigest()


# ---------------------------------------------------------------------------
# 检查点读写
# ---------------------------------------------------------------------------


def _write_checkpoint(path: str, phase: str, fingerprint: str, state: dict) -> None:
    payload = {
        "magic": _CHECKPOINT_MAGIC,
        "version": _CHECKPOINT_VERSION,
        "phase": phase,
        "fingerprint": fingerprint,
        "state": {k: str(v) for k, v in state.items()},
    }
    tmp = f"{path}.tmp.{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2)
    os.replace(tmp, path)


def _read_checkpoint(path: str, expected_phase: str, fingerprint: str) -> dict:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            payload = json.load(fh)
    except (OSError, json.JSONDecodeError) as exc:
        raise CheckpointError(f"无法读取检查点 {path}: {exc}") from exc
    if not isinstance(payload, dict) or payload.get("magic") != _CHECKPOINT_MAGIC:
        raise CheckpointError(f"{path} 不是本服务的检查点文件")
    if payload.get("version") != _CHECKPOINT_VERSION:
        raise CheckpointError(f"检查点版本不受支持: {payload.get('version')!r}")
    if payload.get("phase") != expected_phase:
        raise CheckpointMismatch(
            f"检查点属于另一阶段（{payload.get('phase')!r}），当前需要 {expected_phase!r}"
        )
    if payload.get("fingerprint") != fingerprint:
        raise CheckpointMismatch("检查点属于另一组输入参数，指纹不符")
    state = payload.get("state")
    if not isinstance(state, dict):
        raise CheckpointError("检查点缺少状态字段")
    try:
        return {k: int(v) for k, v in state.items()}
    except (TypeError, ValueError) as exc:
        raise CheckpointError(f"检查点状态字段损坏: {exc}") from exc


# ---------------------------------------------------------------------------
# 阶段一：延迟计算（连续平方 T 次）
# ---------------------------------------------------------------------------


class SquaringPhase:
    """阶段一：y = x^(2^T) mod N，可暂停、可存盘接续。"""

    PHASE = "squaring"

    def __init__(self, N: int, x: int, T: int, primes, counter: OpCounter | None = None):
        _validate_params(N, x, T)
        _validate_primes(primes)
        self._N, self._x, self._T = N, x, T
        self._primes = list(primes)
        self._counter = counter if counter is not None else _noop_counter()
        self._v = x % N  # 当前值 x^(2^t) mod N
        self._t = 0      # 已完成平方次数

    # -- 推进 ---------------------------------------------------------------
    @property
    def remaining(self) -> int:
        return self._T - self._t

    @property
    def done(self) -> bool:
        return self._t == self._T

    @property
    def steps_done(self) -> int:
        return self._t

    def step(self, n: int = 1) -> int:
        """推进至多 n 次平方，返回实际推进次数。"""
        if n < 0:
            raise ValidationError("步数不能为负")
        k = min(n, self.remaining)
        v, N = self._v, self._N
        for _ in range(k):
            v = v * v % N
        self._v = v
        self._t += k
        self._counter.count_square(k)
        return k

    def run(self) -> None:
        self.step(self.remaining)

    # -- 结果 ---------------------------------------------------------------
    @property
    def y(self) -> int:
        if not self.done:
            raise VDFError(f"阶段一尚未完成（{self._t}/{self._T}）")
        return self._v

    @property
    def challenge_prime(self) -> int:
        """完成后派生挑战素数 l。"""
        return select_challenge_prime(self._N, self._x, self._T, self.y, self._primes)

    # -- 存盘 / 接续 ----------------------------------------------------------
    def _fingerprint_str(self) -> str:
        return _fingerprint(self.PHASE, (self._N, self._x, self._T, len(self._primes), *self._primes))

    def save(self, path: str) -> None:
        _write_checkpoint(path, self.PHASE, self._fingerprint_str(), {"t": self._t, "v": self._v})

    @classmethod
    def load(cls, path: str, N: int, x: int, T: int, primes, counter: OpCounter | None = None) -> "SquaringPhase":
        obj = cls(N, x, T, primes, counter=counter)
        state = _read_checkpoint(path, cls.PHASE, obj._fingerprint_str())
        t, v = state.get("t", -1), state.get("v", -1)
        if not (0 <= t <= T) or not (0 <= v < N):
            raise CheckpointError("检查点状态越界")
        obj._t, obj._v = t, v
        return obj


# ---------------------------------------------------------------------------
# 阶段二：凭据生成（固定大小状态推进，内存不随 T 增长）
# ---------------------------------------------------------------------------


class ProofPhase:
    """阶段二：pi = x^floor(2^T / l) mod N。

    2^T 的二进制是 1 后面跟 T 个 0。对它做长除法除以 l：吃掉最高位的 1 后
    余数 rem = 1，之后每步补一个 0（rem *= 2），若 rem >= l 则商比特为 1 并
    rem -= l。商比特高位在前流出，正好同步驱动对 pi 的平方-乘：
    pi <- pi^2 * x^bit (mod N)。T 步后 pi = x^floor(2^T/l)，rem = 2^T mod l。
    状态只有 pi（mod N 剩余）与 rem（< l），大小固定，不随 T 增长。
    """

    PHASE = "proof"

    def __init__(self, N: int, x: int, T: int, l: int, counter: OpCounter | None = None):
        _validate_params(N, x, T)
        if not isinstance(l, int) or not _is_prime(l):
            raise ValidationError(f"挑战素数 l 不合法: {l!r}")
        self._N, self._x, self._T, self._l = N, x, T, l
        self._counter = counter if counter is not None else _noop_counter()
        self._pi = 1 % N   # x^(已流出的商) mod N
        self._rem = 1 % l  # 长除法当前余数（已吃掉 2^T 的最高位 1）
        self._t = 0

    @property
    def remaining(self) -> int:
        return self._T - self._t

    @property
    def done(self) -> bool:
        return self._t == self._T

    @property
    def steps_done(self) -> int:
        return self._t

    def step(self, n: int = 1) -> int:
        if n < 0:
            raise ValidationError("步数不能为负")
        k = min(n, self.remaining)
        pi, rem, N, x, l = self._pi, self._rem, self._N, self._x, self._l
        squares = muls = 0
        for _ in range(k):
            rem2 = rem * 2  # 2^T 后续比特全为 0
            pi = pi * pi % N
            squares += 1
            if rem2 >= l:
                rem = rem2 - l
                pi = pi * x % N
                muls += 1
            else:
                rem = rem2
        self._pi, self._rem = pi, rem
        self._t += k
        self._counter.count_square(squares)
        self._counter.count_mul(muls)
        return k

    def run(self) -> None:
        self.step(self.remaining)

    @property
    def proof(self) -> int:
        """凭据 pi = x^floor(2^T / l) mod N。"""
        if not self.done:
            raise VDFError(f"阶段二尚未完成（{self._t}/{self._T}）")
        return self._pi

    @property
    def remainder(self) -> int:
        """r = 2^T mod l（完成后）。"""
        if not self.done:
            raise VDFError(f"阶段二尚未完成（{self._t}/{self._T}）")
        return self._rem

    def _fingerprint_str(self) -> str:
        return _fingerprint(self.PHASE, (self._N, self._x, self._T, self._l))

    def save(self, path: str) -> None:
        _write_checkpoint(
            path, self.PHASE, self._fingerprint_str(),
            {"t": self._t, "pi": self._pi, "rem": self._rem},
        )

    @classmethod
    def load(cls, path: str, N: int, x: int, T: int, l: int, counter: OpCounter | None = None) -> "ProofPhase":
        obj = cls(N, x, T, l, counter=counter)
        state = _read_checkpoint(path, cls.PHASE, obj._fingerprint_str())
        t, pi, rem = state.get("t", -1), state.get("pi", -1), state.get("rem", -1)
        if not (0 <= t <= T) or not (0 <= pi < N) or not (0 <= rem < l):
            raise CheckpointError("检查点状态越界")
        obj._t, obj._pi, obj._rem = t, pi, rem
        return obj


# ---------------------------------------------------------------------------
# 顶层便捷接口与复核
# ---------------------------------------------------------------------------


def evaluate(N: int, x: int, T: int, primes, counter: OpCounter | None = None) -> tuple[int, int, int]:
    """一次性跑完两个阶段，返回 (y, pi, l)。"""
    phase1 = SquaringPhase(N, x, T, primes, counter=counter)
    phase1.run()
    y = phase1.y
    l = phase1.challenge_prime
    phase2 = ProofPhase(N, x, T, l, counter=counter)
    phase2.run()
    return y, phase2.proof, l


def _pow_counted(base: int, e: int, m: int, counter: OpCounter) -> int:
    """带运算计数的平方-乘模幂（复核端使用，便于核对运算量）。"""
    result = 1 % m
    b = base % m
    while e:
        if e & 1:
            result = result * b % m
            counter.count_mul()
        b = b * b % m
        counter.count_square()
        e >>= 1
    return result


def verify(N: int, x: int, T: int, y: int, pi: int, primes, counter: OpCounter | None = None) -> bool:
    """复核凭据：r = 2^T mod l，检查 pi^l * x^r ≡ y (mod N)。

    运算量为 O(log T) + O(log l) 次模乘/模平方，与 T 次平方无关。
    """
    _validate_params(N, x, T)
    if not isinstance(y, int) or not (0 <= y < N):
        raise ValidationError(f"y 必须满足 0 <= y < N，收到 {y!r}")
    if not isinstance(pi, int) or not (0 <= pi < N):
        raise ValidationError(f"凭据 pi 必须满足 0 <= pi < N，收到 {pi!r}")
    ctr = counter if counter is not None else _noop_counter()
    l = select_challenge_prime(N, x, T, y, primes)
    r = _pow_counted(2, T, l, ctr)          # O(log T) 次运算
    left = _pow_counted(pi, l, N, ctr)      # O(log l) 次运算
    right = _pow_counted(x, r, N, ctr)      # O(log r) <= O(log l) 次运算
    ctr.count_mul()
    return left * right % N == y
