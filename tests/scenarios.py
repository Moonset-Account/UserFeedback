"""Synthetic traces and size-class sets shared by the test modules.

Page size throughout the suite is 64 bytes so that tiny segments still contain
several slots; all numbers are hand-checkable.
"""

from slab_alloc.model import alloc, free

PAGE_SIZE = 64

# Candidate size classes used by the optimizer tests.
CANDIDATES = [
    # slot size, run length in pages
    (8, 1),
    (16, 1),
    (32, 2),
    (64, 2),
]


def classes(specs):
    from slab_alloc.model import SizeClass
    return tuple(SizeClass(slot, run) for slot, run in specs)


# A plain allocate/free/reuse trace: three 8-byte objects then interleaved
# release and re-allocation.
TRACE_REUSE = [
    alloc("a", 8),
    alloc("b", 8),
    alloc("c", 8),
    free("a"),
    alloc("d", 8),   # must reuse a's slot
    free("b"),
    free("c"),
    free("d"),
]

# Two distinct object widths coexisting.  Four 16-byte objects fill the whole
# 16-byte-class segment (four slots per 64-byte page), so the 8-byte objects
# cannot share that segment and must use the dedicated 8-byte class.
TRACE_TWO_WIDTHS = [
    alloc("b0", 16), alloc("b1", 16), alloc("b2", 16), alloc("b3", 16),
    alloc("a", 8),
    alloc("c", 8),
    free("b0"), free("b1"), free("b2"), free("b3"),
    free("a"),
    free("c"),
]

# Alignment stress: 16-byte alignment inside 8-byte slots is only satisfiable
# every other slot; 32-byte alignment inside 16-byte slots every other slot.
TRACE_ALIGN = [
    alloc("a", 8, alignment=16),
    alloc("b", 8, alignment=16),
    alloc("c", 8, alignment=16),
    alloc("d", 8, alignment=16),
    free("b"),
    alloc("e", 8, alignment=16),   # reuses b's aligned slot
    free("a"),
    free("c"),
    free("d"),
    free("e"),
]

# Deterministic drain-and-shrink: the whole segment empties before the next
# allocation, so the tail must shrink and the new segment reuses low pages.
TRACE_SHRINK = [
    alloc("a", 8),
    alloc("b", 8),
    free("a"),
    free("b"),
    alloc("c", 8),
    free("c"),
]

# Two traces that must share one table.
TRACE_SET_X = [
    alloc("x1", 8),
    alloc("x2", 16),
    free("x1"),
    free("x2"),
]

TRACE_SET_Y = [
    alloc("y1", 16),
    alloc("y2", 16),
    alloc("y3", 8),
    free("y1"),
    alloc("y4", 16),
    free("y2"),
    free("y3"),
    free("y4"),
]

# Fragmentation scenario for the end-to-end hole-vs-tail check.
# classes: 8B/1-page (A, capacity 8) and 96B/2-page (C, capacity exactly 1:
# floor(128/96)=1).  The single-slot C segment cannot absorb the small object
# a2, forcing a second 1-page A segment; the two 1-page holes left after the
# frees cannot host the next 2-page C run even though two free pages exist.
TRACE_FRAGMENT = [
    alloc("p0", 8), alloc("p1", 8), alloc("p2", 8), alloc("p3", 8),
    alloc("p4", 8), alloc("p5", 8), alloc("p6", 8), alloc("p7", 8),
    # A segment [0,1) now full; next event forces A segment number two.
    alloc("c1", 33),   # C seg [1,3), its only slot occupied
    alloc("a2", 8),    # C has no free slot -> new A seg [3,4)
    free("p0"), free("p1"), free("p2"), free("p3"),
    free("p4"), free("p5"), free("p6"), free("p7"),
    # A[0,1) drained -> hole [0,1); A[3,4) still live keeps the gap.
    free("a2"),        # A[3,4) drained -> hole [3,4); C keeps tail at 3
    alloc("c2", 33),   # only 1-page holes free -> C seg [4,6), peak 6
    free("c1"),
    free("c2"),
]

# Class table matching TRACE_FRAGMENT.
FRAGMENT_CLASSES = [(8, 1), (96, 2)]

# A trace demonstrating the in-slot waste tie-breaker.
TRACE_WASTE = [
    alloc("w1", 6),
    alloc("w2", 6),
    free("w1"),
    free("w2"),
]
