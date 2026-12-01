"""把长序列切成相互重叠的窗口。

切分规则：
- 按版本规格的 ``window_size`` / ``stride`` 从位置 0 开始切；
- 最后一个窗口若越过序列尾部则裁剪回有效范围（边界窗口）；
- 当序列短于窗口时，产生单个覆盖 ``[0, token_count)`` 的边界窗口；
- 空序列不产生窗口。
"""

from __future__ import annotations

from typing import List, Tuple

from .specs import Request, VersionSpec, Window


def _synthetic_prefix(request_id: str, start: int, end: int) -> Tuple[int, ...]:
    """合成确定性的前缀 token 内容（仅用于本地模拟，无外部数据）。"""
    return tuple(
        (hash((request_id, p)) & 0xFFFF) % 1000 for p in range(start, end)
    )


def plan_windows(request: Request, spec: VersionSpec) -> List[Window]:
    """为请求规划全部窗口，保证覆盖 ``[0, token_count)``。"""
    if request.version_id != spec.version_id:
        raise ValueError(
            f"请求 {request.request_id} 声明版本 {request.version_id}，"
            f"与规格 {spec.version_id} 不一致"
        )

    n = request.token_count
    if n == 0:
        return []

    windows: List[Window] = []
    index = 0
    start = 0
    while start < n:
        end = min(start + spec.window_size, n)
        # 边界窗口：起点贴序列头，或覆盖到序列尾（裁剪过/自然收尾）。
        is_boundary = start == 0 or end == n
        prefix = _synthetic_prefix(request.request_id, start, end)
        windows.append(
            Window(
                window_id=f"{request.request_id}:w{index}",
                request_id=request.request_id,
                version_id=spec.version_id,
                index=index,
                start=start,
                end=end,
                is_boundary=is_boundary,
                prefix=prefix,
            )
        )
        if end >= n:
            break
        start += spec.stride
        index += 1

    _assert_full_coverage(windows, n)
    return windows


def _assert_full_coverage(windows: List[Window], token_count: int) -> None:
    covered = [False] * token_count
    for w in windows:
        if not (0 <= w.start < w.end <= token_count):
            raise AssertionError(f"窗口 {w.window_id} 越界: [{w.start}, {w.end})")
        for p in range(w.start, w.end):
            covered[p] = True
    missing = [p for p, ok in enumerate(covered) if not ok]
    if missing:
        raise AssertionError(f"窗口未覆盖位置: {missing[:10]}")
