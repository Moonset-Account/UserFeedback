"""Compatibility alias for the canonical package :mod:`routepublish`.

The implementation lives in the ``routepublish`` package; this module simply
re-exports its public API so callers using the module name
``route_map_publish`` can ``import route_map_publish as rp``.
"""

from routepublish import *  # noqa: F401,F403
from routepublish import __version__  # noqa: F401
