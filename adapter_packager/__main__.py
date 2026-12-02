"""``python3 -m adapter_packager`` entry point."""

import sys

from .cli import main

if __name__ == "__main__":
    sys.exit(main())
