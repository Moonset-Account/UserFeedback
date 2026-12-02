"""双方本地调用的集合核对模块（基于交换幂的私有集合交集）。

协议概览（所有密码运算都在模素数 ``p`` 的非零剩余乘法群中进行，群阶为
``n = p - 1``）：

1. 每方持有本地记录 ``{标识代表值 v: [本行号, ...]}``。同一标识可对应多行，
   线上只交换**一份**代表值。
2. 每方用自己的私有指数 ``e``（要求 ``gcd(e, n) == 1``）把去重后的代表值
   取幂 ``v**e mod p``，随机打乱后发出「首批」``FirstBatch``；本方保留打乱
   位置到代表值、行号的映射。
3. 收到对方首批后，对其中每个值再取一次本方幂，**按收到时的顺序**返回
   「回包」``ReplyBatch``，并携带本次处理生成的一次性回执号 ``receipt_id``
   以及所回应首批的 ``ref_batch_id``。
4. 原首批发送方收到回包后，用本方指数在模 ``n`` 下的逆元剥掉自己那一层：
   ``(x**(a*b))**(a**-1 mod n) == x**b``，再与对方首批中的 ``y**b`` 集合
   比较。由于 ``b`` 与群阶互素，``x**b == y**b`` 当且仅当 ``x == y``。
   回包与本方首批位置一一对齐，因此命中位置可直接恢复到本地代表值与该
   标识下的全部原行号。
5. 回包按 ``receipt_id`` 做一次性去重：重复送达同一回包不会重复核对，返回
   同一份结果（重复调用标记 ``duplicate=True``）。

明文标识、私有指数与本方行号只存在于对应 ``Party`` 实例及其本地记录中；
线上消息只有盲化值、批次号与回执号。本模块只做题面规定的参数/消息防御性
校验与协议核对，不包含任何攻击或规避逻辑；传输层是进程内、可脚本化的
``Mailbox``，不发起任何网络访问。
"""

from __future__ import annotations

import dataclasses
import math
import random
from types import MappingProxyType
from typing import Any, ClassVar, Iterable, Mapping, Sequence

__all__ = [
    "ReconcileError",
    "InvalidParameterError",
    "InvalidMessageError",
    "is_prime",
    "FirstBatch",
    "ReplyBatch",
    "Envelope",
    "DeliveryEvent",
    "MessageRecord",
    "PartyView",
    "Mailbox",
    "Hit",
    "ReconciliationResult",
    "ReconciliationRun",
    "Party",
    "drive_reconciliation",
    "reconcile",
    "message_to_dict",
    "message_from_dict",
    "format_view",
    "format_views",
    "normalize_records",
]

__version__ = "1.0.0"


# ---------------------------------------------------------------------------
# 错误类型
# ---------------------------------------------------------------------------

class ReconcileError(Exception):
    """集合核对模块的基础异常。"""


class InvalidParameterError(ReconcileError):
    """构造参数不满足题面前提（素数、互素指数、非零互异代表值等）。"""


class InvalidMessageError(ReconcileError):
    """收到的协议消息格式或关联关系不合法。"""


# ---------------------------------------------------------------------------
# 素数判定（确定性 Miller-Rabin，64 位范围内对固定底数集确定性正确）
# ---------------------------------------------------------------------------

_MR_BASES_64: tuple[int, ...] = (
    2, 325, 9375, 28178, 450775, 9780504, 1795265022
)
_SMALL_PRIMES: tuple[int, ...] = (2, 3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37)


def is_prime(n: int) -> bool:
    """判断 ``n`` 是否为素数。

    对小于 ``2**64`` 的整数使用已知确定性 Miller-Rabin 底数集；更大的整数
    仍执行同一轮强概率判定。题面样例使用的素数均在该范围内。
    """
    if isinstance(n, bool) or not isinstance(n, int):
        return False
    if n < 2:
        return False
    for q in _SMALL_PRIMES:
        if n % q == 0:
            return n == q
    d = n - 1
    s = 0
    while d % 2 == 0:
        s += 1
        d //= 2
    for a in _MR_BASES_64:
        a %= n
        if a == 0:
            continue
        x = pow(a, d, n)
        if x == 1 or x == n - 1:
            continue
        for _ in range(s - 1):
            x = (x * x) % n
            if x == n - 1:
                break
        else:
            return False
    return True


# ---------------------------------------------------------------------------
# 记录规范化
# ---------------------------------------------------------------------------

RecordInput = Mapping[int, Iterable[int]] | Iterable[tuple[int, int]]


