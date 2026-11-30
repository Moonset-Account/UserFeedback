"""Claim eligibility for a cloakroom custody handover.

The showcase cloakroom (展馆寄存柜) changed operator.  At the claim window two
kinds of paper can be presented:

* an **original ticket** (原票) issued by the outgoing operator, and
* a **custody ticket** (托管票, a 补票) issued later by the current operator
  for a specific subset of the items.

This module decides, from ticket metadata only, whether a claim may be honoured,
which handovers and claims were accepted, why the rest were refused, and who
owns each piece of the final inventory.  It performs no I/O of its own.

The four inputs
---------------
``items`` -- the item-by-item custody scope (逐件保管范围).  One entry per
physical item id; ``count`` lets an id stand for several pieces (default 1).
This is the hard physical capacity.

``tickets`` -- each ticket has ``kind`` (``original`` / ``replacement``),
``pieces`` (每份票声明的可领取件数) and ``covered_items`` (the items it
explicitly lists).  ``pieces`` defaults to the summed capacity of the covered
items.  Optional ``issued_at`` / ``revoked_at`` / ``superseded_at`` /
``superseded_by`` put the ticket on the timeline.

``transfers`` -- handovers signed by both sides (双方签认的移交).  A transfer
moves pieces out of the claim pool to a holding party and consumes the ticket's
pieces.  An unsigned or formally rejected transfer moves nothing.  Transfers
and claims share one timeline ordered by ``sequence``.

``entitlements`` -- who may claim against a ticket: its holder and any
领取代理, each presenting their own ``token``.  The holder and the agent act on
the *same ticket*, so they draw from one shared remaining count.

Rules
-----
1. **Explicit listing defines coverage.**  A replacement ticket only ever
   speaks for the items it lists; on every other item the original keeps its
   force.  A claim through a ticket on an unlisted item is refused with
   ``item_not_listed``.
2. **Validity may overlap and is accepted.**  When an original and a
   replacement are both valid for the same item (no supersession recorded, or
   the replacement never superseded the original), both may be presented.  The
   item's physical ``count`` is the arbiter: every issued or collected piece
   consumes it, so interleaved claims through both papers cannot over-issue.
   The overlap is reported as the informational ``overlapping_validity``
   mismatch.
3. **Supersession is scoped and reversible.**  A ticket recorded as
   ``superseded`` by ``superseded_by`` yields to its successor only on the
   items the successor itself lists.  Revoking the successor puts the original
   back in force.
4. **Revocation only releases the unissued remainder.**  Pieces already
   transferred or collected stay consumed; revoking a replacement returns only
   the pieces it never handed out, and the original becomes valid again for
   whatever physical capacity is left.
5. **The holder and the agent share one count.**  Both act on the same ticket;
   an optional per-token ``pieces`` limit is an extra cap, never a second pool.
6. **Claims are all-or-nothing.**  A claim asking for more free pieces than
   remain fails with ``count_exhausted``; the caller claims the remainder in a
   later event, which is what makes interleaved hand-outs auditable.

Precedence (which paper the *remaining* pieces are attributed to) is
replacement first, newest issue first, then input order.  It affects the final
inventory ownership and the default ``claimable`` listing, not the right to
claim.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Sequence

# --------------------------------------------------------------------------
# Vocabulary
# --------------------------------------------------------------------------

TICKET_ORIGINAL = "original"
TICKET_REPLACEMENT = "replacement"
TICKET_KINDS = (TICKET_ORIGINAL, TICKET_REPLACEMENT)

STATUS_ACTIVE = "active"
STATUS_SUPERSEDED = "superseded"
STATUS_REVOKED = "revoked"
STATUS_NOT_ISSUED = "not_issued"  # timeline-only, never written in input
TICKET_STATUSES = (STATUS_ACTIVE, STATUS_SUPERSEDED, STATUS_REVOKED)

ROLE_OWNER = "owner"
ROLE_AGENT = "agent"
ROLES = (ROLE_OWNER, ROLE_AGENT)

ACCEPTED = "accepted"
REJECTED = "rejected"

# Refusal reasons.  Stable strings; tests and callers may match on them.
UNKNOWN_CLAIMANT = "unknown_claimant"
NOT_AUTHORIZED_FOR_TICKET = "not_authorized_for_ticket"
TOKEN_MISMATCH = "token_mismatch"
UNKNOWN_TICKET = "unknown_ticket"
TICKET_REVOKED = "ticket_revoked"
TICKET_SUPERSEDED = "ticket_superseded"
TICKET_NOT_ISSUED = "ticket_not_issued"
MISSING_SIGNATURE = "missing_signature"
TRANSFER_NOT_ACCEPTED = "transfer_not_accepted"
EMPTY_TRANSFER = "empty_transfer"
EMPTY_CLAIM = "empty_claim"
ITEM_NOT_IN_SCOPE = "item_not_in_scope"
ITEM_NOT_LISTED = "item_not_listed"
COUNT_EXHAUSTED = "count_exhausted"
TOKEN_LIMIT_EXCEEDED = "token_limit_exceeded"
BAD_QUANTITY = "bad_quantity"

# Structural problem codes, raised as StructureError.
STRUCTURE_ERRORS = (
    "corrupt_record",
    "missing_field",
    "bad_field",
    "duplicate_id",
    "duplicate_item",
    "unknown_item",
    "broken_reference",
    "invalid_count",
    "invalid_role",
    "invalid_status",
    "invalid_kind",
    "invalid_sequence",
    "invalid_timeline",
    "conflicting_token_limit",
    "duplicate_authorization",
    "replacement_without_items",
    "superseded_cycle",
)

SEVERITY_INFO = "info"
SEVERITY_WARN = "warn"
SEVERITY_ERROR = "error"

# Inventory states.
STATE_AVAILABLE = "available"
STATE_EXHAUSTED = "exhausted"
STATE_SEALED = "sealed"


class ClaimError(ValueError):
    """Malformed case input.  Nothing is claimed when this is raised."""


class StructureError(ClaimError):
    """A structural problem with a case, carrying a stable ``code``."""

    def __init__(self, code: str, detail: str):
        if code not in STRUCTURE_ERRORS:
            raise AssertionError(f"unregistered structure code: {code}")
        self.code = code
        self.detail = detail
        super().__init__(f"{code}: {detail}")


# --------------------------------------------------------------------------
# Records
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class ScopeItem:
    """One item id in the custody scope, standing for ``capacity`` pieces."""

    item_id: str
    count: int | None = None
    note: str = ""

    @property
    def capacity(self) -> int:
        return 1 if self.count is None else self.count


@dataclass(frozen=True)
class Ticket:
    """A ticket and the pieces it declares claimable."""

    ticket_id: str
    kind: str
    pieces: int
    covered_items: tuple[str, ...] = ()
    status: str = STATUS_ACTIVE
    holder: str = ""
    issued_at: int | None = None
    revoked_at: int | None = None
    superseded_at: int | None = None
    superseded_by: str | None = None
    note: str = ""

    def covers(self, item_id: str) -> bool:
        return item_id in self.covered_items


@dataclass(frozen=True)
class TransferRecord:
    """A handover document signed by both sides."""

    transfer_id: str
    from_party: str
    to_party: str
    ticket_id: str
    items: tuple[tuple[str, int], ...]
    sequence: int
    accepted: bool = True
    from_signed: bool = True
    to_signed: bool = True
    note: str = ""

    @property
    def quantity(self) -> int:
        return sum(qty for _, qty in self.items)


@dataclass(frozen=True)
class EntitlementRule:
    """Who may claim against ``ticket_id``, under which token."""

    ticket_id: str
    subject: str
    token: str
    role: str = ROLE_OWNER
    pieces: int | None = None
    note: str = ""


@dataclass(frozen=True)
class Claim:
    """One claim event at the window."""

    claim_id: str
    claimant: str
    token: str
    ticket_id: str
    items: tuple[tuple[str, int], ...]
    sequence: int | None = None
    note: str = ""

    @property
    def quantity(self) -> int:
        return sum(qty for _, qty in self.items)


# --------------------------------------------------------------------------
# Case
# --------------------------------------------------------------------------


@dataclass
class CustodyCase:
    """A validated custody case, reusable for queries and audits."""

    items: list[ScopeItem]
    tickets: list[Ticket]
    transfers: list[TransferRecord]
    rules: list[EntitlementRule]
    source: str = ""

    _item_index: dict[str, ScopeItem] = field(init=False, default_factory=dict, repr=False, compare=False)
    _ticket_index: dict[str, Ticket] = field(init=False, default_factory=dict, repr=False, compare=False)
    _coverage: dict[str, list[Ticket]] = field(init=False, default_factory=dict, repr=False, compare=False)
    _rules: dict[tuple[str, str, str], EntitlementRule] = field(
        init=False, default_factory=dict, repr=False, compare=False
    )

    def __post_init__(self) -> None:
        self.reindex()

    def reindex(self) -> None:
        self._item_index = {item.item_id: item for item in self.items}
        self._ticket_index = {ticket.ticket_id: ticket for ticket in self.tickets}
        self._coverage = {item.item_id: [] for item in self.items}
        for ticket in self.tickets:
            for item_id in ticket.covered_items:
                self._coverage.setdefault(item_id, []).append(ticket)
        self._rules = {
            (rule.subject, rule.token, rule.ticket_id): rule for rule in self.rules
        }

    # -- construction -----------------------------------------------------
    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "CustodyCase":
        return parse_case(data)

    def validate(self) -> None:
        _validate(self.items, self.tickets, self.transfers, self.rules)

    # -- queries ----------------------------------------------------------
    def item(self, item_id: str) -> ScopeItem:
        return self._item_index[item_id]

    def ticket(self, ticket_id: str) -> Ticket | None:
        return self._ticket_index.get(ticket_id)

    def item_ids(self) -> list[str]:
        return [item.item_id for item in self.items]

    def ticket_ids(self) -> list[str]:
        return [ticket.ticket_id for ticket in self.tickets]

    def claimant_ids(self) -> list[str]:
        seen: dict[str, None] = {}
        for rule in self.rules:
            seen.setdefault(rule.subject, None)
        return list(seen)

    def tickets_for(self, item_id: str) -> list[Ticket]:
        """Tickets whose explicit coverage includes ``item_id``, in input order."""

        return list(self._coverage.get(item_id, ()))

    def rule_for(self, subject: str, token: str, ticket_id: str) -> EntitlementRule | None:
        return self._rules.get((subject, token, ticket_id))

    def rules_for_subject(self, subject: str) -> list[EntitlementRule]:
        return [rule for rule in self.rules if rule.subject == subject]

    def token_piece_limit(self, token: str, ticket_id: str) -> int | None:
        limits = {
            rule.pieces
            for rule in self.rules
            if rule.token == token and rule.ticket_id == ticket_id and rule.pieces is not None
        }
        return min(limits) if limits else None

    def holder_of(self, ticket_id: str) -> str:
        ticket = self.ticket(ticket_id)
        return ticket.holder if ticket else ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "items": [
                {"item_id": i.item_id, "count": i.count, "note": i.note} for i in self.items
            ],
            "tickets": [
                {
                    "ticket_id": t.ticket_id,
                    "kind": t.kind,
                    "pieces": t.pieces,
                    "covered_items": list(t.covered_items),
                    "status": t.status,
                    "holder": t.holder,
                    "issued_at": t.issued_at,
                    "revoked_at": t.revoked_at,
                    "superseded_at": t.superseded_at,
                    "superseded_by": t.superseded_by,
                    "note": t.note,
                }
                for t in self.tickets
            ],
            "transfers": [
                {
                    "transfer_id": tr.transfer_id,
                    "from_party": tr.from_party,
                    "to_party": tr.to_party,
                    "ticket_id": tr.ticket_id,
                    "items": [{"item_id": i, "quantity": q} for i, q in tr.items],
                    "sequence": tr.sequence,
                    "accepted": tr.accepted,
                    "from_signed": tr.from_signed,
                    "to_signed": tr.to_signed,
                    "note": tr.note,
                }
                for tr in self.transfers
            ],
            "entitlements": [
                {
                    "ticket_id": r.ticket_id,
                    "subject": r.subject,
                    "token": r.token,
                    "role": r.role,
                    "pieces": r.pieces,
                    "note": r.note,
                }
                for r in self.rules
            ],
        }


# --------------------------------------------------------------------------
# Parsing / validation
# --------------------------------------------------------------------------


def parse_case(data: Mapping[str, Any]) -> CustodyCase:
    """Build and validate a :class:`CustodyCase` from a JSON-shaped mapping."""

    return _build_case(data, source="<mapping>")


def load_case(path: str) -> CustodyCase:
    """Read a case from a local JSON file."""

    with open(path, "r", encoding="utf-8") as handle:
        return _build_case(json.load(handle), source=path)


def _require(mapping: Mapping[str, Any], key: str, where: str) -> Any:
    if key not in mapping:
        raise StructureError("missing_field", f"{where}: missing {key!r}")
    return mapping[key]


def _as_str(value: Any, where: str, key: str) -> str:
    if not isinstance(value, str) or not value:
        raise StructureError("bad_field", f"{where}: {key} must be a non-empty string")
    return value


def _as_bool(value: Any, where: str, key: str) -> bool:
    if not isinstance(value, bool):
        raise StructureError("bad_field", f"{where}: {key} must be a bool")
    return value


def _as_seq(value: Any, where: str, key: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise StructureError("invalid_sequence", f"{where}: {key} must be an int >= 0")
    return value


def _as_opt_seq(value: Any, where: str, key: str) -> int | None:
    if value is None:
        return None
    return _as_seq(value, where, key)


def _as_count(value: Any, where: str, key: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise StructureError("invalid_count", f"{where}: {key} must be an int >= 0")
    return value


def _as_positive_or_none(value: Any, where: str, key: str) -> int | None:
    if value is None:
        return None
    result = _as_count(value, where, key)
    if result < 1:
        raise StructureError("invalid_count", f"{where}: {key} must be None or an int >= 1")
    return result


def _parse_items(raw: Any, where: str) -> tuple[tuple[str, int], ...]:
    """Normalize ``items`` from a mapping, a list of ids, or a list of pairs."""

    if isinstance(raw, Mapping):
        pairs = list(raw.items())
    elif isinstance(raw, (list, tuple)):
        pairs = []
        for entry in raw:
            if isinstance(entry, str):
                pairs.append((entry, 1))
            elif isinstance(entry, Mapping):
                item_id = entry.get("item_id", entry.get("item"))
                if item_id is None:
                    raise StructureError("bad_field", f"{where}: item entry lacks item_id")
                pairs.append((item_id, entry.get("quantity", 1)))
            elif isinstance(entry, (list, tuple)) and len(entry) == 2:
                pairs.append((entry[0], entry[1]))
            else:
                raise StructureError("corrupt_record", f"{where}: bad item entry {entry!r}")
    else:
        raise StructureError("corrupt_record", f"{where}: items must be a mapping or list")

    out: list[tuple[str, int]] = []
    seen: set[str] = set()
    for item_id, qty in pairs:
        if not isinstance(item_id, str) or not item_id:
            raise StructureError("bad_field", f"{where}: item id must be a non-empty string")
        if item_id in seen:
            raise StructureError("duplicate_item", f"{where}: {item_id!r} listed twice")
        seen.add(item_id)
        if isinstance(qty, bool) or not isinstance(qty, int) or qty < 1:
            raise StructureError(
                "bad_field", f"{where}: quantity for {item_id!r} must be an int >= 1"
            )
        out.append((item_id, qty))
    return tuple(out)


def _read_items(raw_list: Any, where: str) -> list[ScopeItem]:
    if not isinstance(raw_list, (list, tuple)):
        raise StructureError("corrupt_record", f"{where}: items must be a list")
    items: list[ScopeItem] = []
    for index, raw in enumerate(raw_list):
        w = f"{where}.items[{index}]"
        if not isinstance(raw, Mapping):
            raise StructureError("corrupt_record", f"{w}: must be a mapping")
        item_id = _as_str(_require(raw, "item_id", w), w, "item_id")
        count = _as_positive_or_none(raw.get("count"), w, "count")
        note = raw.get("note", "")
        if not isinstance(note, str):
            raise StructureError("bad_field", f"{w}: note must be a string")
        items.append(ScopeItem(item_id, count, note))
    return items


def _read_tickets(raw_list: Any, where: str, all_item_ids: Sequence[str]) -> list[Ticket]:
    if not isinstance(raw_list, (list, tuple)):
        raise StructureError("corrupt_record", f"{where}: tickets must be a list")
    tickets: list[Ticket] = []
    for index, raw in enumerate(raw_list):
        w = f"{where}.tickets[{index}]"
        if not isinstance(raw, Mapping):
            raise StructureError("corrupt_record", f"{w}: must be a mapping")
        ticket_id = _as_str(_require(raw, "ticket_id", w), w, "ticket_id")
        kind = _as_str(_require(raw, "kind", w), w, "kind")
        if kind not in TICKET_KINDS:
            raise StructureError("invalid_kind", f"{w}: kind {kind!r} not in {TICKET_KINDS}")

        if "covered_items" in raw:
            covered_raw = raw["covered_items"]
            if not isinstance(covered_raw, (list, tuple)):
                raise StructureError("bad_field", f"{w}: covered_items must be a list")
            covered: list[str] = []
            for item_id in covered_raw:
                if not isinstance(item_id, str) or not item_id:
                    raise StructureError(
                        "bad_field", f"{w}: covered item must be a non-empty string"
                    )
                if item_id in covered:
                    raise StructureError("duplicate_id", f"{w}: item {item_id!r} covered twice")
                covered.append(item_id)
        elif kind == TICKET_ORIGINAL:
            # An original without an explicit list covers the whole scope; a
            # replacement must list exactly what it replaces.
            covered = list(all_item_ids)
        else:
            raise StructureError(
                "replacement_without_items",
                f"{w}: replacement ticket {ticket_id!r} must explicitly list covered_items",
            )

        pieces = raw.get("pieces")
        if pieces is None:
            pieces = -1  # sentinel: default to covered capacity after validation
        else:
            pieces = _as_count(pieces, w, "pieces")
        status = raw.get("status", STATUS_ACTIVE)
        if status not in TICKET_STATUSES:
            raise StructureError(
                "invalid_status", f"{w}: status {status!r} not in {TICKET_STATUSES}"
            )
        holder = raw.get("holder", "")
        if not isinstance(holder, str):
            raise StructureError("bad_field", f"{w}: holder must be a string")
        issued_at = _as_opt_seq(raw.get("issued_at"), w, "issued_at")
        revoked_at = _as_opt_seq(raw.get("revoked_at"), w, "revoked_at")
        superseded_at = _as_opt_seq(raw.get("superseded_at"), w, "superseded_at")
        superseded_by = raw.get("superseded_by")
        if superseded_by is not None:
            superseded_by = _as_str(superseded_by, w, "superseded_by")
        note = raw.get("note", "")
        if not isinstance(note, str):
            raise StructureError("bad_field", f"{w}: note must be a string")
        tickets.append(
            Ticket(
                ticket_id=ticket_id,
                kind=kind,
                pieces=pieces,
                covered_items=tuple(covered),
                status=status,
                holder=holder,
                issued_at=issued_at,
                revoked_at=revoked_at,
                superseded_at=superseded_at,
                superseded_by=superseded_by,
                note=note,
            )
        )
    return tickets


def _read_transfers(raw_list: Any, where: str) -> list[TransferRecord]:
    if not isinstance(raw_list, (list, tuple)):
        raise StructureError("corrupt_record", f"{where}: transfers must be a list")
    transfers: list[TransferRecord] = []
    for index, raw in enumerate(raw_list):
        w = f"{where}.transfers[{index}]"
        if not isinstance(raw, Mapping):
            raise StructureError("corrupt_record", f"{w}: must be a mapping")
        transfer_id = _as_str(_require(raw, "transfer_id", w), w, "transfer_id")
        from_party = _as_str(_require(raw, "from_party", w), w, "from_party")
        to_party = _as_str(_require(raw, "to_party", w), w, "to_party")
        ticket_id = _as_str(_require(raw, "ticket_id", w), w, "ticket_id")
        items = _parse_items(_require(raw, "items", w), w)
        sequence = _as_seq(_require(raw, "sequence", w), w, "sequence")
        accepted = _as_bool(raw.get("accepted", True), w, "accepted")
        from_signed = _as_bool(raw.get("from_signed", True), w, "from_signed")
        to_signed = _as_bool(raw.get("to_signed", True), w, "to_signed")
        note = raw.get("note", "")
        if not isinstance(note, str):
            raise StructureError("bad_field", f"{w}: note must be a string")
        transfers.append(
            TransferRecord(
                transfer_id=transfer_id,
                from_party=from_party,
                to_party=to_party,
                ticket_id=ticket_id,
                items=items,
                sequence=sequence,
                accepted=accepted,
                from_signed=from_signed,
                to_signed=to_signed,
                note=note,
            )
        )
    return transfers


def _read_rules(raw_list: Any, where: str) -> list[EntitlementRule]:
    if not isinstance(raw_list, (list, tuple)):
        raise StructureError("corrupt_record", f"{where}: entitlements must be a list")
    rules: list[EntitlementRule] = []
    for index, raw in enumerate(raw_list):
        w = f"{where}.entitlements[{index}]"
        if not isinstance(raw, Mapping):
            raise StructureError("corrupt_record", f"{w}: must be a mapping")
        ticket_id = _as_str(_require(raw, "ticket_id", w), w, "ticket_id")
        subject = _as_str(_require(raw, "subject", w), w, "subject")
        token = _as_str(_require(raw, "token", w), w, "token")
        role = raw.get("role", ROLE_OWNER)
        if role not in ROLES:
            raise StructureError("invalid_role", f"{w}: role {role!r} not in {ROLES}")
        pieces = _as_positive_or_none(raw.get("pieces"), w, "pieces")
        note = raw.get("note", "")
        if not isinstance(note, str):
            raise StructureError("bad_field", f"{w}: note must be a string")
        rules.append(EntitlementRule(ticket_id, subject, token, role, pieces, note))
    return rules


def _build_case(data: Mapping[str, Any], source: str) -> CustodyCase:
    if not isinstance(data, Mapping):
        raise StructureError("corrupt_record", "case must be a mapping")
    items = _read_items(data.get("items", []), "case")
    item_capacity = {item.item_id: item.capacity for item in items}
    tickets = _read_tickets(data.get("tickets", []), "case", list(item_capacity))
    transfers = _read_transfers(data.get("transfers", []), "case")
    rules = _read_rules(data.get("entitlements", data.get("rules", [])), "case")

    tickets = _fill_ticket_defaults(tickets, item_capacity)
    tickets = _derive_ticket_timeline(tickets)
    _validate(items, tickets, transfers, rules)
    return CustodyCase(items=items, tickets=tickets, transfers=transfers, rules=rules, source=source)


def _fill_ticket_defaults(
    tickets: Sequence[Ticket], item_capacity: Mapping[str, int]
) -> list[Ticket]:
    """Default ``pieces`` to the capacity of the items the ticket covers."""

    out: list[Ticket] = []
    for ticket in tickets:
        if ticket.pieces >= 0:
            out.append(ticket)
            continue
        default = sum(item_capacity.get(item_id, 0) for item_id in ticket.covered_items)
        out.append(_replace(ticket, pieces=default))
    return out


def _derive_ticket_timeline(tickets: Sequence[Ticket]) -> list[Ticket]:
    """Fill a missing ``superseded_at`` from the successor's ``issued_at``."""

    by_id = {ticket.ticket_id: ticket for ticket in tickets}
    out: list[Ticket] = []
    for ticket in tickets:
        superseded_at = ticket.superseded_at
        if superseded_at is None and ticket.superseded_by is not None:
            successor = by_id.get(ticket.superseded_by)
            if successor is not None and successor.issued_at is not None:
                superseded_at = successor.issued_at
        out.append(
            ticket
            if superseded_at == ticket.superseded_at
            else _replace(ticket, superseded_at=superseded_at)
        )
    return out


