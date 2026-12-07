"""化名分配器包。"""

from .allocator import Change, ConflictChain, Solution, allocate

__all__ = ["Change", "ConflictChain", "Solution", "allocate"]