def normalize_records(records: RecordInput, prime: int) -> dict[int, tuple[int, ...]]:
    """把 ``{代表值: [行号, ...]}`` 或 ``[(代表值, 行号), ...]`` 规范化。

    同一代表值出现多次（同一标识对应多行）会被合并；代表值必须是模 ``prime``
    的非零规范剩余（``1 <= v < prime``）。返回按首次出现顺序保存行号的映射。
    """
    if isinstance(records, Mapping):
        items: Iterable[tuple[Any, Any]] = records.items()
        grouped: dict[int, list[int]] = {}
        for rep, rows in items:
            _validate_representative(rep, prime)
            if isinstance(rows, (str, bytes)):
                raise InvalidParameterError(
                    f"代表值 {rep!r} 对应的行号必须是行号序列（或单个整数行号）"
                )
            if isinstance(rows, int):
                # 单个行号的简写：{代表值: 行号}
                row_iter: Iterable[Any] = (rows,)
            else:
                try:
                    row_iter = tuple(rows)
                except TypeError as exc:
                    raise InvalidParameterError(
                        f"代表值 {rep!r} 对应的行号必须是可迭代的行号序列"
                    ) from exc
            for row in row_iter:
                _validate_row_number(row)
                grouped.setdefault(rep, []).append(row)
    else:
        grouped = {}
        for pair in records:
            if not isinstance(pair, (tuple, list)) or len(pair) != 2:
                raise InvalidParameterError(
                    "记录既可以是 {代表值: [行号]} 映射，也可以是 "
                    "[(代表值, 行号), ...] 序列"
                )
            rep, row = pair
            _validate_representative(rep, prime)
            _validate_row_number(row)
            grouped.setdefault(rep, []).append(row)

    return {rep: tuple(rows) for rep, rows in grouped.items()}


def _validate_representative(rep: Any, prime: int) -> None:
    if isinstance(rep, bool) or not isinstance(rep, int):
        raise InvalidParameterError(f"标识代表值必须是整数，收到 {rep!r}")
    if not (1 <= rep < prime):
        raise InvalidParameterError(
            f"标识代表值 {rep} 必须是模素数 {prime} 的非零规范剩余 "
            f"(1 <= 代表值 < {prime})"
        )


def _validate_row_number(row: Any) -> None:
    if isinstance(row, bool) or not isinstance(row, int):
        raise InvalidParameterError(f"本行号必须是整数，收到 {row!r}")


def _validate_wire_items(items: Any, prime: int, *, allow_empty: bool = True) -> tuple[int, ...]:
    if not isinstance(items, (tuple, list)):
        raise InvalidMessageError("消息中的 items 必须是整数序列")
    out: list[int] = []
    for v in items:
        if isinstance(v, bool) or not isinstance(v, int):
            raise InvalidMessageError(f"盲化值必须是整数，收到 {v!r}")
        if not (1 <= v < prime):
            raise InvalidMessageError(f"盲化值 {v} 不在模 {prime} 的非零剩余范围内")
        out.append(v)
    if not allow_empty and not out:
        raise InvalidMessageError("消息批次不能为空")
    return tuple(out)


# ---------------------------------------------------------------------------
# 线上消息（只含盲化值与非敏感标识，绝不含明文标识 / 指数 / 行号）
# ---------------------------------------------------------------------------

@dataclasses.dataclass(frozen=True, slots=True)
class FirstBatch:
    """首批消息：本方代表值经私有指数取幂并打乱后的批次。

    - ``batch_id``：本方为这一批生成的一次性批次号。
    - ``items``：打乱后的盲化值 ``v**e mod p``，顺序仅本方保留位置映射。
    """

    batch_id: str
    sender: str
    prime: int
    items: tuple[int, ...]

    kind: ClassVar[str] = "first_batch"


@dataclasses.dataclass(frozen=True, slots=True)
class ReplyBatch:
    """回包消息：对收到的对方首批再取一次幂的结果。

    - ``receipt_id``：处理方为所处理批次生成的一次性回执号，接收方据此去重。
    - ``ref_batch_id``：本回包所回应的对方首批 ``batch_id``。
    - ``items``：与 ``ref_batch_id`` 对应首批 ``items`` **同序对齐**的二次
      盲化值 ``(v**e_peer)**e_self mod p``；顺序保留是为了让原发送方按
      位置恢复命中的本地代表值与行号。
    """

    receipt_id: str
    sender: str
    ref_batch_id: str
    prime: int
    items: tuple[int, ...]

    kind: ClassVar[str] = "reply_batch"


