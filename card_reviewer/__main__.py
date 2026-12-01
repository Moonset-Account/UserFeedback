"""Allow ``python3 -m card_reviewer`` invocation."""

from .io import main

if __name__ == "__main__":
    raise SystemExit(main())
