"""Small bidirectional branch player over a decoded archive."""

from __future__ import annotations

from dataclasses import dataclass

from .archive import DecodedArchive
from .model import DotMatrix
from .replay import CanvasState


class BranchNavigationError(KeyError):
    pass


@dataclass
class BranchPlayer:
    """Walk one root-to-node branch forward and backward.

    The player only reads states already synthesized by :func:`decode_archive`;
    each stop is therefore the verified public matrix for that version.
    """

    decoded: DecodedArchive
    path: tuple[str, ...]
    index: int = 0

    def __post_init__(self) -> None:
        if not self.path:
            raise ValueError("branch path must not be empty")
        for version_id in self.path:
            if version_id not in self.decoded.states:
                raise BranchNavigationError(f"version {version_id!r} is not in archive")
        if not 0 <= self.index < len(self.path):
            raise IndexError("player index outside branch")

    @classmethod
    def for_path(cls, decoded: DecodedArchive, path: tuple[str, ...]) -> "BranchPlayer":
        return cls(decoded=decoded, path=tuple(path), index=0)

    @property
    def version_id(self) -> str:
        return self.path[self.index]

    @property
    def state(self) -> CanvasState:
        return self.decoded.states[self.version_id]

    @property
    def matrix(self) -> DotMatrix:
        return self.decoded.matrices[self.version_id]

    def seek_index(self, index: int) -> "BranchPlayer":
        if not 0 <= index < len(self.path):
            raise IndexError(f"branch index {index} outside 0..{len(self.path) - 1}")
        self.index = index
        return self

    def seek_version(self, version_id: str) -> "BranchPlayer":
        try:
            index = self.path.index(version_id)
        except ValueError as exc:
            raise BranchNavigationError(f"{version_id!r} is not on this branch") from exc
        self.index = index
        return self

    def next(self) -> bool:
        if self.index + 1 >= len(self.path):
            return False
        self.index += 1
        return True

    def previous(self) -> bool:
        if self.index == 0:
            return False
        self.index -= 1
        return True

    def __iter__(self):
        for version_id in self.path:
            yield version_id, self.decoded.states[version_id], self.decoded.matrices[version_id]