WireMessage = FirstBatch | ReplyBatch


def message_to_dict(message: WireMessage) -> dict[str, Any]:
    """把线上消息转为可 JSON 序列化的纯数据字典（用于转录与隐私检查）。"""
    if isinstance(message, FirstBatch):
        return {
            "kind": "first_batch",
            "batch_id": message.batch_id,
            "sender": message.sender,
            "prime": message.prime,
            "items": list(message.items),
        }
    if isinstance(message, ReplyBatch):
        return {
            "kind": "reply_batch",
            "receipt_id": message.receipt_id,
            "sender": message.sender,
            "ref_batch_id": message.ref_batch_id,
            "prime": message.prime,
            "items": list(message.items),
        }
    raise TypeError(f"未知消息类型: {type(message)!r}")


def message_from_dict(data: Mapping[str, Any]) -> WireMessage:
    """``message_to_dict`` 的逆操作，用于模拟序列化 / 反序列化过网。"""
    kind = data.get("kind")
    prime = data["prime"]
    items = tuple(int(v) for v in data["items"])
    if kind == "first_batch":
        return FirstBatch(
            batch_id=str(data["batch_id"]),
            sender=str(data["sender"]),
            prime=int(prime),
            items=items,
        )
    if kind == "reply_batch":
        return ReplyBatch(
            receipt_id=str(data["receipt_id"]),
            sender=str(data["sender"]),
            ref_batch_id=str(data["ref_batch_id"]),
            prime=int(prime),
            items=items,
        )
    raise InvalidMessageError(f"无法识别的消息 kind: {kind!r}")


# ---------------------------------------------------------------------------
# 传输信封、投递事件与双方可见消息视图
# ---------------------------------------------------------------------------

@dataclasses.dataclass(frozen=True, slots=True)
class Envelope:
    """进程内传输信封（真实部署中对应一次消息投递）。"""

    envelope_id: int
    sender: str
    recipient: str
    message: WireMessage


@dataclasses.dataclass(frozen=True, slots=True)
class DeliveryEvent:
    """一次实际投递尝试；同一信封重复投递会产生多条 attempt 递增的事件。"""

    seq: int
    envelope_id: int
    sender: str
    recipient: str
    kind: str
    attempt: int
    receipt_id: str | None = None
    batch_id: str | None = None


@dataclasses.dataclass(frozen=True, slots=True)
class MessageRecord:
    """某一方可见的一条消息记录（负载为纯数据字典）。"""

    envelope_id: int
    sender: str
    recipient: str
    kind: str
    payload: dict[str, Any]
    attempt: int = 0
    seq: int = 0

    @property
    def receipt_id(self) -> str | None:
        value = self.payload.get("receipt_id")
        return value if isinstance(value, str) else None

    @property
    def ref_batch_id(self) -> str | None:
        value = self.payload.get("ref_batch_id")
        return value if isinstance(value, str) else None

    @property
    def batch_id(self) -> str | None:
        value = self.payload.get("batch_id")
        return value if isinstance(value, str) else None

    def to_dict(self) -> dict[str, Any]:
        return {
            "seq": self.seq,
            "envelope_id": self.envelope_id,
            "sender": self.sender,
            "recipient": self.recipient,
            "kind": self.kind,
            "attempt": self.attempt,
            "payload": self.payload,
        }


@dataclasses.dataclass(frozen=True, slots=True)
class PartyView:
    """单个机构在本次核对中能看到的全部消息：自己发出的 + 实际收到的。

    ``received`` 按投递尝试记录，因此重复送达的回包会出现两条 ``attempt``
    不同但 ``receipt_id`` 与负载相同的记录。
    """

    party_id: str
    sent: tuple[MessageRecord, ...]
    received: tuple[MessageRecord, ...]

    @property
    def messages(self) -> tuple[MessageRecord, ...]:
        return self.sent + self.received


