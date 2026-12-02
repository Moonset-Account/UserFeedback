"""SRP-6a 风格的企业内网口令双向认证模块。

仅使用 Python 3.11 标准库实现，包含四个角色模块：

  * 注册：``SrpServer.register`` 只保存账号、盐和验证元 v = g^x mod N。
  * 发起：``SrpClient.start`` 产生客户端临时公值 A = g^a mod N；
    ``SrpServer.begin`` 回复盐、会话编号和 B = (k*v + g^b) mod N。
  * 应答：``SrpClient.respond`` 由转录摘要 u 计算共享材料并给出
    客户端方向确认值 M1。
  * 确认：``SrpServer.confirm`` 校验 M1，成功才签发登录回执并返回
    服务端方向确认值 M2；``SrpClient.finalize`` 校验 M2。

防御性判断（题面要求）：
  * 零模公值（A % N == 0 或 B % N == 0）拒绝；
  * 零扰动值（u == 0）拒绝；
  * 超时会话拒绝；
  * 已完成的同一会话确认重投，幂等返回原回执。
"""

from __future__ import annotations

import hashlib
import secrets
import time
from typing import Callable, Dict, Optional, Tuple

# ---------------------------------------------------------------------------
# 样例参数（题面给定：素数 N、生成元 g、乘数 k）
# ---------------------------------------------------------------------------

# 1024-bit MODP 群素数（RFC 2409 第 2 群 / RFC 5054 样例组）
N_HEX = (
    "EEAF0AB9ADB38DD69C33F80AFA8FC5E86072618775FF3C0B9EA2314C"
    "9C256576D674DF7496EA81D3383B4813D692C6E0E0D5D8E250B98BE4"
    "8E495C1D6089DAD15DC7D7B46154D6B6CE8EF4AD69B15D4982559B29"
    "7BCF1885C529F566660E57EC68EDBC3C05726CC02FD4CBF4976EAA9A"
    "FD5138FE8376435B9FC61D2FC0EB06E3"
)
N = int(N_HEX, 16)
G = 2
K = 3
N_BYTES = (N.bit_length() + 7) // 8


class AuthError(Exception):
    """认证过程中的所有拒绝情况统一抛出此异常。"""


# ---------------------------------------------------------------------------
# 编码约定：所有字段采用 4 字节大端长度前缀 + 原始字节，级联后做 SHA-256
# ---------------------------------------------------------------------------

def _as_bytes(value) -> bytes:
    if isinstance(value, bytes):
        return value
    if isinstance(value, str):
        return value.encode("utf-8")
    raise TypeError(f"不支持的字段类型: {type(value)!r}")


def encode_fields(*fields) -> bytes:
    """长度前缀编码：每个字段编码为 4 字节大端长度 + 字段字节。"""
    out = bytearray()
    for f in fields:
        fb = _as_bytes(f)
        out += len(fb).to_bytes(4, "big")
        out += fb
    return bytes(out)


def pad_int(value: int) -> bytes:
    """大整数按 N 的字节宽度做固定长度大端编码。"""
    if value < 0:
        raise ValueError("不允许编码负数")
    return value.to_bytes(N_BYTES, "big")


def compute_x(account: str, salt: bytes, password: str) -> int:
    """x = SHA-256(长度前缀编码(账号, 盐, 口令)) 的整数解释。"""
    digest = hashlib.sha256(encode_fields(account, salt, password)).digest()
    return int.from_bytes(digest, "big")


def compute_u(account: str, salt: bytes, session_id: str, A: int, B: int) -> int:
    """u = SHA-256(绑定账号、盐、会话编号、A、B 的转录) 的整数解释。"""
    digest = hashlib.sha256(
        encode_fields(account, salt, session_id, pad_int(A), pad_int(B))
    ).digest()
    return int.from_bytes(digest, "big")


def derive_key(S: int) -> bytes:
    """由共享材料 S 派生会话密钥材料。"""
    return hashlib.sha256(encode_fields(pad_int(S))).digest()


def confirmation_value(direction: str, session_id: str, A: int, B: int,
                       key: bytes) -> str:
    """按方向区分的确认值。

    direction 取 "C2S"（客户端证明 M1）或 "S2C"（服务端证明 M2），
    两个方向的确认值不可互换。
    """
    if direction not in ("C2S", "S2C"):
        raise ValueError("direction 必须是 'C2S' 或 'S2C'")
    return hashlib.sha256(
        encode_fields(direction, session_id, pad_int(A), pad_int(B), key)
    ).hexdigest()


def issue_receipt(session_id: str, key: bytes) -> str:
    """登录回执：由会话编号与会话密钥材料派生，可安全出示给客户端。"""
    return "receipt:" + hashlib.sha256(
        encode_fields("receipt", session_id, key)
    ).hexdigest()


# ---------------------------------------------------------------------------
# 服务端
# ---------------------------------------------------------------------------