def _replace(ticket: Ticket, **changes: Any) -> Ticket:
    values = {
        "ticket_id": ticket.ticket_id,
        "kind": ticket.kind,
        "pieces": ticket.pieces,
        "covered_items": ticket.covered_items,
        "status": ticket.status,
        "holder": ticket.holder,
        "issued_at": ticket.issued_at,
        "revoked_at": ticket.revoked_at,
        "superseded_at": ticket.superseded_at,
        "superseded_by": ticket.superseded_by,
        "note": ticket.note,
    }
    values.update(changes)
    return Ticket(**values)


def _validate(
    items: Sequence[ScopeItem],
    tickets: Sequence[Ticket],
    transfers: Sequence[TransferRecord],
    rules: Sequence[EntitlementRule],
) -> None:
    item_ids: set[str] = set()
    for item in items:
        if item.item_id in item_ids:
            raise StructureError("duplicate_id", f"item {item.item_id!r} declared twice")
        item_ids.add(item.item_id)

    ticket_ids: set[str] = set()
    for ticket in tickets:
        if ticket.ticket_id in ticket_ids:
            raise StructureError("duplicate_id", f"ticket {ticket.ticket_id!r} declared twice")
        ticket_ids.add(ticket.ticket_id)

    for ticket in tickets:
        if not ticket.covered_items:
            raise StructureError(
                "bad_field", f"ticket {ticket.ticket_id!r}: covered_items must not be empty"
            )
        for item_id in ticket.covered_items:
            if item_id not in item_ids:
                raise StructureError(
                    "unknown_item",
                    f"ticket {ticket.ticket_id!r} covers unknown item {item_id!r}",
                )
        if ticket.pieces < 0:
            raise StructureError("invalid_count", f"ticket {ticket.ticket_id!r}: pieces < 0")
        if ticket.superseded_by is not None:
            if ticket.superseded_by not in ticket_ids:
                raise StructureError(
                    "broken_reference",
                    f"ticket {ticket.ticket_id!r} superseded_by unknown ticket "
                    f"{ticket.superseded_by!r}",
                )
            if ticket.superseded_by == ticket.ticket_id:
                raise StructureError(
                    "superseded_cycle",
                    f"ticket {ticket.ticket_id!r} cannot supersede itself",
                )
            if ticket.status != STATUS_SUPERSEDED:
                raise StructureError(
                    "invalid_timeline",
                    f"ticket {ticket.ticket_id!r} has superseded_by but status "
                    f"{ticket.status!r}",
                )
        if ticket.superseded_at is not None and ticket.status != STATUS_SUPERSEDED:
            raise StructureError(
                "invalid_timeline",
                f"ticket {ticket.ticket_id!r} has superseded_at but status {ticket.status!r}",
            )
        if ticket.revoked_at is not None and ticket.status != STATUS_REVOKED:
            raise StructureError(
                "invalid_timeline",
                f"ticket {ticket.ticket_id!r} has revoked_at but status {ticket.status!r}",
            )
        if ticket.issued_at is not None:
            for key in ("revoked_at", "superseded_at"):
                other = getattr(ticket, key)
                if other is not None and ticket.issued_at > other:
                    raise StructureError(
                        "invalid_timeline",
                        f"ticket {ticket.ticket_id!r}: issued_at after {key}",
                    )

    _check_supersession_cycles(tickets)

    seen_transfers: set[str] = set()
    for transfer in transfers:
        if transfer.transfer_id in seen_transfers:
            raise StructureError(
                "duplicate_id", f"transfer {transfer.transfer_id!r} declared twice"
            )
        seen_transfers.add(transfer.transfer_id)
        if transfer.ticket_id not in ticket_ids:
            raise StructureError(
                "broken_reference",
                f"transfer {transfer.transfer_id!r} references unknown ticket "
                f"{transfer.ticket_id!r}",
            )
        for item_id, _ in transfer.items:
            if item_id not in item_ids:
                raise StructureError(
                    "unknown_item",
                    f"transfer {transfer.transfer_id!r} references unknown item {item_id!r}",
                )

    seen_rules: set[tuple[str, str, str]] = set()
    token_limits: dict[tuple[str, str], int] = {}
    for rule in rules:
        if rule.ticket_id not in ticket_ids:
            raise StructureError(
                "broken_reference",
                f"entitlement for {rule.subject!r} references unknown ticket "
                f"{rule.ticket_id!r}",
            )
        key = (rule.subject, rule.token, rule.ticket_id)
        if key in seen_rules:
            raise StructureError(
                "duplicate_authorization",
                f"subject {rule.subject!r} listed twice for ticket {rule.ticket_id!r}",
            )
        seen_rules.add(key)
        if rule.pieces is not None:
            limit_key = (rule.token, rule.ticket_id)
            previous = token_limits.get(limit_key)
            if previous is not None and previous != rule.pieces:
                raise StructureError(
                    "conflicting_token_limit",
                    f"token {rule.token!r} has conflicting piece limits "
                    f"{previous} and {rule.pieces} on ticket {rule.ticket_id!r}",
                )
            token_limits[limit_key] = rule.pieces


