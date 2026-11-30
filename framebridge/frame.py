"""物理帧抽象：寄存器组、栈内存、寄存器保存区（RSA）与隐藏返回指针。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional

from framebridge.abi import ABI, INT, FLT


class Memory:
    """可寻址的合成内存（栈/隐藏返回缓冲区都建立在它上面）。

    地址是从 0 开始的非负整数；内部用稀疏字典保存字节，未写入字节读为 0。
    分配指针只单调递增，模拟向下/向上生长由调用方决定，本实现统一向上。
    """

    def __init__(self) -> None:
        self._bytes: Dict[int, int] = {}
        self._high: int = 0

    def allocate(self, size: int, alignment: int = 1) -> int:
        if size < 0 or alignment < 1:
            raise ValueError("分配大小与对齐必须为正")
        base = (self._high + alignment - 1) // alignment * alignment
        self._high = base + size
        return base

    def write(self, address: int, data: bytes | bytearray) -> None:
        if address < 0:
            raise ValueError("地址不能为负")
        for i, b in enumerate(data):
            self._bytes[address + i] = b
        self._high = max(self._high, address + len(data))

    def read(self, address: int, size: int) -> bytes:
        if address < 0 or size < 0:
            raise ValueError("地址与长度不能为负")
        return bytes(self._bytes.get(address + i, 0) for i in range(size))

    def high_watermark(self) -> int:
        return self._high

    def snapshot(self) -> Dict[int, int]:
        return dict(self._bytes)


@dataclass
class Frame:
    """一次调用的物理帧。

    * ``int_regs`` / ``float_regs``：每个寄存器槽保存固定 ``slot_size`` 字节；
    * ``stack``：栈参数区（:class:`Memory`），块按顺序分配；
    * ``rsa``：变参调用的寄存器保存区，分分组保存快照；
    * ``sret_addr``：大返回值时隐藏指针指向的缓冲区地址；
    * ``return_regs``：回程返回值占用的寄存器槽（与实参寄存器分开建模）。
    """

    abi: ABI
    int_regs: List[bytearray] = field(default_factory=list)
    float_regs: List[bytearray] = field(default_factory=list)
    stack: Memory = field(default_factory=Memory)
    rsa: Dict[str, List[bytearray]] = field(default_factory=dict)
    sret_addr: Optional[int] = None
    return_regs: Dict[str, List[bytearray]] = field(default_factory=dict)

    @classmethod
    def empty(cls, abi: ABI) -> "Frame":
        f = cls(abi=abi)
        f.reset_registers()
        return f

    def reset_registers(self) -> None:
        slot = self.abi.slot_size
        self.int_regs = [bytearray(slot) for _ in range(self.abi.int_regs)]
        self.float_regs = [bytearray(slot) for _ in range(self.abi.float_regs)]
        self.return_regs = {
            INT: [bytearray(slot) for _ in range(self.abi.int_regs)],
            FLT: [bytearray(slot) for _ in range(self.abi.float_regs)],
        }
        self.rsa = {}

    # -- 寄存器槽访问 -----------------------------------------------------
    def regs_of(self, group: str) -> List[bytearray]:
        if group == INT:
            return self.int_regs
        if group == FLT:
            return self.float_regs
        raise ValueError(f"未知寄存器分组 {group!r}")

    def write_reg(self, group: str, index: int, data: bytes) -> None:
        regs = self.regs_of(group)
        if not 0 <= index < len(regs):
            raise IndexError(f"{group} 寄存器槽 {index} 越界（共 {len(regs)} 槽）")
        if len(data) > self.abi.slot_size:
            raise ValueError("寄存器槽数据超宽")
        slot = regs[index]
        slot[:] = b"\x00" * self.abi.slot_size
        slot[: len(data)] = data

    def read_reg(self, group: str, index: int, size: int) -> bytes:
        regs = self.regs_of(group)
        if not 0 <= index < len(regs):
            raise IndexError(f"{group} 寄存器槽 {index} 越界（共 {len(regs)} 槽）")
        if size > self.abi.slot_size:
            raise ValueError("寄存器槽读取超宽")
        return bytes(regs[index][:size])

    # -- RSA --------------------------------------------------------------
    def init_rsa(self) -> None:
        if not self.abi.rsa_enabled:
            return
        slot = self.abi.slot_size
        self.rsa = {
            INT: [bytearray(slot) for _ in range(self.abi.rsa_int_size)],
            FLT: [bytearray(slot) for _ in range(self.abi.rsa_float_size)],
        }

    def rsa_copy_from_regs(self) -> None:
        """把当前寄存器文件快照写入 RSA（变参调用约定要求的保存区）。"""
        if not self.abi.rsa_enabled:
            return
        if not self.rsa:
            self.init_rsa()
        for group, count in ((INT, self.abi.rsa_int_size), (FLT, self.abi.rsa_float_size)):
            src = self.regs_of(group)
            for i in range(count):
                self.rsa[group][i][:] = src[i]

    def rsa_matches_regs(self) -> bool:
        """断言辅助：RSA 内容必须与对应寄存器槽逐字节相同。"""
        if not self.abi.rsa_enabled:
            return True
        if not self.rsa:
            return False
        for group, count in ((INT, self.abi.rsa_int_size), (FLT, self.abi.rsa_float_size)):
            src = self.regs_of(group)
            for i in range(count):
                if bytes(self.rsa[group][i]) != bytes(src[i]):
                    return False
        return True
