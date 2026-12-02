"""手工复现题面两个场景的演示脚本（python3 -I scripts/demo_story.py）。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dlp_release import (
    Document,
    Mandatory,
    ReleaseRequest,
    evaluate,
    same_position_alignment,
)


def main() -> None:
    doc = Document(
        tokens_a=("她", "发言", "林岚", "确认"),
        tokens_b=("Ms Lin", "spoke", "She", "confirmed"),
        breaks_after_a=frozenset({2}),
        breaks_after_b=frozenset({2}),
        phrases_a=(),
        phrases_b=(frozenset({1}),),
    )
    alignments = (
        same_position_alignment("cand-1", 4),
        same_position_alignment("cand-2", 4, references=((1, 3),)),
    )
    base = dict(
        document=doc,
        alignments=alignments,
        source_weights={1: 1.0, 2: 1.0, 3: 1.0, 4: 1.0},
        mandatory=Mandatory(frozenset({2, 4}), frozenset({2, 4})),
    )

    d1 = evaluate(ReleaseRequest(authorized_ranges=((1, 2), (4, 4)), **base))
    print("场景一（授权来源 1,2,4）:")
    print("  released =", d1.released)
    print("  中文区间 =", d1.intervals_a, " 英文区间 =", d1.intervals_b)
    print("  未授权来源 =", d1.unauthorized_sources,
          " 保留来源 =", sorted(d1.retained_sources),
          " 权重 =", d1.retained_weight, " 段数 =", d1.segment_count)

    d2 = evaluate(ReleaseRequest(authorized_ranges=((1, 2),), **base))
    print("场景二（撤回来源 4）:")
    print("  released =", d2.released)
    print("  中文区间 =", d2.intervals_a, " 英文区间 =", d2.intervals_b)
    print("  未授权来源 =", d2.unauthorized_sources)
    print("  原因 =", d2.reason)


if __name__ == "__main__":
    main()
