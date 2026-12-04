"""Compatibility alias for the :mod:`freqcompiler` package.

The canonical implementation lives in the ``freqcompiler`` package; this
module re-exports its full public API so that ``import freqtable`` works as a
short alternative entry point.
"""

from freqcompiler import *  # noqa: F401,F403
from freqcompiler import __all__ as __all__  # noqa: F401
