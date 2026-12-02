"""续读凭据（continuation token）。

凭据把**上一页最后一个复合键、上一版版本根、查询范围、页序号**绑定在一起，
并附 HMAC-SHA256 鉴别码。出证方与复核方共享同一把 MAC 密钥：

* 审计员可以独立检测凭据被篡改；
* 翻到下一页时，复核方据此确认“本页从紧随上一页末键的第一条开始”；
* 库在翻页间发布新根不会破坏校验：凭据绑定的是**上一页**的根，
  本页凭自身版本根单独复核。
"""

from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass

from .encoding import TAG_TOKEN, ByteReader, frame, u64
from .errors import TokenError
from .keys import CompositeKey, KeyRange


@dataclass(frozen=True)
class ContinuationToken:
    prev_version: int
    prev_root: bytes
    query: KeyRange
    last_key: CompositeKey
    page_index: int  # 该凭据由第几页签发（首页为 0，凭据在第 0 页末签发）

    def _body(self) -> bytes:
        # 手动组装，每个变长字段独立成帧；复合键与查询范围自身已自描述，
        # 不再外加帧，避免双重长度前缀。
        return (
            frame(TAG_TOKEN)
            + u64(self.prev_version)
            + frame(bytes(self.prev_root))
            + self.query.encode()
            + self.last_key.encode()
            + u64(self.page_index)
        )

    def mac(self, mac_key: bytes) -> bytes:
        return hmac.new(mac_key, self._body(), hashlib.sha256).digest()

    def to_wire(self, mac_key: bytes) -> bytes:
        # 线格式：主体帧 + MAC 帧。
        return frame(self._body() + frame(self.mac(mac_key)))

    @classmethod
    def from_wire(cls, source, mac_key: bytes) -> "ContinuationToken":
        """从字节串或已有的 :class:`ByteReader` 解析并校验凭据。"""
        try:
            if isinstance(source, ByteReader):
                outer = source
                owns_reader = False
            else:
                outer = ByteReader(source)
                owns_reader = True
            body_with_mac = outer.read_frame()
            if owns_reader and not outer.at_end():
                raise TokenError("续读凭据存在多余尾部字节")
            reader = ByteReader(body_with_mac)
            tag = reader.read_frame()
            if tag != TAG_TOKEN:
                raise TokenError("续读凭据域标签错误")
            prev_version = reader.read_u64()
            prev_root = reader.read_frame()
            query = KeyRange.decode(reader)
            last_key = CompositeKey.decode(reader)
            page_index = reader.read_u64()
            provided_mac = reader.read_frame()
            if not reader.at_end():
                raise TokenError("续读凭据主体存在多余字节")
        except TokenError:
            raise
        except (ValueError, IndexError, UnicodeDecodeError) as exc:
            raise TokenError(f"续读凭据无法解析: {exc}") from exc
        token = cls(prev_version, prev_root, query, last_key, page_index)
        expected = token.mac(mac_key)
        if not hmac.compare_digest(expected, provided_mac):
            raise TokenError("续读凭据 MAC 校验失败：绑定关系被篡改")
        return token
