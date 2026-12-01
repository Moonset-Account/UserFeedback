"""因果时钟库：二叉树区间身份与逐区间事件计数。

公开 API 见 :class:`causal_clock.CausalClock`、
:class:`causal_clock.FlatReferenceClock` 与
:class:`causal_clock.IdentityOverlapError`。
"""

from .core import (
    CausalClock,
    FlatReferenceClock,
    IdentityOverlapError,
    clock_to_flat,
    event_at_depth,
    event_compare,
    event_max,
    identity_at_depth,
    identity_fork,
    identity_intersection,
    identity_leaf_prefixes,
    identity_union,
)

__all__ = [
    "CausalClock",
    "FlatReferenceClock",
    "IdentityOverlapError",
    "clock_to_flat",
    "event_at_depth",
    "event_compare",
    "event_max",
    "identity_at_depth",
    "identity_fork",
    "identity_intersection",
    "identity_leaf_prefixes",
    "identity_union",
]
