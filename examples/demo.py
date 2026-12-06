"""End-to-end demo matching the README example (synthetic data only)."""

import os
import sys
from fractions import Fraction

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from gateway_capacity import (
    EMERGENCY,
    Capacity,
    Headroom,
    RequestClass,
    evaluate_capacity,
    select_configuration,
)

classes = [
    RequestClass("web", arrival_rate=2, service_rate=1, connections=1, slots=0),
    RequestClass(
        "emg", arrival_rate=1, service_rate=1, connections=1, slots=0, kind=EMERGENCY
    ),
]
headroom = Headroom(connections=1)
candidates = [
    Capacity(connections=2, slots=9, cost=3, label="small"),
    Capacity(connections=3, slots=9, cost=5, label="mid"),
    Capacity(connections=4, slots=9, cost=9, label="big"),
]

for cap in candidates:
    ev = evaluate_capacity(classes, cap, headroom)
    blocking = {name: str(prob) for name, prob in ev.blocking.items()}
    print(cap.label, "blocking:", blocking, "conserved:", ev.verify_conservation())

sel = select_configuration(
    classes,
    candidates,
    targets={"web": Fraction(1, 2), "emg": Fraction(1, 5)},
    headroom=headroom,
)
print("chosen:", sel.chosen.capacity.label, "cost:", sel.chosen.capacity.cost)
