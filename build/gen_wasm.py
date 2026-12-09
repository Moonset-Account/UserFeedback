#!/usr/bin/env python3
"""Generate the two calibrator WebAssembly binaries.

No external toolchain (wat2wasm/wasm-tools) is required: the modules are
small enough to emit the standard binary format directly.

Each binary exports:
  g       : mutable i32 global, factory reading 3 (gen1) or 17 (gen2)
  get_g() : func () -> i32, returns the global
  set_g(v): func (i32) -> (), writes the global (ToInt32 / i32 wrap rules)
"""
from __future__ import annotations

import os
import struct

WASM_MAGIC = b"\x00asm" + struct.pack("<I", 1)


def uleb(value: int) -> bytes:
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def sleb(value: int) -> bytes:
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7  # Python right shift on negatives is arithmetic.
        sign_bit_set = bool(byte & 0x40)
        if (value == 0 and not sign_bit_set) or (value == -1 and sign_bit_set):
            out.append(byte)
            return bytes(out)
        out.append(byte | 0x80)


def section(section_id: int, payload: bytes) -> bytes:
    return bytes([section_id]) + uleb(len(payload)) + payload


def export_entry(name: str, kind: int, index: int) -> bytes:
    raw = name.encode("utf-8")
    return uleb(len(raw)) + raw + bytes([kind]) + uleb(index)


def build_module(initial_g: int) -> bytes:
    # 1. Type section: type 0 = () -> i32, type 1 = (i32) -> ()
    type_payload = uleb(2)
    type_payload += b"\x60" + uleb(0) + uleb(1) + b"\x7f"
    type_payload += b"\x60" + uleb(1) + b"\x7f" + uleb(0)

    # 3. Function section: func 0 uses type 0, func 1 uses type 1.
    func_payload = uleb(2) + uleb(0) + uleb(1)

    # 6. Global section: one mutable i32 global initialized to the factory value.
    global_payload = uleb(1) + b"\x7f\x01" + b"\x41" + sleb(initial_g) + b"\x0b"

    # 7. Export section: g (global 0), get_g (func 0), set_g (func 1).
    export_payload = (
        uleb(3)
        + export_entry("g", 0x03, 0)
        + export_entry("get_g", 0x00, 0)
        + export_entry("set_g", 0x00, 1)
    )

    # 10. Code section.
    get_body = b"\x00" + b"\x23\x00" + b"\x0b"          # local decls 0; global.get 0; end
    set_body = b"\x00" + b"\x20\x00" + b"\x24\x00" + b"\x0b"  # local.get 0; global.set 0; end
    code_payload = (
        uleb(2)
        + uleb(len(get_body)) + get_body
        + uleb(len(set_body)) + set_body
    )

    return (
        WASM_MAGIC
        + section(1, type_payload)
        + section(3, func_payload)
        + section(6, global_payload)
        + section(7, export_payload)
        + section(10, code_payload)
    )


def main() -> int:
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    out_dir = os.path.join(root, "wasm")
    os.makedirs(out_dir, exist_ok=True)
    for gen, initial in (("gen1", 3), ("gen2", 17)):
        blob = build_module(initial)
        path = os.path.join(out_dir, f"calibrator-{gen}.wasm")
        with open(path, "wb") as fh:
            fh.write(blob)
        print(f"{os.path.relpath(path, root)}: {len(blob)} bytes, g initial = {initial}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
