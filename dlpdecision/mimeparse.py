"""基于标准库 ``email`` 的薄封装：原始 MIME 报文 <-> :class:`MimeTree`。

决策模块的输入契约是“解析后的 MIME 树”（:class:`~dlpdecision.model.MimeTree`）。
本模块提供一个离线解析器，便于用本地合成的真实 MIME 报文做端到端验证；
解析只使用 Python 标准库，不联网、不安装依赖。
"""

from __future__ import annotations

import email
from email.message import Message
from typing import Union

from .model import MimePart, MimeTree, normalize_content_id


def parse_mime(raw: Union[bytes, str]) -> MimeTree:
    """把原始 MIME 报文解析为 :class:`MimeTree`。

    节点 uid 按序号路径确定性生成（``uid-0``、``uid-0-1`` ...），
    可通过 :meth:`MimeTree.path_of` 与测试中的路径辅助函数对照。
    """
    if isinstance(raw, bytes):
        msg = email.message_from_bytes(raw)
    else:
        msg = email.message_from_string(raw)
    root = _build(msg, (0,))
    return MimeTree(root)


def _build(msg: Message, loc: tuple[int, ...]) -> MimePart:
    uid = "uid-" + "-".join(str(i) for i in loc)
    headers = {str(k).lower(): str(v) for k, v in msg.items()}
    ctype = (msg.get_content_type() or "text/plain").lower()
    node = MimePart(
        uid=uid,
        media_type=ctype,
        headers=headers,
        filename=msg.get_filename(),
        content_id=normalize_content_id(msg.get("Content-ID")),
        content_location=(msg.get("Content-Location") or "").strip() or None,
    )

    if msg.is_multipart():
        payload = msg.get_payload()
        node.children = [
            _build(child, loc + (i,)) for i, child in enumerate(payload)
        ]
        return node

    if ctype == "message/rfc822" or msg.get_content_maintype() == "message":
        payload = msg.get_payload()
        embedded = payload[0] if isinstance(payload, list) and payload else payload
        if isinstance(embedded, Message):
            node.children = [_build(embedded, loc + (0,))]
            return node
        node.content = str(payload)
        return node

    if ctype.startswith("text/"):
        data = msg.get_payload(decode=True)
        if data is not None:
            charset = msg.get_content_charset() or "utf-8"
            try:
                node.content = data.decode(charset, errors="replace")
            except LookupError:
                node.content = data.decode("utf-8", errors="replace")
        else:
            node.content = msg.get_payload()
    else:
        node.content = msg.get_payload(decode=True)
        if node.content is None:
            node.content = msg.get_payload()
    return node


# ---------------------------------------------------------------------------
# 序列化：把决策后的 MimeTree 写回标准 MIME 字节（用于验证外发结构可落地）
# ---------------------------------------------------------------------------

def to_mime_bytes(tree: MimeTree) -> bytes:
    """把（决策后的）树序列化为 MIME 字节。仅覆盖本模块模型用到的结构。"""
    return _to_message(tree.root).as_bytes()


def _copy_headers(src: MimePart, dst: Message) -> None:
    skip = {"content-type", "content-transfer-encoding", "mime-version"}
    for key, value in src.headers.items():
        if key in skip:
            continue
        # 去掉 email 库自动处理后可能重复的 Content-Disposition 等也无妨，
        # 这里直接写入原始头。
        try:
            dst[key] = value
        except Exception:
            pass


def _to_message(part: MimePart) -> Message:
    if part.is_multipart:
        maintype, subtype = part.media_type.split("/", 1)
        msg: Message = email.message_from_string("")
        msg.set_type(part.media_type)
        # multipart 需要边界；用 MIMEMultipart 更稳妥
        from email.mime.multipart import MIMEMultipart

        msg = MIMEMultipart(_subtype=subtype)
        _copy_headers(part, msg)
        for child in part.children:
            msg.attach(_to_message(child))
        return msg

    if part.is_message:
        from email.mime.message import MIMEMessage

        if part.children:
            inner = _to_message(part.children[0])
        else:
            inner = email.message_from_string(str(part.content or ""))
        msg = MIMEMessage(inner)
        _copy_headers(part, msg)
        return msg

    if part.is_text_body:
        from email.mime.text import MIMEText

        subtype = part.subtype or "plain"
        text = part.content
        if isinstance(text, bytes):
            text = text.decode("utf-8", errors="replace")
        msg = MIMEText(str(text if text is not None else ""), _subtype=subtype, _charset="utf-8")
        _copy_headers(part, msg)
        return msg

    from email.mime.base import MIMEBase
    from email import encoders

    maintype = part.maintype or "application"
    subtype = part.subtype or "octet-stream"
    msg = MIMEBase(maintype, subtype)
    data = part.content
    if isinstance(data, str):
        data = data.encode("utf-8")
    if not isinstance(data, (bytes, bytearray)):
        data = str(data).encode("utf-8")
    msg.set_payload(bytes(data))
    encoders.encode_base64(msg)
    _copy_headers(part, msg)
    return msg
