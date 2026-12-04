"""允许 ``python -m custody_acceptance <spec.json>`` 运行 CLI。"""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
