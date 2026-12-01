"""Deterministic replay engine for the source-tree multicast bench.

The engine consumes an ordered list of events.  List order (or an explicit
``order`` key used only when a caller asks for time sorting) is the total
order for events sharing a timestamp, which is what lets a scenario express
the two explicit "timer expiry vs. new member join at the same instant"
orderings.

Every handler mutates :class:`~mcast_replay.model.GroupState` and appends
records to the trace.  The public surface is intentionally small:

* :meth:`ReplayBench.configure_upstream` -- set the current reverse-path
  ingress for an (S,G) without emitting a message.
* :meth:`ReplayBench.step` -- process one event dict, return new records.
* :meth:`ReplayBench.replay` -- process an event list in order.
* :func:`run_scenario` / :func:`load_scenario` -- JSON/dict entry points.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .model import (
    EventType,
    GroupState,
    MsgKind,
    PruneStatus,
    ReplayResult,
    ScenarioError,
    SegmentState,
    TimerRecord,
    Topology,
    Trace,
    TraceKind,
    UpstreamPhase,
    GraftRequest,
    override_timer_id,
)


class ReplayBench:
    """Stateful replay bench for one router replaying source trees."""

    def __init__(
        self,
        topology: Topology | dict[str, Any] | None = None,
        *,
        override_interval: float = 2.5,
    ) -> None:
        if topology is None:
            topology = Topology()
        elif isinstance(topology, dict):
            topology = Topology.from_dict(topology)
        self.topology: Topology = topology
        self.override_interval = float(override_interval)
        self.states: dict[tuple[str, str], GroupState] = {}
        self.timers: dict[str, TimerRecord] = {}
        self.trace = Trace()
        self.now: float = 0.0
        self._data_counter = 0

    # ------------------------------------------------------------------
    # State access
    # ------------------------------------------------------------------

    def state(
        self, source: str, group: str, *, create: bool = True
    ) -> GroupState | None:
        key = (source, group)
        gs = self.states.get(key)
        if gs is None and create:
            gs = GroupState(source=source, group=group)
            for seg_id in self.topology.segments:
                gs.segments[seg_id] = SegmentState(segment_id=seg_id)
            self.states[key] = gs
        return gs

    def get_state(self, source: str, group: str) -> GroupState:
        gs = self.state(source, group)
        assert gs is not None
        return gs

    def configure_upstream(
        self,
        source: str,
        group: str,
        port: str,
        neighbor: str,
    ) -> GroupState:
        """Configure the current reverse-path ingress (topology/RPF setup).

        No control message is emitted; use an ``upstream_change`` event when
        the switch itself must drive a sequenced Graft.
        """
        self.topology.require_port(port)
        gs = self.get_state(source, group)
        gs.upstream.port = port
        gs.upstream.neighbor = neighbor
        return gs

    # ------------------------------------------------------------------
    # Replay loop
    # ------------------------------------------------------------------

    def replay(
        self,
        events: list[dict[str, Any]],
        *,
        sort_by_time: bool = False,
    ) -> Trace:
        """Process events in list order and return the trace."""
        ordered = list(events)
        if sort_by_time:
            ordered.sort(key=lambda e: (float(e.get("t", 0.0)),
                                        int(e.get("order", 0))))
        for event in ordered:
            self.step(event)
        return self.trace

    def step(self, event: dict[str, Any]) -> list[dict[str, Any]]:
        """Process one event; return the trace records appended by it."""
        if not isinstance(event, dict):
            raise ScenarioError(f"event must be an object, got {type(event)!r}")
        etype = event.get("type")
        if etype is None:
            raise ScenarioError("event missing 'type'")
        etype = EventType.ALIASES.get(etype, etype)
        t = float(event.get("t", self.now))
        self.now = t
        before = len(self.trace.records)

        handler = {
            EventType.SET_UPSTREAM: self._ev_set_upstream,
            EventType.UPSTREAM_CHANGE: self._ev_upstream_change,
            EventType.ADD_LISTENER: self._ev_add_listener,
            EventType.REMOVE_LISTENER: self._ev_remove_listener,
            EventType.MESSAGE: self._ev_message,
            EventType.DATA: self._ev_data,
            EventType.FIRE_TIMER: self._ev_fire_timer,
        }.get(etype)
        if handler is None:
            raise ScenarioError(f"unknown event type {etype!r}")
        handler(event, t)
        return self.trace.records[before:]

    # ------------------------------------------------------------------
    # Event handlers -- local configuration / membership
    # ------------------------------------------------------------------

    def _ev_set_upstream(self, ev: dict[str, Any], t: float) -> None:
        source, group = _sg(ev)
        port = ev.get("port")
        neighbor = ev.get("neighbor")
        if not port or not neighbor:
            raise ScenarioError("set_upstream requires 'port' and 'neighbor'")
        self.configure_upstream(source, group, port, neighbor)
        self.trace.add(
            "observation", t=t, action="upstream_configured",
            source=source, group=group, port=port, neighbor=neighbor,
        )

    def _ev_upstream_change(self, ev: dict[str, Any], t: float) -> None:
        source, group = _sg(ev)
        new_port = ev.get("port")
        new_neighbor = ev.get("neighbor")
        if not new_port or not new_neighbor:
            raise ScenarioError("upstream_change requires 'port' and 'neighbor'")
        self.topology.require_port(new_port)
        gs = self.get_state(source, group)
        up = gs.upstream
        old_port, old_neighbor, old_gen = up.port, up.neighbor, up.generation

        up.port = new_port
        up.neighbor = new_neighbor
        up.generation += 1
        seq = up.seq_next + 1
        up.seq_next = seq
        req = GraftRequest(
            seq=seq, neighbor=new_neighbor, port=new_port,
            sent_at=t, generation=up.generation,
        )
        up.grafts[seq] = req
        up.active_seq = seq
        up.phase = UpstreamPhase.GRAFTED

        self.trace.add(
            "observation", t=t, action="upstream_changed",
            source=source, group=group,
            old_port=old_port, old_neighbor=old_neighbor, old_generation=old_gen,
            new_port=new_port, new_neighbor=new_neighbor,
            generation=up.generation, graft_seq=seq,
        )
        self._emit_control(
            t, MsgKind.GRAFT, source, group,
            port=new_port, to=new_neighbor, seq=seq,
            extra={"generation": up.generation},
        )

    def _ev_add_listener(self, ev: dict[str, Any], t: float) -> None:
        source, group = _sg(ev)
        seg_id = _seg_id(ev)
        listener = ev.get("listener") or ev.get("listener_id")
        if not listener:
            raise ScenarioError("add_listener requires 'listener'")
        self.topology.require_segment(seg_id)
        gs = self.get_state(source, group)
        seg = gs.segment(seg_id)

        seg.listeners.add(str(listener))
        self.trace.add(
            "observation", t=t, action="listener_added",
            source=source, group=group, segment=seg_id,
            listener=str(listener),
            listeners=sorted(seg.listeners),
        )

        # A new membership on a segment with a pending override prune is an
        # explicit interest assertion: the pending prune action is revoked.
        self._revoke_pending_prune(
            gs, seg, t, reason=f"new_member:{listener}"
        )

        if seg.status == PruneStatus.PRUNED:
            seg.status = PruneStatus.NONE
            seg.prune_epoch += 1
            self.trace.add(
                "observation", t=t, action="segment_reactivated",
                source=source, group=group, segment=seg_id,
                reason="new_member_after_commit",
            )

        self._refresh_upstream(gs, t, cause="listener_join")

    def _ev_remove_listener(self, ev: dict[str, Any], t: float) -> None:
        source, group = _sg(ev)
        seg_id = _seg_id(ev)
        listener = ev.get("listener") or ev.get("listener_id")
        if not listener:
            raise ScenarioError("remove_listener requires 'listener'")
        self.topology.require_segment(seg_id)
        gs = self.get_state(source, group)
        seg = gs.segment(seg_id)
        existed = str(listener) in seg.listeners
        seg.listeners.discard(str(listener))
        self.trace.add(
            "observation", t=t, action="listener_removed",
            source=source, group=group, segment=seg_id,
            listener=str(listener), existed=existed,
            listeners=sorted(seg.listeners),
        )
        self._refresh_upstream(gs, t, cause="listener_leave")

    # ------------------------------------------------------------------
    # Event handler -- incoming control messages
    # ------------------------------------------------------------------

    def _ev_message(self, ev: dict[str, Any], t: float) -> None:
        msg = ev.get("msg")
        if not isinstance(msg, dict):
            raise ScenarioError("message event requires an object 'msg'")
        kind = msg.get("kind")
        if kind not in MsgKind.ALL:
            raise ScenarioError(
                f"unknown control message kind {kind!r}; "
                f"expected one of {MsgKind.ALL}"
            )
        source = msg.get("source", ev.get("source"))
        group = msg.get("group", ev.get("group"))
        if not source or not group:
            raise ScenarioError("control message requires 'source' and 'group'")

        seg_id = msg.get("segment") or ev.get("segment")
        frm = msg.get("from") or msg.get("neighbor")
        port = msg.get("port")

        # Record the observed control message first (full replay visibility).
        self._emit_control(
            t, kind, source, group, dir="in",
            port=port, frm=frm, seq=msg.get("seq"),
            segment=seg_id,
            extra={k: v for k, v in msg.items()
                   if k not in ("kind", "source", "group", "segment",
                                "from", "neighbor", "port", "seq")},
        )

        if kind == MsgKind.JOIN:
            self._msg_join(source, group, seg_id, frm, t)
        elif kind == MsgKind.LEAVE:
            self._msg_leave(source, group, seg_id, frm, t)
        elif kind == MsgKind.PRUNE:
            self._msg_prune(source, group, seg_id, frm, t, msg)
        elif kind == MsgKind.PRUNE_OVERRIDE:
            self._msg_override(source, group, seg_id, frm, t)
        elif kind == MsgKind.GRAFT:
            self._msg_graft(source, group, seg_id, frm, t, msg)
        elif kind == MsgKind.GRAFT_ACK:
            self._msg_graft_ack(source, group, frm, t, msg)

    def _require_seg(self, source: str, group: str, seg_id: str | None):
        if not seg_id:
            raise ScenarioError(
                f"control message for ({source},{group}) requires 'segment'"
            )
        self.topology.require_segment(seg_id)
        gs = self.get_state(source, group)
        return gs, gs.segment(seg_id)

    def _msg_join(self, source, group, seg_id, frm, t) -> None:
        gs, seg = self._require_seg(source, group, seg_id)
        if not frm:
            raise ScenarioError("join message requires 'from'")
        seg.interested_peers.add(str(frm))
        self.trace.add(
            "observation", t=t, action="peer_join",
            source=source, group=group, segment=seg_id, peer=str(frm),
            interested_peers=sorted(seg.interested_peers),
        )
        self._revoke_pending_prune(gs, seg, t, reason=f"peer_join:{frm}")
        if seg.status == PruneStatus.PRUNED:
            seg.status = PruneStatus.NONE
            seg.prune_epoch += 1
            self.trace.add(
                "observation", t=t, action="segment_reactivated",
                source=source, group=group, segment=seg_id,
                reason=f"peer_join_after_commit:{frm}",
            )
        self._refresh_upstream(gs, t, cause="peer_join")

    def _msg_leave(self, source, group, seg_id, frm, t) -> None:
        gs, seg = self._require_seg(source, group, seg_id)
        if not frm:
            raise ScenarioError("leave message requires 'from'")
        seg.interested_peers.discard(str(frm))
        self.trace.add(
            "observation", t=t, action="peer_leave",
            source=source, group=group, segment=seg_id, peer=str(frm),
            interested_peers=sorted(seg.interested_peers),
        )
        self._refresh_upstream(gs, t, cause="peer_leave")

    def _msg_prune(self, source, group, seg_id, frm, t, msg) -> None:
        gs, seg = self._require_seg(source, group, seg_id)
        if not frm:
            raise ScenarioError("prune message requires 'from'")
        seg.interested_peers.discard(str(frm))
        seg.pruned_peers.add(str(frm))

        if seg.status == PruneStatus.PRUNED:
            self.trace.add(
                "observation", t=t, action="prune_ignored",
                source=source, group=group, segment=seg_id,
                **{"from": str(frm)}, reason="segment_already_pruned",
            )
            return

        spec = self.topology.segments[seg_id]
        if not spec.shared:
            # Point-to-point link: the prune takes effect immediately.
            self.trace.add(
                "observation", t=t, action="prune_received",
                source=source, group=group, segment=seg_id,
                **{"from": str(frm)}, media="p2p",
            )
            self._commit_prune(gs, seg, t, timer=None, prune_from=str(frm))
            return

        # Shared segment: arm the prune-override timer.  A repeated Prune
        # restarts the window for that (S,G,segment).
        timer_id = override_timer_id(source, group, seg_id)
        old = self.timers.get(timer_id)
        if old is not None and not old.canceled and not old.fired:
            old.canceled = True
            self.trace.add(
                "observation", t=t, action="timer_canceled",
                timer_id=timer_id, reason="restarted_by_new_prune",
            )

        seg.arm_count += 1
        due = t + self.override_interval
        timer = TimerRecord(
            id=timer_id, due_at=due, kind="prune_override",
            source=source, group=group, segment=seg_id,
            prune_from=str(frm), epoch=seg.arm_count,
        )
        self.timers[timer_id] = timer
        seg.status = PruneStatus.PENDING_OVERRIDE
        seg.prune_timer_id = timer_id
        seg.prune_due = due
        seg.prune_from = str(frm)

        self.trace.add(
            "observation", t=t, action="prune_armed",
            source=source, group=group, segment=seg_id,
            timer_id=timer_id, due_at=due,
            override_interval=self.override_interval,
            **{"from": str(frm)}, epoch=seg.arm_count,
        )

    def _msg_override(self, source, group, seg_id, frm, t) -> None:
        gs, seg = self._require_seg(source, group, seg_id)
        if not frm:
            raise ScenarioError("prune_override message requires 'from'")
        # The overriding router still has listeners: assert its interest and
        # revoke the pending prune action.
        seg.interested_peers.add(str(frm))
        revoked = self._revoke_pending_prune(
            gs, seg, t, reason=f"prune_override:{frm}"
        )
        self.trace.add(
            "observation", t=t, action="prune_override_received",
            source=source, group=group, segment=seg_id, peer=str(frm),
            prune_revoked=revoked,
            interested_peers=sorted(seg.interested_peers),
        )
        if seg.status == PruneStatus.PRUNED:
            seg.status = PruneStatus.NONE
            seg.prune_epoch += 1
        self._refresh_upstream(gs, t, cause="prune_override")

    def _msg_graft(self, source, group, seg_id, frm, t, msg) -> None:
        gs, seg = self._require_seg(source, group, seg_id)
        if not frm:
            raise ScenarioError("graft message requires 'from'")
        seq = msg.get("seq")
        if not isinstance(seq, int) or isinstance(seq, bool):
            raise ScenarioError("graft message requires an integer 'seq'")

        seg.interested_peers.add(str(frm))
        self._revoke_pending_prune(gs, seg, t, reason=f"graft:{frm}")
        if seg.status == PruneStatus.PRUNED:
            seg.status = PruneStatus.NONE
            seg.prune_epoch += 1
            self.trace.add(
                "observation", t=t, action="segment_reactivated",
                source=source, group=group, segment=seg_id,
                reason=f"graft_after_commit:{frm}",
            )

        # The bench is the upstream router on this segment: answer the
        # sequenced Graft with a GraftAck echoing the same sequence.
        egress_port = self.topology.segments[seg_id].port
        self._emit_control(
            t, MsgKind.GRAFT_ACK, source, group,
            port=egress_port, to=str(frm), seq=seq, segment=seg_id,
        )
        self.trace.add(
            "observation", t=t, action="graft_ack_sent",
            source=source, group=group, segment=seg_id,
            to=str(frm), seq=seq, port=egress_port,
        )
        self._refresh_upstream(gs, t, cause="downstream_graft")

    def _msg_graft_ack(self, source, group, frm, t, msg) -> None:
        gs = self.get_state(source, group)
        up = gs.upstream
        seq = msg.get("seq")
        if not isinstance(seq, int) or isinstance(seq, bool):
            raise ScenarioError("graft_ack requires an integer 'seq'")
        frm = str(frm) if frm is not None else None
        ack_port = msg.get("port")

        req = up.grafts.get(seq)
        matched = False
        reason: str
        expected_neighbor = req.neighbor if req is not None else None

        if req is None:
            reason = "unknown_seq"
        elif req.acked:
            reason = "already_acked"
        elif frm is None:
            reason = "missing_from"
        elif frm != req.neighbor:
            # The core defensive rule: an ack from an old upstream neighbour
            # can never complete the request sent to the new neighbour, even
            # if it carries the same sequence number.
            reason = "stale_neighbor"
        elif ack_port is not None and ack_port != req.port:
            reason = "wrong_ingress"
        else:
            req.acked = True
            up.confirmed_seq = seq
            if up.active_seq == seq:
                up.active_seq = None
                # The sequenced graft for the current upstream is confirmed:
                # the subscription is active on this RPF neighbour again.
                up.phase = UpstreamPhase.JOINED
            matched = True
            reason = "matched"

        self.trace.add(
            "observation", t=t, action="graft_ack_result",
            source=source, group=group, seq=seq,
            **{"from": frm},
            matched=matched, reason=reason,
            expected_neighbor=expected_neighbor,
            current_neighbor=up.neighbor,
            current_port=up.port, generation=up.generation,
            active_seq=up.active_seq,
            pending_seqs=up.pending_seqs(),
        )

    # ------------------------------------------------------------------
    # Event handler -- data plane
    # ------------------------------------------------------------------

    def _ev_data(self, ev: dict[str, Any], t: float) -> None:
        source, group = _sg(ev)
        packet_id = ev.get("packet_id") or ev.get("id")
        if packet_id is None:
            self._data_counter += 1
            packet_id = f"pkt-{self._data_counter}"
        arrival = ev.get("arrival_port") or ev.get("port")
        if not arrival:
            raise ScenarioError("data event requires 'arrival_port'")

        gs = self.states.get((source, group))
        if gs is None:
            self.trace.add(
                "drop", t=t, packet=packet_id,
                source=source, group=group, port=arrival,
                reason="no_state", detail="no (source,group) state exists",
            )
            return

        up = gs.upstream
        if not up.port:
            self.trace.add(
                "drop", t=t, packet=packet_id,
                source=source, group=group, port=arrival,
                reason="no_upstream_ingress",
                detail="RPF upstream port not configured",
            )
            return

        # Reverse-path check: packets are accepted only from the current
        # reverse-path ingress for this (S,G).
        if arrival != up.port:
            self.trace.add(
                "drop", t=t, packet=packet_id,
                source=source, group=group, port=arrival,
                reason="rpf_check_failed",
                detail=(f"arrived on {arrival!r}, current RPF ingress is "
                        f"{up.port!r} via {up.neighbor!r}"),
                expected_port=up.port, expected_neighbor=up.neighbor,
            )
            return

        forwarded = 0
        for seg_id, seg in gs.segments.items():
            spec = self.topology.segments[seg_id]
            # Upstream (reverse-path) segments are never downstream egresses;
            # the RPF ingress port is validated separately above.
            if spec.role == "upstream":
                continue
            egress = spec.port
            if seg.status == PruneStatus.PRUNED:
                self.trace.add(
                    "observation", t=t, action="forward_skipped",
                    packet=packet_id, source=source, group=group,
                    segment=seg_id, egress=egress, reason="segment_pruned",
                )
                continue
            if not seg.forwarding_eligible():
                self.trace.add(
                    "observation", t=t, action="forward_skipped",
                    packet=packet_id, source=source, group=group,
                    segment=seg_id, egress=egress,
                    reason="no_known_interest",
                )
                continue
            self.trace.add(
                "forward", t=t, packet=packet_id,
                source=source, group=group,
                ingress=arrival, egress=egress, segment=seg_id,
                media="shared" if spec.shared else "p2p",
            )
            forwarded += 1

        if forwarded == 0:
            self.trace.add(
                "observation", t=t, action="data_no_egress",
                packet=packet_id, source=source, group=group,
                ingress=arrival,
            )

    # ------------------------------------------------------------------
    # Timer firing
    # ------------------------------------------------------------------

    def _ev_fire_timer(self, ev: dict[str, Any], t: float) -> None:
        timer_id = ev.get("timer_id")
        if not timer_id:
            raise ScenarioError("fire_timer requires 'timer_id'")
        self.fire_timer(str(timer_id), t)

    def fire_timer(self, timer_id: str, t: float | None = None) -> None:
        """Fire a timer callback (used by ``fire_timer`` events and tests)."""
        timer = self.timers.get(timer_id)
        now = self.now if t is None else float(t)
        if timer is None:
            raise ScenarioError(f"unknown timer {timer_id!r}")
        if timer.canceled:
            self.trace.add(
                "observation", t=now, action="timer_fire_skipped",
                timer_id=timer_id, reason="canceled_before_expiry",
                source=timer.source, group=timer.group, segment=timer.segment,
            )
            return
        if timer.fired:
            self.trace.add(
                "observation", t=now, action="timer_fire_skipped",
                timer_id=timer_id, reason="already_fired",
                source=timer.source, group=timer.group, segment=timer.segment,
            )
            return

        timer.fired = True
        gs = self.get_state(timer.source, timer.group)
        seg = gs.segment(timer.segment)
        self._commit_prune(gs, seg, now, timer=timer,
                           prune_from=timer.prune_from)

    # ------------------------------------------------------------------
    # Internal state transitions
    # ------------------------------------------------------------------

    def _cancel_timer(
        self, timer_id: str, *, reason: str, t: float
    ) -> TimerRecord | None:
        timer = self.timers.get(timer_id)
        if timer is None or timer.canceled or timer.fired:
            return timer
        timer.canceled = True
        self.trace.add(
            "observation", t=t, action="timer_canceled",
            timer_id=timer_id, reason=reason,
            source=timer.source, group=timer.group, segment=timer.segment,
        )
        return timer

    def _revoke_pending_prune(
        self,
        gs: GroupState,
        seg: SegmentState,
        t: float,
        *,
        reason: str,
    ) -> bool:
        """Cancel the pending override timer; return whether a prune was revoked."""
        timer_id = seg.prune_timer_id
        if timer_id is None:
            return False
        timer = self.timers.get(timer_id)
        if timer is None or timer.canceled or timer.fired:
            seg.prune_timer_id = None
            seg.prune_due = None
            seg.prune_from = None
            seg.status = PruneStatus.NONE if seg.status == PruneStatus.PENDING_OVERRIDE else seg.status
            return False

        self._cancel_timer(timer_id, reason=reason, t=t)
        seg.prune_timer_id = None
        seg.prune_due = None
        seg.prune_from = None
        seg.status = PruneStatus.NONE
        self.trace.add(
            "observation", t=t, action="prune_revoked",
            source=gs.source, group=gs.group, segment=seg.segment_id,
            timer_id=timer_id, reason=reason,
        )
        return True

    def _commit_prune(
        self,
        gs: GroupState,
        seg: SegmentState,
        t: float,
        *,
        timer: TimerRecord | None,
        prune_from: str | None,
    ) -> None:
        seg.status = PruneStatus.PRUNED
        seg.prune_timer_id = None
        seg.prune_due = None
        seg.prune_from = None
        seg.prune_epoch += 1
        self.trace.add(
            "observation", t=t, action="prune_committed",
            source=gs.source, group=gs.group, segment=seg.segment_id,
            timer_id=timer.id if timer is not None else None,
            prune_from=prune_from, prune_epoch=seg.prune_epoch,
        )
        self._refresh_upstream(gs, t, cause="override_expired")

    def _has_downstream_interest(self, gs: GroupState) -> bool:
        """Whether any *downstream-role* segment is currently eligible."""
        for seg_id, seg in gs.segments.items():
            spec = self.topology.segments.get(seg_id)
            if spec is not None and spec.role == "upstream":
                continue
            if seg.forwarding_eligible():
                return True
        return False

    def _refresh_upstream(
        self, gs: GroupState, t: float, *, cause: str
    ) -> None:
        """Drive upstream Join/Prune/Graft from downstream interest."""
        up = gs.upstream
        if not up.port or not up.neighbor:
            return
        wanted = self._has_downstream_interest(gs)

        if wanted and up.phase in (UpstreamPhase.NONE, UpstreamPhase.PRUNED):
            if up.phase == UpstreamPhase.PRUNED:
                # The upstream branch was pruned: re-establish with a
                # sequenced Graft so the new request has its own ack key.
                seq = up.seq_next + 1
                up.seq_next = seq
                req = GraftRequest(
                    seq=seq, neighbor=up.neighbor, port=up.port,
                    sent_at=t, generation=up.generation,
                )
                up.grafts[seq] = req
                up.active_seq = seq
                up.phase = UpstreamPhase.GRAFTED
                self.trace.add(
                    "observation", t=t, action="upstream_graft",
                    source=gs.source, group=gs.group, cause=cause,
                    graft_seq=seq, generation=up.generation,
                )
                self._emit_control(
                    t, MsgKind.GRAFT, gs.source, gs.group,
                    port=up.port, to=up.neighbor, seq=seq,
                    extra={"cause": cause, "generation": up.generation},
                )
            else:
                up.phase = UpstreamPhase.JOINED
                self._emit_control(
                    t, MsgKind.JOIN, gs.source, gs.group,
                    port=up.port, to=up.neighbor,
                    extra={"cause": cause},
                )
        elif not wanted and up.phase in (
            UpstreamPhase.JOINED, UpstreamPhase.GRAFTED
        ):
            up.phase = UpstreamPhase.PRUNED
            up.active_seq = None
            self._emit_control(
                t, MsgKind.PRUNE, gs.source, gs.group,
                port=up.port, to=up.neighbor,
                extra={"cause": cause},
            )

    # ------------------------------------------------------------------
    # Output helpers
    # ------------------------------------------------------------------

    def _emit_control(
        self,
        t: float,
        msg: str,
        source: str,
        group: str,
        *,
        dir: str = "out",  # noqa: A002 - stored as the trace's "dir" field
        port: str | None,
        to: str | None = None,
        frm: str | None = None,
        seq: int | None = None,
        segment: str | None = None,
        extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        fields: dict[str, Any] = {
            "t": t,
            "dir": dir,
            "msg": msg,
            "source": source,
            "group": group,
            "port": port,
            "to": to,
            "seq": seq,
            "segment": segment,
        }
        if frm is not None:
            fields["from"] = frm
        if extra:
            fields.update(extra)
        return self.trace.add(TraceKind.CONTROL, **fields)


def _sg(ev: dict[str, Any]) -> tuple[str, str]:
    source = ev.get("source")
    group = ev.get("group")
    if not source or not group:
        raise ScenarioError("event requires 'source' and 'group'")
    return str(source), str(group)


def _seg_id(ev: dict[str, Any]) -> str:
    seg = ev.get("segment")
    if not seg:
        raise ScenarioError("event requires 'segment'")
    return str(seg)


# ---------------------------------------------------------------------------
# Scenario entry points
# ---------------------------------------------------------------------------

def load_scenario(path: str | Path) -> dict[str, Any]:
    with Path(path).open("r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict):
        raise ScenarioError(f"scenario {path!r} must be a JSON object")
    return data


def run_scenario(
    scenario: dict[str, Any],
    *,
    override_interval: float | None = None,
) -> ReplayResult:
    """Build a bench from a scenario dict and replay its events."""
    topology = Topology.from_dict(scenario.get("topology", {}))
    interval = (
        override_interval
        if override_interval is not None
        else float(scenario.get("override_interval", 2.5))
    )
    bench = ReplayBench(topology, override_interval=interval)

    for up in scenario.get("initial_upstreams", []):
        bench.configure_upstream(
            str(up["source"]), str(up["group"]),
            str(up["port"]), str(up["neighbor"]),
        )

    events = scenario.get("events", [])
    if not isinstance(events, list):
        raise ScenarioError("scenario 'events' must be a list")
    bench.replay(events, sort_by_time=bool(scenario.get("sort_by_time", False)))
    return ReplayResult(bench=bench, trace=bench.trace, scenario=scenario)
