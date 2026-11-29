"""Bad-zone example: the band that is logically adjacent and physically far."""

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from block_planner import (  # noqa: E402
    DriveGeometry,
    DriveMap,
    HeadState,
    Remap,
    make_request,
    plan_reads,
    verify_schedule,
)

g = DriveGeometry(
    tabs_per_track=4,
    tracks_per_layer=8,
    spare_tracks_per_layer=2,
    track_seek_cost=1,
    layer_switch_cost=4,
)
m = DriveMap(
    geometry=g,
    zone_width=2,
    remaps={1: Remap(band=1, physical_start=18, note="bad zone -> far spare")},
)
reqs = [make_request("a", [8]), make_request("b", [0, 13]), make_request("c", [8, 12])]
plan = plan_reads(m, HeadState(physical_track=2), reqs)
print(plan.schedule.summary())
print(plan.schedule.first_ready_at)
verify_schedule(plan, m, reqs)
print("verified ok")
