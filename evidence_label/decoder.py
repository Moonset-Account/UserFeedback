"""标签复核核心：游程 -> 全部合法证物编号。

匹配模型（游程分组对齐）
========================
理想 token 流为 ``START [SEP DATA]* SEP STOP``，码字图案为奇数长度、黑条开头，
分隔符 ``SEP`` 是白色空。观测游程黑白交替、黑开头，下标奇偶即颜色。

复核过程等价于把理想元素流切成与观测游程一一对应的 *组*：

* 默认每个理想元素独占一个观测游程；
* 在 token 边界选择"丢失分隔符"时，分隔白空从流中删除，且前后两个黑元素
  （上一 token 末黑条、下一 token 首黑条）并入同一观测黑游程，组的理想宽度
  为各成员之和；
* 若连续丢失且中间 token 长度为 1（无内部白空），更多黑元素并入同一组。

DFS 状态记录当前 token、token 内元素位置、下一个观测游程下标、当前正在
累加的黑组 (累加理想宽度, 游程下标)（无则 None）、已收集缺口与数据码字。
每关闭一个组（确认该观测游程归它独占）就用

    observed ∈ s*ideal*(1±tolerance)

缩窄统一比例区间 s；区间始终非空的路径才合法，最终输出区间中点为代表比例。

分隔符是白元素：保留时自成一组；丢失时不产生组，仅触发两侧黑元素合并。

双向扫描（四种扫描姿态）
========================
观测游程可能从标签任一端读入，且反向视角下每个码字图案呈物理镜像。解码器
并行尝试"游程方向（原样/反转）× 图案朝向（原样/镜像，镜像时交换起止标）"
四种姿态，每种姿态复用同一套分组 DFS，并受完整宽度与统一比例约束，因此不会
产生伪解。镜像姿态按扫描方向产出 token，需把数据码字顺序反转、缺口下标镜像
回正向编号坐标；正向姿态坐标天然对齐，无需变换。

这样无论输入序列是正向游程 R 还是反向游程 reverse(R)，都能归一化识别出同一
证物编号。归并键为（证物编号, 正向缺口位置）：正反两解对应同一编号、同一
缺口布局时只保留一条，direction 标注其来自哪些姿态（forward / reverse /
forward+reverse）。

校验同余式只在归一化后的正向数据码字序列上判定；不满足同余式时，即使每个
字符都能逐字读出，也不会输出任何"局部最接近"的确证编号。
"""

from __future__ import annotations

from typing import Dict, List, Optional, Sequence, Tuple

from .model import EvidenceMatch, LabelSpec

# 正在累加的黑色合并组：(累加理想宽度, 观测游程下标)；无则 None。
BlackGroup = Optional[Tuple[int, int]]


