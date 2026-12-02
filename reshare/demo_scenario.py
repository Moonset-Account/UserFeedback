"""Run the deterministic small-field example: ``python3 -m reshare.demo_scenario``."""

from __future__ import annotations

import json
import sys

from .demo import ROUND2_SELECTED, public_value, run_demo
from .round import check_reconstructed_public_key, verify_new_group_key


def main() -> int:
    first, second = run_demo()

    print("=== round 1: old 2-of-3 group -> new 3-of-5 group ===")
    print(f"p={first.params.p} q={first.params.q} g={first.params.g}")
    print(f"selected dealers={list(first.params.selected_old_points)}")
    print(f"original public key g^s = {first.public_key}")
    verified = verify_new_group_key(
        first.params,
        first.ordered_contributions(),
        first.public_key,
    )
    print(f"new public commitment   = {list(verified.elements)}")
    print(f"new public key          = {verified.constant}  (unchanged: {verified.constant == first.public_key})")
    for point in sorted(first.new_shares):
        share = first.new_shares[point]
        public = public_value(first.params, share)
        ok = public == verified.evaluate(first.params, point)
        print(f"  new member {point:>2}: g^share = {public:>2}  matches commitment: {ok}")
    subset = (4, 8, 12)
    check_reconstructed_public_key(
        first.params,
        [first.new_shares[point] for point in subset],
        first.public_key,
    )
    print(f"subset {subset} reconstructs g^s: True")

    print("\n=== round 2: same five members, one selected dealer withholds ===")
    print(f"selected dealers={list(second.params.selected_old_points)}, skipped={ROUND2_SELECTED[-1]}")
    print(f"new commit derived: {second.new_commitment is not None}")
    print(f"members that kept their previous share: {list(second.kept_previous)}")
    for point in sorted(second.new_shares):
        share = second.new_shares[point]
        state = "kept previous" if point in second.kept_previous else "advanced"
        print(f"  member {point:>2}: {state}, g^share = {public_value(second.params, share)}")

    print("\npublic transcript of round 1 (no secret scalars):")
    print(json.dumps(first.as_public(), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
