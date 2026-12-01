"""裂边拼合取证库 (fragment_match).

输入双面片号、可选翻面朝向、各边齿形序列与纸面上保存完好的横线交点，
在整数网格上枚举最多八片碎片的拼合，最大化匹配齿数、最小化无法解释的
横线数，并判定指定接缝在全部最优拼法中的地位（必然/可选/排除）。

公开 API：
    Piece, Marker, LayoutWitness, PlacedPiece, EdgePairResult
    SeamStatus
    orient_piece, all_orientations, canonical_layout_key
    evaluate_edge_pair
    solve
    classify_seam
    load_pieces, dump_pieces
"""

from .model import Piece, Marker, SIDES, OPPOSITE_SIDE
from .geometry import (
    OrientedPiece,
    PlacedPiece,
    LayoutWitness,
    Segment,
    orient_piece,
    all_orientations,
    canonical_layout_key,
    normalize_variants,
)
from .witness import render_ascii, witness_to_json, witness_from_json
from .edges import evaluate_edge_pair, EdgePairResult
from .solver import solve, SolutionResult, SeamStatus, classify_seam
from .io_json import load_pieces, dump_pieces

__all__ = [
    "Piece",
    "Marker",
    "SIDES",
    "OPPOSITE_SIDE",
    "OrientedPiece",
    "PlacedPiece",
    "LayoutWitness",
    "Segment",
    "orient_piece",
    "all_orientations",
    "canonical_layout_key",
    "normalize_variants",
    "render_ascii",
    "witness_to_json",
    "witness_from_json",
    "evaluate_edge_pair",
    "EdgePairResult",
    "solve",
    "SolutionResult",
    "SeamStatus",
    "classify_seam",
    "load_pieces",
    "dump_pieces",
]
