"""两套合成 ABI 之间的调用帧桥接。

桥接流程：

1. 用源 ABI 的落位计划对源帧解码，得到与平台无关的逻辑实参；
2. 用目标 ABI 的落位计划重新编码，生成目标帧（含各自的隐藏指针、
   变参提升、RSA 快照与栈布局）；
3. （模拟被调端执行后）把目标帧上的返回值映射回源帧：大返回值经隐藏
   指针缓冲区复制，小返回值按源 ABI 的寄存器分组重排；
4. 源帧解码侧即可按源 ABI 规则取回最终结果。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, List, Optional, Sequence

from framebridge.abi import ABI
from framebridge.allocate import Plan, allocate, needs_sret
from framebridge.encode import (
    decode_frame,
    decode_return,
    deserialize,
    encode_frame,
    encode_return,
    equal_values,
)
from framebridge.frame import Frame, Memory
from framebridge.signature import Signature


@dataclass
class BridgeResult:
    """:meth:`Bridge.round_trip` 的产物，便于测试逐项核对。"""

    logical_args: List[Any]
    source_frame: Frame
    target_frame: Frame
    source_plan: Plan
    target_plan: Plan
    return_value: Any


class Bridge:
    """在 ``source_abi`` 与 ``target_abi`` 之间往返转交同一次调用。"""

    def __init__(self, source_abi: ABI, target_abi: ABI):
        self.source_abi = source_abi
        self.target_abi = target_abi
        # 两侧各自的隐藏返回缓冲区；栈参数区仍归属各帧自身
        self._source_sret = Memory()
        self._target_sret = Memory()

    # ------------------------------------------------------------------
    def plans(self, signature: Signature) -> tuple:
        """同时生成两侧落位计划。"""
        return allocate(signature, self.source_abi), allocate(signature, self.target_abi)

    def build_source_frame(self, signature: Signature, values: Sequence[Any]) -> tuple:
        """构造一份源端物理帧（测试中作为桥接输入）。"""
        plan = allocate(signature, self.source_abi)
        frame = encode_frame(plan, values, sret_memory=self._source_sret)
        return plan, frame

    def translate(self, signature: Signature, source_frame: Frame) -> tuple:
        """源帧 -> 逻辑实参 -> 目标帧。返回 ``(逻辑实参, 目标计划, 目标帧)``。"""
        source_plan = allocate(signature, self.source_abi)
        logical = decode_frame(source_plan, source_frame)

        target_plan = allocate(signature, self.target_abi)
        target_frame = encode_frame(target_plan, logical, sret_memory=self._target_sret)
        return logical, target_plan, target_frame

    def map_return(
        self,
        signature: Signature,
        source_frame: Frame,
        target_frame: Frame,
    ) -> Any:
        """把目标帧上的返回值映射回源帧，并返回逻辑返回值。"""
        rtype = signature.return_type
        target_plan = allocate(signature, self.target_abi)
        source_plan = allocate(signature, self.source_abi)

        if needs_sret(rtype, self.target_abi):
            raw = self._target_sret.read(
                target_frame.sret_addr, rtype.size
            )
            value = deserialize(rtype, raw, self.target_abi)
        else:
            value = decode_return(rtype, self.target_abi, target_frame)

        if needs_sret(rtype, self.source_abi):
            # 源端同样走隐藏指针：写入源端自己的 sret 缓冲区
            encode_return(
                rtype, value, self.source_abi, source_frame,
                sret_memory=self._source_sret,
            )
        else:
            encode_return(rtype, value, self.source_abi, source_frame)

        # 源端视角再解一次，确认映射自洽
        reread = decode_return(
            rtype, self.source_abi, source_frame,
            sret_memory=self._source_sret,
        )
        if not equal_values(rtype, value, reread, self.source_abi):
            raise AssertionError("回程结果映射自洽检查失败")
        # 保持计划对象引用便于外部检查
        self._last_plans = (source_plan, target_plan)
        return value

    def round_trip(
        self,
        signature: Signature,
        values: Sequence[Any],
        callee: Optional[Callable[[List[Any]], Any]] = None,
    ) -> BridgeResult:
        """一次完整往返：源帧生成 -> 转交目标 -> 回程结果映射。

        ``callee`` 接收解码后的逻辑实参并产生返回值；为 None 时返回 None
        （用于无返回值或只核对参数的场景）。
        """
        source_plan, source_frame = self.build_source_frame(signature, values)
        logical, target_plan, target_frame = self.translate(signature, source_frame)

        # 两侧逻辑实参必须与输入完全一致（按原始形参类型比较）
        for i, (param, original, decoded) in enumerate(
            zip(signature.params, values, logical)
        ):
            if not equal_values(param.type, original, decoded, self.source_abi):
                raise AssertionError(f"第 {i} 个实参往返不一致")

        result = callee(logical) if callee is not None else None
        if not needs_sret(signature.return_type, self.target_abi):
            encode_return(signature.return_type, result, self.target_abi, target_frame)
        else:
            encode_return(
                signature.return_type, result, self.target_abi, target_frame,
                sret_memory=self._target_sret,
            )

        mapped = self.map_return(signature, source_frame, target_frame)
        return BridgeResult(
            logical_args=logical,
            source_frame=source_frame,
            target_frame=target_frame,
            source_plan=source_plan,
            target_plan=target_plan,
            return_value=mapped,
        )


def round_trip(
    signature: Signature,
    values: Sequence[Any],
    source_abi: ABI,
    target_abi: ABI,
    callee: Optional[Callable[[List[Any]], Any]] = None,
) -> BridgeResult:
    """模块级便捷函数：构造临时 :class:`Bridge` 并完成一次往返。"""
    return Bridge(source_abi, target_abi).round_trip(signature, values, callee)
