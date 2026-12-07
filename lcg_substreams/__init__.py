"""Randomly addressable substreams over an integer affine recurrence.

The underlying generator is

    x(n + 1) = (multiplier * x(n) + increment) mod modulus

with arbitrary positive modulus.  The modulus need not be prime and the
multiplier minus one need not be invertible, so implementations must avoid
closed-form geometric sums and modular division on the state transition.

Public API
----------
AffineGenerator      affine recurrence with O(log n) state recovery
Substream            finite or unbounded arithmetic slice of global steps
Intersection         earliest common global step plus both local indices
intersection(a, b)   function form of Substream.intersection
"""

from .core import AffineGenerator, Intersection, Substream, intersection

__all__ = ["AffineGenerator", "Intersection", "Substream", "intersection"]
