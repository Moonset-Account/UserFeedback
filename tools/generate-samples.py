#!/usr/bin/env python3
"""
tools/generate-samples.py
=========================

只使用 Python 标准库，确定性地生成“随题合成样例”（不读取任何外部文件、不联网）。

样例严格对应题面陈述的结构不变量：
  * 8×8、位深 8、索引色（color type 3）PNG；
  * PLTE 3 个索引 + tRNS 三档 alpha：0（全透明）/ 128（半透明）/ 255（不透明）；
  * IDAT 压缩流切成两段（两个 IDAT 块）；
  * 归档过程按写入顺序产生恰好 24 条 Credit 修订（22 条 tEXt 普通文字署名，
    其中第 12 与第 24 条为 iTXt 压缩国际文字署名；最后一条 C24 是含中文的
    压缩 iTXt，即“最后生效的 Credit”）；
  * 另有 3 条关键字为 Review 的内部批注（tEXt，不公开），穿插在修订之间；
  * 主样本 proof-24rev-927.png 精确为 927 字节。

927 的精确命中方式：所有块按固定文案构造后，第 23 条历史 tEXt 的文本尾部
追加 P 个 ASCII 空格（tEXt 不压缩，每字节使文件恰好 +1），P = 927 - 固定长度。
该历史块在公开稿中会被整体删除，因此填充字节不会进入公开文件，也不影响任何
图像解码。清单 manifest.json 记录全部核验所需的期望数据。
"""

from __future__ import annotations

import hashlib
import json
import struct
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SAMPLES_DIR = ROOT / "samples"

PNG_SIGNATURE = bytes([0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A])

HERO_TARGET_BYTES = 927
CREDIT_REVISION_COUNT = 24
REVIEW_COUNT = 3

# 三个调色板索引：RGB 高区分度，alpha 由 tRNS 给出三档。
PALETTE_RGB = [
    (220, 30, 60),    # index 0：全透明（alpha=0）
    (20, 160, 90),    # index 1：半透明（alpha=128）
    (30, 80, 220),    # index 2：不透明（alpha=255）
]
TRNS_ALPHA = bytes([0, 128, 255])

# 8×8 确定性对称校样纹样，每行 8 个索引字符。
GRID = [
    "00112200",
    "01112210",
    "11222211",
    "12222221",
    "12222221",
    "11222211",
    "01112210",
    "00112200",
]

# 最后生效的 Credit：含中文的压缩 iTXt（公开稿唯一保留的文字块）。
# 文案保持紧凑，为 927 字节总预算与长度求解留出余量。
FINAL_CHINESE_CREDIT = "Credit：最终署名｜视觉组 林安（第24次生效）"
# 第 12 次修订：较早的中文压缩 iTXt（历史署名，必须被删除）。
FIRST_CHINESE_CREDIT = "校样署名r12·林安"

# 三条 Review 内部批注的紧凑且唯一的文本（供泄漏扫描；中文说明放在 manifest.note）。
REVIEW_TEXTS = [
    "RV-note-1",
    "RV-note-2",
    "RV-note-3",
]

# 第 23 条历史普通署名的固定长标记；其后的空格填充由 927 求解器追加。
# 该块是历史块，公开稿会整体删除，因此填充不进入公开文件。
REV23_PREFIX = "r23-history-pad-marker"


def png_chunk(chunk_type: bytes, data: bytes) -> bytes:
    """序列化完整 PNG 块：长度(4) + 类型(4) + 数据 + CRC32(4)。"""
    return (
        struct.pack(">I", len(data))
        + chunk_type
        + data
        + struct.pack(">I", zlib.crc32(chunk_type + data) & 0xFFFFFFFF)
    )