class Mailbox:
    """可脚本化的进程内邮箱 / 传输台账。

    不做任何真实网络 I/O。``post`` 只登记信封；``deliver`` 记录一次投递
    尝试并返回事件；对同一信封再次调用 ``deliver``（或 ``redeliver``）即
    模拟重复送达。``views()`` 单独列出每一方各能看到哪些消息。
    """

    def __init__(self) -> None:
        self._envelopes: list[Envelope] = []
        self._events: list[DeliveryEvent] = []
        self._attempts: dict[int, int] = {}

    def post(self, message: WireMessage, *, sender: str, recipient: str) -> Envelope:
        if not isinstance(sender, str) or not sender:
            raise InvalidParameterError("sender 必须是非空字符串")
        if not isinstance(recipient, str) or not recipient:
            raise InvalidParameterError("recipient 必须是非空字符串")
        if sender == recipient:
            raise InvalidParameterError("收发双方必须是不同机构")
        envelope = Envelope(
            envelope_id=len(self._envelopes) + 1,
            sender=sender,
            recipient=recipient,
            message=message,
        )
        self._envelopes.append(envelope)
        self._attempts[envelope.envelope_id] = 0
        return envelope

    def deliver(self, envelope: Envelope) -> DeliveryEvent:
        if not any(e.envelope_id == envelope.envelope_id for e in self._envelopes):
            raise InvalidMessageError(f"信封 {envelope.envelope_id} 未在本邮箱登记")
        self._attempts[envelope.envelope_id] += 1
        attempt = self._attempts[envelope.envelope_id]
        message = envelope.message
        event = DeliveryEvent(
            seq=len(self._events) + 1,
            envelope_id=envelope.envelope_id,
            sender=envelope.sender,
            recipient=envelope.recipient,
            kind=message.kind,
            attempt=attempt,
            receipt_id=getattr(message, "receipt_id", None),
            batch_id=getattr(message, "batch_id", None),
        )
        self._events.append(event)
        return event

    def redeliver(self, envelope: Envelope) -> DeliveryEvent:
        """重复投递同一信封（模拟首批回包重复送达）。"""
        return self.deliver(envelope)

    @property
    def envelopes(self) -> tuple[Envelope, ...]:
        return tuple(self._envelopes)

    @property
    def events(self) -> tuple[DeliveryEvent, ...]:
        return tuple(self._events)

    def envelope(self, envelope_id: int) -> Envelope:
        for env in self._envelopes:
            if env.envelope_id == envelope_id:
                return env
        raise InvalidMessageError(f"未知信封 id: {envelope_id}")

    def delivery_count(self, envelope_id: int) -> int:
        return self._attempts.get(envelope_id, 0)

    def view(self, party_id: str) -> PartyView:
        sent: list[MessageRecord] = []
        for env in self._envelopes:
            if env.sender == party_id:
                sent.append(
                    MessageRecord(
                        envelope_id=env.envelope_id,
                        sender=env.sender,
                        recipient=env.recipient,
                        kind=env.message.kind,
                        payload=message_to_dict(env.message),
                        attempt=0,
                        seq=0,
                    )
                )

        received: list[MessageRecord] = []
        for event in self._events:
            if event.recipient != party_id:
                continue
            env = self.envelope(event.envelope_id)
            received.append(
                MessageRecord(
                    envelope_id=event.envelope_id,
                    sender=event.sender,
                    recipient=event.recipient,
                    kind=event.kind,
                    payload=message_to_dict(env.message),
                    attempt=event.attempt,
                    seq=event.seq,
                )
            )
        return PartyView(party_id=party_id, sent=tuple(sent), received=tuple(received))

    def views(self) -> dict[str, PartyView]:
        party_ids: list[str] = []
        for env in self._envelopes:
            for pid in (env.sender, env.recipient):
                if pid not in party_ids:
                    party_ids.append(pid)
        return {pid: self.view(pid) for pid in party_ids}


def format_view(view: PartyView, *, max_items: int | None = 12) -> str:
    """把某一方的可见消息视图格式化为可读文本（用于演示与核验记录）。"""
    lines = [f"=== 机构 {view.party_id} 可见消息 ==="]
    lines.append(f"-- 本方发出 {len(view.sent)} 条 --")
    for rec in view.sent:
        lines.append(_format_record(rec, max_items=max_items))
    lines.append(f"-- 本方收到 {len(view.received)} 次投递 --")
    for rec in view.received:
        dup = "（重复投递 attempt={}）".format(rec.attempt) if rec.attempt > 1 else ""
        lines.append(_format_record(rec, max_items=max_items) + dup)
    return "\n".join(lines)


def format_views(views: Mapping[str, PartyView], *, max_items: int | None = 12) -> str:
    return "\n\n".join(format_view(v, max_items=max_items) for v in views.values())


