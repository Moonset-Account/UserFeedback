"""Exact-fraction block speculative decoder.

Algorithm (one block, interleaved draft -> verify slots)
-------------------------------------------------------
At the start of a block the confirmed output prefix is ``emitted``.  For
each of ``K`` slots:

1. *Draft proposal*: draw ``u_d`` from the independent ``draft`` band and
   inverse-CDF sample ``d ~ q_draft(· | prefix)`` from the draft tree.
2. *Acceptance*: draw ``u_a`` from the independent ``accept`` band and
   accept ``d`` iff ``u_a <= p_target(d | prefix) / q_draft(d | prefix)``,
   evaluated exactly as ``u_a * q_draft <= p_target``.
   - accepted: append ``d`` to the output; if ``d`` is the terminator the
     whole run stops with early termination; otherwise continue the next
     slot.
   - first rejection: draw from the ``correct`` band and resample one token
     from the positive residual
     ``r(t) = max(p_target(t|prefix) - q_draft(t|prefix), 0)`` (exact
     unnormalized inverse CDF); append that token and end the block.
3. If all ``K`` draft tokens are accepted (without hitting the terminator),
   draw from the ``bonus`` band and sample one extra token from the target
   tree at the prefix ``emitted + K draft tokens``; append it and end the
   block.

The :class:`BlockDecoder` exposes one decision per :meth:`BlockDecoder.step`
call, so a checkpoint can be taken (and later restored) after *any*
decision inside a block.  :meth:`BlockDecoder.run_block` and
:meth:`BlockDecoder.run` are convenience drivers.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .rational import (
    Fraction,
    acceptance_holds,
    as_fraction,
    fraction_ratio,
    inverse_cdf_token,
    sample_residual,
)
from .tapes import (
    PURPOSE_ACCEPT,
    PURPOSE_BONUS,
    PURPOSE_CORRECT,
    PURPOSE_DRAFT,
    Tapes,
)
from .trees import TokenTree

# -- phase constants --------------------------------------------------------

PHASE_IDLE = "idle"  # no block started yet
PHASE_DRAFTING = "drafting"  # next action: draft the next slot
PHASE_PENDING_VERIFY = "pending_verify"  # a draft proposal awaits acceptance
PHASE_PENDING_CORRECT = "pending_correct"  # first rejection awaits residual draw
PHASE_PENDING_BONUS = "pending_bonus"  # all K drafts accepted; bonus target draw
PHASE_BLOCK_DONE = "block_done"  # current block finished; another may start
PHASE_TERMINATED = "terminated"  # terminator emitted; run over

_TERMINAL_PHASES = frozenset({PHASE_TERMINATED})

# Semantic visit-purpose names recorded on every Visit (distinct from the
# short tape-purpose keys ``draft/accept/correct/bonus`` used for cursors).
VISIT_DRAFT_PROPOSAL = "draft_proposal"
VISIT_ACCEPTANCE_CHECK = "acceptance_check"
VISIT_RESIDUAL_CORRECTION = "residual_correction"
VISIT_BONUS_TARGET = "bonus_target"

# Mapping from a recorded visit purpose to the tape band that fed it.
VISIT_PURPOSE_TO_TAPE = {
    VISIT_DRAFT_PROPOSAL: PURPOSE_DRAFT,
    VISIT_ACCEPTANCE_CHECK: PURPOSE_ACCEPT,
    VISIT_RESIDUAL_CORRECTION: PURPOSE_CORRECT,
    VISIT_BONUS_TARGET: PURPOSE_BONUS,
}


class DecoderStateError(RuntimeError):
    """A step was called in a phase where that decision is not valid."""


# -- recorded visits and decision events ------------------------------------


@dataclass(frozen=True)
class Visit:
    """One tree access actually performed by the decoder.

    ``purpose`` is one of ``draft_proposal``, ``acceptance_check``,
    ``residual_correction``, ``bonus_target``.  ``tree`` is the name of the
    tree accessed.  ``prefix`` is the exact conditional prefix queried.
    """

    seq: int
    purpose: str
    tree: str
    prefix: tuple[int, ...]
    slot: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "seq": self.seq,
            "purpose": self.purpose,
            "tree": self.tree,
            "prefix": list(self.prefix),
            "slot": self.slot,
        }

    @classmethod
    def from_dict(cls, data: MappingLike) -> "Visit":
        return cls(
            seq=int(data["seq"]),
            purpose=str(data["purpose"]),
            tree=str(data["tree"]),
            prefix=tuple(int(t) for t in data["prefix"]),
            slot=(None if data.get("slot") is None else int(data["slot"])),
        )


MappingLike = dict[str, Any]


@dataclass(frozen=True)
class DraftProposal:
    slot: int
    token: int
    prefix: tuple[int, ...]
    u: Fraction
    draft_prob: Fraction
    visit_seq: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "slot": self.slot,
            "token": self.token,
            "prefix": list(self.prefix),
            "u": str(self.u),
            "draft_prob": str(self.draft_prob),
            "visit_seq": self.visit_seq,
        }

    @classmethod
    def from_dict(cls, data: MappingLike) -> "DraftProposal":
        return cls(
            slot=int(data["slot"]),
            token=int(data["token"]),
            prefix=tuple(int(t) for t in data["prefix"]),
            u=as_fraction(data["u"]),
            draft_prob=as_fraction(data["draft_prob"]),
            visit_seq=int(data["visit_seq"]),
        )


@dataclass(frozen=True)
class AcceptanceDecision:
    slot: int
    token: int
    prefix: tuple[int, ...]
    u: Fraction
    target_prob: Fraction
    draft_prob: Fraction
    accepted: bool
    ratio: Fraction | None
    visit_seq: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "slot": self.slot,
            "token": self.token,
            "prefix": list(self.prefix),
            "u": str(self.u),
            "target_prob": str(self.target_prob),
            "draft_prob": str(self.draft_prob),
            "accepted": self.accepted,
            "ratio": (str(self.ratio) if self.ratio is not None else None),
            "visit_seq": self.visit_seq,
        }

    @classmethod
    def from_dict(cls, data: MappingLike) -> "AcceptanceDecision":
        ratio = data.get("ratio")
        return cls(
            slot=int(data["slot"]),
            token=int(data["token"]),
            prefix=tuple(int(t) for t in data["prefix"]),
            u=as_fraction(data["u"]),
            target_prob=as_fraction(data["target_prob"]),
            draft_prob=as_fraction(data["draft_prob"]),
            accepted=bool(data["accepted"]),
            ratio=(as_fraction(ratio) if ratio is not None else None),
            visit_seq=int(data["visit_seq"]),
        )


@dataclass(frozen=True)
class CorrectionDecision:
    slot: int
    token: int
    prefix: tuple[int, ...]
    u: Fraction
    residual: dict[int, Fraction] = field(default_factory=dict)
    residual_mass: Fraction = Fraction(0)
    visit_seq: int = -1


@dataclass(frozen=True)
class BonusDecision:
    slot: int
    token: int
    prefix: tuple[int, ...]
    u: Fraction
    target_prob: Fraction
    visit_seq: int


@dataclass(frozen=True)
class DecodeResult:
    """Output of a run / block: word order, visited prefixes, tape cursors."""

    tokens: tuple[int, ...]
    visits: tuple[Visit, ...]
    cursors: dict[str, int]
    phase: str
    stop_reason: str | None
    blocks: int

    @property
    def prefixes(self) -> tuple[tuple[int, ...], ...]:
        """All prefixes actually queried, in visit order."""
        return tuple(v.prefix for v in self.visits)

    def visits_for(self, purpose: str) -> tuple[Visit, ...]:
        return tuple(v for v in self.visits if v.purpose == purpose)

    def to_dict(self) -> dict[str, Any]:
        return {
            "tokens": list(self.tokens),
            "visits": [v.to_dict() for v in self.visits],
            "cursors": dict(self.cursors),
            "phase": self.phase,
            "stop_reason": self.stop_reason,
            "blocks": self.blocks,
        }


# -- checkpoint -------------------------------------------------------------

CHECKPOINT_VERSION = 1


@dataclass
class Checkpoint:
    """JSON-safe snapshot of every bit of decoder state needed to resume."""

    version: int
    emitted: list[int]
    visits: list[dict[str, Any]]
    cursors: dict[str, int]
    phase: str
    block_index: int
    base_len: int
    slot: int
    drafts: list[int]
    stop_reason: str | None
    pending: dict[str, Any] | None
    rejection: dict[str, Any] | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "emitted": list(self.emitted),
            "visits": [dict(v) for v in self.visits],
            "cursors": dict(self.cursors),
            "phase": self.phase,
            "block_index": self.block_index,
            "base_len": self.base_len,
            "slot": self.slot,
            "drafts": list(self.drafts),
            "stop_reason": self.stop_reason,
            "pending": (dict(self.pending) if self.pending is not None else None),
            "rejection": (dict(self.rejection) if self.rejection is not None else None),
        }

    @classmethod
    def from_dict(cls, data: MappingLike) -> "Checkpoint":
        version = int(data.get("version", CHECKPOINT_VERSION))
        if version != CHECKPOINT_VERSION:
            raise ValueError(f"unsupported checkpoint version {version}")
        return cls(
            version=version,
            emitted=[int(t) for t in data["emitted"]],
            visits=[dict(v) for v in data.get("visits", [])],
            cursors={str(k): int(v) for k, v in data.get("cursors", {}).items()},
            phase=str(data["phase"]),
            block_index=int(data.get("block_index", 0)),
            base_len=int(data.get("base_len", 0)),
            slot=int(data.get("slot", 0)),
            drafts=[int(t) for t in data.get("drafts", [])],
            stop_reason=(None if data.get("stop_reason") is None else str(data["stop_reason"])),
            pending=data.get("pending"),
            rejection=data.get("rejection"),
        )

    def to_json(self, *, indent: int | None = 2) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=indent)

    @classmethod
    def from_json(cls, text: str) -> "Checkpoint":
        return cls.from_dict(json.loads(text))


# -- decoder ----------------------------------------------------------------

class BlockDecoder:
    """Stateful exact-rational block speculative decoder.

    Use :meth:`step` for one decision at a time (snapshot after each call),
    or :meth:`run_block` / :meth:`run` for convenience.
    """

    def __init__(
        self,
        target: TokenTree,
        draft: TokenTree,
        draft_len: int,
        terminator: int,
        tapes: Tapes,
    ) -> None:
        if not isinstance(target, TokenTree):
            raise TypeError("target must be a TokenTree")
        if not isinstance(draft, TokenTree):
            raise TypeError("draft must be a TokenTree")
        if not isinstance(tapes, Tapes):
            raise TypeError("tapes must be a Tapes bundle")
        draft_len = int(draft_len)
        if draft_len < 1:
            raise ValueError("draft_len must be >= 1")
        self.target = target
        self.draft = draft
        self.draft_len = draft_len
        self.terminator = int(terminator)
        self.tapes = tapes
        self._reset_state()

    def _reset_state(self) -> None:
        self.emitted: list[int] = []
        self.visits: list[Visit] = []
        self._visit_seq = 0
        self.block_index = 0
        self.base_len = 0
        self.slot = 0
        self.drafts: list[int] = []
        self.phase: str = PHASE_IDLE
        self.stop_reason: str | None = None
        self.pending: DraftProposal | None = None
        self.rejection: AcceptanceDecision | None = None

    # -- introspection ---------------------------------------------------

    @property
    def tokens(self) -> tuple[int, ...]:
        return tuple(self.emitted)

    @property
    def prefixes(self) -> tuple[tuple[int, ...], ...]:
        return tuple(v.prefix for v in self.visits)

    @property
    def cursors(self) -> dict[str, int]:
        return self.tapes.cursors()

    def result(self) -> DecodeResult:
        reason = self.stop_reason if self.stop_reason is not None else self.phase
        return DecodeResult(
            tokens=tuple(self.emitted),
            visits=tuple(self.visits),
            cursors=self.tapes.cursors(),
            phase=self.phase,
            stop_reason=reason,
            blocks=self.block_index,
        )

    def _record(self, purpose: str, tree_name: str, prefix: tuple[int, ...], slot: int | None) -> Visit:
        visit = Visit(
            seq=self._visit_seq,
            purpose=purpose,
            tree=tree_name,
            prefix=tuple(prefix),
            slot=slot,
        )
        self._visit_seq += 1
        self.visits.append(visit)
        return visit

    def _require_phase(self, expected: str) -> None:
        if self.phase != expected:
            raise DecoderStateError(
                f"expected phase {expected!r} but decoder is in phase {self.phase!r} "
                f"(block {self.block_index}, slot {self.slot})"
            )

    # -- block / decision steps ------------------------------------------

    def start_block(self) -> "BlockDecoder":
        """Begin a new block from the current confirmed output prefix."""
        if self.phase == PHASE_TERMINATED:
            raise DecoderStateError("decoder already terminated by the terminator token")
        if self.phase not in (PHASE_IDLE, PHASE_BLOCK_DONE):
            raise DecoderStateError(
                f"cannot start a block while phase is {self.phase!r}; "
                "finish the current block first"
            )
        self.block_index += 1
        self.base_len = len(self.emitted)
        self.slot = 0
        self.drafts = []
        self.pending = None
        self.rejection = None
        self.phase = PHASE_DRAFTING
        return self

    def draft_next(self) -> DraftProposal:
        """Decision 1 of a slot: propose one draft token from the draft tree."""
        self._require_phase(PHASE_DRAFTING)
        prefix = tuple(self.drafts)
        dist = self.draft.distribution(prefix)
        u = self.tapes.draft.draw()
        token = inverse_cdf_token(dist, u)
        q = as_fraction(dist[token])
        visit = self._record(VISIT_DRAFT_PROPOSAL, self.draft.name, prefix, self.slot)
        proposal = DraftProposal(
            slot=self.slot,
            token=int(token),
            prefix=prefix,
            u=u,
            draft_prob=q,
            visit_seq=visit.seq,
        )
        self.pending = proposal
        self.phase = PHASE_PENDING_VERIFY
        return proposal

    def verify_pending(self) -> AcceptanceDecision:
        """Decision 2 of a slot: exact ratio acceptance test."""
        self._require_phase(PHASE_PENDING_VERIFY)
        proposal = self.pending
        assert proposal is not None
        prefix = proposal.prefix
        p = self.target.prob(prefix, proposal.token)
        q = proposal.draft_prob
        u = self.tapes.accept.draw()
        accepted = acceptance_holds(u, p, q)
        ratio = fraction_ratio(p, q)
        visit = self._record(VISIT_ACCEPTANCE_CHECK, self.target.name, prefix, proposal.slot)
        decision = AcceptanceDecision(
            slot=proposal.slot,
            token=proposal.token,
            prefix=prefix,
            u=u,
            target_prob=p,
            draft_prob=q,
            accepted=accepted,
            ratio=ratio,
            visit_seq=visit.seq,
        )
        if accepted:
            self.emitted.append(proposal.token)
            self.drafts.append(proposal.token)
            self.pending = None
            self.rejection = None
            if proposal.token == self.terminator:
                self.phase = PHASE_TERMINATED
                self.stop_reason = "terminator"
                return decision
            self.slot += 1
            if self.slot >= self.draft_len:
                self.phase = PHASE_PENDING_BONUS
            else:
                self.phase = PHASE_DRAFTING
        else:
            self.rejection = decision
            self.pending = None
            self.phase = PHASE_PENDING_CORRECT
        return decision

    def correct(self) -> CorrectionDecision:
        """Decision after the first rejection: resample from positive residual."""
        self._require_phase(PHASE_PENDING_CORRECT)
        rejection = self.rejection
        assert rejection is not None
        prefix = rejection.prefix
        target_dist = self.target.distribution(prefix)
        draft_dist = self.draft.distribution(prefix)
        u = self.tapes.correct.draw()
        token, residual, mass = sample_residual(target_dist, draft_dist, u)
        visit = self._record(VISIT_RESIDUAL_CORRECTION, self.target.name, prefix, rejection.slot)
        correction = CorrectionDecision(
            slot=rejection.slot,
            token=int(token),
            prefix=prefix,
            u=u,
            residual=residual,
            residual_mass=mass,
            visit_seq=visit.seq,
        )
        self.emitted.append(correction.token)
        self.rejection = None
        self.phase = PHASE_TERMINATED if correction.token == self.terminator else PHASE_BLOCK_DONE
        if self.phase == PHASE_TERMINATED:
            self.stop_reason = "terminator"
        return correction

    def bonus(self) -> BonusDecision:
        """Decision after all K drafts pass: one extra target sample."""
        self._require_phase(PHASE_PENDING_BONUS)
        prefix = tuple(self.drafts)
        dist = self.target.distribution(prefix)
        u = self.tapes.bonus.draw()
        token = inverse_cdf_token(dist, u)
        p = as_fraction(dist[token])
        visit = self._record(VISIT_BONUS_TARGET, self.target.name, prefix, self.draft_len)
        bonus = BonusDecision(
            slot=self.draft_len,
            token=int(token),
            prefix=prefix,
            u=u,
            target_prob=p,
            visit_seq=visit.seq,
        )
        self.emitted.append(bonus.token)
        self.phase = PHASE_TERMINATED if bonus.token == self.terminator else PHASE_BLOCK_DONE
        if self.phase == PHASE_TERMINATED:
            self.stop_reason = "terminator"
        return bonus

    def step(self) -> Any:
        """Perform exactly one pending decision and return its event.

        Dispatches to :meth:`draft_next`, :meth:`verify_pending`,
        :meth:`correct` or :meth:`bonus` according to the current phase.
        """
        if self.phase == PHASE_DRAFTING:
            return self.draft_next()
        if self.phase == PHASE_PENDING_VERIFY:
            return self.verify_pending()
        if self.phase == PHASE_PENDING_CORRECT:
            return self.correct()
        if self.phase == PHASE_PENDING_BONUS:
            return self.bonus()
        raise DecoderStateError(
            f"step() has no decision for phase {self.phase!r}; "
            "call start_block() / run_block() / run() first"
        )

    def run_block(self) -> DecodeResult:
        """Run exactly one block from the current state to its end."""
        if self.phase in (PHASE_IDLE, PHASE_BLOCK_DONE):
            self.start_block()
        if self.phase == PHASE_TERMINATED:
            return self.result()
        # Drive slot decisions until the block resolves.
        while self.phase in (
            PHASE_DRAFTING,
            PHASE_PENDING_VERIFY,
            PHASE_PENDING_CORRECT,
            PHASE_PENDING_BONUS,
        ):
            self.step()
            if self.phase in (PHASE_BLOCK_DONE, PHASE_TERMINATED):
                break
        return self.result()

    def run(self, max_tokens: int | None = None) -> DecodeResult:
        """Run blocks until the terminator or ``max_tokens`` emitted tokens.

        ``max_tokens`` is enforced at every single-token emission, so the
        result never overshoots the cap and the decoder may be resumed
        later (via checkpoint or a further :meth:`run` call).
        """
        if max_tokens is not None:
            max_tokens = int(max_tokens)
            if max_tokens < 0:
                raise ValueError("max_tokens must be >= 0")
        while True:
            if self.phase == PHASE_TERMINATED:
                break
            if max_tokens is not None and len(self.emitted) >= max_tokens:
                self.stop_reason = "max_tokens"
                break
            if self.phase in (PHASE_IDLE, PHASE_BLOCK_DONE):
                self.start_block()
            if self.phase == PHASE_TERMINATED:
                break
            self.step()
        return self.result()

    # -- checkpointing ---------------------------------------------------

    def snapshot(self) -> Checkpoint:
        """Capture all state (including tape cursors) at this instant."""
        return Checkpoint(
            version=CHECKPOINT_VERSION,
            emitted=list(self.emitted),
            visits=[v.to_dict() for v in self.visits],
            cursors=self.tapes.cursors(),
            phase=self.phase,
            block_index=self.block_index,
            base_len=self.base_len,
            slot=self.slot,
            drafts=list(self.drafts),
            stop_reason=self.stop_reason,
            pending=(self.pending.to_dict() if self.pending is not None else None),
            rejection=(self.rejection.to_dict() if self.rejection is not None else None),
        )

    def restore(self, checkpoint: Checkpoint | dict[str, Any]) -> "BlockDecoder":
        """Restore state and rewind the four tapes to the saved cursors."""
        cp = Checkpoint.from_dict(checkpoint) if isinstance(checkpoint, dict) else checkpoint
        self.emitted = list(cp.emitted)
        self.visits = [Visit.from_dict(v) for v in cp.visits]
        self._visit_seq = max((v.seq for v in self.visits), default=-1) + 1
        self.phase = cp.phase
        self.block_index = cp.block_index
        self.base_len = cp.base_len
        self.slot = cp.slot
        self.drafts = list(cp.drafts)
        self.stop_reason = cp.stop_reason
        self.pending = DraftProposal.from_dict(cp.pending) if cp.pending is not None else None
        self.rejection = (
            AcceptanceDecision.from_dict(cp.rejection) if cp.rejection is not None else None
        )
        self.tapes.restore_cursors(cp.cursors)
        return self

    def save_checkpoint(self, path: str | Path) -> Path:
        """Write the JSON checkpoint to ``path`` (UTF-8)."""
        path = Path(path)
        path.write_text(self.snapshot().to_json(), encoding="utf-8")
        return path

    def load_checkpoint(self, path: str | Path) -> "BlockDecoder":
        """Restore a JSON checkpoint previously written by :meth:`save_checkpoint`."""
        text = Path(path).read_text(encoding="utf-8")
        return self.restore(Checkpoint.from_json(text))


def decode(
    target: TokenTree,
    draft: TokenTree,
    draft_len: int,
    terminator: int,
    tapes: Tapes,
    *,
    max_tokens: int | None = None,
) -> DecodeResult:
    """One-shot convenience wrapper around :class:`BlockDecoder`."""
    return BlockDecoder(target, draft, draft_len, terminator, tapes).run(max_tokens=max_tokens)
