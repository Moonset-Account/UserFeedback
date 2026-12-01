"""Incremental coordinator: pull shard pages, prove the nucleus prefix, sample.

Correctness of the stopping rule
--------------------------------
Let ``T`` be the exact total weight, known once every shard has served one page
(each page carries ``shard_weight``).  Order the vocabulary by weight
descending, token id ascending, and let ``S`` be the received entries whose
order key is *strictly smaller* than the smallest unread bound published by any
shard.

Every unread entry sorts at or after its own shard's bound, hence at or after
the smallest bound, so ``S`` is exactly the set of global entries above that
bound: no unseen entry can overtake it, and no member of it can be misplaced.
If ``sum(S) >= p * T`` the shortest prefix reaching the threshold ends inside
``S``, so its members are fully known and the coordinator may stop pulling.

Ties never leak in: an entry tied with the unread bound, or any zero-weight
entry, has a key ``>=`` the bound and stays outside ``S`` until it is actually
pulled -- which cannot happen before the threshold is already satisfied by
strictly heavier entries.

Because each shard's bound only moves forward as its pages are consumed, the
global cutoff is monotone and ``S`` only grows; the coordinator feeds received
entries through a min-heap and drains it as the cutoff advances.

Selection maps ``r * prefix_weight`` into the half-open interval
``[cum_i, cum_{i+1})`` of the prefix, exactly as the centralized reference.
"""

from __future__ import annotations

import heapq
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Callable, Iterable

from .shard import OutOfRangeError, ShardTable, StaleVersionError
from .types import (
    CannotSampleError,
    InvalidRequestError,
    Page,
    ProtocolError,
    PullStep,
    TransientShardError,
    as_fraction,
)

FetchFn = Callable[[str, int, int, "int | None"], Page]
OrderKey = tuple[Fraction, int]
_UNKNOWN = object()  # cutoff not yet knowable: some shard is still unseeded


def _ratio(value: Fraction) -> str:
    return f"{value.numerator}/{value.denominator}"


@dataclass(frozen=True)
class PrefixEntry:
    token_id: int
    weight: Fraction
    shard_id: str

    def to_json(self) -> dict[str, object]:
        return {
            "token_id": self.token_id,
            "weight": _ratio(self.weight),
            "shard_id": self.shard_id,
        }


@dataclass(frozen=True)
class UnreadBound:
    """The frontmost unread lower bound at stop time.

    ``token_id is None`` means every shard was read to the end.  Otherwise no
    unread entry sorts before ``(weight, token_id)``, so this is the tightest
    statement the coordinator can make about what it has *not* seen.
    """

    shard_id: str
    weight: Fraction
    token_id: int | None
    unread_entries: int

    def to_json(self) -> dict[str, object]:
        return {
            "shard_id": self.shard_id,
            "weight": _ratio(self.weight),
            "token_id": self.token_id,
            "unread_entries": self.unread_entries,
        }


@dataclass(frozen=True)
class NucleusResult:
    version: int
    probability: Fraction
    random_value: Fraction
    total_weight: Fraction
    threshold: Fraction
    prefix: tuple[PrefixEntry, ...]
    prefix_weight: Fraction
    selected_token: int
    selected_weight: Fraction
    selected_interval: tuple[Fraction, Fraction]
    unread_bound: UnreadBound
    steps: tuple[PullStep, ...]
    pages_fetched: int
    retries: int
    restarts: int
    stops_early: bool

    def to_json(self) -> dict[str, object]:
        return {
            "version": self.version,
            "probability": _ratio(self.probability),
            "random_value": _ratio(self.random_value),
            "total_weight": _ratio(self.total_weight),
            "threshold": _ratio(self.threshold),
            "prefix": [entry.to_json() for entry in self.prefix],
            "prefix_weight": _ratio(self.prefix_weight),
            "selected_token": self.selected_token,
            "selected_weight": _ratio(self.selected_weight),
            "selected_interval": [_ratio(x) for x in self.selected_interval],
            "unread_bound": self.unread_bound.to_json(),
            "pages_fetched": self.pages_fetched,
            "retries": self.retries,
            "restarts": self.restarts,
            "stops_early": self.stops_early,
            "steps": [step.to_json() for step in self.steps],
        }

    def trace_json(self) -> list[dict[str, object]]:
        return [step.to_json() for step in self.steps]

    def render_trace(self) -> str:
        lines = [step.render() for step in self.steps]
        bound = self.unread_bound
        token = "none" if bound.token_id is None else bound.token_id
        lines.append(
            "stop: frontmost unread bound "
            f"shard={bound.shard_id or '-'} weight={bound.weight} token={token}"
        )
        return "\n".join(lines)