def _format_record(rec: MessageRecord, *, max_items: int | None) -> str:
    payload = rec.payload
    items = payload.get("items", [])
    if max_items is not None and len(items) > max_items:
        shown = ", ".join(str(x) for x in items[:max_items]) + f", ...(+{len(items) - max_items})"
    else:
        shown = ", ".join(str(x) for x in items)
    head = f"[{rec.envelope_id}] {rec.sender} -> {rec.recipient} {rec.kind}"
    ids = []
    if payload.get("batch_id"):
        ids.append(f"batch_id={payload['batch_id']}")
    if payload.get("receipt_id"):
        ids.append(f"receipt_id={payload['receipt_id']}")
    if payload.get("ref_batch_id"):
        ids.append(f"ref_batch_id={payload['ref_batch_id']}")
    ids.append(f"prime={payload.get('prime')}")
    return f"  {head} ({'; '.join(ids)})\n      items[{len(items)}]=[{shown}]"


# ---------------------------------------------------------------------------
# 核对结果
# ---------------------------------------------------------------------------

@dataclasses.dataclass(frozen=True, slots=True)
class Hit:
    """单个命中标识：持有方本地的明文代表值及其下全部原行号。"""

    representative: int
    row_numbers: tuple[int, ...]


@dataclasses.dataclass(frozen=True, slots=True)
class ReconciliationResult:
    """一方对某条回包完成核对后的本地结果（只含持有方自己的明文与行号）。"""

    party_id: str
    receipt_id: str
    ref_batch_id: str
    hits: tuple[Hit, ...]
    duplicate: bool = False

    @property
    def matched_representatives(self) -> tuple[int, ...]:
        return tuple(hit.representative for hit in self.hits)

    @property
    def row_numbers(self) -> tuple[int, ...]:
        """所有命中标识对应的全部原行号，按行号升序去重后的稳定视图。"""
        rows: set[int] = set()
        for hit in self.hits:
            rows.update(hit.row_numbers)
        return tuple(sorted(rows))

    def rows_for(self, representative: int) -> tuple[int, ...]:
        for hit in self.hits:
            if hit.representative == representative:
                return hit.row_numbers
        return ()


# ---------------------------------------------------------------------------
# 参与方
# ---------------------------------------------------------------------------

@dataclasses.dataclass(slots=True)
class _SentBatch:
    batch_id: str
    position_reps: tuple[int, ...]
    items: tuple[int, ...]


@dataclasses.dataclass(slots=True)
class _ReceivedFirst:
    batch_id: str
    sender: str
    items: tuple[int, ...]
    double_items: tuple[int, ...]
    reply: ReplyBatch


