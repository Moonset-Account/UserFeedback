# claimcheck — claim eligibility for a cloakroom custody handover

A small, dependency-free Python 3.11 module that decides, **from ticket metadata
only**, whether a piece in a cloakroom (展馆寄存柜) may be handed over at the claim
window when the operator changed and two kinds of paper circulate:

* the **original ticket** (原票) issued by the outgoing operator, and
* a later **custody ticket** (托管票 / 补票) issued by the current operator for a
  specific subset of the items.

The module answers three questions at once, over one shared timeline:

1. which signed handovers (移交) and claims (领取) are **accepted**;
2. for everything refused, **why** (a stable reason code plus a specific detail);
3. who owns each piece in the **final inventory** (最终库存归属).

There is no network access, no I/O outside files you pass in, and no
third-party dependency.

## The rules it encodes

* **Explicit listing defines coverage.** A replacement (补票) only ever speaks for
  the items it lists; on every other item the original keeps its force. A claim
  through a ticket for an *unlisted* item is refused with `item_not_listed`.
* **Overlapping validity is allowed, not guessed away.** An original and a
  replacement may both be valid for the same item. Both papers can be presented;
  the item's physical capacity (`count`) is the arbiter, so the two tickets can
  never hand out more pieces than physically exist. The overlap is reported as an
  informational `overlapping_validity` mismatch.
* **Supersession is scoped and reversible.** A ticket recorded as `superseded`
  by `superseded_by` yields to its successor **only on the items the successor
  lists**. Revoking the successor puts the original back in force.
* **Revocation only releases the unissued remainder.** Pieces already handed over
  or collected stay consumed; revoking a replacement returns only the pieces it
  never issued, and the original resumes ownership of whatever physical capacity
  is left.
* **Holder and agent share one count.** The owner and an 领取代理 act on the same
  ticket, so they draw on one shared remaining count. A per-token `pieces` limit
  is an extra cap on that pool, never a second pool.
* **Claims are all-or-nothing.** A claim larger than the free count is refused
  with `count_exhausted`; the caller collects the remainder in a later event,
  which is what makes interleaved hand-outs auditable.

## Install / run

Python 3.11.6, standard library only. From the repository root:

```bash
# run the test suite
python3 -m unittest discover -s tests -v

# audit a case file (JSON on stdout)
python3 -m claimcheck case.json --pretty
python3 -m claimcheck case.json claims.json --pretty   # claims in a separate file
```

`python3 -m claimcheck` exits `0` on a clean audit and `1` if the case is
malformed (the structural error is written to stderr). It reads only the paths
you pass and writes nothing.

## Public API

Everything below is re-exported from `claimcheck`.

### Building a case

| name | meaning |
| --- | --- |
| `parse_case(mapping) -> CustodyCase` | Build and validate a case from a JSON-shaped mapping. |
| `load_case(path) -> CustodyCase` | Same, reading a local JSON file. |
| `CustodyCase` | Validated case; also `.to_dict()`, `.validate()`, `.item_ids()`, `.ticket_ids()`, `.claimant_ids()`, `.tickets_for(item)`, `.claimable`-style queries. |
| `ScopeItem(item_id, count=None)` | One custody-scope entry; `capacity` is `count` or 1. |
| `Ticket(ticket_id, kind, pieces, covered_items, status, holder, …)` | A ticket and its lifecycle. |
| `TransferRecord(...)` / `Claim(...)` / `EntitlementRule(...)` | The other inputs. |
| `StructureError`, `ClaimError` | Raised on malformed input, before anything is decided; `StructureError.code` is a stable string. |

### Checking claims

| name | meaning |
| --- | --- |
| `check_claims(case, claims) -> CaseResult` | Run the case's transfers and the given claims on one timeline. |
| `check_claim(case, claim) -> ClaimResult` | Check one claim after the recorded transfers. |
| `claimable(case, claimant, token)` | Items and free piece counts a token could claim from scratch. |
| `find_mismatches(case)` | Static consistency findings with no claims applied. |
| `describe_failures(result)` | One human-readable line per refusal. |
| `status_at(ticket, seq)`, `effective_status(case, ticket_id, item_id, seq)`, `effective_ticket(case, item_id, seq)`, `operative_tickets(case, ledger, item_id, seq)`, `end_sequence(case)` | Ticket-lifecycle and precedence helpers. |

### Reading a result

`CaseResult` exposes:

* `.accepted` — accepted handovers **and** claims in timeline order;
* `.accepted_claims` / `.accepted_transfers` / `.rejected_…`;
* `.reasons()` — `(kind, id, code, detail)` for every refusal;
* `.inventory` — per item: capacity, handed over, claimed, remaining, owning
  ticket and holder, state (`available` / `exhausted` / `sealed`), `claimed_by`,
  `handed_to`;