@dataclass
class _ShardState:
    next_offset: int = 0
    total_entries: int | None = None
    shard_weight: Fraction | None = None
    bound_weight: Fraction = Fraction(0)
    bound_token: int | None = None
    last_key: OrderKey | None = None
    expected_next_key: OrderKey | None = None
    received_weight: Fraction = Fraction(0)

    @property
    def seeded(self) -> bool:
        return self.total_entries is not None and self.shard_weight is not None

    @property
    def exhausted(self) -> bool:
        return self.total_entries is not None and self.next_offset >= self.total_entries


class _Snapshot:
    """Everything collected for one vocabulary version.  Never mixed."""

    def __init__(self, shard_ids: Iterable[str]) -> None:
        self.shard_ids = tuple(shard_ids)
        self.shards: dict[str, _ShardState] = {sid: _ShardState() for sid in self.shard_ids}
        self._heap: list[tuple[OrderKey, int, Fraction, str]] = []
        self.safe: list[tuple[OrderKey, int, Fraction, str]] = []
        self.safe_sum: Fraction = Fraction(0)
        self._tokens: set[int] = set()

    # -- ingestion ----------------------------------------------------
    def add_page(self, page: Page) -> None:
        state = self.shards[page.shard_id]
        if state.total_entries is not None and page.total_entries != state.total_entries:
            raise ProtocolError(
                f"{page.shard_id}: total_entries changed from {state.total_entries} "
                f"to {page.total_entries} within version {page.version}"
            )
        if state.shard_weight is not None and page.shard_weight != state.shard_weight:
            raise ProtocolError(
                f"{page.shard_id}: shard_weight changed from {state.shard_weight} "
                f"to {page.shard_weight} within version {page.version}"
            )
        if page.offset != state.next_offset:
            raise ProtocolError(
                f"{page.shard_id}: got offset {page.offset}, expected {state.next_offset}"
            )
        if page.returned_weight != sum((e.weight for e in page.entries), Fraction(0)):
            raise ProtocolError(f"{page.shard_id}: returned_weight does not match entries")

        previous_key = state.last_key
        if (
            state.expected_next_key is not None
            and page.entries
            and page.entries[0].sort_key != state.expected_next_key
        ):
            # The page does not continue where the published bound said it
            # would: a different snapshot slipped in.  Refuse to splice.
            raise ProtocolError(
                f"{page.shard_id}: page at offset {page.offset} starts at "
                f"token {page.entries[0].token_id}, but the previous bound "
                "announced a different head"
            )
        for entry in page.entries:
            key = entry.sort_key
            if previous_key is not None and key <= previous_key:
                raise ProtocolError(
                    f"{page.shard_id}: listing not strictly increasing at token {entry.token_id}"
                )
            if entry.token_id in self._tokens:
                raise ProtocolError(f"token {entry.token_id} received more than once")
            previous_key = key
            self._tokens.add(entry.token_id)
            heapq.heappush(self._heap, (key, entry.token_id, entry.weight, page.shard_id))

        state.last_key = previous_key
        state.received_weight += page.returned_weight
        state.total_entries = page.total_entries
        state.shard_weight = page.shard_weight
        state.next_offset = page.next_offset
        state.bound_weight = page.bound_weight
        state.bound_token = page.bound_token

        if state.next_offset > state.total_entries:
            raise ProtocolError(f"{page.shard_id}: page overran the listing")
        if state.exhausted:
            if page.bound_token is not None:
                raise ProtocolError(f"{page.shard_id}: bound reported with no unread entries")
            state.bound_weight = Fraction(0)
            state.bound_token = None
        elif page.bound_token is None:
            raise ProtocolError(f"{page.shard_id}: unread entries but no bound")
        else:
            bound_key: OrderKey = (-page.bound_weight, page.bound_token)
            if previous_key is not None and bound_key < previous_key:
                raise ProtocolError(
                    f"{page.shard_id}: bound {bound_key} is ahead of the last returned entry"
                )
            state.expected_next_key = bound_key
        if state.exhausted:
            state.expected_next_key = None
        if page.has_more != (not state.exhausted):
            raise ProtocolError(f"{page.shard_id}: has_more disagrees with total_entries")
        if not page.entries and not state.exhausted:
            raise ProtocolError(
                f"{page.shard_id}: empty page at offset {page.offset} with unread entries"
            )
        if state.exhausted and state.received_weight != state.shard_weight:
            raise ProtocolError(
                f"{page.shard_id}: returned weight {state.received_weight} does not "
                f"equal the published shard weight {state.shard_weight}"
            )
        self._advance()

    # -- derived state ------------------------------------------------
    def cutoff(self) -> "OrderKey | None | object":
        """Smallest unread bound key; ``None`` when every shard is read.

        While any shard is unseeded its bound is unknown, so nothing can be
        proven yet: the private ``_UNKNOWN`` sentinel is returned instead of
        comparing against a placeholder that might hide a heavier unseen entry.
        """

        if not self.fully_seeded:
            return _UNKNOWN
        best: OrderKey | None = None
        for state in self.shards.values():
            if state.exhausted:
                continue
            key: OrderKey = (-state.bound_weight, state.bound_token)  # type: ignore[arg-type]
            if best is None or key < best:
                best = key
        return best

    def frontmost_unread(self) -> tuple[OrderKey, str] | None:
        best: OrderKey | None = None
        owner = ""
        for shard_id, state in self.shards.items():
            if state.exhausted:
                continue
            key: OrderKey = (-state.bound_weight, state.bound_token)  # type: ignore[arg-type]
            if best is None or key < best:
                best, owner = key, shard_id
        return (best, owner) if best is not None else None

    def _advance(self) -> None:
        cutoff = self.cutoff()
        if cutoff is _UNKNOWN:
            return
        assert cutoff is None or isinstance(cutoff, tuple)
        while self._heap and (cutoff is None or self._heap[0][0] < cutoff):
            item = heapq.heappop(self._heap)
            self.safe.append(item)
            self.safe_sum += item[2]

    def unread_entries(self) -> int:
        return sum(
            (state.total_entries or 0) - state.next_offset
            for state in self.shards.values()
        )

    @property
    def fully_seeded(self) -> bool:
        return all(state.seeded for state in self.shards.values())

    @property
    def total_weight(self) -> Fraction:
        return sum(
            (state.shard_weight for state in self.shards.values()),  # type: ignore[arg-type]
            Fraction(0),
        )

    def shortest_prefix(self, threshold: Fraction) -> list[PrefixEntry]:
        """The global shortest prefix; valid only once ``safe_sum >= threshold``."""

        prefix: list[PrefixEntry] = []
        cumulative = Fraction(0)
        for _, token_id, weight, shard_id in self.safe:
            prefix.append(PrefixEntry(token_id=token_id, weight=weight, shard_id=shard_id))
            cumulative += weight
            if cumulative >= threshold:
                return prefix
        raise ProtocolError("threshold lies beyond the proven prefix")


