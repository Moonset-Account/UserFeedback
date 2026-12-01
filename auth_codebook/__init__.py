"""认证配对短语码本生成器 (authentication codebook generator).

公开 API 见 ``generate_codebook`` / ``replay_witness`` / ``ConfusionMap``。
"""

from .perception import ConfusionMap, Edit, Perception, legal_perceptions
from .segmentation import (
    cumulative_boundaries,
    prefix_cutoff,
    segment_candidate,
)
from .conflict import ConflictWitness, build_conflict_graph, replay_witness
from .selector import maximum_safe_subset
from .generator import (
    Candidate,
    CodebookResult,
    ExclusionReason,
    generate_codebook,
)

__all__ = [
    "ConfusionMap",
    "Edit",
    "Perception",
    "legal_perceptions",
    "cumulative_boundaries",
    "prefix_cutoff",
    "segment_candidate",
    "ConflictWitness",
    "build_conflict_graph",
    "replay_witness",
    "maximum_safe_subset",
    "Candidate",
    "CodebookResult",
    "ExclusionReason",
    "generate_codebook",
]
