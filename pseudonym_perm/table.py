"""Deterministic small-domain demonstration table.

The built-in demo uses a tiny synthetic business range so every Feistel value
can be checked by hand or with a one-line HMAC recomputation.  The key is a
fixed, publicly labelled *synthetic* key (not a credential).
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from typing import Any

from .domain import LicenseDomain
from .feistel import ROUNDS, round_mask, round_message
from .versioning import PseudonymLibrary

DEMO_VERSION = "demo-small-v1"
DEMO_LO = 100
DEMO_HI = 109
DEMO_RESERVED: tuple[int, ...] = (100, 104, 108)
DEMO_KEY = b"synthetic-demo-hmac-key-2026-12-07"

DEMO_VERIFICATION_SNIPPET = (
    "python3 - <<'PY'\n"
    "import hmac, hashlib\n"
    "key = b'synthetic-demo-hmac-key-2026-12-07'\n"
    "msg = (0).to_bytes(4, 'big') + bytes([0])  # round 0, right half R=0\n"
    "print(hmac.new(key, msg, hashlib.sha256).hexdigest())\n"
    "PY"
)


@dataclass(frozen=True)
class TableRow:
    original: int
    rank: int
    forward_path: tuple[int, ...]
    pseudonym_rank: int
    pseudonym: int
    reverse_path: tuple[int, ...]
    decoded: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "original": self.original,
            "rank": self.rank,
            "forward_path": list(self.forward_path),
            "pseudonym_rank": self.pseudonym_rank,
            "pseudonym": self.pseudonym,
            "reverse_path": list(self.reverse_path),
            "decoded": self.decoded,
        }


def build_demo_library() -> PseudonymLibrary:
    library = PseudonymLibrary()
    library.add_version(
        DEMO_VERSION,
        lo=DEMO_LO,
        hi=DEMO_HI,
        reserved=DEMO_RESERVED,
        key=DEMO_KEY,
    )
    return library


def build_table_rows(library: PseudonymLibrary | None = None) -> list[TableRow]:
    library = library or build_demo_library()
    cfg = library.get_version(DEMO_VERSION)
    domain: LicenseDomain = cfg.domain
    rows: list[TableRow] = []
    for rank, original in enumerate(domain.usable):
        forward = library.encode_walk(DEMO_VERSION, original)
        pseudonym = domain.number_of_rank(forward.final)
        reverse = library.decode_walk(DEMO_VERSION, pseudonym)
        decoded = domain.number_of_rank(reverse.final)
        rows.append(
            TableRow(
                original=original,
                rank=rank,
                forward_path=forward.path,
                pseudonym_rank=forward.final,
                pseudonym=pseudonym,
                reverse_path=reverse.path,
                decoded=decoded,
            )
        )
    return rows


def build_mask_rows(library: PseudonymLibrary | None = None) -> list[dict[str, Any]]:
    """All round-mask values for every possible right half of the demo width."""
    library = library or build_demo_library()
    cfg = library.get_version(DEMO_VERSION)
    domain = cfg.domain
    rows: list[dict[str, Any]] = []
    for i in range(ROUNDS):
        for right in range(1 << domain.half):
            message = round_message(i, right, domain.block_len)
            digest = hmac_sha256_hex(cfg.key, message)
            mask = round_mask(cfg.key, i, right, domain)
            rows.append(
                {
                    "round": i,
                    "right": right,
                    "message_hex": message.hex(),
                    "hmac_sha256_hex": digest,
                    "mask": mask,
                }
            )
    return rows


def hmac_sha256_hex(key: bytes, message: bytes) -> str:
    import hmac
    import hashlib

    return hmac.new(key, message, hashlib.sha256).hexdigest()


def render_csv(rows: list[TableRow] | None = None) -> str:
    rows = rows or build_table_rows()
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(
        [
            "original_license",
            "rank",
            "forward_feistel_outputs",
            "pseudonym_rank",
            "pseudonym_license",
            "reverse_feistel_outputs",
            "decoded_license",
        ]
    )
    for row in rows:
        writer.writerow(
            [
                row.original,
                row.rank,
                "->".join(str(x) for x in row.forward_path),
                row.pseudonym_rank,
                row.pseudonym,
                "->".join(str(x) for x in row.reverse_path),
                row.decoded,
            ]
        )
    return buffer.getvalue()


def render_markdown(
    rows: list[TableRow] | None = None,
    mask_rows: list[dict[str, Any]] | None = None,
) -> str:
    library = build_demo_library()
    cfg = library.get_version(DEMO_VERSION)
    domain = cfg.domain
    rows = rows or build_table_rows(library)
    mask_rows = mask_rows or build_mask_rows(library)

    lines: list[str] = []
    lines.append("# 小域可复核正反向表（合成数据）")
    lines.append("")
    lines.append("## 1. 版本与域参数")
    lines.append("")
    lines.append(f"- 版本号 `{DEMO_VERSION}`（更换保留区或密钥必须换新版本号）")
    lines.append(f"- 业务连续范围：`[{DEMO_LO}, {DEMO_HI}]`，共 {DEMO_HI - DEMO_LO + 1} 个编号")
    lines.append(f"- 永久保留号（永不分配）：`{list(DEMO_RESERVED)}`")
    lines.append(
        f"- 可分配编号（按升序压缩为连续秩）：`{list(domain.usable)}`，"
        f"秩域 `0..{domain.m - 1}`，M={domain.m}"
    )
    lines.append(
        f"- Feistel 偶数位宽 W={domain.width}（最小满足 2^W >= M 的正偶数），"
        f"等半宽 h={domain.half}，右半块定长 B={domain.block_len} 字节，大端序"
    )
    lines.append(f"- 轮数：{ROUNDS}；轮掩码：HMAC-SHA256(key, u32be(轮号) || 右半块大端)")
    lines.append("- 密钥为公开的**合成演示密钥** `synthetic-demo-hmac-key-2026-12-07`，不是凭据")
    lines.append("")
    lines.append("## 2. 正反向映射表")
    lines.append("")
    lines.append(
        "`正向 Feistel 输出序列` 是正向游走中每次四轮 Feistel 的 W 位输出；"
        "最后一个值落入秩域 `[0,6]`，其对应业务编号即假名。"
        "`反向 Feistel 输出序列` 是同版本反向游走的逐次结果，末值还原为原秩。"
    )
    lines.append("")
    lines.append("| 原始许可号 | 秩 r | 正向 Feistel 输出序列 | 假名秩 p | 假名编号 | 反向 Feistel 输出序列 | 复原编号 |")
    lines.append("|---:|---:|---|---:|---:|---|---:|")
    for row in rows:
        lines.append(
            "| {orig} | {r} | {fp} | {pr} | {p} | {rp} | {dec} |".format(
                orig=row.original,
                r=row.rank,
                fp=" → ".join(str(x) for x in row.forward_path),
                pr=row.pseudonym_rank,
                p=row.pseudonym,
                rp=" → ".join(str(x) for x in row.reverse_path),
                dec=row.decoded,
            )
        )
    lines.append("")
    lines.append("所有行均满足 `复原编号 == 原始许可号`，且假名编号全部属于可分配集合、")
    lines.append("不包含保留号 `100/104/108`。")
    lines.append("")
    lines.append("## 3. 轮掩码复核表（h=2，右半块只有 0..3）")
    lines.append("")
    lines.append(
        "消息为 `u32be(轮号) || 1 字节右半块`；掩码取 HMAC-SHA256 摘要前 "
        f"{domain.block_len} 字节按大端解释后与 `0b{(1 << domain.half) - 1:0{domain.half}b}` 按位与。"
    )
    lines.append("")
    lines.append("| 轮 i | 右半 R | HMAC 消息 hex | HMAC-SHA256 hex | 掩码 M_i(R)（2 位） |")
    lines.append("|---:|---:|---|---|---:|")
    for m in mask_rows:
        lines.append(
            f"| {m['round']} | {m['right']} | `{m['message_hex']}` | "
            f"`{m['hmac_sha256_hex']}` | {m['mask']} |"
        )
    lines.append("")
    lines.append("## 4. 独立复核方法")
    lines.append("")
    lines.append("不依赖本库内部函数，直接用标准库即可复算任一掩码，例如轮 0、R=0：")
    lines.append("")
    lines.append("```bash")
    lines.append(DEMO_VERIFICATION_SNIPPET)
    lines.append("```")
    lines.append("")
    lines.append(
        "期望输出为 `{golden}`（与上表第 1 行一致）。".format(
            golden=mask_rows[0]["hmac_sha256_hex"] if mask_rows else "（先运行表格生成）"
        )
    )
    lines.append("")
    lines.append(
        "完整的逐行断言、独立参考实现交叉核对与黄金向量见 `tests/`；"
        "重新生成本表：`python3 -m pseudonym_perm table --format markdown --out examples/small_domain_table.md`。"
    )
    lines.append("")
    return "\n".join(lines)