class SrpServer:
    """注册与登录会话的服务端。"""

    def __init__(self, n: int = N, g: int = G, k: int = K,
                 timeout: float = 30.0,
                 clock: Callable[[], float] = time.monotonic):
        self.n = n
        self.g = g
        self.k = k
        self.timeout = timeout
        self.clock = clock
        # account -> (salt, verifier)
        self._users: Dict[str, Tuple[bytes, int]] = {}
        # session_id -> 进行中的会话状态
        self._sessions: Dict[str, dict] = {}
        # session_id -> (M1, M2, receipt)，用于已完成确认的重投幂等
        self._completed: Dict[str, Tuple[str, str, str]] = {}

    # -- 注册 ------------------------------------------------------------

    def register(self, account: str, password: str,
                 salt: Optional[bytes] = None) -> bytes:
        """注册账号，只保存账号、盐和验证元 v = g^x mod N。返回盐。"""
        if not account:
            raise AuthError("账号不能为空")
        salt = secrets.token_bytes(16) if salt is None else bytes(salt)
        x = compute_x(account, salt, password)
        v = pow(self.g, x, self.n)
        self._users[account] = (salt, v)
        return salt

    # -- 登录：应答 --------------------------------------------------------

    def begin(self, account: str, A: int,
              session_id: Optional[str] = None) -> Tuple[bytes, str, int]:
        """处理客户端发起，返回 (盐, 会话编号, B)。

        拒绝：未知账号、零模公值 A、会话编号冲突、零扰动值 u。
        """
        if account not in self._users:
            raise AuthError("未知账号")
        if not isinstance(A, int) or A % self.n == 0:
            raise AuthError("零模公值 A 被拒绝")
        salt, v = self._users[account]
        sid = session_id if session_id is not None else secrets.token_hex(8)
        if sid in self._sessions or sid in self._completed:
            raise AuthError("会话编号冲突")
        b = secrets.randbits(256)
        B = (self.k * v + pow(self.g, b, self.n)) % self.n
        u = compute_u(account, salt, sid, A, B)
        if u == 0:
            raise AuthError("零扰动值 u 被拒绝")
        self._sessions[sid] = {
            "account": account,
            "A": A,
            "B": B,
            "b": b,
            "u": u,
            "v": v,
            "created": self.clock(),
        }
        return salt, sid, B

    # -- 登录：确认 --------------------------------------------------------

    def confirm(self, session_id: str, M1: str) -> Tuple[str, str]:
        """校验客户端确认值 M1，成功返回 (M2, 登录回执)。

        同一会话的相同确认重投时幂等返回原 (M2, 回执)；
        超时会话、未知会话、确认值不符均拒绝。
        """
        # 已完成会话的重投：同一确认值返回原回执
        done = self._completed.get(session_id)
        if done is not None:
            stored_m1, m2, receipt = done
            if M1 == stored_m1:
                return m2, receipt
            raise AuthError("会话已完成，确认值不符")

        sess = self._sessions.get(session_id)
        if sess is None:
            raise AuthError("未知会话")
        if self.clock() - sess["created"] > self.timeout:
            del self._sessions[session_id]
            raise AuthError("会话超时")

        A, B, b, u, v = sess["A"], sess["B"], sess["b"], sess["u"], sess["v"]
        S = pow((A * pow(v, u, self.n)) % self.n, b, self.n)
        key = derive_key(S)
        expected = confirmation_value("C2S", session_id, A, B, key)
        if not secrets.compare_digest(M1, expected):
            raise AuthError("客户端确认值不符")
        M2 = confirmation_value("S2C", session_id, A, B, key)
        receipt = issue_receipt(session_id, key)
        self._completed[session_id] = (M1, M2, receipt)
        del self._sessions[session_id]
        return M2, receipt


# ---------------------------------------------------------------------------
# 客户端
# ---------------------------------------------------------------------------

class SrpClient:
    """客户端，支持同一账号并发进行多次握手（按句柄区分）。"""

    def __init__(self, account: str, password: str,
                 n: int = N, g: int = G, k: int = K):
        self.account = account
        self.password = password
        self.n = n
        self.g = g
        self.k = k
        # handle -> 进行中的握手状态
        self._pending: Dict[str, dict] = {}

    def start(self) -> Tuple[str, int]:
        """发起握手，返回 (本地句柄, A)。把账号和 A 发给服务端。"""
        a = secrets.randbits(256)
        A = pow(self.g, a, self.n)
        handle = secrets.token_hex(8)
        self._pending[handle] = {"a": a, "A": A}
        return handle, A

    def respond(self, handle: str, salt: bytes, session_id: str,
                B: int) -> str:
        """收到服务端应答后计算客户端确认值 M1。

        拒绝：零模公值 B、零扰动值 u。
        """
        st = self._pending.get(handle)
        if st is None:
            raise AuthError("未知本地句柄")
        if not isinstance(B, int) or B % self.n == 0:
            raise AuthError("零模公值 B 被拒绝")
        x = compute_x(self.account, salt, self.password)
        A = st["A"]
        u = compute_u(self.account, salt, session_id, A, B)
        if u == 0:
            raise AuthError("零扰动值 u 被拒绝")
        base = (B - self.k * pow(self.g, x, self.n)) % self.n
        S = pow(base, (st["a"] + u * x) % (self.n - 1), self.n)
        key = derive_key(S)
        st.update({"session_id": session_id, "B": B, "key": key})
        return confirmation_value("C2S", session_id, A, B, key)

    def finalize(self, handle: str, M2: str, receipt: str) -> str:
        """校验服务端确认值 M2，通过则接受并返回登录回执。"""
        st = self._pending.get(handle)
        if st is None or "key" not in st:
            raise AuthError("握手状态不完整")
        expected = confirmation_value("S2C", st["session_id"], st["A"],
                                      st["B"], st["key"])
        if not secrets.compare_digest(M2, expected):
            raise AuthError("服务端确认值不符")
        if receipt != issue_receipt(st["session_id"], st["key"]):
            raise AuthError("登录回执不符")
        del self._pending[handle]
        return receipt