def _check_supersession_cycles(tickets: Sequence[Ticket]) -> None:
    links = {
        ticket.ticket_id: ticket.superseded_by
        for ticket in tickets
        if ticket.superseded_by is not None
    }
    for start in links:
        seen: list[str] = []
        node: str | None = start
        while node is not None and node in links:
            if node in seen:
                raise StructureError(
                    "superseded_cycle",
                    "supersession chain loops: " + " -> ".join(seen + [node]),
                )
            seen.append(node)
            node = links[node]


# --------------------------------------------------------------------------
# Ticket lifecycle
# --------------------------------------------------------------------------


def status_at(ticket: Ticket, sequence: int) -> str:
    """Declared ticket status as of ``sequence``, without restoration.

    ``issued_at`` delays activation.  When the matching timestamp is absent,
    the declared status holds from the start of the timeline.
    """

    if ticket.issued_at is not None and sequence < ticket.issued_at:
        return STATUS_NOT_ISSUED
    if ticket.status == STATUS_REVOKED:
        if ticket.revoked_at is None or sequence >= ticket.revoked_at:
            return STATUS_REVOKED
    if ticket.status == STATUS_SUPERSEDED:
        if ticket.superseded_at is None or sequence >= ticket.superseded_at:
            return STATUS_SUPERSEDED
    return STATUS_ACTIVE