@dataclass
class _Run:
    shard_ids: tuple[str, ...]
    page_limit: int
    max_restarts: int
    max_pages: int
    max_retries: int
    version: int | None = None
    snapshot: _Snapshot = field(init=False)
    steps: list[PullStep] = field(default_factory=list)
    pages: int = 0
    retries: int = 0
    restarts: int = 0
    event: str | None = None
    retry_streak: int = 0
    p: Fraction = Fraction(1)
    threshold: Fraction | None = None

    def __post_init__(self) -> None:
        self.snapshot = _Snapshot(self.shard_ids)

    def record(self, kind: str, shard_id: str, offset: int, **kw: object) -> None:
        self.steps.append(
            PullStep(step=len(self.steps), shard_id=shard_id, offset=offset, kind=kind, **kw)
        )
        if len(self.steps) > 4 * self.max_pages + 64:
            raise ProtocolError("pull trace exceeded the operation budget")

    def note_progress(self) -> None:
        self.retry_streak = 0


class NucleusCoordinator:
    """Pull shard pages until the nucleus prefix is proven, then sample."""

    def __init__(
        self,
        shards: ShardTable | Iterable | None = None,
        *,
        shard_ids: Iterable[str] | None = None,
        fetch: FetchFn | None = None,
        max_pages: int = 100_000,
        max_restarts: int = 8,
        max_retries: int = 32,
    ) -> None:
        """Build a coordinator.

        Either pass shard objects/table (the local simulator) or, when the
        coordinator is talking to remote shards, pass ``shard_ids`` plus a
        ``fetch`` callable.  In the latter form the coordinator has *only*
        page data and summaries to reason about -- exactly the production
        situation.
        """

        if shards is not None and shard_ids is not None:
            raise InvalidRequestError("pass either shards or shard_ids, not both")
        if shards is not None:
            table = shards if isinstance(shards, ShardTable) else ShardTable(shards)
            self._shard_ids = table.shard_ids
            self._fetch = fetch or table.fetch
        else:
            ids = tuple(shard_ids or ())
            if not ids or len(set(ids)) != len(ids):
                raise InvalidRequestError("shard_ids must be non-empty and unique")
            if fetch is None:
                raise InvalidRequestError("fetch is required when shard_ids are given")
            self._shard_ids = ids
            self._fetch = fetch
        self._max_pages = max_pages
        self._max_restarts = max_restarts
        self._max_retries = max_retries

    # -- public API ---------------------------------------------------
    def sample(
        self,
        version: int,
        probability: object,
        random_value: object,
        *,
        page_limit: int = 4,
    ) -> NucleusResult:
        """Sample one token.

        ``version`` is the vocabulary version the caller believes is current.
        ``probability`` must be in ``(0, 1]`` and ``random_value`` in ``[0, 1)``.
        Any page from a different version discards the whole snapshot; any
        transient failure retries the *same* offset, never advancing twice.
        """

        if not isinstance(version, int) or isinstance(version, bool):
            raise TypeError("version must be an int")
        if version < 0:
            raise InvalidRequestError("version must be non-negative")
        p = as_fraction(probability, field="probability")
        r = as_fraction(random_value, field="random_value")
        if not (0 < p <= 1):
            raise InvalidRequestError("probability must satisfy 0 < p <= 1")
        if not (0 <= r < 1):
            raise InvalidRequestError("random_value must satisfy 0 <= r < 1")
        if not isinstance(page_limit, int) or isinstance(page_limit, bool) or page_limit < 1:
            raise InvalidRequestError("page_limit must be a positive int")

        run = _Run(
            shard_ids=self._shard_ids,
            page_limit=page_limit,
            max_restarts=self._max_restarts,
            max_pages=self._max_pages,
            max_retries=self._max_retries,
            p=p,
            version=version,
        )
        threshold = self._seed(run)

        while run.snapshot.safe_sum < threshold:
            target = run.snapshot.frontmost_unread()
            if target is None:
                raise ProtocolError("all shards exhausted without reaching the threshold")
            _, shard_id = target
            offset = run.snapshot.shards[shard_id].next_offset
            page = self._attempt(run, shard_id, offset)
            if page is None:
                if run.event == "restart":
                    threshold = self._seed(run)
                continue
            self._accept(run, page)

        prefix = run.snapshot.shortest_prefix(threshold)
        prefix_weight = sum((entry.weight for entry in prefix), Fraction(0))
        chosen, interval = _select(prefix, r * prefix_weight)

        target = run.snapshot.frontmost_unread()
        unread_count = run.snapshot.unread_entries()
        if target is None:
            unread = UnreadBound(
                shard_id="", weight=Fraction(0), token_id=None, unread_entries=0
            )
            stop_shard, stop_offset = "", 0
        else:
            (neg_weight, token), shard_id = target
            unread = UnreadBound(
                shard_id=shard_id,
                weight=-neg_weight,
                token_id=token,
                unread_entries=unread_count,
            )
            stop_shard = shard_id
            stop_offset = run.snapshot.shards[shard_id].next_offset

        run.record(
            "stop",
            stop_shard,
            stop_offset,
            version=run.version,
            stop_proven_after=True,
            detail=f"prefix of {len(prefix)} entries, weight={_ratio(prefix_weight)}",
        )
        return NucleusResult(
            version=run.version if run.version is not None else 0,
            probability=p,
            random_value=r,
            total_weight=run.snapshot.total_weight,
            threshold=threshold,
            prefix=tuple(prefix),
            prefix_weight=prefix_weight,
            selected_token=chosen.token_id,
            selected_weight=chosen.weight,
            selected_interval=interval,
            unread_bound=unread,
            steps=tuple(run.steps),
            pages_fetched=run.pages,
            retries=run.retries,
            restarts=run.restarts,
            stops_early=target is not None,
        )

    # -- protocol internals --------------------------------------------
    def _attempt(self, run: _Run, shard_id: str, offset: int) -> Page | None:
        """Fetch one page, absorbing transport and version failures.

        Returns ``None`` when nothing usable arrived.  ``run.event`` then says
        whether the cursor must stay put (``"transient"``/``"lag"``) or the
        whole snapshot must be discarded (``"restart"``).
        """

        run.event = None
        try:
            page = self._fetch(shard_id, offset, run.page_limit, run.version)
        except TransientShardError as exc:
            self._backoff(run)
            run.event = "transient"
            run.retries += 1
            run.record(
                "retry",
                shard_id,
                offset,
                version=run.version,
                error=str(exc),
                detail="cursor unchanged",
            )
            return None
        except StaleVersionError as exc:
            if run.version is not None and exc.current < run.version:
                # The shard has not caught up with the pinned version yet; it
                # must not serve the old one, so wait and ask again.
                self._backoff(run)
                run.event = "lag"
                run.retries += 1
                run.record(
                    "retry",
                    shard_id,
                    offset,
                    version=run.version,
                    error=str(exc),
                    detail=f"shard still at v{exc.current}, waiting for v{run.version}",
                )
                return None
            self._begin_restart(run, exc.current, shard_id, str(exc))
            return None
        except OutOfRangeError as exc:
            raise ProtocolError(str(exc)) from exc

        if run.version is None:
            run.version = page.version
        if page.version != run.version:
            if page.version > run.version:
                self._begin_restart(
                    run,
                    page.version,
                    shard_id,
                    f"page reports v{page.version}, pinned v{run.version}",
                )
            else:
                self._backoff(run)
                run.event = "lag"
                run.retries += 1
                run.record(
                    "retry",
                    shard_id,
                    offset,
                    version=run.version,
                    error=f"stale-version: shard at v{page.version}",
                    detail="cursor unchanged",
                )
            return None
        return page

    def _backoff(self, run: _Run) -> None:
        run.retry_streak += 1
        if run.retry_streak > run.max_retries:
            raise ProtocolError(
                f"no progress after {run.max_retries} consecutive retries "
                f"(pinned version {run.version})"
            )

    def _begin_restart(self, run: _Run, new_version: int, shard_id: str, why: str) -> None:
        run.restarts += 1
        if run.restarts > run.max_restarts:
            raise ProtocolError(f"vocabulary changed more than {run.max_restarts} times")
        old_version = run.version
        run.version = new_version
        run.snapshot = _Snapshot(run.shard_ids)
        run.event = "restart"
        run.retry_streak = 0
        run.threshold = None
        run.record(
            "reset",
            shard_id,
            0,
            version=new_version,
            error="version-change",
            detail=f"discard v{old_version} snapshot ({why})",
        )

    def _accept(self, run: _Run, page: Page) -> None:
        # Decisions use only pages and summaries that already arrived; the
        # coordinator never consults shard-local state here.
        if page.shard_id not in run.snapshot.shards:
            raise ProtocolError(f"page from unknown shard {page.shard_id!r}")
        run.snapshot.add_page(page)
        run.pages += 1
        run.note_progress()

        snapshot = run.snapshot
        if run.threshold is None and snapshot.fully_seeded:
            # First moment the whole vocabulary's weight is known exactly.
            total = snapshot.total_weight
            if total == 0:
                raise CannotSampleError(run.version if run.version is not None else 0)
            run.threshold = run.p * total
        threshold = run.threshold
        proven = (
            threshold is not None
            and snapshot.fully_seeded
            and snapshot.safe_sum >= threshold
        )
        detail = None
        if threshold is not None and snapshot.fully_seeded:
            detail = f"proven={_ratio(snapshot.safe_sum)} threshold={_ratio(threshold)}"
        run.record(
            "page",
            page.shard_id,
            page.offset,
            page_entries=len(page.entries),
            next_offset=page.next_offset,
            version=page.version,
            stop_proven_after=proven,
            detail=detail,
        )
        if run.pages > self._max_pages:
            raise ProtocolError(f"exceeded the {self._max_pages}-page budget")

    def _seed(self, run: _Run) -> Fraction:
        """Read one page from every shard, then return ``p * T``.

        ``p`` is carried on the run so the threshold is fixed the instant the
        last seed page lands, and the proof flag can be attached to that page.
        """

        while True:
            target = next(
                (sid for sid in run.shard_ids if not run.snapshot.shards[sid].seeded),
                None,
            )
            if target is None:
                break
            state = run.snapshot.shards[target]
            page = self._attempt(run, target, state.next_offset)
            if page is None:
                continue
            self._accept(run, page)

        if run.threshold is None:  # pragma: no cover - seeding sets it
            raise AssertionError("seeding finished without a threshold")
        return run.threshold