class LabelDecoder:
    """按固定 :class:`LabelSpec` 复核游程的解码器（实例本身无可变状态）。"""

    def __init__(self, spec: LabelSpec) -> None:
        self.spec = spec
        eps = spec.tolerance
        self._low_factor = 1.0 - eps
        self._high_factor = 1.0 + eps

    def _constrain(
        self,
        lo: float,
        hi: float,
        ideal_width: int,
        observed: float,
    ) -> Optional[Tuple[float, float]]:
        """要求 observed ≈ s*ideal_width，返回缩窄后的比例区间；不可行返回 None。"""
        w = float(ideal_width)
        new_lo = max(lo, self._low_factor * observed / w)
        new_hi = min(hi, self._high_factor * observed / w)
        if new_lo <= new_hi:
            return new_lo, new_hi
        return None

    def _decode_one_direction(
        self,
        runs: Tuple[float, ...],
        direction: str,
    ) -> List[dict]:
        spec = self.spec
        n = len(runs)
        patterns = spec.codewords
        start_mark = spec.start_mark
        stop_mark = spec.stop_mark
        data_chars = spec.data_chars
        sep_w = spec.separator_width
        max_lost = spec.max_lost_separators
        results: Dict[Tuple[str, ...], dict] = {}

        def close_group(
            group: BlackGroup, lo: float, hi: float
        ) -> Optional[Tuple[float, float]]:
            """用观测游程校验一个已完成的黑/白组。"""
            if group is None:
                return lo, hi
            ideal_width, run_idx = group
            return self._constrain(lo, hi, ideal_width, runs[run_idx])

        def dfs(
            token: str,
            elem: int,
            run_idx: int,
            black_group: BlackGroup,
            lo: float,
            hi: float,
            gaps: Tuple[int, ...],
            chars: Tuple[str, ...],
        ) -> None:
            pat = patterns[token]

            # 阶段 1：消费当前 token 内 elem 起的元素（首黑条可能已在 black_group）。
            j = run_idx
            cur_lo, cur_hi = lo, hi
            k = elem
            while k < len(pat):
                is_black = k % 2 == 0
                if is_black:
                    # 黑元素：开启新黑组（独占一个观测黑游程）。
                    if j >= n:
                        return
                    black_group = (pat[k], j)
                    j += 1
                else:
                    # 白元素：先关闭当前黑组，再让白元素独占一个白游程。
                    closed = close_group(black_group, cur_lo, cur_hi)
                    if closed is None or j >= n:
                        return
                    cur_lo, cur_hi = closed
                    narrowed = self._constrain(cur_lo, cur_hi, pat[k], runs[j])
                    if narrowed is None:
                        return
                    cur_lo, cur_hi = narrowed
                    black_group = None
                    j += 1
                k += 1

            # 当前 token 已消费完。black_group 持有其末黑条（可能是合并组）。
            if token == stop_mark:
                closed = close_group(black_group, cur_lo, cur_hi)
                if closed is not None and j == n:
                    end_lo, end_hi = closed
                    if chars not in results:
                        results[chars] = {
                            "chars": chars,
                            "gaps": gaps,
                            "lo": end_lo,
                            "hi": end_hi,
                            "direction": direction,
                        }
                return

            sep_index = len(chars)  # 下一个分隔符的 0 基下标

            # 边界选择 A：保留分隔符 —— 关闭黑组，分隔白空独占游程。
            if j < n:
                closed = close_group(black_group, cur_lo, cur_hi)
                if closed is not None:
                    keep_lo, keep_hi = closed
                    narrowed = self._constrain(keep_lo, keep_hi, sep_w, runs[j])
                    if narrowed is not None:
                        keep_lo, keep_hi = narrowed
                        for nxt in (*data_chars, stop_mark):
                            next_chars = (
                                chars if nxt == stop_mark else chars + (nxt,)
                            )
                            dfs(
                                nxt,
                                0,
                                j + 1,
                                None,
                                keep_lo,
                                keep_hi,
                                gaps,
                                next_chars,
                            )

            # 边界选择 B：丢失分隔符 —— 删白空，下一 token 首黑条并入当前黑组。
            if len(gaps) < max_lost and black_group is not None:
                for nxt in (*data_chars, stop_mark):
                    nxt_pat = patterns[nxt]
                    merged_width = black_group[0] + nxt_pat[0]
                    merged_group: BlackGroup = (merged_width, black_group[1])
                    next_chars = (
                        chars if nxt == stop_mark else chars + (nxt,)
                    )
                    dfs(
                        nxt,
                        1,  # 首黑条已并入合并组，从第二个元素继续
                        black_group[1] + 1,
                        merged_group,
                        cur_lo,
                        cur_hi,
                        gaps + (sep_index,),
                        next_chars,
                    )

        dfs(start_mark, 0, 0, None, 0.0, float("inf"), (), ())
        return list(results.values())

    def decode(self, runs: Sequence[float]) -> List[EvidenceMatch]:
        """复核一条游程序列，返回归并后的全部合法结果。"""
        if not runs:
            raise ValueError("游程序列为空")
        if any(r <= 0 for r in runs):
            raise ValueError("游程宽度必须全部为正")
        if len(runs) % 2 == 0:
            raise ValueError("黑开头且黑结尾的游程序列长度必须为奇数")

        runs_t = tuple(float(r) for r in runs)
        spec = self.spec
        mirrored_codewords = {
            name: tuple(reversed(pattern))
            for name, pattern in spec.codewords.items()
        }

        def normalize(item: dict, mirrored: bool) -> dict:
            """把某扫描方向产出的 token/缺口换算回正向编号坐标。

            镜像扫描（游程反转 + 图案镜像）按扫描方向产出 token，需要反转
            字符顺序并镜像缺口下标；正向扫描坐标天然对齐，无需变换。
            """
            if not mirrored:
                return item
            n_sep = len(item["chars"]) + 1
            item["chars"] = tuple(reversed(item["chars"]))
            item["gaps"] = tuple(
                sorted(n_sep - 1 - g for g in item["gaps"])
            )
            return item

        def sub_spec(codewords, start, stop):
            return LabelSpec(
                codewords=codewords,
                start_mark=start,
                stop_mark=stop,
                tolerance=spec.tolerance,
                max_lost_separators=spec.max_lost_separators,
                separator_width=spec.separator_width,
                checksum=None,
            )

        reversed_runs = tuple(reversed(runs_t))
        # 四种扫描姿态 = 游程方向（原样/反转）× 图案朝向（原样/镜像，镜像
        # 时交换起止标）。对任一物理输入，只有与标签实际读取方向对齐的两个
        # 姿态能产出结果，另两个因颜色/起止标对不上而自然为空，不会引入伪解。
        # 镜像姿态按扫描方向产出 token，须归一化回正向编号坐标。
        attempts = (
            (runs_t, spec.codewords, spec.start_mark, spec.stop_mark,
             "forward", False),
            (reversed_runs, mirrored_codewords, spec.stop_mark,
             spec.start_mark, "reverse", True),
            (reversed_runs, spec.codewords, spec.start_mark,
             spec.stop_mark, "reverse", False),
            (runs_t, mirrored_codewords, spec.stop_mark,
             spec.start_mark, "forward", True),
        )
        raw: List[dict] = []
        for seq, codewords, start, stop, direction, mirrored in attempts:
            decoder = LabelDecoder(sub_spec(codewords, start, stop))
            for item in decoder._decode_one_direction(seq, direction):
                raw.append(normalize(item, mirrored))

        # 校验同余式：只在数据码字正向顺序上判定。
        if spec.checksum is not None:
            raw = [item for item in raw if spec.checksum.accepts(item["chars"])]

        # 归并：同一编号 + 同一正向缺口位置即同一物理解，合并方向。
        merged: Dict[Tuple[str, Tuple[int, ...]], EvidenceMatch] = {}
        for item in raw:
            key = ("".join(item["chars"]), item["gaps"])
            lo, hi = item["lo"], item["hi"]
            if key in merged:
                existing = merged[key]
                directions = existing.direction.split("+")
                if item["direction"] not in directions:
                    directions.append(item["direction"])
                merged[key] = EvidenceMatch(
                    evidence_id=existing.evidence_id,
                    direction="+".join(sorted(directions)),
                    gaps=existing.gaps,
                    scale=existing.scale,
                    scale_low=min(existing.scale_low, lo),
                    scale_high=max(existing.scale_high, hi),
                    lost_separators=existing.lost_separators,
                )
            else:
                merged[key] = EvidenceMatch(
                    evidence_id=key[0],
                    direction=item["direction"],
                    gaps=item["gaps"],
                    scale=(lo + hi) / 2.0,
                    scale_low=lo,
                    scale_high=hi,
                    lost_separators=len(item["gaps"]),
                )

        return sorted(
            merged.values(),
            key=lambda m: (m.evidence_id, m.gaps, m.direction),
        )


def verify_label(
    runs: Sequence[float],
    spec: LabelSpec,
) -> List[EvidenceMatch]:
    """便捷封装：用 ``spec`` 复核 ``runs``，等价于 ``LabelDecoder(spec).decode(runs)``。"""
    return LabelDecoder(spec).decode(runs)
