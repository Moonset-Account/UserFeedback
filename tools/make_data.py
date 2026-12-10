#!/usr/bin/env python3
"""Generate *synthetic* manuscript fixtures for the binding-station demo.

Outputs only deterministic local files:
  plain text, RFC 1952 gzip (custom headers included on purpose),
  and the local "ZBE v1" container defined in README.md.

Standard library only. Run with:  python3 -I tools/make_data.py
"""
import gzip
import hashlib
import json
import os
import struct
import zlib

ROOT = os.path.join(os.path.dirname(__file__), "..", "web", "data")
PLAIN = os.path.join(ROOT, "plain")
GZIP = os.path.join(ROOT, "gzip")
ZBE = os.path.join(ROOT, "zbe")

# ---- ZBE v1 -------------------------------------------------------------
# Container: "ZBE1" | u16 version | u16 frame_count | u32 decoded_len
# Frames:    u32 frame_len | rot13-ish byte transform payload
# Footer:    u32 xor_checksum | "ZEND"
ROT = 13


def rot(data: bytes, k: int) -> bytes:
    return bytes((b + k) & 0xFF for b in data)


def zbe_encode(text: str, frame_size: int = 256) -> bytes:
    raw = text.encode("utf-8")
    out = bytearray(b"ZBE1")
    n = max(1, (len(raw) + frame_size - 1) // frame_size) if raw else 1
    out += struct.pack("<HHI", 1, n, len(raw))
    check = 0
    for b in raw:
        check ^= b
    for i in range(n):
        chunk = raw[i * frame_size:(i + 1) * frame_size]
        frame = rot(chunk, ROT)
        out += struct.pack("<I", len(frame))
        out += frame
    out += struct.pack("<I", check)
    out += b"ZEND"
    return bytes(out)


def write(path, data, binary=True):
    mode = "wb" if binary else "w"
    with open(path, mode) as f:
        f.write(data)


# ---- fixtures ------------------------------------------------------------
MANUSCRIPTS = [
    ("m1", "春晓稿",
     "春眠不觉晓，处处闻啼鸟。夜来风雨声，花落知多少。" * 4),
    ("m2", "Emoji 稿",
     "装订台测试 📜✂️📦 首尾可见 😀 — 中间内容很长 — 结尾标记 🏁。"),
    ("m3", "空稿", ""),
    ("m4", "单字符稿", "终"),
    ("m5", "大稿", ("段落一二三四五六七八九十。" * 400)),
]


def gzip_with_header(text: str, extra: bytes, name: str, comment: str) -> bytes:
    """Build a gzip member with FEXTRA/FNAME/FCOMMENT flags (RFC 1952)."""
    raw = text.encode("utf-8")
    comp = zlib.compressobj(6, zlib.DEFLATED, -15)
    body = comp.compress(raw) + comp.flush()
    crc = zlib.crc32(raw) & 0xFFFFFFFF
    header = bytearray()
    header += b"\x1f\x8b"          # magic
    header += b"\x08"              # CM = deflate
    flg = 0x04 | 0x08 | 0x10       # FEXTRA | FNAME | FCOMMENT
    header += bytes([flg])
    header += struct.pack("<I", 1700000000)  # MTIME (fixed)
    header += b"\x00"              # XFL
    header += b"\xff"              # OS = unknown
    header += struct.pack("<H", len(extra)) + extra
    header += name.encode("utf-8") + b"\x00"
    header += comment.encode("utf-8") + b"\x00"
    return bytes(header) + body + struct.pack("<II", crc, len(raw))


def main():
    for d in (PLAIN, GZIP, ZBE):
        os.makedirs(d, exist_ok=True)
    catalog = []
    for mid, title, text in MANUSCRIPTS:
        raw = text.encode("utf-8")
        write(os.path.join(PLAIN, mid + ".txt"), text, binary=False)

        if mid == "m2":
            gz = gzip_with_header(text, b"XYdemo-extra", mid, "synthetic comment")
        else:
            gz = gzip.compress(raw, compresslevel=6, mtime=1700000000)
        write(os.path.join(GZIP, mid + ".gz"), gz)

        frame_size = 64 if mid == "m5" else 256
        write(os.path.join(ZBE, mid + ".zbe"), zbe_encode(text, frame_size))

        catalog.append({
            "id": mid,
            "title": title,
            "plain": "/data/plain/%s.txt" % mid,
            "gzip": "/data/gzip/%s.gz" % mid,
            "zbe": "/data/zbe/%s.zbe" % mid,
            "decodedBytes": len(raw),
            "sha256": hashlib.sha256(raw).hexdigest()[:16],
            "head": text[:2],
            "tail": text[-2:] if text else "",
        })

    # Corrupt fixtures for boundary tests.
    good = gzip.compress("损坏测试正文".encode(), mtime=1700000000)
    bad_gz = bytearray(good)
    bad_gz[len(bad_gz) // 2] ^= 0xA5
    write(os.path.join(GZIP, "corrupt.gz"), bytes(bad_gz))

    good_zbe = zbe_encode("封装损坏测试正文内容", frame_size=8)
    bad_zbe = bytearray(good_zbe)
    # flip a byte inside the first data frame (after 10-byte main header +
    # 4-byte frame length prefix)
    bad_zbe[14] ^= 0x5A
    write(os.path.join(ZBE, "corrupt.zbe"), bytes(bad_zbe))

    with open(os.path.join(ROOT, "catalog.json"), "w", encoding="utf-8") as f:
        json.dump({"version": 1, "manuscripts": catalog}, f,
                  ensure_ascii=False, indent=2)
    print("fixtures written:", len(catalog), "manuscripts + 2 corrupt files")


if __name__ == "__main__":
    main()