def effective_status(case: CustodyCase, ticket_id: str, item_id: str, sequence: int) -> str:
    """Status of ``ticket_id`` *for one item* as of ``sequence``.

    Supersession only binds the items the successor actually lists: a
    replacement replaces exactly what it names, so a superseded original stays
    in force for every other item.  If the successor is revoked, the original
    returns to active for its remaining capacity.
    """

    ticket = case.ticket(ticket_id)
    if ticket is None:
        return STATUS_NOT_ISSUED
    if item_id not in ticket.covered_items:
        return STATUS_NOT_ISSUED

    status = status_at(ticket, sequence)
    seen: set[str] = {ticket_id}
    while status == STATUS_SUPERSEDED:
        successor_id = ticket.superseded_by
        if successor_id is None:
            return STATUS_SUPERSEDED
        successor = case.ticket(successor_id)
        if successor is None:
            return STATUS_SUPERSEDED
        if item_id not in successor.covered_items:
            # the successor does not replace this item; this ticket still owns it
            return STATUS_ACTIVE
        successor_status = status_at(successor, sequence)
        if successor_status == STATUS_REVOKED:
            # withdrawn replacement: only its unissued pieces come back, which
            # the capacity ledger already accounts for
            return STATUS_ACTIVE
        if successor_status == STATUS_ACTIVE or successor_status == STATUS_NOT_ISSUED:
            return STATUS_SUPERSEDED
        if successor.ticket_id in seen:
            return STATUS_SUPERSEDED
        seen.add(successor.ticket_id)
        ticket = successor
    return status


_STATUS_REASON = {
    STATUS_REVOKED: TICKET_REVOKED,
    STATUS_SUPERSEDED: TICKET_SUPERSEDED,
    STATUS_NOT_ISSUED: TICKET_NOT_ISSUED,
}


