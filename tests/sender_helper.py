"""测试辅助：本地合成发送端，生成哈希链、标签分组、密钥公布与交接。

只在本机内存中构造合成数据，不做任何联网或真实目标访问。
"""

from __future__ import annotations

import os
from dataclasses import dataclass

from receiver.models import ChainConfig, HandoverPacket, KeyPacket, Packet
from receiver.primitives import (
    canonical_aad,
    derive_commitment,
    mac_key,
    mac_tag,
)


@dataclass
class BuiltChain:
    config: ChainConfig
    keys: dict[int, bytes]  # slot -> 链密钥 K_s


def build_chain(
    generation: int,
    chain_length: int,
    slot_length_ms: int = 100,
    disclosure_delay: int = 2,
    retention_window: int = 3,
) -> BuiltChain:
    """生成一条完整摘要链：K_0..K_{n-1}，承诺 C = K_0 的形象即链首推导值。"""
    head = os.urandom(32)
    keys: dict[int, bytes] = {chain_length - 1: head}
    cur = head
    for slot in range(chain_length - 1, 0, -1):
        from receiver.primitives import chain_step

        cur = chain_step(cur)
        keys[slot - 1] = cur
    commitment = derive_commitment(head, chain_length)
    config = ChainConfig(
        generation=generation,
        commitment=commitment,
        slot_length_ms=slot_length_ms,
        disclosure_delay=disclosure_delay,
        retention_window=retention_window,
        max_slot=chain_length - 1,
    )
    return BuiltChain(config=config, keys=keys)


def make_packet(
    chain: BuiltChain,
    slot: int,
    payload: bytes,
    arrival_lower_ms: int,
    arrival_upper_ms: int,
    *,
    generation: int | None = None,
) -> Packet:
    gen = chain.config.generation if generation is None else generation
    aad = canonical_aad((gen, slot, payload))
    tag = mac_tag(mac_key(chain.keys[slot]), aad)
    return Packet(
        generation=gen,
        slot=slot,
        payload=payload,
        tag=tag,
        arrival_lower_ms=arrival_lower_ms,
        arrival_upper_ms=arrival_upper_ms,
    )


def make_tampered_packet(packet: Packet) -> Packet:
    """返回载荷被篡改、标签不变的分组（用于认证失败测试）。"""
    return Packet(
        generation=packet.generation,
        slot=packet.slot,
        payload=packet.payload + b"x",
        tag=packet.tag,
        arrival_lower_ms=packet.arrival_lower_ms,
        arrival_upper_ms=packet.arrival_upper_ms,
    )


def make_key(chain: BuiltChain, slot: int, *, generation: int | None = None) -> KeyPacket:
    gen = chain.config.generation if generation is None else generation
    return KeyPacket(generation=gen, slot=slot, key=chain.keys[slot])


def make_handover(
    old_chain: BuiltChain,
    new_chain: BuiltChain,
    anchor_slot: int,
) -> HandoverPacket:
    h = HandoverPacket(
        old_generation=old_chain.config.generation,
        anchor_slot=anchor_slot,
        new_generation=new_chain.config.generation,
        new_commitment=new_chain.config.commitment,
        new_max_slot=new_chain.config.max_slot,
        new_disclosure_delay=new_chain.config.disclosure_delay,
        new_retention_window=new_chain.config.retention_window,
        tag="",
    )
    aad = canonical_aad(
        (
            h.old_generation,
            h.anchor_slot,
            h.new_generation,
            h.new_commitment,
            h.new_max_slot,
            h.new_disclosure_delay,
            h.new_retention_window,
        )
    )
    tag = mac_tag(mac_key(old_chain.keys[anchor_slot]), aad)
    object.__setattr__(h, "tag", tag)
    return h