def _select(
    prefix: list[PrefixEntry], x: Fraction
) -> tuple[PrefixEntry, tuple[Fraction, Fraction]]:
    running = Fraction(0)
    for index, entry in enumerate(prefix):
        nxt = running + entry.weight
        if x < nxt or index == len(prefix) - 1:
            return entry, (running, nxt)
        running = nxt
    raise AssertionError("empty prefix")  # pragma: no cover


def sample_centralized(
    weights: dict[int, object],
    probability: object,
    random_value: object,
) -> dict[str, object]:
    """Reference centralized nucleus sampler over the whole vocabulary.

    Uses the same exact-rational order, threshold and half-open interval
    mapping as the coordinator, so it is the ground truth the distributed pull
    must reproduce bit for bit.
    """

    p = as_fraction(probability, field="probability")
    r = as_fraction(random_value, field="random_value")
    if not (0 < p <= 1):
        raise InvalidRequestError("probability must satisfy 0 < p <= 1")
    if not (0 <= r < 1):
        raise InvalidRequestError("random_value must satisfy 0 <= r < 1")

    converted = [(as_fraction(w, field=f"weight[{t}]"), int(t)) for t, w in weights.items()]
    for weight, _ in converted:
        if weight < 0:
            raise InvalidRequestError("weights must be non-negative")
    ordered = sorted(converted, key=lambda pair: (-pair[0], pair[1]))
    total = sum((weight for weight, _ in ordered), Fraction(0))
    if total == 0:
        raise CannotSampleError(0)
    threshold = p * total

    prefix: list[tuple[int, Fraction]] = []
    cumulative = Fraction(0)
    for weight, token in ordered:
        prefix.append((token, weight))
        cumulative += weight
        if cumulative >= threshold:
            break

    # Independent half-open interval scan over the prefix, written as a plain
    # cumulative walk so a regression in the coordinator's ``_select`` cannot
    # hide behind shared helper code.
    prefix_weight = cumulative
    x = r * prefix_weight
    bounds: list[tuple[Fraction, Fraction]] = []
    running = Fraction(0)
    for _, weight in prefix:
        bounds.append((running, running + weight))
        running += weight
    index = None
    for position, (low, high) in enumerate(bounds):
        if low <= x < high:
            index = position
            break
    if index is None:
        # Reachable only if every weight in the prefix is zero, which the
        # threshold walk above rules out; kept explicit rather than silent.
        index = len(bounds) - 1
    token, chosen_weight = prefix[index]
    return {
        "total_weight": total,
        "threshold": threshold,
        "prefix": prefix,
        "prefix_weight": prefix_weight,
        "selected_token": token,
        "selected_weight": chosen_weight,
        "selected_interval": bounds[index],
    }
