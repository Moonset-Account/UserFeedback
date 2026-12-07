"""本地合成数据与测试密钥的样本生成器。

仅用于离线单元测试：密钥由固定种子经 SHA-256 派生，明文块由种子化
的 :class:`random.Random` 生成，保证样本可复现，不接触任何真实材料。
"""

from __future__ import annotations

import hashlib
import random
from dataclasses import dataclass
from typing import List, Sequence, Tuple

from .crypto import (
    FRAME_TYPE_DATA,
    FRAME_TYPE_XOR,
    compute_block_hmac,
    compute_frame_tag,
    xor_blocks,
)
from .models import Frame, Manifest

# 固定的本地测试密钥种子（非真实密钥，仅用于离线测试）。
DEFAULT_KEY_SEED = b"securecast-local-test-key-seed-v1"
DEFAULT_DATA_SEED = 20261208


def derive_test_keys(seed: bytes = DEFAULT_KEY_SEED) -> Tuple[bytes, bytes]:
    """从固定种子派生帧密钥与块密钥。"""

    frame_key = hashlib.sha256(b"frame-key" + seed).digest()
    block_key = hashlib.sha256(b"block-key" + seed).digest()
    return frame_key, block_key


def make_data_frame(
    frame_key: bytes, seq: int, index: int, block: bytes, line: int = 0
) -> Frame:
    """构造带正确标签的 DATA 帧。"""

    tag = compute_frame_tag(frame_key, FRAME_TYPE_DATA, seq, (index,), block)
    return Frame(FRAME_TYPE_DATA, seq, (index,), block, tag, line)


def make_xor_frame(
    frame_key: bytes,
    seq: int,
    indices: Sequence[int],
    blocks: Sequence[bytes],
    line: int = 1,
) -> Frame:
    """构造带正确标签的 XOR 帧（payload = 各块按 indices 顺序异或）。"""

    payload = xor_blocks(blocks)
    tag = compute_frame_tag(
        frame_key, FRAME_TYPE_XOR, seq, tuple(indices), payload
    )
    return Frame(FRAME_TYPE_XOR, seq, tuple(indices), payload, tag, line)


@dataclass(frozen=True)
class Session:
    """一次合成通告会话的全部材料。"""

    manifest: Manifest
    frame_key: bytes
    block_key: bytes
    blocks: Tuple[bytes, ...]
    frames: Tuple[Frame, ...]
    # DATA 帧与 XOR 帧的序号分段，方便测试挑选。
    data_seqs: Tuple[int, ...]
    xor_seqs: Tuple[int, ...]


def build_sample_session(
    block_count: int = 6,
    block_size: int = 16,
    xor_groups: Sequence[Sequence[int]] = ((0, 1, 2), (2, 3), (4, 5)),
    *,
    data_seed: int = DEFAULT_DATA_SEED,
    key_seed: bytes = DEFAULT_KEY_SEED,
) -> Session:
    """生成一个可复现的合成会话。

    默认布局：6 个块，序号 0..5 为 DATA 帧，序号 6..8 为三个 XOR 帧。
    """

    if block_count <= 0 or block_size <= 0:
        raise ValueError("block_count 与 block_size 必须为正")
    flattened = [i for group in xor_groups for i in group]
    if any(i < 0 or i >= block_count for i in flattened):
        raise ValueError("xor_groups 引用了越界块序号")

    frame_key, block_key = derive_test_keys(key_seed)
    rng = random.Random(data_seed)
    blocks = tuple(
        bytes(rng.randrange(256) for _ in range(block_size))
        for _ in range(block_count)
    )
    hmacs = tuple(compute_block_hmac(block_key, b) for b in blocks)
    manifest = Manifest(block_count, block_size, hmacs)

    frames: List[Frame] = []
    data_seqs = tuple(range(block_count))
    for index, seq in enumerate(data_seqs):
        frames.append(make_data_frame(frame_key, seq, index, blocks[index], line=0))

    xor_seqs = tuple(
        range(block_count, block_count + len(xor_groups))
    )
    for seq, group in zip(xor_seqs, xor_groups):
        frames.append(
            make_xor_frame(
                frame_key, seq, group, [blocks[i] for i in group], line=1
            )
        )

    return Session(
        manifest=manifest,
        frame_key=frame_key,
        block_key=block_key,
        blocks=blocks,
        frames=tuple(frames),
        data_seqs=data_seqs,
        xor_seqs=xor_seqs,
    )


# ----------------------------------------------------------------------
# 故障注入辅助：用于构造负向测试，本身不产生任何攻击载荷，
# 只是在本地合成帧上制造可被防御性核验拒绝的变异。
# ----------------------------------------------------------------------
def flip_frame_tag(frame: Frame) -> Frame:
    """翻转标签首字节，制造必然失败的帧认证。"""

    broken = bytearray(frame.tag)
    broken[0] ^= 0x01
    return Frame(
        frame.frame_type,
        frame.seq,
        frame.indices,
        frame.payload,
        bytes(broken),
        frame.line,
    )


def mutate_frame_payload(frame: Frame) -> Frame:
    """翻转载荷首字节但保留原标签，制造标签不匹配帧。"""

    broken = bytearray(frame.payload)
    broken[0] ^= 0xFF
    return Frame(
        frame.frame_type,
        frame.seq,
        frame.indices,
        bytes(broken),
        frame.tag,
        frame.line,
    )