def _precedence_key(case: CustodyCase, ticket: Ticket) -> tuple[int, int, int]:
    position = next(
        (index for index, candidate in enumerate(case.tickets) if candidate.ticket_id == ticket.ticket_id),
        len(case.tickets),
    )
    return (
        0 if ticket.kind == TICKET_REPLACEMENT else 1,
        -(ticket.issued_at if ticket.issued_at is not None else -1),
        position,
    )


def effective_ticket(case: CustodyCase, item_id: str, sequence: int) -> tuple[Ticket | None, str]:
    """Preferred ticket for ``item_id`` at ``sequence`` (metadata view).

    An active replacement that explicitly lists the item is preferred;
    otherwise the first active original covering it.  Preference is for
    reporting and attribution only: overlapping tickets are all valid and the
    physical capacity arbitrates.

    ``None`` means no ticket is valid for the item at all; the note says why.
    """

    covering = case.tickets_for(item_id)
    if not covering:
        return None, "not_covered"

    active = [
        t for t in covering
        if effective_status(case, t.ticket_id, item_id, sequence) == STATUS_ACTIVE
    ]
    replacements = [t for t in active if t.kind == TICKET_REPLACEMENT]
    if replacements:
        replacements.sort(key=lambda t: _precedence_key(case, t))
        return replacements[-1], "replacement"

    originals = [t for t in active if t.kind == TICKET_ORIGINAL]
    if originals:
        return originals[0], "original"

    kinds = {t.kind for t in covering}
    if kinds == {TICKET_REPLACEMENT}:
        return None, "replacement_only"
    if any(t.kind == TICKET_ORIGINAL for t in covering):
        if any(
            t.kind == TICKET_ORIGINAL
            and effective_status(case, t.ticket_id, item_id, sequence) == STATUS_REVOKED
            for t in covering
        ):
            return None, "original_revoked"
        return None, "original_inactive"
    return None, "replacement_inactive"


def operative_tickets(
    case: CustodyCase, ledger: "_Ledger", item_id: str, sequence: int
) -> list[Ticket]:
    """Tickets that may still issue ``item_id`` at ``sequence``, best first.

    A ticket qualifies when it explicitly lists the item, is active for it, and
    has pieces of its own declared count left.  Several may qualify at once:
    that is the accepted overlapping-validity case, arbitrated by the item's
    physical capacity.
    """

    candidates = [
        t for t in case.tickets_for(item_id)
        if t.covers(item_id)
        and effective_status(case, t.ticket_id, item_id, sequence) == STATUS_ACTIVE
        and ledger.ticket_remaining(t.ticket_id) > 0
    ]
    candidates.sort(key=lambda t: _precedence_key(case, t))
    return candidates


# --------------------------------------------------------------------------
# Output records
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Allocation:
    item_id: str
    quantity: int
    ticket_id: str


@dataclass(frozen=True)
class ClaimResult:
    claim_id: str
    sequence: int
    claimant: str
    token: str
    ticket_id: str
    status: str
    requested: tuple[tuple[str, int], ...]
    allocated: tuple[Allocation, ...] = ()
    reason: str | None = None
    detail: str = ""
    remaining: tuple[tuple[str, int], ...] = ()
    note: str = ""

    @property
    def ok(self) -> bool:
        return self.status == ACCEPTED


@dataclass(frozen=True)
class TransferOutcome:
    transfer_id: str
    sequence: int
    ticket_id: str
    from_party: str
    to_party: str
    status: str
    items: tuple[tuple[str, int], ...]
    moved: tuple[Allocation, ...] = ()
    reason: str | None = None
    detail: str = ""
    note: str = ""

    @property
    def ok(self) -> bool:
        return self.status == ACCEPTED


@dataclass(frozen=True)
class InventoryLine:
    item_id: str
    capacity: int
    handed_over: int
    claimed: int
    remaining: int
    ticket_id: str | None
    holder: str
    ticket_kind: str | None
    state: str
    claimed_by: tuple[str, ...] = ()
    handed_to: tuple[str, ...] = ()
    note: str = ""


@dataclass(frozen=True)
class TicketPosition:
    ticket_id: str
    kind: str
    holder: str
    declared: int
    issued: int
    claimed: int
    remaining: int
    status: str
    note: str = ""
    scope: tuple[tuple[str, str], ...] = ()

    def status_for(self, item_id: str) -> str:
        """Effective status of this ticket for one covered item."""

        for scope_item, scope_status in self.scope:
            if scope_item == item_id:
                return scope_status
        return STATUS_NOT_ISSUED

    @property
    def unissued_at_exit(self) -> int:
        """Pieces never issued at all -- for a revoked or superseded ticket these
        are exactly the pieces that return to the original's pool."""

        if self.status == STATUS_ACTIVE:
            return 0
        return self.remaining


@dataclass(frozen=True)
class Mismatch:
    code: str
    severity: str
    message: str
    item_id: str | None = None
    ticket_id: str | None = None


@dataclass
class CaseResult:
    case: CustodyCase
    transfers: list[TransferOutcome]
    claims: list[ClaimResult]
    inventory: dict[str, InventoryLine]
    tickets: dict[str, TicketPosition]
    mismatches: list[Mismatch]

    # -- convenience views -------------------------------------------------
    @property
    def accepted_transfers(self) -> list[TransferOutcome]:
        return [t for t in self.transfers if t.ok]

    @property
    def rejected_transfers(self) -> list[TransferOutcome]:
        return [t for t in self.transfers if not t.ok]

    @property
    def accepted_claims(self) -> list[ClaimResult]:
        return [c for c in self.claims if c.ok]

    @property
    def rejected_claims(self) -> list[ClaimResult]:
        return [c for c in self.claims if not c.ok]

    @property
    def accepted(self) -> list[TransferOutcome | ClaimResult]:
        """Accepted handovers and claims in timeline order (接受的交接)."""

        return sorted(
            self.accepted_transfers + self.accepted_claims,
            key=lambda entry: entry.sequence,
        )

    @property
    def leftover(self) -> dict[str, int]:
        return {item_id: line.remaining for item_id, line in self.inventory.items()}

    @property
    def ownership(self) -> dict[str, dict[str, Any]]:
        """Final inventory ownership per item (最终库存归属)."""

        return {
            item_id: {
                "ticket_id": line.ticket_id,
                "holder": line.holder,
                "ticket_kind": line.ticket_kind,
                "remaining": line.remaining,
                "state": line.state,
            }
            for item_id, line in self.inventory.items()
        }

    def reasons(self) -> list[tuple[str, str, str, str]]:
        """``(kind, id, code, detail)`` for every refusal, in timeline order."""

        out: list[tuple[str, str, str, str]] = []
        for transfer in self.transfers:
            if not transfer.ok:
                out.append(
                    ("transfer", transfer.transfer_id, transfer.reason or "", transfer.detail)
                )
        for claim in self.claims:
            if not claim.ok:
                out.append(("claim", claim.claim_id, claim.reason or "", claim.detail))
        return out

    def to_dict(self) -> dict[str, Any]:
        return {
            "transfers": [
                {
                    "transfer_id": t.transfer_id,
                    "sequence": t.sequence,
                    "ticket_id": t.ticket_id,
                    "to_party": t.to_party,
                    "status": t.status,
                    "reason": t.reason,
                    "detail": t.detail,
                    "items": [{"item_id": i, "quantity": q} for i, q in t.items],
                    "moved": [
                        {"item_id": a.item_id, "quantity": a.quantity, "ticket_id": a.ticket_id}
                        for a in t.moved
                    ],
                }
                for t in self.transfers
            ],
            "claims": [
                {
                    "claim_id": c.claim_id,
                    "sequence": c.sequence,
                    "claimant": c.claimant,
                    "token": c.token,
                    "ticket_id": c.ticket_id,
                    "status": c.status,
                    "reason": c.reason,
                    "detail": c.detail,
                    "requested": [{"item_id": i, "quantity": q} for i, q in c.requested],
                    "allocated": [
                        {"item_id": a.item_id, "quantity": a.quantity, "ticket_id": a.ticket_id}
                        for a in c.allocated
                    ],
                    "remaining": [{"item_id": i, "quantity": q} for i, q in c.remaining],
                }
                for c in self.claims
            ],
            "inventory": [
                {
                    "item_id": line.item_id,
                    "capacity": line.capacity,
                    "handed_over": line.handed_over,
                    "claimed": line.claimed,
                    "remaining": line.remaining,
                    "ticket_id": line.ticket_id,
                    "holder": line.holder,
                    "ticket_kind": line.ticket_kind,
                    "state": line.state,
                    "claimed_by": list(line.claimed_by),
                    "handed_to": list(line.handed_to),
                    "note": line.note,
                }
                for line in self.inventory.values()
            ],
            "tickets": [
                {
                    "ticket_id": p.ticket_id,
                    "kind": p.kind,
                    "holder": p.holder,
                    "declared": p.declared,
                    "issued": p.issued,
                    "claimed": p.claimed,
                    "remaining": p.remaining,
                    "status": p.status,
                    "scope": [
                        {"item_id": item_id, "status": status}
                        for item_id, status in p.scope
                    ],
                }
                for p in self.tickets.values()
            ],
            "ownership": self.ownership,
            "reasons": [
                {"kind": kind, "id": ident, "code": code, "detail": detail}
                for kind, ident, code, detail in self.reasons()
            ],
            "mismatches": [
                {
                    "code": m.code,
                    "severity": m.severity,
                    "message": m.message,
                    "item_id": m.item_id,
                    "ticket_id": m.ticket_id,
                }
                for m in self.mismatches
            ],
        }