* `.ownership` — the final inventory ownership per item;
* `.tickets` — per ticket: declared, issued, claimed, remaining, status;
* `.mismatches` — static findings (`overlapping_validity`, `overdeclared_ticket`,
  `uncovered_item`, `sealed_remainder`, …);
* `.to_dict()` — the whole thing as JSON-serialisable data.

### Input shape

```jsonc
{
  "items":    [{"item_id": "coat", "count": 4}, {"item_id": "camera"}],
  "tickets": [
    {"ticket_id": "orig", "kind": "original", "holder": "cloakroom",
     "covered_items": ["coat", "camera"]},
    {"ticket_id": "repl", "kind": "replacement", "holder": "cloakroom",
     "covered_items": ["coat"], "pieces": 3, "issued_at": 5,
     "status": "revoked", "revoked_at": 10}
  ],
  "transfers": [
    {"transfer_id": "h1", "from_party": "counter", "to_party": "cloakroom",
     "ticket_id": "orig", "items": {"coat": 1}, "sequence": 1,
     "accepted": true, "from_signed": true, "to_signed": true}
  ],
  "entitlements": [
    {"ticket_id": "orig", "subject": "alice", "token": "own-a", "role": "owner"},
    {"ticket_id": "orig", "subject": "bob", "token": "agt-b", "role": "agent"},
    {"ticket_id": "repl", "subject": "alice", "token": "own-a", "role": "owner"}
  ],
  "claims": [
    {"claim_id": "k1", "claimant": "alice", "token": "own-a",
     "ticket_id": "repl", "items": {"coat": 1}, "sequence": 6}
  ]
}
```

Notes on the shape:

* `items` values may be `{"item_id": ...}` objects, `{"id": n}` maps, plain id
  strings, or `[id, n]` pairs.
* `count` defaults to 1; `pieces` defaults to the summed capacity of the
  ticket's `covered_items`.
* An `original` with no `covered_items` covers the whole scope; a `replacement`
  must list what it replaces (`replacement_without_items` otherwise).
* `revoked_at` / `superseded_at` admit the status; without them the declared
  `status` holds from the start of the timeline.
* A claim without `sequence` runs after every recorded event, in input order.

### Refusal reason codes

`unknown_claimant`, `not_authorized_for_ticket`, `token_mismatch`,
`unknown_ticket`, `ticket_revoked`, `ticket_superseded`, `ticket_not_issued`,
`missing_signature`, `transfer_not_accepted`, `empty_transfer`, `empty_claim`,
`item_not_in_scope`, `item_not_listed`, `count_exhausted`,
`token_limit_exceeded`, `bad_quantity`.

## Worked example

`examples/sample_case.py` holds one complete synthetic case. To print the audit:

```bash
python3 -m examples.export_case > sample.json
python3 -m claimcheck sample.json --pretty
```

It produces: `h1` accepted, `h2` refused for `missing_signature`, `k1`,`k2`,`k4`
accepted, `k3` refused for `count_exhausted`, `k5` for `item_not_listed`, `k6`
for `ticket_revoked`, `k7` accepted; the final owner of the remaining camera is
the original ticket.

## Verification scope

`python3 -m unittest discover -s tests -v` runs 111 tests (all synthetic; no
network, no fixtures read from outside the repo):

| file | what it proves |
| --- | --- |
| `tests/test_structure.py` | Malformed metadata is refused with a stable code (duplicate ids, unknown items, bad roles/status/kinds, broken references, invalid counts/timelines, supersession cycles). |
| `tests/test_claim_basics.py` | Authorisation, explicit coverage, capacity and declared-piece caps, transfer signing, `claimable`, empty claims, default sequencing. |
| `tests/test_claim_structure.py` | Claim-list structure errors (unknown item, duplicate claim id, missing fields) and lifecycle refusals (not yet issued, superseded, unknown ticket). |
| `tests/test_revocation.py` | Revocation arithmetic: only never-issued pieces come back, collected pieces stay collected, the original resumes ownership, capacity beats a paper's declaration. |
| `tests/test_interleaving.py` | The cases called out by the brief: overlapping validity on one item, two claimants interleaving, one shared owner/agent pool, partial claims followed by revocation (only the unissued remainder returns), scoped supersession, sealed remainders. |
| `tests/test_audit_output.py` | Accepted-event ordering, refusal reasons and details, ownership/leftover consistency, JSON export, mismatch findings, file loading, per-token budgets. |
| `tests/test_headline_scenario.py` | End-to-end acceptance of the headline scenario: accepted handovers, reasons, final inventory ownership, and order-independence given explicit sequences. |
| `tests/test_invariants.py` | Seeded generated cases: capacity is never oversold, no ticket issues more than it declares, accepted allocations match the ledger, every refusal has a registered reason, runs are deterministic. |
| `tests/test_cli.py` | The `python3 -m claimcheck` endpoint on the packaged example, including malformed input. |

What is **not** covered by tests: nothing is asserted about real ticket formats,
OCR, or external identity systems — the module deliberately works from the
metadata shape above only.
