"""The required demonstration scenario, scripted with exact message ordering.

Story
-----
A originates stream ``(A, L1)``.  Its seq space 0..7 is exhausted by eight
normal updates (seq 0..7); the next update triggers the generation-0 clear
record.  B and C are A's synchronized neighbours.

The script deliberately holds two of B's old acknowledgements:

* the ACK for the last generation-0 advertisement (``g0 s7`` with digest D7);
* the ACK for the generation-0 clear record.

B then drops during the clear (A removes B from the clear-wait set) and comes
back, re-running summary exchange and catching the clear watermark.  C's clear
confirmation lets A finish the clear and publish the first generation-1
advertisement (``g1 s0``).  Only then are B's two old acknowledgements
released.  The module must classify them as stale without changing generation
state or propagating anything.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from .lab import Lab, NodeSnapshot
from .model import (
    AckPayload,
    ClearMessage,
    ClearRef,
    LsaMessage,
    LsaRef,
    Summary,
    clear_digest,
)
from .node import AdjState


@dataclass
class Check:
    name: str
    passed: bool
    detail: str = ""


@dataclass
class ScenarioReport:
    lab: Lab
    notes: list[str] = field(default_factory=list)
    checks: list[Check] = field(default_factory=list)
    d7_digest: str = ""
    clear_digest: str = ""
    gen1_digest: str = ""
    old_lsa_ack_id: str = ""
    old_clear_ack_id: str = ""
    gen1_message_to_b_id: str = ""
    milestone_seq: dict[str, int] = field(default_factory=dict)
    snapshot_during_clear_a: Optional[NodeSnapshot] = None
    snapshot_after_disconnect_a: Optional[NodeSnapshot] = None
    snapshot_reconnected_a: Optional[NodeSnapshot] = None
    snapshot_final: dict[str, NodeSnapshot] = field(default_factory=dict)

    def check(self, name: str, condition: bool, detail: str = "") -> None:
        self.checks.append(Check(name=name, passed=bool(condition), detail=detail))

    @property
    def all_passed(self) -> bool:
        return all(c.passed for c in self.checks)

    def transcript(self) -> str:
        lines: list[str] = []
        lines.append("=" * 78)
        lines.append("Adjacent sync lab — stale acknowledgement across generation roll-over")
        lines.append("=" * 78)
        lines.extend(self.notes)
        lines.append("")
        lines.append("-- ordered event log (key events) --")
        wanted = {
            "node_added", "link_added", "connect", "disconnect", "reconnect",
            "summary_sent", "summary_received", "adjacency_synced",
            "lsa_published", "clear_published", "clear_sent", "clear_received",
            "clear_applied", "clear_confirmed", "clear_wait_peer_lost",
            "generation_advanced", "ack_accepted", "stale_ack", "conflict_detected",
            "invalid_ack", "ack_digest_mismatch",
        }
        for ev in self.lab.event_log:
            if ev.kind in wanted:
                lines.append(ev.line())
        lines.append("")
        lines.append("-- checks --")
        for c in self.checks:
            lines.append(f"[{'PASS' if c.passed else 'FAIL'}] {c.name}" + (f" — {c.detail}" if c.detail else ""))
        lines.append("")
        lines.append("-- final per-node view --")
        for name, snap in self.snapshot_final.items():
            lines.append(self._snapshot_text(snap))
        lines.append("")
        lines.append("-- route tables (undirected point-to-point view) --")
        for name in sorted(self.lab.nodes):
            rt = self.lab.routes(name)
            lines.append(f"node {name}:")
            for row in rt.as_rows():
                lines.append(
                    f"  -> {row['target']:<2} cost={row['cost']:<3} "
                    f"next={row['next_hop']:<2} path={row['path']}"
                )
        lines.append("")
        lines.append(
            "RESULT: " + ("ALL CHECKS PASSED" if self.all_passed else "FAILURES PRESENT")
        )
        return "\n".join(lines)

    @staticmethod
    def _snapshot_text(snap: NodeSnapshot) -> str:
        lines = [f"[snapshot] node={snap.node} adjacencies={snap.adjacencies}"]
        if snap.edges:
            for e in snap.edges:
                lines.append(
                    f"  edge usable for SPF: {e.source} --({e.link_id}, "
                    f"metric={e.metric}, g{e.gen}s{e.seq}, {e.digest})--> {e.target}"
                )
        else:
            lines.append("  edge usable for SPF: <none>")
        wm = ", ".join(f"{k[0]}::{k[1]} -> g{v}" for k, v in snap.watermarks.items()) or "<none>"
        lines.append(f"  clear watermarks: {wm}")
        if snap.pending_sync:
            for p in snap.pending_sync:
                lines.append(f"  pending: {p.kind} peer={p.peer} ref={p.ref or '-'} reason={p.reason}")
        else:
            lines.append("  pending sync entries: <none>")
        if snap.conflicts:
            lines.append(f"  conflicts recorded: {len(snap.conflicts)}")
        if snap.stale_acks:
            for n in snap.stale_acks:
                tgt = getattr(n.target, "digest", "?")
                lines.append(f"  stale ack: peer={n.peer} reason={n.reason} digest={tgt}")
        return "\n".join(lines)


def _pending_envs(bus, **kwargs):
    return bus.pending(**kwargs)


def _one_pending(bus, *, desc: str, predicate=None, **kwargs):
    envs = _pending_envs(bus, **kwargs)
    if predicate is not None:
        envs = [e for e in envs if predicate(e)]
    if len(envs) != 1:
        raise RuntimeError(f"expected exactly one pending message for {desc}, got {len(envs)}: {[e.id for e in envs]}")
    return envs[0]


def _ack_target(env):
    payload = env.payload
    return getattr(payload, "target", None)


def _is_lsa_ack(env, *, gen: Optional[int] = None, seq: Optional[int] = None,
                 digest: Optional[str] = None) -> bool:
    t = _ack_target(env)
    if not isinstance(t, LsaRef):
        return False
    if gen is not None and t.gen != gen:
        return False
    if seq is not None and t.seq != seq:
        return False
    if digest is not None and t.digest != digest:
        return False
    return True


def _is_clear_ack(env, *, gen: Optional[int] = None, digest: Optional[str] = None) -> bool:
    t = _ack_target(env)
    if not isinstance(t, ClearRef):
        return False
    if gen is not None and t.gen != gen:
        return False
    if digest is not None and t.digest != digest:
        return False
    return True


def build_stale_ack_demo() -> ScenarioReport:
    lab = Lab()
    report = ScenarioReport(lab=lab)
    notes = report.notes

    # -- topology -----------------------------------------------------------
    A = lab.add_node("A")
    B = lab.add_node("B")
    C = lab.add_node("C")
    lab.add_link("A", "B", metric=10)
    lab.add_link("A", "C", metric=5)
    lab.connect("A", "B")
    lab.connect("A", "C")
    lab.pump_until_idle()
    notes.append("Topology A-B(metric10), A-C(metric5); both adjacencies exchange")
    notes.append("summaries and reach SYNCED before any advertisement.")
    report.check("initial adjacencies synced",
                  A.adj["B"].state == AdjState.SYNCED and A.adj["C"].state == AdjState.SYNCED,
                  f"B={A.adj['B'].state.value}, C={A.adj['C'].state.value}")

    # A second, stable stream so snapshots show more than one entry.
    ad_l2, _ = lab.publish_update("A", "L2", peer="C", metric=5)
    assert ad_l2 is not None
    lab.pump_until_idle()

    # -- exhaust seq 0..7 on stream (A, L1) --------------------------------
    ads = []
    for seq_metric in range(8):
        ad, clear = lab.publish_update(
            "A", "L1", peer="B", metric=1 + seq_metric  # metrics 1..8
        )
        assert ad is not None and clear is None
        assert ad.gen == 0 and ad.seq == seq_metric
        ads.append(ad)
        if seq_metric < 7:
            lab.pump_until_idle()
    d7 = ads[-1]
    report.d7_digest = d7.digest
    notes.append(
        f"Eight normal updates consumed seq 0..7; last is g0 s7 digest={d7.digest} "
        f"(metric=8)."
    )
    report.check("seq space exhausted at 7", d7.seq == 7 and len(ads) == 8,
                 f"last seq={d7.seq}")

    # -- stage B's old LSA ack for g0 s7 (hold the envelope) ---------------
    ab7 = _one_pending(
        lab.bus, src="A", dst="B", payload_type=LsaMessage,
        desc="A->B g0s7",
    )
    assert ab7.payload.ad.seq == 7 and ab7.payload.ad.digest == d7.digest
    lab.deliver(ab7.id)  # B receives the last gen-0 advertisement
    old_lsa_ack = _one_pending(
        lab.bus, src="B", dst="A", payload_type=AckPayload,
        desc="B ack g0s7",
    )
    tgt = old_lsa_ack.payload.target
    assert isinstance(tgt, LsaRef) and tgt.gen == 0 and tgt.seq == 7 and tgt.digest == d7.digest
    report.old_lsa_ack_id = old_lsa_ack.id
    notes.append(
        f"B processed g0s7 and produced old LSA ack {old_lsa_ack.id} "
        f"(ref g0s7 {d7.digest}); delivery is held by the script."
    )

    ac7 = _one_pending(
        lab.bus, src="A", dst="C", payload_type=LsaMessage,
        desc="A->C g0s7",
    )
    lab.deliver(ac7.id)
    c_s7_ack = _one_pending(
        lab.bus, src="C", dst="A", payload_type=AckPayload,
        desc="C ack g0s7",
    )
    lab.deliver(c_s7_ack.id)  # C's s7 acknowledgement converges normally

    # -- ninth update triggers generation-0 clear ---------------------------
    ad9, clear = lab.publish_update("A", "L1", peer="B", metric=99)
    assert ad9 is None and clear is not None
    report.clear_digest = clear.digest
    report.milestone_seq["clear_published"] = lab.event_index(
        "clear_published", origin="A", link_id="L1", gen=0
    )
    notes.append(
        f"The next update has no seq left: A publishes clear record "
        f"clear(A,L1,g0) digest={clear.digest} and waits on synced {{B,C}}."
    )
    report.check("clear record gen0 created",
                 clear.gen == 0 and clear.digest == clear_digest("A", "L1", 0),
                 clear.digest)

    cb = _one_pending(lab.bus, src="A", dst="B", payload_type=ClearMessage, desc="A->B clear")
    cc = _one_pending(lab.bus, src="A", dst="C", payload_type=ClearMessage, desc="A->C clear")
    lab.deliver(cb.id)  # B applies watermark and answers the clear
    old_clear_ack = _one_pending(
        lab.bus, src="B", dst="A", payload_type=AckPayload, desc="B clear ack",
        predicate=lambda e: _is_clear_ack(e, gen=0, digest=clear.digest),
    )
    ct = old_clear_ack.payload.target
    assert isinstance(ct, ClearRef) and ct.gen == 0 and ct.digest == clear.digest
    report.old_clear_ack_id = old_clear_ack.id
    notes.append(
        f"B applied the clear (purged g0 L1, watermark=0) and produced clear ack "
        f"{old_clear_ack.id}; this confirmation is also held."
    )

    lab.deliver(cc.id)  # C applies clear
    c_clear_ack = _one_pending(
        lab.bus, src="C", dst="A", payload_type=AckPayload, desc="C clear ack",
        predicate=lambda e: _is_clear_ack(e, gen=0, digest=clear.digest),
    )
    notes.append("C applied the clear; C's clear acknowledgement is held pending.")

    report.snapshot_during_clear_a = lab.snapshot("A")
    report.check(
        "A waits for B and C clear confirmations",
        {p.peer for p in report.snapshot_during_clear_a.pending_sync
         if p.kind == "clear_confirm_wait"} == {"B", "C"},
        str([(p.kind, p.peer) for p in report.snapshot_during_clear_a.pending_sync]),
    )
    report.check(
        "A routing view drops cleared L1 while clear outstanding",
        [e.link_id for e in report.snapshot_during_clear_a.edges] == ["L2"],
        str([e.link_id for e in report.snapshot_during_clear_a.edges]),
    )

    # -- B drops during the clear -------------------------------------------
    lab.disconnect("A", "B")
    report.milestone_seq["b_disconnect"] = lab.event_index("adjacency_down", peer="B")
    report.snapshot_after_disconnect_a = lab.snapshot("A")
    report.check(
        "B removed from clear wait after disconnect",
        {p.peer for p in report.snapshot_after_disconnect_a.pending_sync
         if p.kind == "clear_confirm_wait"} == {"C"},
        str([(p.kind, p.peer) for p in report.snapshot_after_disconnect_a.pending_sync]),
    )
    report.check(
        "held B->A messages are blocked by link down",
        {e.id for e in lab.bus.blocked_messages()} >= {report.old_lsa_ack_id, report.old_clear_ack_id},
        f"blocked={[e.id for e in lab.bus.blocked_messages()]}",
    )
    notes.append("A-B link goes down mid-clear: A drops B from the wait set; B's two")
    notes.append("old acknowledgements remain queued and the link blocks their delivery.")

    # -- B comes back and re-syncs via summaries -----------------------------
    lab.reconnect("A", "B")
    report.milestone_seq["b_reconnect"] = lab.event_index(
        "adjacency_up", peer="B", incarnation=2
    )
    sum_ab = _one_pending(lab.bus, src="A", dst="B", payload_type=Summary, desc="A summary after reconnect")
    sum_ba = _one_pending(lab.bus, src="B", dst="A", payload_type=Summary, desc="B summary after reconnect")
    lab.deliver(sum_ab.id)
    lab.deliver(sum_ba.id)
    report.snapshot_reconnected_a = lab.snapshot("A")
    report.check(
        "A-B re-sync reaches SYNCED on new incarnation",
        A.adj["B"].state == AdjState.SYNCED and A.adj["B"].incarnation == 2
        and B.adj["A"].state == AdjState.SYNCED and B.adj["A"].incarnation == 2,
        f"A view={A.adj['B'].state.value}/inc{A.adj['B'].incarnation}, "
        f"B view={B.adj['A'].state.value}/inc{B.adj['A'].incarnation}",
    )
    b_wm = B.watermarks.get(("A", "L1"))
    report.check("B caught up clear watermark g0", b_wm == 0, f"watermark={b_wm}")
    notes.append("B returns: both sides exchange summaries; B already holds watermark g0 and")
    notes.append("the stable L2 entry, so no gap remains and the new adjacency is SYNCED.")

    # -- C confirms -> clear completes -> next generation first ad ----------
    lab.deliver(c_clear_ack.id)
    report.milestone_seq["generation_advanced"] = lab.event_index(
        "generation_advanced", origin="A", link_id="L1", old_gen=0, new_gen=1
    )
    report.check("A advances to generation 1 at seq 0", A.streams[("A", "L1")].gen == 1
                 and A.streams[("A", "L1")].seq_next == 0
                 and A.streams[("A", "L1")].clear_wait is None)

    ad1, _ = lab.publish_update("A", "L1", peer="B", metric=100)
    assert ad1 is not None and ad1.gen == 1 and ad1.seq == 0
    report.gen1_digest = ad1.digest
    report.milestone_seq["gen1_first_ad_published"] = lab.event_index(
        "lsa_published", origin="A", link_id="L1", gen=1, seq=0
    )
    gen1_ab = _one_pending(
        lab.bus, src="A", dst="B", payload_type=LsaMessage, desc="A->B g1s0",
        predicate=lambda e: e.payload.ad.gen == 1 and e.payload.ad.seq == 0,
    )
    gen1_ac = _one_pending(
        lab.bus, src="A", dst="C", payload_type=LsaMessage, desc="A->C g1s0",
        predicate=lambda e: e.payload.ad.gen == 1 and e.payload.ad.seq == 0,
    )
    report.gen1_message_to_b_id = gen1_ab.id
    notes.append(
        f"C's clear ACK completes the clear; A starts gen 1 and publishes its first "
        f"advertisement g1 s0 digest={ad1.digest} (metric=100), flooded to re-synced B and C."
    )

    # Deliver the new generation-1 copies and their fresh acknowledgements.
    lab.deliver(gen1_ab.id)
    lab.deliver(gen1_ac.id)
    new_b_ack = _one_pending(
        lab.bus, src="B", dst="A", payload_type=AckPayload, desc="B g1 ack",
        predicate=lambda e: _is_lsa_ack(e, gen=1, seq=0, digest=ad1.digest),
    )
    new_c_ack = _one_pending(
        lab.bus, src="C", dst="A", payload_type=AckPayload, desc="C g1 ack",
        predicate=lambda e: _is_lsa_ack(e, gen=1, seq=0, digest=ad1.digest),
    )
    assert isinstance(new_b_ack.payload.target, LsaRef)
    assert new_b_ack.payload.target.gen == 1 and new_b_ack.payload.target.digest == ad1.digest
    lab.deliver(new_b_ack.id)
    lab.deliver(new_c_ack.id)

    # -- now release B's OLD acknowledgements, after the gen-1 first ad -----
    lab.deliver(report.old_clear_ack_id)
    report.milestone_seq["stale_clear_ack"] = lab.event_index(
        "stale_ack", peer="B", reason="clear-already-completed"
    )
    lab.deliver(report.old_lsa_ack_id)
    report.milestone_seq["stale_lsa_ack"] = lab.event_index(
        "stale_ack", peer="B", reason="old-generation-lsa"
    )
    notes.append(
        f"Only now are B's old acknowledgements released ({report.old_clear_ack_id} "
        f"clear-g0 and {report.old_lsa_ack_id} lsa-g0s7) — after the g1s0 advertisement."
    )

    # Drain anything still queued (fresh acks etc.).
    lab.pump_until_idle()

    # -- final state + ordering assertions ----------------------------------
    report.snapshot_final = lab.snapshots()
    a_final = report.snapshot_final["A"]
    b_final = report.snapshot_final["B"]
    c_final = report.snapshot_final["C"]

    order_ok = (
        0 < report.milestone_seq["clear_published"]
        < report.milestone_seq["b_disconnect"]
        < report.milestone_seq["b_reconnect"]
        < report.milestone_seq["generation_advanced"]
        < report.milestone_seq["gen1_first_ad_published"]
        < report.milestone_seq["stale_clear_ack"]
        < report.milestone_seq["stale_lsa_ack"]
    )
    report.check(
        "event ordering: clear -> drop -> return -> gen advance -> g1s0 -> stale acks",
        order_ok,
        str(report.milestone_seq),
    )

    stream = A.streams[("A", "L1")]
    report.check(
        "old clear ack did not restart clearing or roll generation back",
        stream.gen == 1 and stream.phase == "normal" and stream.clear_wait is None
        and stream.seq_next == 1,  # g1s0 consumed
        f"gen={stream.gen} phase={stream.phase} seq_next={stream.seq_next}",
    )
    l1_edges = [e for e in a_final.edges if e.link_id == "L1"]
    report.check(
        "A final usable edge is the gen-1 L1 edge metric 100",
        len(l1_edges) == 1 and l1_edges[0].gen == 1 and l1_edges[0].seq == 0
        and l1_edges[0].digest == report.gen1_digest and l1_edges[0].metric == 100
        and l1_edges[0].target == "B",
        str([(e.link_id, e.gen, e.seq, e.digest, e.metric) for e in a_final.edges]),
    )
    report.check(
        "B installed the gen-1 L1 edge and kept L2",
        {(e.link_id, e.gen, e.seq, e.digest) for e in b_final.edges}
        >= {("L1", 1, 0, report.gen1_digest), ("L2", 0, 0, ad_l2.digest)},
        str([(e.link_id, e.gen, e.seq, e.digest) for e in b_final.edges]),
    )
    report.check(
        "C installed the gen-1 L1 edge",
        any(e.link_id == "L1" and e.gen == 1 and e.digest == report.gen1_digest
            for e in c_final.edges),
    )
    report.check(
        "A recorded the late clear ack as stale (clear-already-completed)",
        any(n.reason == "clear-already-completed"
            and isinstance(n.target, ClearRef) and n.target.gen == 0
            for n in A.stale_acks),
        str([(n.peer, n.reason, getattr(n.target, "gen", None)) for n in A.stale_acks]),
    )
    report.check(
        "A recorded the late g0s7 LSA ack as stale-generation",
        any(n.reason == "old-generation-lsa"
            and isinstance(n.target, LsaRef) and n.target.seq == 7
            for n in A.stale_acks),
    )
    report.check("no conflict was produced in this scenario", len(A.conflicts) == 0
                 and len(B.conflicts) == 0 and len(C.conflicts) == 0)
    report.check("no invalid or digest-mismatched acks",
                 not A.invalid_acks and not A.mismatched_acks,
                 f"invalid={len(A.invalid_acks)} mismatch={len(A.mismatched_acks)}")
    report.check("final pending sync lists are empty on all nodes",
                 all(not s.pending_sync for s in report.snapshot_final.values()),
                 str({n: [(p.kind, p.peer) for p in s.pending_sync]
                      for n, s in report.snapshot_final.items() if s.pending_sync}))

    # Routing actually works over the converged edges.  The gen-1 L1 update
    # carries metric 100 (the content changed across the roll-over) and L2 is
    # metric 5, so the B<->C path via A costs 105.
    rt_b = lab.routes("B")
    report.check(
        "SPF from B reaches C via A with cost 105 (gen1 L1 metric100 + L2 metric5)",
        rt_b.reachable("C") and rt_b.dist["C"] == 105
        and rt_b.next_hop.get("C") == "A",
        str(rt_b.as_rows()),
    )
    rt_c = lab.routes("C")
    report.check(
        "SPF from C reaches B via A with cost 105",
        rt_c.reachable("B") and rt_c.dist["B"] == 105 and rt_c.next_hop.get("B") == "A",
        str(rt_c.as_rows()),
    )

    notes.append("Final SPF: B -> A -> C cost 105 and C -> A -> B cost 105 over the")
    notes.append("converged gen-1 edge set (L1 metric changed to 100); all pending entries drained.")
    return report


def run_stale_ack_demo() -> ScenarioReport:
    report = build_stale_ack_demo()
    print(report.transcript())
    return report


if __name__ == "__main__":  # pragma: no cover
    run_stale_ack_demo()