class Party:
    """一个机构在本地调用的集合核对参与方。

    构造参数：

    - ``party_id``：机构标识（如 ``"A"``），仅用于消息路由与视图分列。
    - ``prime``：双方约定的素数 ``p``（题面样例给出）。
    - ``exponent``：本方私有指数，必须与群阶 ``p-1`` 互素；构造时校验。
    - ``records``：本方名单，``{标识代表值: [行号, ...]}`` 或
      ``[(标识代表值, 行号), ...]``；代表值互不相同且非零，同一代表值可
      对应多行。
    - ``rng``：可选的 ``random.Random``，用于打乱与一次性号生成；传入带
      种子的实例可使合成测试完全可复现。默认使用系统熵。
    - ``token_prefix``：一次性号前缀，便于测试辨识。

    本对象是明文标识、私有指数与本方行号的唯一持有方；这些数据不会进入
    任何 ``FirstBatch`` / ``ReplyBatch`` 消息。
    """

    def __init__(
        self,
        party_id: str,
        prime: int,
        exponent: int,
        records: RecordInput,
        *,
        rng: random.Random | None = None,
        token_prefix: str | None = None,
    ) -> None:
        if not isinstance(party_id, str) or not party_id:
            raise InvalidParameterError("party_id 必须是非空字符串")
        if isinstance(prime, bool) or not isinstance(prime, int) or not is_prime(prime):
            raise InvalidParameterError(f"prime={prime!r} 不是合法素数")
        group_order = prime - 1
        if isinstance(exponent, bool) or not isinstance(exponent, int):
            raise InvalidParameterError("私有指数必须是整数")
        if math.gcd(exponent, group_order) != 1:
            raise InvalidParameterError(
                f"私有指数 {exponent} 与群阶 {group_order} 不互素"
            )
        # 指数在模群阶意义下等价；规范化到 [1, n-1] 便于求逆与复现。
        exponent_mod = exponent % group_order
        if exponent_mod == 0:
            raise InvalidParameterError(
                f"私有指数 {exponent} 模群阶 {group_order} 为 0"
            )

        self.party_id = party_id
        self.prime = prime
        self.group_order = group_order
        self._exponent = exponent_mod
        self._records = normalize_records(records, prime)
        self._rng = rng if rng is not None else random.Random()
        self._token_prefix = token_prefix or f"{party_id}-"
        self._token_counter = 0

        self._sent_batches: dict[str, _SentBatch] = {}
        self._received_first: dict[str, _ReceivedFirst] = {}
        self._receipt_results: dict[str, ReconciliationResult] = {}

    # -- 持有方本地状态（不随消息外出） ------------------------------------

    @property
    def exponent(self) -> int:
        """本方私有指数（仅持有方本地可见）。"""
        return self._exponent

    @property
    def records(self) -> Mapping[int, tuple[int, ...]]:
        """本方 ``{代表值: 全部行号}`` 只读视图（仅持有方本地可见）。"""
        return MappingProxyType(self._records)

    @property
    def representative_count(self) -> int:
        return len(self._records)

    @property
    def row_count(self) -> int:
        return sum(len(rows) for rows in self._records.values())

    @property
    def seen_receipt_ids(self) -> tuple[str, ...]:
        """已完成核对的一次性回执号（重复回包据此去重）。"""
        return tuple(self._receipt_results.keys())

    @property
    def processed_batch_ids(self) -> tuple[str, ...]:
        """已处理过的对方首批 batch_id（首批重复投递时幂等返回同一回包）。"""
        return tuple(self._received_first.keys())

    def _new_token(self, kind: str) -> str:
        self._token_counter += 1
        suffix = self._rng.getrandbits(64)
        return f"{self._token_prefix}{kind}-{self._token_counter:04d}-{suffix:016x}"

    # -- 协议步骤 1：本方代表值取幂 + 打乱 --------------------------------

    def prepare_first_batch(self) -> FirstBatch:
        """生成本方首批：对每个**去重代表值**取幂并随机打乱。

        同一标识的多行只产生一个盲化值；打乱后的位置→代表值映射保存在
        本对象中，供回包对齐后恢复行号。
        """
        pairs: list[tuple[int, int]] = [
            (rep, pow(rep, self._exponent, self.prime))
            for rep in sorted(self._records)
        ]
        self._rng.shuffle(pairs)
        position_reps = tuple(rep for rep, _ in pairs)
        items = tuple(blinded for _, blinded in pairs)
        batch_id = self._new_token("batch")
        self._sent_batches[batch_id] = _SentBatch(
            batch_id=batch_id,
            position_reps=position_reps,
            items=items,
        )
        return FirstBatch(
            batch_id=batch_id,
            sender=self.party_id,
            prime=self.prime,
            items=items,
        )

    # -- 协议步骤 2：收到对方首批，再取一次幂并带回执号 -------------------

    def receive_first_batch(self, batch: FirstBatch) -> ReplyBatch:
        """处理对方首批：校验、逐元素再取本方幂、生成一次性回执号。

        二次幂结果保持 ``batch.items`` 的顺序（不重新打乱），以便首批发送
        方按位置对齐恢复行号。同一 ``batch_id`` 重复到达时幂等返回首次的
        回包（同一回执号）。
        """
        if not isinstance(batch, FirstBatch):
            raise InvalidMessageError("receive_first_batch 只接受 FirstBatch")
        if batch.prime != self.prime:
            raise InvalidMessageError(
                f"批次素数 {batch.prime} 与本方约定素数 {self.prime} 不一致"
            )
        if not isinstance(batch.batch_id, str) or not batch.batch_id:
            raise InvalidMessageError("首批缺少合法 batch_id")
        if not isinstance(batch.sender, str) or not batch.sender:
            raise InvalidMessageError("首批缺少合法 sender")
        if batch.sender == self.party_id:
            raise InvalidMessageError("不能处理本方发出的首批")
        items = _validate_wire_items(batch.items, self.prime)

        cached = self._received_first.get(batch.batch_id)
        if cached is not None:
            return cached.reply

        double_items = tuple(pow(v, self._exponent, self.prime) for v in items)
        receipt_id = self._new_token("receipt")
        reply = ReplyBatch(
            receipt_id=receipt_id,
            sender=self.party_id,
            ref_batch_id=batch.batch_id,
            prime=self.prime,
            items=double_items,
        )
        self._received_first[batch.batch_id] = _ReceivedFirst(
            batch_id=batch.batch_id,
            sender=batch.sender,
            items=items,
            double_items=double_items,
            reply=reply,
        )
        return reply

    # -- 协议步骤 3：收到回包，本地核对并恢复全部命中行号 ------------------

    def receive_reply(self, reply: ReplyBatch) -> ReconciliationResult:
        """处理发给本方的回包，完成交集核对并恢复本地全部命中行号。

        相同 ``receipt_id`` 的重复投递只核对一次：第二次调用返回与首次相同
        的命中结果，但 ``duplicate=True``。
        """
        if not isinstance(reply, ReplyBatch):
            raise InvalidMessageError("receive_reply 只接受 ReplyBatch")
        if reply.prime != self.prime:
            raise InvalidMessageError(
                f"回包素数 {reply.prime} 与本方约定素数 {self.prime} 不一致"
            )
        if not isinstance(reply.receipt_id, str) or not reply.receipt_id:
            raise InvalidMessageError("回包缺少合法 receipt_id")
        if not isinstance(reply.ref_batch_id, str) or not reply.ref_batch_id:
            raise InvalidMessageError("回包缺少合法 ref_batch_id")
        items = _validate_wire_items(reply.items, self.prime)

        cached = self._receipt_results.get(reply.receipt_id)
        if cached is not None:
            return dataclasses.replace(cached, duplicate=True)

        sent = self._sent_batches.get(reply.ref_batch_id)
        if sent is None:
            raise InvalidMessageError(
                f"回包引用的首批 {reply.ref_batch_id} 不是本方发出的批次"
            )
        if len(items) != len(sent.items):
            raise InvalidMessageError(
                "回包长度与所回应首批长度不一致："
                f"{len(items)} != {len(sent.items)}"
            )

        peer_first = self._peer_first_for(reply.sender)
        peer_beta_layer = set(peer_first.items)

        # 剥掉本方指数层：reply[i] = x_i**(a*b)，乘 a^{-1} 后得到 x_i**b。
        inverse_self = pow(self._exponent, -1, self.group_order)
        hit_reps: list[int] = []
        for position, rep in enumerate(sent.position_reps):
            peer_layer_value = pow(items[position], inverse_self, self.prime)
            if peer_layer_value in peer_beta_layer:
                hit_reps.append(rep)

        hits = tuple(
            Hit(representative=rep, row_numbers=self._records[rep])
            for rep in sorted(hit_reps)
        )
        result = ReconciliationResult(
            party_id=self.party_id,
            receipt_id=reply.receipt_id,
            ref_batch_id=reply.ref_batch_id,
            hits=hits,
            duplicate=False,
        )
        self._receipt_results[reply.receipt_id] = result
        return result

    def _peer_first_for(self, sender: str) -> _ReceivedFirst:
        candidates = [rf for rf in self._received_first.values() if rf.sender == sender]
        if not candidates:
            raise InvalidMessageError(
                f"尚未收到来自 {sender!r} 的首批，无法完成回包核对"
            )
        # 题面模型为每方每轮一个批次；若存在多个，取最近处理的一个。
        return candidates[-1]


