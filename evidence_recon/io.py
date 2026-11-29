"""Build a :class:`~evidence_recon.models.Scenario` from plain Python data.

The dict format mirrors the dataclasses but is convenient for hand-written
record files and for the command-line tool.  Example::

    {
      "scales": [
        {"scale_id": "S1", "bias_bounds": [[-1, 1]], "precision": 1}
      ],
      "tares": [
        {"tare_id": "T1", "box_id": "BOX1", "mass": 1000}
      ],
      "known_item_masses": [
        {"item_id": "A", "mass": 300}
      ],
      "chains": [
        {
          "box_id": "BOX1", "seal_id": "SEAL-17",
          "initial_members": ["A", "B"],
          "legs": [
            {"leg_id": "L1", "item_id": "A", "direction": "OUT"},
            {"leg_id": "L2", "item_id": "A", "direction": "IN"}
          ],
          "boundaries": [
            {"after_legs": 0, "record_id": "W0", "tare_id": "T1",
             "scale_id": "S1", "reading": 1370},
            ...
          ]
        }
      ]
    }

Every mass, tolerance, precision and reading is an integer in the smallest
scale unit.  ``boundaries`` may also be given as ``[after_legs, {...}]`` pairs.
"""

from __future__ import annotations

from typing import Any, Dict, Mapping

from .models import (
    Chain, KnownItemMass, Leg, ModelError, Scale, Scenario, Tare, Weighing,
)


def _require(mapping: Mapping[str, Any], key: str, where: str):
    if key not in mapping:
        raise ModelError(f"{where}: missing required field {key!r}")
    return mapping[key]


def scale_from_dict(d: Mapping[str, Any]) -> Scale:
    bounds = d.get("bias_bounds", [[0, 0]])
    return Scale(
        scale_id=_require(d, "scale_id", "scale"),
        bias_bounds=tuple(tuple(int(x) for x in b) for b in bounds),
        precision=int(d.get("precision", 1)),
        bias_group=d.get("bias_group"),
        remark=d.get("remark", ""),
    )


def tare_from_dict(d: Mapping[str, Any]) -> Tare:
    return Tare(
        tare_id=_require(d, "tare_id", "tare"),
        box_id=_require(d, "box_id", "tare"),
        mass=None if d.get("mass") is None else int(d["mass"]),
        tolerance=int(d.get("tolerance", 0)),
    )


def known_from_dict(d: Mapping[str, Any]) -> KnownItemMass:
    return KnownItemMass(
        item_id=_require(d, "item_id", "known_item_mass"),
        mass=int(_require(d, "mass", "known_item_mass")),
        scale_id=d.get("scale_id"),
    )


def leg_from_dict(d: Mapping[str, Any]) -> Leg:
    return Leg(
        leg_id=_require(d, "leg_id", "leg"),
        item_id=_require(d, "item_id", "leg"),
        direction=_require(d, "direction", "leg"),
        qty=None if d.get("qty") is None else int(d["qty"]),
        note=d.get("note", ""),
    )


def _weighing_from_dict(box_id: str, seal_id: str, record: Mapping[str, Any]) -> Weighing:
    return Weighing(
        record_id=_require(record, "record_id", "boundary"),
        box_id=box_id,
        seal_id=record.get("seal_id", seal_id),
        tare_id=_require(record, "tare_id", "boundary"),
        scale_id=_require(record, "scale_id", "boundary"),
        reading=int(_require(record, "reading", "boundary")),
    )


def chain_from_dict(d: Mapping[str, Any]) -> Chain:
    box_id = _require(d, "box_id", "chain")
    seal_id = _require(d, "seal_id", "chain")
    legs = tuple(leg_from_dict(x) for x in d.get("legs", ()))
    boundaries = []
    for item in d.get("boundaries", ()):
        if isinstance(item, (list, tuple)) and len(item) == 2:
            count, record = item
        else:
            count = _require(item, "after_legs", "boundary")
            record = item
        boundaries.append((int(count), _weighing_from_dict(box_id, seal_id, record)))
    return Chain(
        box_id=box_id,
        seal_id=seal_id,
        legs=legs,
        boundaries=tuple(boundaries),
        initial_members=tuple(d.get("initial_members", ())),
        base_mass=int(d.get("base_mass", 0)),
    )


def scenario_from_dict(d: Mapping[str, Any]) -> Scenario:
    return Scenario(
        scales=tuple(scale_from_dict(x) for x in d.get("scales", ())),
        tares=tuple(tare_from_dict(x) for x in d.get("tares", ())),
        known_item_masses=tuple(
            known_from_dict(x) for x in d.get("known_item_masses", ())
        ),
        chains=tuple(chain_from_dict(x) for x in d.get("chains", ())),
    )


def scenario_to_dict(scenario: Scenario) -> Dict[str, Any]:
    def scale_dict(s: Scale):
        return {
            "scale_id": s.scale_id,
            "bias_bounds": [list(b) for b in s.bias_bounds],
            "precision": s.precision,
            "bias_group": s.bias_group,
            "remark": s.remark,
        }

    def tare_dict(t: Tare):
        return {
            "tare_id": t.tare_id, "box_id": t.box_id,
            "mass": t.mass, "tolerance": t.tolerance,
        }

    def known_dict(k: KnownItemMass):
        return {"item_id": k.item_id, "mass": k.mass, "scale_id": k.scale_id}

    def chain_dict(c: Chain):
        return {
            "box_id": c.box_id,
            "seal_id": c.seal_id,
            "initial_members": list(c.initial_members),
            "base_mass": c.base_mass,
            "legs": [
                {"leg_id": l.leg_id, "item_id": l.item_id,
                 "direction": l.direction, "qty": l.qty, "note": l.note}
                for l in c.legs
            ],
            "boundaries": [
                {
                    "after_legs": count,
                    "record_id": w.record_id,
                    "seal_id": w.seal_id,
                    "tare_id": w.tare_id,
                    "scale_id": w.scale_id,
                    "reading": w.reading,
                }
                for count, w in c.boundaries
            ],
        }

    return {
        "scales": [scale_dict(s) for s in scenario.scales],
        "tares": [tare_dict(t) for t in scenario.tares],
        "known_item_masses": [known_dict(k) for k in scenario.known_item_masses],
        "chains": [chain_dict(c) for c in scenario.chains],
    }
