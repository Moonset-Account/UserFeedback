"""Allow ``python3 -m verification_strategy`` to run the synthetic demo."""

from .demo import main

if __name__ == "__main__":
    raise SystemExit(main())