def build_image_pre_iend_chunks() -> list[bytes]:
    """IEND 之前的全部图像块：IHDR / PLTE / tRNS / IDAT×2（两段）。"""
    assert len(GRID) == 8 and all(len(row) == 8 for row in GRID)

    ihdr_data = struct.pack(">IIBBBBB", 8, 8, 8, 3, 0, 0, 0)  # 8×8 / 8bit / indexed

    plte_data = b"".join(bytes(rgb) for rgb in PALETTE_RGB)
    assert len(plte_data) == 9

    raw_scanlines = b"".join(b"\x00" + bytes(int(ch) for ch in row) for row in GRID)
    assert len(raw_scanlines) == 72  # 8 行 × (1 filter + 8 index)

    compressed = zlib.compress(raw_scanlines, level=9)
    split_at = max(1, len(compressed) // 2)  # 图像数据分成两段
    return [
        png_chunk(b"IHDR", ihdr_data),
        png_chunk(b"PLTE", plte_data),
        png_chunk(b"tRNS", TRNS_ALPHA),
        png_chunk(b"IDAT", compressed[:split_at]),
        png_chunk(b"IDAT", compressed[split_at:]),
    ]


IEND_CHUNK = png_chunk(b"IEND", b"")
IMAGE_PRE_IEND_COUNT = 5  # IHDR, PLTE, tRNS, IDAT, IDAT


def build_base_png() -> bytes:
    """不含任何文字块的同一原图（IEND 在末尾）。"""
    return PNG_SIGNATURE + b"".join(build_image_pre_iend_chunks()) + IEND_CHUNK


def assemble_with_texts(text_blocks: list[bytes]) -> bytes:
    """标准 PNG 顺序：签名 + 图像块 + 文字块（按写入顺序）+ IEND。"""
    return (
        PNG_SIGNATURE
        + b"".join(build_image_pre_iend_chunks())
        + b"".join(text_blocks)
        + IEND_CHUNK
    )


def text_chunk(keyword: str, text: str) -> bytes:
    keyword_b = keyword.encode("latin-1")
    text_b = text.encode("latin-1")
    assert b"\x00" not in keyword_b and b"\x00" not in text_b
    return png_chunk(b"tEXt", keyword_b + b"\x00" + text_b)


def itxt_chunk(
    keyword: str,
    text: str,
    *,
    language: str = "",
    translated_keyword: str = "",
    compressed: bool = True,
) -> bytes:
    """iTXt 块（默认压缩 UTF-8 文本；语言标签/译文关键字留空以保持紧凑）。"""
    keyword_b = keyword.encode("latin-1")
    text_b = text.encode("utf-8")
    payload = zlib.compress(text_b, level=9) if compressed else text_b
    flag = 1 if compressed else 0
    data = (
        keyword_b
        + b"\x00"
        + bytes([flag, 0])  # compression flag / method(0=zlib)
        + language.encode("utf-8")
        + b"\x00"
        + translated_keyword.encode("utf-8")
        + b"\x00"
        + payload
    )
    return png_chunk(b"iTXt", data)


def expected_rgba() -> list[list[int]]:
    """索引 → PLTE RGB + tRNS alpha 的参考 RGBA（64 像素）。"""
    rgba: list[list[int]] = []
    for row in GRID:
        for ch in row:
            idx = int(ch)
            r, g, b = PALETTE_RGB[idx]
            rgba.append([r, g, b, TRNS_ALPHA[idx]])
    return rgba


def build_hero_events(rev23_pad: int) -> list[tuple[str, bytes, dict]]:
    """按写入顺序构造时间线事件：(role, chunk_bytes, meta)。"""
    events: list[tuple[str, bytes, dict]] = []

    def credit_plain(n: int, value: str, note: str) -> None:
        events.append((
            "credit",
            text_chunk("Credit", value),
            {"revision": n, "kind": "tEXt", "keyword": "Credit", "text": value, "note": note},
        ))

    def credit_itxt(n: int, value: str, note: str, **kw) -> None:
        events.append((
            "credit",
            itxt_chunk("Credit", value, **kw),
            {"revision": n, "kind": "iTXt", "keyword": "Credit", "text": value, "note": note,
             "compressed": kw.get("compressed", True)},
        ))

    def review(n: int, value: str, note: str) -> None:
        events.append((
            "review",
            text_chunk("Review", value),
            {"review": n, "kind": "tEXt", "keyword": "Review", "text": value, "note": note},
        ))

    # PNG 内的署名值使用紧凑修订码（927 字节预算约束）；
    # 每条修订的中文说明记录在 manifest.timeline[].note，供页面时间线展示。
    # —— 第 1–3 次：普通文字署名 ——
    credit_plain(1, "r01", "首次普通文字署名（初始稿）")
    credit_plain(2, "r02", "第 2 次普通署名")
    credit_plain(3, "r03", "第 3 次普通署名")
    review(1, REVIEW_TEXTS[0], "内部 Review 批注 1：裁切与出血检查（不公开）")
    # —— 第 4–11 次：连续普通署名修订 ——
    credit_plain(4, "r04", "第 4 次：字体子集更新")
    credit_plain(5, "r05", "第 5 次：色彩配置检查")
    credit_plain(6, "r06", "第 6 次：8×8 索引校样导出")
    credit_plain(7, "r07", "第 7 次：三档 alpha 核验")
    credit_plain(8, "r08", "第 8 次：修复后重新导出")
    credit_plain(9, "r09", "第 9 次：归档元数据追加")
    credit_plain(10, "r10", "第 10 次：等待批注")
    credit_plain(11, "r11", "第 11 次：国际署名之前")
    # —— 第 12 次：较早的压缩中文 iTXt（历史，将被取代） ——
    credit_itxt(12, FIRST_CHINESE_CREDIT, "第 12 次：首条压缩国际文字署名（中文）")
    review(2, REVIEW_TEXTS[1], "内部 Review 批注 2：中文署名措辞待最终确认（不公开）")
    # —— 第 13–22 次：普通署名继续修订 ——
    credit_plain(13, "r13", "第 13 次：国际署名草稿")
    credit_plain(14, "r14", "第 14 次：UTF-8 措辞核验")
    credit_plain(15, "r15", "第 15 次：启用 iTXt 压缩")
    credit_plain(16, "r16", "第 16 次：块顺序检查")
    credit_plain(17, "r17", "第 17 次：关注下载体积")
    credit_plain(18, "r18", "第 18 次：历史保留在归档")
    review(3, REVIEW_TEXTS[2], "内部 Review 批注 3：批注不得进入公开 PNG（不公开）")
    credit_plain(19, "r19", "第 19 次：最终措辞待定")
    credit_plain(20, "r20", "第 20 次：负责人签批")
    credit_plain(21, "r21", "第 21 次：准备公开渠道")
    credit_plain(22, "r22", "第 22 次：稍后清除旧署名")
    # —— 第 23 次：最后一条普通署名（长标记 + 长度求解空格填充，历史块，会被删除） ——
    credit_plain(
        23,
        REV23_PREFIX + (" " * rev23_pad),
        f"第 23 次：最后一条普通署名（合成样例长度校准填充 {rev23_pad} 字节，随历史块删除）",
    )
    # —— 第 24 次：最后生效的 Credit，压缩中文 iTXt（公开稿唯一保留） ——
    credit_itxt(24, FINAL_CHINESE_CREDIT, "第 24 次：最终生效 Credit（含中文，压缩 iTXt）")

    assert sum(1 for role, _, _ in events if role == "credit") == CREDIT_REVISION_COUNT
    assert sum(1 for role, _, _ in events if role == "review") == REVIEW_COUNT
    return events


def build_hero_png() -> tuple[bytes, int]:
    """构造精确 927 字节主样本，返回 (png_bytes, pad_bytes)。"""
    def size_with_pad(pad: int) -> int:
        events = build_hero_events(rev23_pad=pad)
        return len(assemble_with_texts([block for _, block, _ in events]))

    size_without_pad = size_with_pad(0)
    pad = HERO_TARGET_BYTES - size_without_pad
    if pad < 0:
        raise RuntimeError(
            f"固定文案构造长度 {size_without_pad} 已超过目标 {HERO_TARGET_BYTES}（超出 {-pad} 字节）；"
            "请缩短时间线文案。"
        )

    hero = assemble_with_texts(
        [block for _, block, _ in build_hero_events(rev23_pad=pad)]
    )
    if len(hero) != HERO_TARGET_BYTES:
        raise RuntimeError(f"主样本长度求解失败：{len(hero)} != {HERO_TARGET_BYTES}")
    return hero, pad


def write_fixture(name: str, data: bytes) -> dict:
    path = SAMPLES_DIR / name
    path.write_bytes(data)
    return {
        "file": f"samples/{name}",
        "bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    }


def chunk_index(png_bytes: bytes) -> list[dict]:
    """轻量块遍历（与 src/png-credit.js 互为独立对照）。"""
    out: list[dict] = []
    off = 8
    idx = 0
    while off + 8 <= len(png_bytes):
        length = struct.unpack(">I", png_bytes[off:off + 4])[0]
        ctype = png_bytes[off + 4:off + 8].decode("latin-1")
        end = off + 12 + length
        if end > len(png_bytes):
            raise RuntimeError(f"块 #{idx} {ctype} 截断")
        out.append({
            "index": idx, "type": ctype, "dataLength": length,
            "serializedLength": end - off, "start": off, "end": end,
        })
        off = end
        idx += 1
        if ctype == "IEND":
            break
    return out


def main() -> None:
    SAMPLES_DIR.mkdir(parents=True, exist_ok=True)

    base_png = build_base_png()
    base_meta = write_fixture("sample-no-text.png", base_png)
    base_chunks = chunk_index(base_png)
    assert [c["type"] for c in base_chunks] == ["IHDR", "PLTE", "tRNS", "IDAT", "IDAT", "IEND"]

    hero_png, pad = build_hero_png()
    hero_meta = write_fixture("proof-24rev-927.png", hero_png)
    hero_chunks = chunk_index(hero_png)
    assert hero_chunks[-1]["type"] == "IEND"  # IEND 必须在所有文字块之后

    # 单条普通 Credit：唯一文字块即最后 Credit，最小化后应与输入逐字节相同。
    single_credit = assemble_with_texts([
        text_chunk("Credit", "r-only-single-credit"),
    ])
    single_meta = write_fixture("sample-single-credit.png", single_credit)

    # Credit 之后再写 Review：最后生效 Credit 不是文件中最后一个文字块。
    review_after = assemble_with_texts([
        text_chunk("Credit", "r-final-before-review"),
        text_chunk("Review", "RV-after-credit"),
    ])
    review_after_meta = write_fixture("sample-review-after-credit.png", review_after)
    ra_chunks = chunk_index(review_after)
    # 顺序：5 个图像块 + Credit(index 5) + Review(index 6) + IEND(index 7)
    assert [c["type"] for c in ra_chunks] == ["IHDR", "PLTE", "tRNS", "IDAT", "IDAT", "tEXt", "tEXt", "IEND"]
    ra_credit_len = ra_chunks[IMAGE_PRE_IEND_COUNT]["serializedLength"]

    # 未压缩 iTXt 中文署名（边界：compressionFlag=0）。
    itxt_plain = assemble_with_texts([
        itxt_chunk("Credit", "Credit：未压缩国际文字署名｜边界样例（中文 UTF-8）", compressed=False),
    ])
    itxt_plain_meta = write_fixture("sample-itxt-uncompressed.png", itxt_plain)

    # 小写关键字 credit（分类归一化边界）。
    lower_kw = assemble_with_texts([
        text_chunk("credit", "r-lowercase-keyword"),
    ])
    lower_meta = write_fixture("sample-lowercase-credit.png", lower_kw)

    # 主样本中最后一条 Credit 块 = 最后一个 iTXt（C24）。
    itxt_chunks = [c for c in hero_chunks if c["type"] == "iTXt"]
    last_credit_chunk = itxt_chunks[-1]
    expected_hero_public = len(base_png) + last_credit_chunk["serializedLength"]

    # 字节级泄漏扫描使用足够长、唯一的字符串（短修订码在解码层/结构层核验）。
    forbidden_in_hero_public = [
        REVIEW_TEXTS[0], REVIEW_TEXTS[1], REVIEW_TEXTS[2],
        REV23_PREFIX, FIRST_CHINESE_CREDIT,
    ]

    timeline_meta = [
        {"order": i + 1, "role": role, **meta}
        for i, (role, _block, meta) in enumerate(build_hero_events(pad))
    ]

    manifest = {
        "schemaVersion": 1,
        "description": "随题合成 PNG 样例清单；全部由 tools/generate-samples.py 确定性生成。",
        "generator": "tools/generate-samples.py",
        "heroTargetBytes": HERO_TARGET_BYTES,
        "heroSizePadBytes": pad,
        "image": {
            "width": 8,
            "height": 8,
            "bitDepth": 8,
            "colorType": 3,
            "colorTypeLabel": "indexed",
            "interlace": 0,
            "idatSegments": 2,
            "paletteRgb": [list(rgb) for rgb in PALETTE_RGB],
            "trnsAlpha": list(TRNS_ALPHA),
            "alphaTiersPresent": [0, 128, 255],
            "grid": GRID,
            "expectedRgba": expected_rgba(),
        },
        "contract": {
            "rule": "publicLength === baseWithoutTextLength + lastCreditSerializedLength",
            "baseFile": "samples/sample-no-text.png",
            "baseLength": len(base_png),
            "lastCreditChunk": last_credit_chunk,
            "lastCreditText": FINAL_CHINESE_CREDIT,
            "expectedHeroPublicLength": expected_hero_public,
        },
        "samples": [
            {
                **hero_meta,
                "role": "hero-24-revisions-with-reviews",
                "creditRevisions": CREDIT_REVISION_COUNT,
                "reviewChunks": REVIEW_COUNT,
                "idatSegments": 2,
                "expectedPublicLength": expected_hero_public,
                "lastCreditText": FINAL_CHINESE_CREDIT,
                "mustContainInPublic": [FINAL_CHINESE_CREDIT],
                "forbiddenInPublic": forbidden_in_hero_public,
            },
            {
                **base_meta,
                "role": "base-image-without-text-chunks",
                "creditRevisions": 0,
                "reviewChunks": 0,
                "expectedPublicLength": len(base_png),
            },
            {
                **single_meta,
                "role": "single-plain-credit",
                "creditRevisions": 1,
                "reviewChunks": 0,
                "expectedPublicLength": len(single_credit),
                "expectByteIdenticalAfterMinimize": True,
                "lastCreditText": "r-only-single-credit",
            },
            {
                **review_after_meta,
                "role": "credit-followed-by-review",
                "creditRevisions": 1,
                "reviewChunks": 1,
                "expectedPublicLength": len(base_png) + ra_credit_len,
                "lastCreditText": "r-final-before-review",
                "forbiddenInPublic": ["RV-after-credit"],
            },
            {
                **itxt_plain_meta,
                "role": "single-uncompressed-itxt-chinese",
                "creditRevisions": 1,
                "reviewChunks": 0,
                "expectedPublicLength": len(itxt_plain),
                "expectByteIdenticalAfterMinimize": True,
                "lastCreditText": "Credit：未压缩国际文字署名｜边界样例（中文 UTF-8）",
            },
            {
                **lower_meta,
                "role": "lowercase-credit-keyword",
                "creditRevisions": 1,
                "reviewChunks": 0,
                "expectedPublicLength": len(lower_kw),
                "expectByteIdenticalAfterMinimize": True,
            },
        ],
        "heroChunks": hero_chunks,
        "baseChunks": base_chunks,
        "timeline": timeline_meta,
    }

    manifest_path = SAMPLES_DIR / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(f"HERO_BYTES={len(hero_png)} TARGET={HERO_TARGET_BYTES} PAD={pad}")
    print(f"BASE_BYTES={len(base_png)} LAST_CREDIT_CHUNK={last_credit_chunk['serializedLength']} "
          f"EXPECTED_PUBLIC={expected_hero_public}")
    for m in manifest["samples"]:
        print(f"FIXTURE {m['role']:<40} {m['bytes']:>4} bytes  {m['file']}")
    print(f"MANIFEST={manifest_path}")


if __name__ == "__main__":
    main()