# ---------------------------------------------------------------------------
# 端到端脚本驱动（合成验证 / 演示用；真实部署中由双方各自的网络层调用
# Party 的三个方法，Mailbox 仅替换为实际传输）
# ---------------------------------------------------------------------------

@dataclasses.dataclass(slots=True)
class ReconciliationRun:
    """一次完整双方可核对运行的全部本地结果与传输台账。"""

    party_a: Party
    party_b: Party
    mailbox: Mailbox
    calls_a: tuple[ReconciliationResult, ...]
    calls_b: tuple[ReconciliationResult, ...]

    @property
    def result_a(self) -> ReconciliationResult:
        return self.calls_a[-1]

    @property
    def result_b(self) -> ReconciliationResult:
        return self.calls_b[-1]

    @property
    def views(self) -> dict[str, PartyView]:
        return self.mailbox.views()

    def views_text(self, *, max_items: int | None = 12) -> str:
        return format_views(self.views, max_items=max_items)


def drive_reconciliation(
    party_a: Party,
    party_b: Party,
    *,
    mailbox: Mailbox | None = None,
    cross_first_batches: bool = False,
    cross_replies: bool = False,
    duplicate_replies: Sequence[str] = (),
) -> ReconciliationRun:
    """按题面时序驱动一次完整核对，传输由进程内 :class:`Mailbox` 模拟。

    参数：

    - ``cross_first_batches=True``：两个首批交叉传输——先投递 B→A 的首批
      （A 立即处理并产出回包），再投递 A→B 的首批。
    - ``cross_replies=True``：两个回包也交换投递顺序。
    - ``duplicate_replies``：需要重复送达的回包标签，可取
      ``"reply_to_a"``（B 发给 A、回应 A 首批的回包）、
      ``"reply_to_b"``（A 发给 B、回应 B 首批的回包）或 ``"both"``。
      每个被选中的回包在首次投递处理后再原样投递一次。

    该函数只是测试 / 演示驱动；模块的公开核心是 :class:`Party` 的三个方法
    与 :class:`Mailbox` 台账。
    """
    dup = set(duplicate_replies)
    mail = mailbox if mailbox is not None else Mailbox()

    # 步骤 1：双方各自取幂、打乱并发出首批（两批在途交叉）。
    first_a = party_a.prepare_first_batch()
    env_first_a = mail.post(
        first_a, sender=party_a.party_id, recipient=party_b.party_id
    )
    first_b = party_b.prepare_first_batch()
    env_first_b = mail.post(
        first_b, sender=party_b.party_id, recipient=party_a.party_id
    )

    # 步骤 2：投递首批；接收方立即二次取幂并带回执号回包。
    reply_to_a_env: Envelope | None = None  # B -> A
    reply_to_b_env: Envelope | None = None  # A -> B

    if cross_first_batches:
        # 两个首批交叉传输：B 的首批先到 A，A 先产出 A->B 回包。
        ordered_firsts: list[tuple[Envelope, Party, str]] = [
            (env_first_b, party_a, "b_first"),
            (env_first_a, party_b, "a_first"),
        ]
    else:
        ordered_firsts = [
            (env_first_a, party_b, "a_first"),
            (env_first_b, party_a, "b_first"),
        ]
    for env, receiver, which in ordered_firsts:
        mail.deliver(env)
        if which == "a_first":  # A 的首批由 B 处理 -> B 回给 A
            reply = receiver.receive_first_batch(env.message)
            reply_to_a_env = mail.post(
                reply, sender=party_b.party_id, recipient=party_a.party_id
            )
        else:  # B 的首批由 A 处理 -> A 回给 B
            reply = receiver.receive_first_batch(env.message)
            reply_to_b_env = mail.post(
                reply, sender=party_a.party_id, recipient=party_b.party_id
            )

    assert reply_to_a_env is not None and reply_to_b_env is not None

    calls_a: list[ReconciliationResult] = []
    calls_b: list[ReconciliationResult] = []

    def _deliver_reply(env: Envelope, party: Party, calls: list[ReconciliationResult],
                       label: str) -> None:
        mail.deliver(env)
        calls.append(party.receive_reply(env.message))
        if label in dup or "both" in dup:
            mail.redeliver(env)
            calls.append(party.receive_reply(env.message))

    reply_jobs: list[tuple[Envelope, Party, list[ReconciliationResult], str]] = [
        (reply_to_a_env, party_a, calls_a, "reply_to_a"),
        (reply_to_b_env, party_b, calls_b, "reply_to_b"),
    ]
    if cross_replies:
        reply_jobs.reverse()
    for env, party, calls, label in reply_jobs:
        _deliver_reply(env, party, calls, label)

    return ReconciliationRun(
        party_a=party_a,
        party_b=party_b,
        mailbox=mail,
        calls_a=tuple(calls_a),
        calls_b=tuple(calls_b),
    )