# --------------------------------------------------------------------------
# Ledger and engine
# --------------------------------------------------------------------------


class _Ledger:
    """Running counts of issued and claimed pieces for one case."""

    def __init__(self, case: CustodyCase) -> None:
        self.case = case
        self.handed = {item.item_id: 0 for item in case.items}
        self.claimed = {item.item_id: 0 for item in case.items}
        self.issued_on = {ticket.ticket_id: 0 for ticket in case.tickets}
        self.claimed_on = {ticket.ticket_id: 0 for ticket in case.tickets}
        self.token_used: dict[tuple[str, str], int] = {}
        self.handed_to: dict[str, list[str]] = {item.item_id: [] for item in case.items}
        self.claimed_by: dict[str, list[str]] = {item.item_id: [] for item in case.items}

    def capacity(self, item_id: str) -> int:
        return self.case.item(item_id).capacity

    def used(self, item_id: str) -> int:
        return self.handed[item_id] + self.claimed[item_id]

    def free(self, item_id: str) -> int:
        return max(0, self.capacity(item_id) - self.used(item_id))

    def ticket_remaining(self, ticket_id: str) -> int:
        ticket = self.case.ticket(ticket_id)
        assert ticket is not None
        return max(0, ticket.pieces - self.issued_on[ticket_id] - self.claimed_on[ticket_id])

    def token_remaining(self, token: str, ticket_id: str) -> int | None:
        limit = self.case.token_piece_limit(token, ticket_id)
        if limit is None:
            return None
        return max(0, limit - self.token_used.get((token, ticket_id), 0))

    def commit_issue(self, ticket_id: str, item_id: str, qty: int) -> None:
        self.issued_on[ticket_id] += qty
        self.handed[item_id] += qty

    def commit_claim(self, ticket_id: str, item_id: str, qty: int, token: str) -> None:
        self.claimed_on[ticket_id] += qty
        self.claimed[item_id] += qty
        self.token_used[(token, ticket_id)] = (
            self.token_used.get((token, ticket_id), 0) + qty
        )


def _check_line(
    ledger: _Ledger, ticket: Ticket, item_id: str, seq: int, qty: int
) -> tuple[str | None, str]:
    """Refusal for one item line, or ``(None, "")`` when it may proceed."""

    case = ledger.case
    if item_id not in case._item_index:
        return ITEM_NOT_IN_SCOPE, f"item {item_id!r} is not in the custody scope"

    if not ticket.covers(item_id):
        return (
            ITEM_NOT_LISTED,
            f"ticket {ticket.ticket_id!r} ({ticket.kind}) does not list item {item_id!r}",
        )

    status = effective_status(case, ticket.ticket_id, item_id, seq)
    if status != STATUS_ACTIVE:
        return (
            _STATUS_REASON[status],
            f"ticket {ticket.ticket_id!r} is {status} for item {item_id!r} "
            f"at sequence {seq}",
        )

    free = ledger.free(item_id)
    if qty > free:
        return COUNT_EXHAUSTED, f"item {item_id!r} has {free} free piece(s), {qty} requested"

    ticket_left = ledger.ticket_remaining(ticket.ticket_id)
    if qty > ticket_left:
        return (
            COUNT_EXHAUSTED,
            f"ticket {ticket.ticket_id!r} has {ticket_left} piece(s) left of its "
            f"declared {ticket.pieces}, {qty} requested",
        )
    return None, ""


def _reject_claim(
    claim: Claim,
    seq: int,
    code: str,
    detail: str,
    remaining: tuple[tuple[str, int], ...] = (),
) -> ClaimResult:
    return ClaimResult(
        claim_id=claim.claim_id,
        sequence=seq,
        claimant=claim.claimant,
        token=claim.token,
        ticket_id=claim.ticket_id,
        status=REJECTED,
        requested=claim.items,
        reason=code,
        detail=detail,
        remaining=remaining,
        note=claim.note,
    )


def _free_snapshot(ledger: _Ledger, claim: Claim) -> tuple[tuple[str, int], ...]:
    return tuple((item_id, ledger.free(item_id)) for item_id, _ in claim.items)


def _claim_ticket_failure(
    case: CustodyCase, claim: Claim, ticket: Ticket | None
) -> tuple[str, str] | None:
    """Authorisation layer: is this claimant/token entitled to this ticket?"""

    rule = case.rule_for(claim.claimant, claim.token, claim.ticket_id)
    if rule is not None:
        return None
    subject_rules = case.rules_for_subject(claim.claimant)
    if not subject_rules:
        return UNKNOWN_CLAIMANT, f"claimant {claim.claimant!r} has no entitlement in this case"
    if ticket is None:
        return UNKNOWN_TICKET, f"ticket {claim.ticket_id!r} is not recorded in this case"
    same_ticket = [r for r in subject_rules if r.ticket_id == claim.ticket_id]
    if same_ticket:
        return (
            TOKEN_MISMATCH,
            f"token {claim.token!r} is not the token recorded for {claim.claimant!r} "
            f"on ticket {claim.ticket_id!r}",
        )
    return (
        NOT_AUTHORIZED_FOR_TICKET,
        f"{claim.claimant!r} is not authorized for ticket {claim.ticket_id!r}",
    )


def _apply_claim(ledger: _Ledger, claim: Claim, seq: int) -> ClaimResult:
    case = ledger.case

    if not claim.items:
        return _reject_claim(claim, seq, EMPTY_CLAIM, "claim lists no items")

    ticket = case.ticket(claim.ticket_id)
    auth_failure = _claim_ticket_failure(case, claim, ticket)
    if auth_failure is not None:
        return _reject_claim(claim, seq, auth_failure[0], auth_failure[1])
    assert ticket is not None

    for item_id, qty in claim.items:
        if qty < 1:
            return _reject_claim(
                claim, seq, BAD_QUANTITY, f"quantity for {item_id!r} must be >= 1"
            )

    failures: list[tuple[str, str]] = []
    for item_id, qty in claim.items:
        code, detail = _check_line(ledger, ticket, item_id, seq, qty)
        if code is not None:
            failures.append((code, detail))
    budget = ledger.token_remaining(claim.token, claim.ticket_id)
    if budget is not None and claim.quantity > budget:
        failures.append(
            (
                TOKEN_LIMIT_EXCEEDED,
                f"token {claim.token!r} has {budget} piece(s) of its budget left, "
                f"{claim.quantity} requested",
            )
        )
    if failures:
        return _reject_claim(
            claim,
            seq,
            failures[0][0],
            "; ".join(detail for _, detail in failures),
            remaining=_free_snapshot(ledger, claim),
        )

    allocations: list[Allocation] = []
    for item_id, qty in claim.items:
        ledger.commit_claim(ticket.ticket_id, item_id, qty, claim.token)
        ledger.claimed_by[item_id].append(claim.claimant)
        allocations.append(Allocation(item_id, qty, ticket.ticket_id))

    return ClaimResult(
        claim_id=claim.claim_id,
        sequence=seq,
        claimant=claim.claimant,
        token=claim.token,
        ticket_id=claim.ticket_id,
        status=ACCEPTED,
        requested=claim.items,
        allocated=tuple(allocations),
        remaining=_free_snapshot(ledger, claim),
        note=claim.note,
    )


