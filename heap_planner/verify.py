"""Rebuild the relocated heap image from a plan and verify reference identity.

The verifier simulates the VM's narrow-reference walk using *only* the
rebuilt bytes plus the plan's metadata (base choices and layout map):

1. Read the signed narrow word stored at ``source_address + slot``.
2. Add it to the source object's chosen base address -> the reached address.
3. For a direct route this must equal the target object's relocated address.
4. For a trampoline route the reached address must be a planned trampoline;
   read the wide pointer stored in that cell and require it to equal the
   target object's relocated address.
5. Optionally read per-object identity cookies and check them.

``check_plan`` performs an independent structural/arithmetic audit of a plan
without touching bytes.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .codec import (
    decode_signed,
    decode_unsigned,
    encode_signed,
    encode_unsigned,
    intervals_overlap,
    is_narrow_reachable,
)
from .model import HeapSpec, Plan, PlanError, validate_spec


@dataclass
class RefVerification:
    ref_id: str
    source: str
    target: str
    ok: bool
    mode: str
    slot: int
    base_id: str
    encoded_bytes_hex: str
    decoded_offset: int
    reached_address: int
    final_address: int
    resolved_object_id: str | None
    detail: str = ""


@dataclass
class VerificationReport:
    ok: bool
    references: list[RefVerification] = field(default_factory=list)
    identity_checks: list[dict] = field(default_factory=list)
    layout_errors: list[str] = field(default_factory=list)

    @property
    def failed(self) -> list[RefVerification]:
        return [r for r in self.references if not r.ok]

    def summary(self) -> str:
        lines = [
            f"verification {'PASSED' if self.ok else 'FAILED'}: "
            f"{len(self.references)} references, "
            f"{len(self.identity_checks)} identity cookies, "
            f"{len(self.layout_errors)} layout errors"
        ]
        for rv in self.references:
            mark = "ok " if rv.ok else "BAD"
            lines.append(
                f"  [{mark}] {rv.ref_id}: {rv.source} -> {rv.target} "
                f"mode={rv.mode} offset={rv.decoded_offset} "
                f"reached=0x{rv.reached_address:x} final=0x{rv.final_address:x} "
                f"resolved={rv.resolved_object_id} {rv.detail}"
            )
        for err in self.layout_errors:
            lines.append(f"  layout-error: {err}")
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# Independent plan audit
# ---------------------------------------------------------------------------

def check_plan(spec: HeapSpec, plan: Plan) -> list[str]:
    """Return a list of structural/arithmetic problems with ``plan`` (empty = valid)."""
    errors: list[str] = []
    try:
        validate_spec(spec)
    except Exception as exc:  # malformed spec is reported through the audit too
        errors.append(f"invalid spec: {exc}")
        return errors

    if set(plan.object_addresses) != {o.id for o in spec.objects}:
        errors.append("object_addresses must contain exactly every object id")
    if set(plan.base_choices) != {o.id for o in spec.objects}:
        errors.append("base_choices must contain exactly every object id")

    heap_start, heap_end = spec.heap_start, spec.heap_end
    intervals: list[tuple[int, int, str]] = []

    for o in spec.objects:
        addr = plan.object_addresses.get(o.id)
        if addr is None:
            continue
        if not isinstance(addr, int) or isinstance(addr, bool):
            errors.append(f"object {o.id!r}: address must be an int")
            continue
        end = addr + o.size
        if addr < heap_start or end > heap_end:
            errors.append(
                f"object {o.id!r}: [0x{addr:x},0x{end:x}) outside heap "
                f"[0x{heap_start:x},0x{heap_end:x})"
            )
        if addr % o.alignment != 0:
            errors.append(
                f"object {o.id!r}: address 0x{addr:x} not aligned to {o.alignment}"
            )
        if o.fixed_address is not None and addr != o.fixed_address:
            errors.append(
                f"object {o.id!r}: fixed at 0x{o.fixed_address:x} but plan "
                f"places it at 0x{addr:x}"
            )
        intervals.append((addr, end, f"object:{o.id}"))

    for i, (s1, e1, label1) in enumerate(intervals):
        for s2, e2, label2 in intervals[i + 1 :]:
            if intervals_overlap(s1, e1, s2, e2):
                errors.append(f"overlap between {label1} and {label2}")

    tramp_by_id = {t.id: t for t in plan.trampolines}
    tramp_intervals: list[tuple[int, int, str]] = []
    for t in plan.trampolines:
        end = t.address + t.size
        if t.address < heap_start or end > heap_end:
            errors.append(
                f"trampoline {t.id}: [0x{t.address:x},0x{end:x}) outside heap"
            )
        if t.address % t.alignment != 0:
            errors.append(
                f"trampoline {t.id}: address not aligned to {t.alignment}"
            )
        if t.target not in plan.object_addresses:
            errors.append(f"trampoline {t.id}: unknown target {t.target!r}")
        if t.pointer_offset + t.wide_bits // 8 > t.size:
            errors.append(f"trampoline {t.id}: wide pointer exceeds cell size")
        tramp_intervals.append((t.address, end, f"tramp:{t.id}"))

    for ts, te, tlabel in tramp_intervals:
        for os_, oe, olabel in intervals:
            if intervals_overlap(ts, te, os_, oe):
                errors.append(f"trampoline {tlabel} overlaps {olabel}")
    for i, (s1, e1, l1) in enumerate(tramp_intervals):
        for s2, e2, l2 in tramp_intervals[i + 1 :]:
            if intervals_overlap(s1, e1, s2, e2):
                errors.append(f"trampolines {l1} and {l2} overlap")

    # Routes must match spec refs and the arithmetic must be right.
    spec_refs = {r.id: r for r in spec.refs}
    if {r.ref_id for r in plan.routes} != set(spec_refs):
        errors.append("routes must cover exactly every input reference id")

    served: dict[str, list[str]] = {t.id: [] for t in plan.trampolines}
    for route in plan.routes:
        r = spec_refs.get(route.ref_id)
        if r is None:
            errors.append(f"route for unknown ref {route.ref_id!r}")
            continue
        if (route.source, route.target, route.slot) != (
            r.source,
            r.target,
            r.slot,
        ):
            errors.append(f"route {route.ref_id}: source/target/slot mismatch")
        base = next((b for b in spec.bases if b.id == route.base_id), None)
        if base is None:
            errors.append(f"route {route.ref_id}: unknown base {route.base_id!r}")
            continue
        if plan.base_choices.get(r.source) != route.base_id:
            errors.append(
                f"route {route.ref_id}: base {route.base_id!r} differs from "
                f"object {r.source!r} choice {plan.base_choices.get(r.source)!r}"
            )
        obj = next((o for o in spec.objects if o.id == r.source), None)
        if obj is not None and r.slot + base.bits // 8 > obj.size:
            errors.append(f"route {route.ref_id}: slot+narrow width exceeds source size")

        expected_reach = plan.object_addresses.get(r.target)
        if route.mode == "direct":
            if route.trampoline_id is not None:
                errors.append(f"route {route.ref_id}: direct route has trampoline id")
            if route.reach_address != expected_reach:
                errors.append(f"route {route.ref_id}: reach address != target address")
            if expected_reach is not None:
                off = expected_reach - base.base
                if off != route.encoded_offset:
                    errors.append(f"route {route.ref_id}: encoded offset mismatch")
                if not is_narrow_reachable(expected_reach, base.base, base.bits):
                    errors.append(f"route {route.ref_id}: claimed direct but out of range")
        elif route.mode == "trampoline":
            tid = route.trampoline_id
            tp = tramp_by_id.get(tid) if tid else None
            if tp is None:
                errors.append(f"route {route.ref_id}: missing trampoline {tid!r}")
                continue
            if tp.target != r.target:
                errors.append(
                    f"route {route.ref_id}: trampoline targets {tp.target!r} "
                    f"but ref targets {r.target!r}"
                )
            served[tid].append(route.ref_id)
            if route.reach_address != tp.address:
                errors.append(f"route {route.ref_id}: reach address != tramp address")
            off = tp.address - base.base
            if off != route.encoded_offset:
                errors.append(f"route {route.ref_id}: encoded offset mismatch")
            if not is_narrow_reachable(tp.address, base.base, base.bits):
                errors.append(
                    f"route {route.ref_id}: trampoline not reachable from chosen base"
                )
        else:
            errors.append(f"route {route.ref_id}: unknown mode {route.mode!r}")

    for t in plan.trampolines:
        if sorted(served.get(t.id, [])) != sorted(t.served_refs):
            errors.append(
                f"trampoline {t.id}: served_refs {t.served_refs} does not match "
                f"routes {served.get(t.id, [])}"
            )

    # Identity cookies must not share bytes with narrow reference slots of the
    # same object, otherwise the rebuilt image cannot carry both faithfully.
    for o in spec.objects:
        if o.identity is None:
            continue
        id_lo = o.identity_offset
        id_hi = id_lo + len(o.identity)
        for route in plan.routes:
            if route.source != o.id:
                continue
            w = route.narrow_bits // 8
            slot_lo, slot_hi = route.slot, route.slot + w
            if slot_lo < id_hi and id_lo < slot_hi:
                errors.append(
                    f"object {o.id!r}: identity cookie [{id_lo},{id_hi}) "
                    f"overlaps ref {route.ref_id!r} slot [{slot_lo},{slot_hi})"
                )

    expected_bytes = sum(t.size for t in plan.trampolines)
    if plan.trampoline_bytes != expected_bytes:
        errors.append("plan.trampoline_bytes does not match sum of trampoline sizes")
    if plan.trampoline_count != len(plan.trampolines):
        errors.append("plan.trampoline_count does not match trampoline list")

    return errors


def assert_plan_valid(spec: HeapSpec, plan: Plan) -> None:
    errors = check_plan(spec, plan)
    if errors:
        raise PlanError("plan consistency check failed:\n  - " + "\n  - ".join(errors))


# ---------------------------------------------------------------------------
# Image construction
# ---------------------------------------------------------------------------

def build_relocated_image(
    spec: HeapSpec,
    plan: Plan,
    *,
    fill: int | None = None,
) -> bytearray:
    """Materialize the relocated heap as a ``heap_size`` byte image.

    Writes identity cookies, trampoline wide pointers and every narrow
    reference word exactly as the plan encodes them.
    """
    assert_plan_valid(spec, plan)
    fill_value = 0xCC if fill is None else fill
    if not 0 <= fill_value <= 0xFF:
        raise ValueError("fill must be a byte in [0, 255]")
    image = bytearray([fill_value]) * spec.heap_size

    def put(addr: int, data: bytes, what: str) -> None:
        start = addr - spec.heap_start
        end = start + len(data)
        if start < 0 or end > len(image):
            raise PlanError(f"{what} write at 0x{addr:x} + {len(data)} escapes heap image")
        image[start:end] = data

    # 1) Object identity cookies (object bytes that travel with the object).
    for o in spec.objects:
        if o.identity is not None:
            addr = plan.object_addresses[o.id] + o.identity_offset
            put(addr, bytes(o.identity), f"identity cookie for {o.id}")

    # 2) Trampoline wide pointers to the relocated target objects.
    for t in plan.trampolines:
        target_addr = plan.object_addresses[t.target]
        wide = encode_unsigned(target_addr, t.wide_bits, spec.endian)
        put(t.address + t.pointer_offset, wide, f"wide pointer in {t.id}")

    # 3) All narrow reference words, rebuilt from the relocated layout.
    for route in plan.routes:
        base = spec.base(route.base_id)
        word = encode_signed(route.encoded_offset, base.bits, spec.endian)
        src_addr = plan.object_addresses[route.source]
        put(src_addr + route.slot, word, f"narrow ref {route.ref_id}")

    return image


# ---------------------------------------------------------------------------
# Byte-level verification
# ---------------------------------------------------------------------------

def verify_relocation(
    spec: HeapSpec,
    plan: Plan,
    image: bytearray | bytes | None = None,
) -> VerificationReport:
    """Rebuild (if needed) and walk every reference from the bytes.

    Returns a :class:`VerificationReport`; ``report.ok`` is True iff every
    reference resolves to the same target object id recorded in the spec and
    every identity cookie matches.
    """
    layout_errors = check_plan(spec, plan)
    report = VerificationReport(
        ok=not layout_errors, layout_errors=layout_errors
    )

    if image is None:
        image = build_relocated_image(spec, plan)
    if len(image) != spec.heap_size:
        report.ok = False
        report.layout_errors.append(
            f"image length {len(image)} != heap_size {spec.heap_size}"
        )
        return report

    addr_to_object = dict(plan.object_addresses)
    object_id_at_address = {addr: oid for oid, addr in addr_to_object.items()}
    tramp_by_addr = {t.address: t for t in plan.trampolines}

    def read(abs_addr: int, length: int, what: str) -> bytes:
        start = abs_addr - spec.heap_start
        if start < 0 or start + length > len(image):
            raise PlanError(f"{what} read at 0x{abs_addr:x} escapes heap image")
        return bytes(image[start : start + length])

    for route in plan.routes:
        base = spec.base(route.base_id)
        width = base.bits // 8
        src_addr = plan.object_addresses[route.source]
        raw = read(src_addr + route.slot, width, f"ref {route.ref_id}")
        decoded = decode_signed(raw, base.bits, spec.endian)
        reached = base.base + decoded

        expected_target_addr = plan.object_addresses[route.target]
        final_address = reached
        resolved_id: str | None = None
        detail = ""
        ok = False

        if route.mode == "direct":
            ok = reached == expected_target_addr
            resolved_id = object_id_at_address.get(reached)
            if not ok:
                detail = (
                    f"direct resolved to 0x{reached:x}, expected target "
                    f"0x{expected_target_addr:x}"
                )
            elif resolved_id != route.target:
                ok = False
                detail = f"address 0x{reached:x} maps to {resolved_id!r}"
        else:
            tp = tramp_by_addr.get(reached)
            if tp is None:
                detail = f"narrow target 0x{reached:x} is not a planned trampoline"
            else:
                wp_raw = read(
                    tp.address + tp.pointer_offset,
                    tp.wide_bits // 8,
                    f"wide pointer {tp.id}",
                )
                final_address = decode_unsigned(wp_raw, tp.wide_bits, spec.endian)
                resolved_id = object_id_at_address.get(final_address)
                ok = (
                    reached == tp.address
                    and final_address == expected_target_addr
                    and resolved_id == route.target
                )
                if not ok:
                    detail = (
                        f"trampoline {tp.id} wide pointer 0x{final_address:x} "
                        f"does not match target 0x{expected_target_addr:x} "
                        f"({route.target})"
                    )

        report.references.append(
            RefVerification(
                ref_id=route.ref_id,
                source=route.source,
                target=route.target,
                ok=ok,
                mode=route.mode,
                slot=route.slot,
                base_id=route.base_id,
                encoded_bytes_hex=raw.hex(),
                decoded_offset=decoded,
                reached_address=reached,
                final_address=final_address,
                resolved_object_id=resolved_id,
                detail=detail,
            )
        )
        if not ok:
            report.ok = False

    # Identity cookies: the object's own relocated bytes still carry its id.
    for o in spec.objects:
        if o.identity is None:
            continue
        addr = plan.object_addresses[o.id]
        raw = read(addr + o.identity_offset, len(o.identity), f"identity {o.id}")
        match = raw == bytes(o.identity)
        report.identity_checks.append(
            {
                "object": o.id,
                "address": addr,
                "ok": match,
                "bytes_hex": raw.hex(),
                "expected_hex": bytes(o.identity).hex(),
            }
        )
        if not match:
            report.ok = False

    return report


@dataclass
class RelocationResult:
    plan: Plan
    image: bytearray
    report: VerificationReport


def relocate_and_verify(spec: HeapSpec, **plan_kwargs) -> RelocationResult:
    """Run :func:`~heap_planner.planner.plan_heap`, rebuild bytes and verify."""
    from .planner import plan_heap

    plan = plan_heap(spec, **plan_kwargs)
    image = build_relocated_image(spec, plan)
    report = verify_relocation(spec, plan, image)
    return RelocationResult(plan=plan, image=image, report=report)
