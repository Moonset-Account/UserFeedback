"""Declarative dict / JSON loading for snapshots and location tables.

Schema (all integer addresses may be ``int`` or ``"0x.."`` strings)::

    {
      "endianness": "little",                 // optional, default "little"
      "register_width": 64,                   // optional default register width
      "registers": {"rax": "0x1122...", ...}, // name -> value
      "register_widths": {"al": 8, ...},      // optional per-register width
      "memory": [                             // known chunks; everything else is a hole
        {"start": "0x7fff1020", "data": "2b000000"}
      ],
      "variables": [
        {
          "name": "x", "bits": 128, "scope": ["outer"],
          "entries": [
            {
              "range": ["0x401000", "0x401080"],   // half-open [start, end)
              "inline_path": ["inner@0x401080"],   // optional, default []
              "label": "after-call",                // optional
              "pieces": [
                {"source": {"kind": "register", "register": "rax"},
                 "var_offset": 0, "bit_offset": 0, "bit_width": 64},
                {"source": {"kind": "memory",
                            "base": {"kind": "register", "register": "rbp"},
                            "offset": 16, "size": 8,
                            "endianness": "little"},
                 "var_offset": 64}
              ]
            }
          ]
        }
      ]
    }

Expression sources also accept ``{"kind": "constant", "value": "0x2a",
"width": 8}`` and memory bases ``{"kind": "address", "address": "0x7fff.."}``.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping

from .bitutils import Endianness, as_int, parse_hex_bytes
from .model import (
    AddressBase,
    ConstExpr,
    LocationEntry,
    LocationRange,
    MemExpr,
    Piece,
    RegExpr,
    RegisterBase,
    VariableSpec,
    normalize_inline_path,
)
from .snapshot import MemoryMap, MemoryChunk, RegisterFile, Snapshot
from .table import LocationTable
from .engine import Restorer


# ---------------------------------------------------------------------------
# Snapshot
# ---------------------------------------------------------------------------


def snapshot_from_dict(data: Mapping[str, Any]) -> Snapshot:
    endianness = Endianness.parse(data.get("endianness"), Endianness.LITTLE)
    default_width = int(data.get("register_width", 64))

    registers_data = data.get("registers", {}) or {}
    values = {name: as_int(value, name=f"registers.{name}")
              for name, value in registers_data.items()}
    widths_data = data.get("register_widths", {}) or {}
    widths = {name: int(width) for name, width in widths_data.items()}
    register_file = RegisterFile(values=values, widths=widths,
                                 default_width=default_width)

    memory = MemoryMap()
    for chunk_data in data.get("memory", []) or []:
        if isinstance(chunk_data, MemoryChunk):
            memory.add_chunk(chunk_data)
            continue
        start = as_int(chunk_data["start"], name="memory.start")
        raw = chunk_data.get("data", b"")
        if isinstance(raw, str):
            data_bytes = parse_hex_bytes(raw)
        elif isinstance(raw, list):
            data_bytes = parse_hex_bytes(raw)
        elif isinstance(raw, (bytes, bytearray)):
            data_bytes = bytes(raw)
        else:
            raise TypeError(f"unsupported memory data: {raw!r}")
        memory.add_chunk(MemoryChunk(start=start, data=data_bytes))

    return Snapshot(registers=register_file, memory=memory, endianness=endianness)


# ---------------------------------------------------------------------------
# Expressions / pieces / table
# ---------------------------------------------------------------------------


def _base_from_dict(data: Mapping[str, Any]):
    kind = data.get("kind", "register")
    if kind == "register":
        return RegisterBase(register=str(data["register"]))
    if kind == "address":
        return AddressBase(address=as_int(data["address"], name="base.address"))
    raise ValueError(f"unknown memory base kind {kind!r}")


def expr_from_dict(data: Mapping[str, Any]):
    kind = data.get("kind")
    if kind == "register":
        width = data.get("width")
        return RegExpr(
            register=str(data["register"]),
            width=None if width is None else int(width),
        )
    if kind == "memory":
        endian = data.get("endianness")
        return MemExpr(
            base=_base_from_dict(data.get("base", {"kind": "register",
                                                   "register": data.get("base_register", "rbp")})),
            offset=as_int(data.get("offset", 0), name="memory.offset"),
            size=int(data["size"]),
            endianness=None if endian is None else Endianness.parse(endian),
        )
    if kind == "constant":
        width = data.get("width")
        return ConstExpr(
            value=as_int(data["value"], name="constant.value"),
            width=None if width is None else int(width),
        )
    raise ValueError(f"unknown expression kind {kind!r}; expected register/memory/constant")


def piece_from_dict(data: Mapping[str, Any]) -> Piece:
    source = expr_from_dict(data["source"]) if "source" in data else expr_from_dict(data)
    bit_width = data.get("bit_width")
    return Piece(
        source=source,
        var_offset=int(data.get("var_offset", data.get("var_bit_offset", 0))),
        bit_offset=int(data.get("bit_offset", data.get("src_bit_offset", 0))),
        bit_width=None if bit_width is None else int(bit_width),
    )


def entry_from_dict(data: Mapping[str, Any]) -> LocationEntry:
    range_data = data["range"]
    if isinstance(range_data, LocationRange):
        location_range = range_data
    else:
        if len(range_data) != 2:
            raise ValueError(f"range must be [start, end), got {range_data!r}")
        location_range = LocationRange(
            start=as_int(range_data[0], name="range.start"),
            end=as_int(range_data[1], name="range.end"),
        )
    pieces = tuple(piece_from_dict(p) for p in data.get("pieces", []))
    path = normalize_inline_path(data.get("inline_path", ()))
    return LocationEntry(
        range=location_range,
        pieces=pieces,
        inline_path=path,
        label=data.get("label"),
    )


def spec_from_dict(data: Mapping[str, Any]) -> VariableSpec:
    return VariableSpec(
        name=str(data["name"]),
        bits=int(data["bits"]),
        entries=tuple(entry_from_dict(e) for e in data.get("entries", [])),
        scope=normalize_inline_path(data.get("scope", ())),
    )


def table_from_dict(data: Mapping[str, Any]) -> LocationTable:
    variables = data.get("variables", [])
    return LocationTable([spec_from_dict(v) for v in variables])


def scenario_from_dict(data: Mapping[str, Any]) -> tuple[LocationTable, Snapshot]:
    """Build ``(table, snapshot)`` from a full scenario mapping."""
    snapshot = snapshot_from_dict(data)
    table = table_from_dict(data)
    return table, snapshot


def load_scenario(path: str | Path) -> tuple[LocationTable, Snapshot]:
    """Load a JSON scenario file."""
    text = Path(path).read_text(encoding="utf-8")
    return scenario_from_dict(json.loads(text))


def restore_from_dict(
    data: Mapping[str, Any],
    name: str,
    pc: int | str,
    inline_path: Any = None,
) :
    """One-shot restore from a full scenario mapping."""
    table, snapshot = scenario_from_dict(data)
    return Restorer(table, snapshot).restore(name, pc, inline_path)


def restore_from_file(
    path: str | Path,
    name: str,
    pc: int | str,
    inline_path: Any = None,
):
    table, snapshot = load_scenario(path)
    return Restorer(table, snapshot).restore(name, pc, inline_path)
