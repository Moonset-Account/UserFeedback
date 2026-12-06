"""Small offline smoke demo using synthetic data only."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from secure_update.model import (
    ALLOW_DIGESTS,
    APPEND,
    REVOKED_DIGESTS,
    DatabaseState,
    EntrySet,
    Image,
    Package,
)
from secure_update.planner import find_installation_order, render_report


def main() -> None:
    legacy = Image("fw-legacy", "legacy", ("iss-a",))
    recovery = Image("rec-a", "recovery", ("iss-b",))
    initial = DatabaseState(
        allow_issuers=EntrySet(["iss-a", "iss-b"])
    )
    packages = [
        Package(
            "p-anchor", ALLOW_DIGESTS, APPEND, EntrySet(["rec-a"])
        ),
        Package(
            "p-isolate",
            REVOKED_DIGESTS,
            APPEND,
            EntrySet(["fw-legacy"]),
        ),
    ]
    result = find_installation_order(
        [legacy, recovery], packages, initial
    )
    print(render_report(result))


if __name__ == "__main__":
    main()