def _apply_transfer(ledger: _Ledger, transfer: TransferRecord) -> TransferOutcome:
    case = ledger.case
    seq = transfer.sequence

    def reject(code: str, detail: str) -> TransferOutcome:
        return TransferOutcome(
            transfer_id=transfer.transfer_id,
            sequence=seq,
            ticket_id=transfer.ticket_id,
            from_party=transfer.from_party,
            to_party=transfer.to_party,
            status=REJECTED,
            items=transfer.items,
            reason=code,
            detail=detail,
            note=transfer.note,
        )

    if not transfer.from_signed or not transfer.to_signed:
        return reject(MISSING_SIGNATURE, "handover is not signed by both sides")
    if not transfer.accepted:
        return reject(TRANSFER_NOT_ACCEPTED, "handover was recorded as not accepted")
    if not transfer.items:
        return reject(EMPTY_TRANSFER, "handover lists no items")

    ticket = case.ticket(transfer.ticket_id)
    if ticket is None:
        return reject(UNKNOWN_TICKET, f"ticket {transfer.ticket_id!r} is not recorded")

    failures: list[tuple[str, str]] = []
    for item_id, qty in transfer.items:
        if qty < 1:
            failures.append((BAD_QUANTITY, f"quantity for {item_id!r} must be >= 1"))
            continue
        code, detail = _check_line(ledger, ticket, item_id, seq, qty)
        if code is not None:
            failures.append((code, detail))
    if failures:
        return reject(failures[0][0], "; ".join(detail for _, detail in failures))

    moved: list[Allocation] = []
    for item_id, qty in transfer.items:
        ledger.commit_issue(ticket.ticket_id, item_id, qty)
        ledger.handed_to[item_id].append(transfer.to_party)
        moved.append(Allocation(item_id, qty, ticket.ticket_id))

    return TransferOutcome(
        transfer_id=transfer.transfer_id,
        sequence=seq,
        ticket_id=transfer.ticket_id,
        from_party=transfer.from_party,
        to_party=transfer.to_party,
        status=ACCEPTED,
        items=transfer.items,
        moved=tuple(moved),
        note=transfer.note,
    )


# --------------------------------------------------------------------------
# Public entry points
# --------------------------------------------------------------------------


def check_claims(
    case: CustodyCase,
    claims: Iterable[Claim | Mapping[str, Any]],
    *,
    include_mismatches: bool = True,
) -> CaseResult:
    """Run the case's transfers and ``claims`` on one timeline.

    Events are ordered by ``sequence``; at equal sequence a transfer runs
    before a claim, and otherwise input order is kept.  A claim without
    ``sequence`` runs after every sequenced event, in input order.  Raises
    :class:`StructureError` for an unknown item id or a repeated claim id;
    every other refusal is reported in the result.
    """

    raw_claims: list[Claim] = []
    seen_ids: set[str] = set()
    for index, raw in enumerate(claims):
        claim = raw if isinstance(raw, Claim) else _claim_from_dict(raw, f"claims[{index}]")
        if claim.claim_id in seen_ids:
            raise StructureError("duplicate_id", f"claim {claim.claim_id!r} declared twice")
        seen_ids.add(claim.claim_id)
        for item_id, _ in claim.items:
            if item_id not in case._item_index:
                raise StructureError(
                    "unknown_item", f"claim {claim.claim_id!r}: unknown item {item_id!r}"
                )
        raw_claims.append(claim)

    base = max(
        end_sequence(case) - 1,
        max(
            [t.sequence for t in case.transfers]
            + [c.sequence for c in raw_claims if c.sequence is not None],
            default=-1,
        ),
    ) + 1
    sequenced: list[Claim] = []
    for claim in raw_claims:
        if claim.sequence is None:
            sequenced.append(
                Claim(
                    claim_id=claim.claim_id,
                    claimant=claim.claimant,
                    token=claim.token,
                    ticket_id=claim.ticket_id,
                    items=claim.items,
                    sequence=base,
                    note=claim.note,
                )
            )
            base += 1
        else:
            sequenced.append(claim)

    ledger = _Ledger(case)
    events: list[tuple[int, int, int, str, Any]] = []
    for index, transfer in enumerate(case.transfers):
        events.append((transfer.sequence, 0, index, "transfer", transfer))
    for index, claim in enumerate(sequenced):
        events.append((claim.sequence if claim.sequence is not None else 0, 1, index, "claim", claim))
    events.sort(key=lambda entry: (entry[0], entry[1], entry[2]))

    transfer_outcomes: list[TransferOutcome] = []
    claim_results: list[ClaimResult] = []
    for _, _, _, kind, payload in events:
        if kind == "transfer":
            transfer_outcomes.append(_apply_transfer(ledger, payload))
        else:
            claim_results.append(_apply_claim(ledger, payload, payload.sequence or 0))

    results: dict[str, ClaimResult] = {c.claim_id: c for c in claim_results}
    # keep the caller's order as well as timeline order
    ordered_claims = [results[c.claim_id] for c in sequenced]

    horizon = max(end_sequence(case), max([entry[0] for entry in events], default=-1) + 1)
    inventory = _inventory(case, ledger, horizon)
    positions = _positions(case, ledger, horizon)
    mismatches = _mismatches(case, inventory, positions, horizon) if include_mismatches else []

    return CaseResult(
        case=case,
        transfers=transfer_outcomes,
        claims=ordered_claims,
        inventory=inventory,
        tickets=positions,
        mismatches=mismatches,
    )


def check_claim(case: CustodyCase, claim: Claim | Mapping[str, Any]) -> ClaimResult:
    """Check a single claim after the case's transfers.

    For interleaved claims use :func:`check_claims`; a single claim cannot
    express ``部分领取后撤销补票`` because it has no later event.
    """

    if isinstance(claim, Mapping):
        claim = _claim_from_dict(claim, "claim")
    return check_claims(case, [claim], include_mismatches=False).claims[0]


def end_sequence(case: CustodyCase) -> int:
    """First sequence strictly after every recorded timeline point.

    Timeline points are transfer sequences and the ticket lifecycle timestamps
    (``issued_at`` / ``revoked_at`` / ``superseded_at``).  An unsequenced claim
    is evaluated here, i.e. "as of now".
    """

    points: list[int] = [transfer.sequence for transfer in case.transfers]
    for ticket in case.tickets:
        for value in (ticket.issued_at, ticket.revoked_at, ticket.superseded_at):
            if value is not None:
                points.append(value)
    return max(points, default=-1) + 1


def claimable(case: CustodyCase, claimant: str, token: str) -> list[tuple[str, int]]:
    """Items and free piece counts this claimant/token could claim from scratch.

    Considers only tickets the token is entitled to, evaluated at the end of
    the recorded timeline.  Overlapping tickets share the physical capacity, so
    the result is the largest physically available count, not the sum.
    """

    ledger = _Ledger(case)
    horizon = end_sequence(case)
    out: dict[str, int] = {}
    for rule in case.rules:
        if rule.subject != claimant or rule.token != token:
            continue
        ticket = case.ticket(rule.ticket_id)
        if ticket is None:
            continue
        for item_id in ticket.covered_items:
            if effective_status(case, ticket.ticket_id, item_id, horizon) != STATUS_ACTIVE:
                continue
            free = min(ledger.free(item_id), ledger.ticket_remaining(ticket.ticket_id))
            limit = ledger.token_remaining(token, ticket.ticket_id)
            if limit is not None:
                free = min(free, limit)
            if free > 0:
                out[item_id] = max(out.get(item_id, 0), free)
    return list(out.items())


