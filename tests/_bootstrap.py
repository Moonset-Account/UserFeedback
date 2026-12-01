"""Path bootstrap imported first by every test module.

Keeps the suite working under ``python3 -I -m unittest discover -s tests``
(isolated mode omits the working directory from ``sys.path``) as well as the
documented non-isolated invocation.
"""

import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)
