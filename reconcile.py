"""Convenience top-level entry point re-exporting the :mod:`set_reconcile` API.

The canonical package is ``set_reconcile``; this module exists so that
``import reconcile`` also works from the workspace root.
"""

from set_reconcile import *  # noqa: F401,F403
from set_reconcile import __version__  # noqa: F401

__all__ = getattr(__import__("set_reconcile"), "__all__", [])