def find_mismatches(case: CustodyCase) -> list[Mismatch]:
    """Static consistency findings for a case (no claims applied)."""

    ledger = _Ledger(case)
    horizon = end_sequence(case)
    return _mismatches(
        case,
        _inventory(case, ledger, horizon),
        _positions(case, ledger, horizon),
        horizon,
    )


def describe_failures(result: CaseResult) -> str:
    """One line per refusal, or ``no failures``."""

    lines: list[str] = []
    for transfer in result.rejected_transfers:
        lines.append(
            f"transfer {transfer.transfer_id} rejected [{transfer.reason}]: {transfer.detail}"
        )
    for claim in result.rejected_claims:
        lines.append(
            f"claim {claim.claim_id} by {claim.claimant} rejected [{claim.reason}]: {claim.detail}"
        )
    if not lines:
        return "no failures"
    return "\n".join(lines)


def _claim_from_dict(raw: Mapping[str, Any], where: str) -> Claim:
    if not isinstance(raw, Mapping):
        raise StructureError("corrupt_record", f"{where}: must be a mapping")
    claim_id = raw.get("claim_id", raw.get("id"))
    if claim_id is None:
        raise StructureError("missing_field", f"{where}: missing 'claim_id'")
    claim_id = _as_str(claim_id, where, "claim_id")
    claimant = _as_str(_require(raw, "claimant", where), where, "claimant")
    token = _as_str(_require(raw, "token", where), where, "token")
    ticket_id = _as_str(_require(raw, "ticket_id", where), where, "ticket_id")
    items = _parse_items(_require(raw, "items", where), where)
    sequence = raw.get("sequence")
    if sequence is not None:
        sequence = _as_seq(sequence, where, "sequence")
    note = raw.get("note", "")
    if not isinstance(note, str):
        raise StructureError("bad_field", f"{where}: note must be a string")
    return Claim(claim_id, claimant, token, ticket_id, items, sequence, note)


# --------------------------------------------------------------------------
# Result assembly
# --------------------------------------------------------------------------


def _inventory(case: CustodyCase, ledger: _Ledger, horizon: int) -> dict[str, InventoryLine]:
    lines: dict[str, InventoryLine] = {}
    for item in case.items:
        remaining = ledger.free(item.item_id)
        operative = operative_tickets(case, ledger, item.item_id, horizon)
        preferred, note = effective_ticket(case, item.item_id, horizon)
        if operative:
            preferred = operative[0]
            state = STATE_EXHAUSTED if remaining == 0 else STATE_AVAILABLE
            note = "operative" if remaining > 0 else "physically used up"
        elif remaining == 0:
            state = STATE_EXHAUSTED
            note = "physically used up"
        else:
            state = STATE_SEALED
            if preferred is not None and ledger.ticket_remaining(preferred.ticket_id) == 0:
                note = "every valid ticket has used its declared pieces"
        lines[item.item_id] = InventoryLine(
            item_id=item.item_id,
            capacity=item.capacity,
            handed_over=ledger.handed[item.item_id],
            claimed=ledger.claimed[item.item_id],
            remaining=remaining,
            ticket_id=preferred.ticket_id if preferred else None,
            holder=preferred.holder if preferred else "",
            ticket_kind=preferred.kind if preferred else None,
            state=state,
            claimed_by=tuple(dict.fromkeys(ledger.claimed_by[item.item_id])),
            handed_to=tuple(dict.fromkeys(ledger.handed_to[item.item_id])),
            note=note,
        )
    return lines


def _positions(case: CustodyCase, ledger: _Ledger, horizon: int) -> dict[str, TicketPosition]:
    out: dict[str, TicketPosition] = {}
    for ticket in case.tickets:
        scope = tuple(
            (item_id, effective_status(case, ticket.ticket_id, item_id, horizon))
            for item_id in ticket.covered_items
        )
        scope_statuses = {status for _, status in scope}
        if STATUS_ACTIVE in scope_statuses:
            status = STATUS_ACTIVE
        elif STATUS_SUPERSEDED in scope_statuses:
            status = STATUS_SUPERSEDED
        else:
            status = status_at(ticket, horizon)
        out[ticket.ticket_id] = TicketPosition(
            ticket_id=ticket.ticket_id,
            kind=ticket.kind,
            holder=ticket.holder,
            declared=ticket.pieces,
            issued=ledger.issued_on[ticket.ticket_id],
            claimed=ledger.claimed_on[ticket.ticket_id],
            remaining=ledger.ticket_remaining(ticket.ticket_id),
            status=status,
            note=ticket.note,
            scope=scope,
        )
    return out


def _overlap_finding(case: CustodyCase, item_id: str, horizon: int) -> Mismatch | None:
    """Report an item that more than one ticket validly covers at any time.

    The overlap is a metadata fact, not a refusal: it may hold at the end of the
    timeline or have held earlier (e.g. before a revocation).  All timeline
    points are sampled so a brief overlap is still reported.
    """

    covering = case.tickets_for(item_id)
    if len(covering) < 2:
        return None

    points = {horizon}
    for ticket in covering:
        for value in (ticket.issued_at, ticket.revoked_at, ticket.superseded_at):
            if value is not None:
                points.add(value)
                points.add(value + 1)

    for point in sorted(points):
        valid = [
            ticket
            for ticket in covering
            if effective_status(case, ticket.ticket_id, item_id, point) == STATUS_ACTIVE
        ]
        if len(valid) < 2:
            continue
        preferred, _ = effective_ticket(case, item_id, point)
        preferred_id = preferred.ticket_id if preferred else valid[0].ticket_id
        others = [t.ticket_id for t in valid if t.ticket_id != preferred_id]
        return Mismatch(
            "overlapping_validity",
            SEVERITY_INFO,
            f"item {item_id!r} is validly listed on {len(valid)} tickets at "
            f"sequence {point}; {preferred_id!r} is preferred over "
            f"{', '.join(repr(t) for t in others)}, and the physical count arbitrates",
            item_id=item_id,
            ticket_id=preferred_id,
        )
    return None


def _mismatches(
    case: CustodyCase,
    inventory: Mapping[str, InventoryLine],
    positions: Mapping[str, TicketPosition],
    horizon: int,
) -> list[Mismatch]:
    findings: list[Mismatch] = []
    item_capacity = {item.item_id: item.capacity for item in case.items}

    for item in case.items:
        if not case.tickets_for(item.item_id):
            findings.append(
                Mismatch(
                    "uncovered_item",
                    SEVERITY_ERROR,
                    f"item {item.item_id!r} is in the custody scope but no ticket covers it",
                    item_id=item.item_id,
                )
            )

    for ticket in case.tickets:
        capacity = sum(item_capacity.get(i, 0) for i in ticket.covered_items)
        if ticket.pieces > capacity:
            findings.append(
                Mismatch(
                    "overdeclared_ticket",
                    SEVERITY_WARN,
                    f"ticket {ticket.ticket_id!r} declares {ticket.pieces} piece(s) "
                    f"but covers only {capacity}",
                    ticket_id=ticket.ticket_id,
                )
            )
        if ticket.pieces == 0:
            findings.append(
                Mismatch(
                    "empty_ticket",
                    SEVERITY_WARN,
                    f"ticket {ticket.ticket_id!r} declares no claimable pieces",
                    ticket_id=ticket.ticket_id,
                )
            )

    for item in case.items:
        overlap = _overlap_finding(case, item.item_id, horizon)
        if overlap is not None:
            findings.append(overlap)

    for item_id, line in inventory.items():
        if line.state == STATE_SEALED and line.remaining > 0:
            findings.append(
                Mismatch(
                    "sealed_remainder",
                    SEVERITY_WARN,
                    f"item {item_id!r} keeps {line.remaining} piece(s) with no operative "
                    f"ticket ({line.note})",
                    item_id=item_id,
                )
            )

    for ticket_id, position in positions.items():
        if position.remaining > 0 and position.status != STATUS_ACTIVE:
            findings.append(
                Mismatch(
                    "inactive_ticket_with_remainder",
                    SEVERITY_INFO,
                    f"ticket {ticket_id!r} is {position.status}; its "
                    f"{position.remaining} never-issued piece(s) return to the original "
                    f"pool and are no longer claimable through it",
                    ticket_id=ticket_id,
                )
            )
    return findings
