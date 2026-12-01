"""Test bootstrap: make the sibling ``admission`` package importable.

Under ``python -I -m unittest discover -s tests`` the repository root is not
on ``sys.path`` (isolated mode drops both cwd and PYTHONPATH handling).  Every
test module imports this helper first; it inserts the repository root based on
its own file location, which works regardless of the launch directory.
"""

import os
import sys

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)