def reconcile(
    *,
    prime: int,
    records_a: RecordInput,
    records_b: RecordInput,
    exponent_a: int,
    exponent_b: int,
    party_a_id: str = "A",
    party_b_id: str = "B",
    rng: random.Random | int | None = None,
    cross_first_batches: bool = False,
    cross_replies: bool = False,
    duplicate_replies: Sequence[str] = (),
    mailbox: Mailbox | None = None,
) -> ReconciliationRun:
    """一键构造双方并运行完整核对（主要用于演示与快速验证）。

    生产使用时应分别在两个机构本地构造 :class:`Party`，并把其发出的
    ``FirstBatch`` / ``ReplyBatch`` 交给真实传输层。
    """
    if rng is None:
        rng_obj = random.Random()
    elif isinstance(rng, random.Random):
        rng_obj = rng
    else:
        rng_obj = random.Random(rng)

    party_a = Party(
        party_a_id, prime, exponent_a, records_a,
        rng=rng_obj, token_prefix=f"{party_a_id}-",
    )
    party_b = Party(
        party_b_id, prime, exponent_b, records_b,
        rng=rng_obj, token_prefix=f"{party_b_id}-",
    )
    return drive_reconciliation(
        party_a,
        party_b,
        mailbox=mailbox,
        cross_first_batches=cross_first_batches,
        cross_replies=cross_replies,
        duplicate_replies=duplicate_replies,
    )
