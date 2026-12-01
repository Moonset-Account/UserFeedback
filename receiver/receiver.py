"""离线接收模块核心实现。

安全模型（题面规定的防御性判断）
--------------------------------
1. 分组准入只依据**到达当时**的可信时钟上界：
   仅当 ``arrival_upper_ms < (slot + d) * T`` 时纳入候验。
   时钟区间事后收窄不会、也无法追认当时已被拒绝的分组——拒绝结论与
   当时观测值一起固化在 ``_rejected`` 中，重投只产生重放轨迹。
2. 若准入时该时隙密钥已经披露（接收端已持有可信链密钥），按 TESLA
   安全规则拒绝（``key_already_known``），防止“先披露后到达”的伪造。
3. 密钥只在通过单向摘要链校验后接受；公布可乱序、重复或跳格，
   接受一个高点密钥即沿链补出中间所有时隙的密钥。
4. 换链交接分组必须在旧链上通过 MAC 认证，且显式绑定新世代与新承诺；
   未确认换链前出现的新世代分组一律拒绝。
5. 时隙在时钟越过保留窗口后关闭：已认证的消息按世代内时隙序释放，
   未满足条件的时隙形成带原因的缺失记录。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from receiver.models import (
    ChainConfig,
    ClockEvent,
    Event,
    GenerationSwitchedEvent,
    HandoverConfirmedEvent,
    HandoverPacket,
    KeyEvent,
    KeyPacket,
    MissingRecord,
    Packet,
    RejectedEvent,
    Release,
    ReplayEvent,
    EVENT_HANDOVER_BUFFERED,
    EVENT_KEY_ACCEPTED,
    EVENT_KEY_DUPLICATE,
    EVENT_KEY_CONFLICT,
    EVENT_KEY_LATE,
    REASON_BAD_KEY,
    REASON_BAD_TAG,
    REASON_CONFLICT,
    REASON_HANDOVER_UNBOUND,
    REASON_KEY_ALREADY_KNOWN,
    REASON_KEY_UNDISCLOSED,
    REASON_LATE_ARRIVAL,
    REASON_NO_PACKET,
    REASON_REJECTED_PACKET,
    REASON_SLOT_BEYOND_BOUNDARY,
    REASON_UNKNOWN_GENERATION,
)
from receiver.primitives import (
    canonical_aad,
    chain_step,
    mac_key,
    tag_matches,
    verify_chain_key,
)

# 重放轨迹类型
REPLAY_DUPLICATE = "duplicate"
REPLAY_CONFLICT = "conflict"
REPLAY_REJECTED_REDELIVERY = "rejected_redelivery"
REPLAY_LATE_DISCLOSURE = "late_disclosure"
REPLAY_CROSS_CHAIN_SAME_SLOT = "cross_chain_same_slot"

# 时隙记录状态
_STATUS_ADMITTED = "admitted"
_STATUS_VERIFIED = "verified"
_STATUS_CLOSED = "closed"


@dataclass
class _SlotRecord:
    """单个时隙的内部记录；关闭的合成时隙 ``packet`` 为 None。"""

    status: str
    packet: Optional[Packet] = None
    close_reason: Optional[str] = None


@dataclass
class _ChainState:
    config: ChainConfig
    keys: dict[int, bytes] = field(default_factory=dict)
    slots: dict[int, _SlotRecord] = field(default_factory=dict)
    closed_upto: int = -1
    release_cursor: int = 0
    handover_to: Optional[int] = None
    handover_anchor: Optional[int] = None


class OfflineReceiver:
    """公告离线接收端。

    :param initial_config: 首条摘要链（世代 0）的配置与承诺。
    """

    def __init__(self, initial_config: ChainConfig) -> None:
        if initial_config.generation != 0:
            raise ValueError("首条链的世代必须为 0")
        self._chains: dict[int, _ChainState] = {0: _ChainState(initial_config)}
        self._active_generation = 0
        # (generation, slot) -> 固化的拒绝原因
        self._rejected: dict[tuple[int, int], str] = {}
        # 已通过认证的分组历史（跨链同序号判定需要，泵弹出槽位后仍可查）。
        self._verified_history: dict[tuple[int, int], Packet] = {}
        self._pending_handovers: list[tuple[HandoverPacket, int]] = []
        self._clock_high_water_ms = 0
        self.events: list[object] = []
        self.releases: list[Release] = []
        self.missing: list[MissingRecord] = []

    # ------------------------------------------------------------------
    # 只读视图
    # ------------------------------------------------------------------
    @property
    def clock_high_water_ms(self) -> int:
        return self._clock_high_water_ms

    @property
    def active_generation(self) -> int:
        return self._active_generation

    def known_keys(self, generation: int) -> dict[int, bytes]:
        """返回某世代已确认时隙密钥的副本（调试/测试用）。"""
        state = self._chains.get(generation)
        return dict(state.keys) if state else {}

    def is_closed(self, generation: int, slot: int) -> bool:
        state = self._chains.get(generation)
        return bool(state and slot <= state.closed_upto)

    # ------------------------------------------------------------------
    # 入口 1：接收带认证标签的分组
    # ------------------------------------------------------------------
    def handle_packet(self, packet: Packet) -> list[object]:
        events: list[object] = []
        self._observe_clock(packet.arrival_upper_ms, events)

        state = self._chains.get(packet.generation)
        if state is None:
            self._reject(
                events,
                packet.generation,
                packet.slot,
                REASON_UNKNOWN_GENERATION,
                "换链交接尚未确认，新世代分组不得纳入",
            )
            return events

        cfg = state.config
        if packet.slot > cfg.max_slot:
            self._reject(
                events,
                packet.generation,
                packet.slot,
                REASON_SLOT_BEYOND_BOUNDARY,
                f"时隙 {packet.slot} 超出链上界 {cfg.max_slot}",
            )
            return events

        key_id = (packet.generation, packet.slot)

        # 规则 1 的固化：当时拒绝的结论不随时钟收窄而改变。
        if key_id in self._rejected:
            self._record(
                events,
                ReplayEvent(
                    replay_type=REPLAY_REJECTED_REDELIVERY,
                    generation=packet.generation,
                    slot=packet.slot,
                    detail=(
                        "该时隙分组曾因 "
                        f"{self._rejected[key_id]} 被拒，重投不能追认"
                    ),
                    observed_at_ms=packet.arrival_upper_ms,
                ),
            )
            self._record(
                events,
                RejectedEvent(
                    generation=packet.generation,
                    slot=packet.slot,
                    reason=REASON_REJECTED_PACKET,
                    detail="拒绝结论已固化，重投仍拒绝",
                ),
            )
            return events

        # 时隙已离开保留窗口：迟到的实体分组无法再纳入。
        if packet.slot <= state.closed_upto:
            self._reject(
                events,
                packet.generation,
                packet.slot,
                REASON_LATE_ARRIVAL,
                "时隙已关闭，分组到达晚于保留窗口",
            )
            return events

        existing = state.slots.get(packet.slot)
        if existing is not None and existing.packet is not None:
            # 同世代同时隙的重复/冲突；跨链同序号在另一世代独立成轨。
            same = (
                existing.packet.payload == packet.payload
                and existing.packet.tag == packet.tag
            )
            if same:
                replay_type, detail = (
                    REPLAY_DUPLICATE,
                    "完全相同的分组重复到达",
                )
            else:
                replay_type, detail = (
                    REPLAY_CONFLICT,
                    "同时隙出现内容/标签冲突的分组，保留先到者",
                )
            self._record(
                events,
                ReplayEvent(
                    replay_type=replay_type,
                    generation=packet.generation,
                    slot=packet.slot,
                    detail=detail,
                    observed_at_ms=packet.arrival_upper_ms,
                ),
            )
            if not same:
                self._record(
                    events,
                    RejectedEvent(
                        generation=packet.generation,
                        slot=packet.slot,
                        reason=REASON_CONFLICT,
                        detail="冲突副本拒绝，候验中的先到分组不受影响",
                    ),
                )
            return events

        # 规则 2：密钥已披露后到达的分组不可信。
        if packet.slot in state.keys:
            self._reject(
                events,
                packet.generation,
                packet.slot,
                REASON_KEY_ALREADY_KNOWN,
                "分组到达时对应时隙密钥已经披露",
            )
            return events

        # 规则 1（核心）：到达上界必须严格早于披露时刻。
        disclosure_at = cfg.disclosure_time_ms(packet.slot)
        if packet.arrival_upper_ms >= disclosure_at:
            self._reject(
                events,
                packet.generation,
                packet.slot,
                REASON_LATE_ARRIVAL,
                (
                    f"到达上界 {packet.arrival_upper_ms} 不严格早于披露时刻 "
                    f"{disclosure_at}"
                ),
            )
            return events

        # 纳入候验
        state.slots[packet.slot] = _SlotRecord(
            status=_STATUS_ADMITTED, packet=packet
        )
        self._note_cross_chain_coexistence(packet, events)
        self._try_verify(state, packet.slot, state.slots[packet.slot], events)

        self._finalize_due(state, events)
        self._pump(events)
        return events

    # ------------------------------------------------------------------
    # 入口 2：密钥公布（乱序 / 重复 / 跳格）
    # ------------------------------------------------------------------
    def handle_key(self, key_packet: KeyPacket, observed_at_ms: int) -> list[object]:
        events: list[object] = []
        self._observe_clock(observed_at_ms, events)

        state = self._chains.get(key_packet.generation)
        if state is None:
            self._reject(
                events,
                key_packet.generation,
                key_packet.slot,
                REASON_UNKNOWN_GENERATION,
                "未知世代的密钥公布，无承诺可锚定",
            )
            return events

        cfg = state.config
        if key_packet.slot < 0 or key_packet.slot > cfg.max_slot:
            self._reject(
                events,
                key_packet.generation,
                key_packet.slot,
                REASON_SLOT_BEYOND_BOUNDARY,
                "密钥时隙超出链边界",
            )
            return events

        slot, key = key_packet.slot, key_packet.key
        prior = state.keys.get(slot)
        if prior is not None:
            if prior == key:
                self._record(
                    events,
                    KeyEvent(
                        kind=EVENT_KEY_DUPLICATE,
                        generation=key_packet.generation,
                        slot=slot,
                        detail="同一时隙密钥重复公布，内容一致，幂等忽略",
                    ),
                )
            else:
                self._record(
                    events,
                    KeyEvent(
                        kind=EVENT_KEY_CONFLICT,
                        generation=key_packet.generation,
                        slot=slot,
                        detail="同一时隙公布了冲突密钥，保留已确认的链上密钥",
                    ),
                )
                self._reject(
                    events,
                    key_packet.generation,
                    slot,
                    REASON_CONFLICT,
                    "冲突密钥与既有链密钥不一致",
                )
            return events

        # 用承诺做链校验；已持有可信密钥时可就近锚定，减少迭代。
        if not state.keys:
            ok = verify_chain_key(key, slot, cfg.commitment)
        else:
            anchor_slot, anchor_key = self._highest_anchor(state)
            if slot >= anchor_slot:
                ok = verify_chain_key(key, slot, cfg.commitment)
            else:
                probe = key
                for _ in range(anchor_slot - slot):
                    probe = chain_step(probe)
                ok = probe == anchor_key
        if not ok:
            self._reject(
                events,
                key_packet.generation,
                slot,
                REASON_BAD_KEY,
                "密钥无法通过单向摘要链校验",
            )
            return events

        late = slot <= state.closed_upto
        self._install_key(state, slot, key, events)
        # 新密钥可能正好是某个缓存交接的锚点，尝试补确认。
        self._drain_pending_handovers(events)
        if late:
            # 迟到披露：链上为真，但时隙已出保留窗口，只记录重放轨迹。
            self._record(
                events,
                KeyEvent(
                    kind=EVENT_KEY_LATE,
                    generation=key_packet.generation,
                    slot=slot,
                    detail="迟到披露：时隙已关闭，密钥不入证、不改写缺失记录",
                ),
            )
            self._record(
                events,
                ReplayEvent(
                    replay_type=REPLAY_LATE_DISCLOSURE,
                    generation=key_packet.generation,
                    slot=slot,
                    detail=(
                        "密钥在保留窗口关闭后才公布，候验分组无法被补证，"
                        "缺失记录维持原样"
                    ),
                    observed_at_ms=observed_at_ms,
                ),
            )

        self._finalize_due(state, events)
        self._pump(events)
        return events

    # ------------------------------------------------------------------
    # 入口 3：换链交接
    # ------------------------------------------------------------------
    def handle_handover(
        self, handover: HandoverPacket, observed_at_ms: int
    ) -> list[object]:
        events: list[object] = []
        self._observe_clock(observed_at_ms, events)

        state = self._chains.get(handover.old_generation)
        if state is None:
            self._reject(
                events,
                handover.old_generation,
                handover.anchor_slot,
                REASON_HANDOVER_UNBOUND,
                "交接分组引用了未知旧链",
            )
            return events

        cfg = state.config
        if handover.anchor_slot > cfg.max_slot:
            self._reject(
                events,
                handover.old_generation,
                handover.anchor_slot,
                REASON_SLOT_BEYOND_BOUNDARY,
                "交接锚点时隙超出旧链边界",
            )
            return events

        if handover.new_generation in self._chains:
            # 幂等：同一交接重复到达。
            self._record(
                events,
                ReplayEvent(
                    replay_type=REPLAY_DUPLICATE,
                    generation=handover.new_generation,
                    slot=handover.anchor_slot,
                    detail="换链交接重复到达，已确认，幂等忽略",
                    observed_at_ms=observed_at_ms,
                ),
            )
            return events

        anchor_key = state.keys.get(handover.anchor_slot)
        if anchor_key is None:
            # 锚点密钥未到：缓存交接，等密钥公布后再认证（此时不采信内容）。
            self._pending_handovers.append((handover, observed_at_ms))
            self._record(
                events,
                Event(
                    kind=EVENT_HANDOVER_BUFFERED,
                    generation=handover.old_generation,
                    slot=handover.anchor_slot,
                    detail="交接分组已缓存，等待锚点时隙密钥披露后认证",
                ),
            )
            return events

        self._confirm_handover(state, handover, events, buffered=False)
        self._drain_pending_handovers(events)

        for chain_state in self._chains.values():
            self._finalize_due(chain_state, events)
        self._pump(events)
        return events

    # ------------------------------------------------------------------
    # 入口 4：显式推进可信时钟（无消息到达时也能关闭窗口）
    # ------------------------------------------------------------------
    def advance_clock(self, upper_bound_ms: int) -> list[object]:
        events: list[object] = []
        self._observe_clock(upper_bound_ms, events)
        for chain_state in self._chains.values():
            self._finalize_due(chain_state, events)
        self._pump(events)
        return events

    # ==================================================================
    # 内部机制
    # ==================================================================
    def _observe_clock(self, upper_bound_ms: int, events: list[object]) -> None:
        if upper_bound_ms > self._clock_high_water_ms:
            self._clock_high_water_ms = upper_bound_ms
            self._record(
                events,
                ClockEvent(
                    clock_high_water_ms=upper_bound_ms,
                    detail="可信时钟上界抬升（只增不减，收窄不追认）",
                ),
            )

    def _record(self, sink: list[object], event: object) -> None:
        sink.append(event)
        self.events.append(event)

    def _reject(
        self,
        sink: list[object],
        generation: Optional[int],
        slot: Optional[int],
        reason: str,
        detail: str,
    ) -> None:
        self._record(
            sink,
            RejectedEvent(
                generation=generation, slot=slot, reason=reason, detail=detail
            ),
        )
        if generation is not None and slot is not None:
            # 固化拒绝结论；已有合法候验记录的时隙不被污染。
            state = self._chains.get(generation)
            if state is None or slot not in state.slots:
                self._rejected[(generation, slot)] = reason

    def _highest_anchor(self, state: _ChainState) -> tuple[int, bytes]:
        highest = max(state.keys)
        return highest, state.keys[highest]

    def _install_key(
        self,
        state: _ChainState,
        slot: int,
        key: bytes,
        events: list[object],
    ) -> None:
        # 沿链补出中间时隙密钥，覆盖“跳过几格”的公布方式。
        derived: dict[int, bytes] = {slot: key}
        cursor = slot
        current = key
        while cursor > 0 and (cursor - 1) not in state.keys:
            current = chain_step(current)
            cursor -= 1
            derived[cursor] = current

        # 与已确认的低点密钥对撞校验（防御性分支，正常链上不会触发）。
        for derived_slot, derived_key in derived.items():
            existing = state.keys.get(derived_slot)
            if existing is not None and existing != derived_key:
                self._reject(
                    events,
                    state.config.generation,
                    derived_slot,
                    REASON_BAD_KEY,
                    "补链派生密钥与既有密钥冲突",
                )
                return
        state.keys.update(derived)

        # 对所有刚拿到密钥、仍在候验的时隙补证候验。
        for derived_slot in sorted(derived):
            record = state.slots.get(derived_slot)
            if record is not None and record.status == _STATUS_ADMITTED:
                self._try_verify(state, derived_slot, record, events)

        self._record(
            events,
            KeyEvent(
                kind=EVENT_KEY_ACCEPTED,
                generation=state.config.generation,
                slot=slot,
                detail=f"密钥通过摘要链校验，连带确认 {len(derived)} 个时隙密钥",
            ),
        )

    def _try_verify(
        self,
        state: _ChainState,
        slot: int,
        record: _SlotRecord,
        events: list[object],
    ) -> None:
        key = state.keys.get(slot)
        if key is None or record.status != _STATUS_ADMITTED:
            return
        packet = record.packet
        assert packet is not None
        aad = canonical_aad((packet.generation, packet.slot, packet.payload))
        if tag_matches(packet.tag, mac_key(key), aad):
            record.status = _STATUS_VERIFIED
            self._verified_history[
                (state.config.generation, slot)
            ] = packet
        else:
            # 密钥已可信而标签不符：认证失败，移出候验并固化。
            state.slots.pop(slot, None)
            self._rejected[(state.config.generation, slot)] = REASON_BAD_TAG
            self._reject(
                events,
                state.config.generation,
                slot,
                REASON_BAD_TAG,
                "候验分组 MAC 与已披露密钥不匹配",
            )

    def _finalize_due(self, state: _ChainState, events: list[object]) -> None:
        """关闭所有时钟已越过保留窗口的时隙。

        关闭的时隙入槽为合成记录（或把候验记录标记关闭），随后由
        :meth:`_pump` 按保序光标统一出队，因此每个缺口恰好记账一次。
        """
        cfg = state.config
        close_slot = (
            self._clock_high_water_ms // cfg.slot_length_ms
            - cfg.disclosure_delay
            - cfg.retention_window
        )
        upper = min(cfg.max_slot, close_slot)
        while state.closed_upto < upper:
            slot = state.closed_upto + 1
            state.closed_upto = slot
            record = state.slots.get(slot)
            if record is not None and record.status == _STATUS_VERIFIED:
                continue  # 已认证，交给 _pump 按序释放
            if record is not None:
                # 窗口关闭时仍未拿到可信密钥。
                record.status = _STATUS_CLOSED
                record.close_reason = REASON_KEY_UNDISCLOSED
                continue
            reason = self._rejected.get((cfg.generation, slot))
            # 换链确认前的 unknown_generation 拒绝属于“链路尚未建立”，
            # 不能污染该时隙最终的缺口原因。
            if reason == REASON_UNKNOWN_GENERATION:
                reason = REASON_NO_PACKET
            state.slots[slot] = _SlotRecord(
                status=_STATUS_CLOSED,
                close_reason=reason or REASON_NO_PACKET,
            )

    def _pump(self, events: list[object]) -> None:
        """按世代、时隙序向应用释放；缺口同步形成缺失记录。

        保序规则：
        * 已认证时隙 -> 释放；已关闭时隙 -> 写带原因的缺失记录；
        * 时隙没有任何结论（无记录且未关闭，或仍在候验）-> 停住等待，
          因为分组/密钥可能稍后才到，绝不在结论形成前滑过；
        * 当前世代光标越过链尾、且存在已确认交接时才切换到下一世代。
        """
        while True:
            state = self._chains.get(self._active_generation)
            if state is None:
                return
            cfg = state.config
            progressed = False
            while state.release_cursor <= cfg.max_slot:
                slot = state.release_cursor
                record = state.slots.get(slot)
                if record is None or record.status == _STATUS_ADMITTED:
                    break  # 结论未形成，保序等待
                state.release_cursor += 1
                progressed = True
                if record.status == _STATUS_VERIFIED:
                    assert record.packet is not None
                    self.releases.append(
                        Release(
                            generation=cfg.generation,
                            slot=slot,
                            payload=record.packet.payload,
                        )
                    )
                elif record.status == _STATUS_CLOSED:
                    self.missing.append(
                        MissingRecord(
                            generation=cfg.generation,
                            slot=slot,
                            reason=record.close_reason or REASON_NO_PACKET,
                        )
                    )
                state.slots.pop(slot, None)

            if state.release_cursor > cfg.max_slot and state.handover_to is not None:
                next_gen = state.handover_to
                self._active_generation = next_gen
                self._record(
                    events,
                    GenerationSwitchedEvent(
                        generation=next_gen,
                        detail=(
                            f"世代 {cfg.generation} 已排空，"
                            f"按交接锚点 {state.handover_anchor} "
                            f"切到世代 {next_gen}"
                        ),
                    ),
                )
                continue
            if not progressed:
                return

    def _note_cross_chain_coexistence(
        self, packet: Packet, events: list[object]
    ) -> None:
        """跨链同序号并存：合法的新世代分组照常准入，仅留重放轨迹。"""
        for gen in range(packet.generation):
            prior_packet = self._verified_history.get((gen, packet.slot))
            if prior_packet is None:
                state = self._chains.get(gen)
                prior = state.slots.get(packet.slot) if state else None
                prior_packet = prior.packet if prior is not None else None
            if prior_packet is None and (gen, packet.slot) not in self._rejected:
                continue
            # 重放副本判定：新分组与旧链同序号实体的载荷、标签逐字节相同，
            # 即把旧链分组改头换面投到新世代（其 MAC 在新链密钥下必失败）。
            replayed = (
                prior_packet is not None
                and prior_packet.payload == packet.payload
                and prior_packet.tag == packet.tag
            )
            detail = (
                "新世代携带与旧世代完全相同的分组（跨链重放副本，"
                "标签在新链下无法通过认证）"
                if replayed
                else "跨链同序号并存：时隙号在新旧世代各自独立成轨"
            )
            self._record(
                events,
                ReplayEvent(
                    replay_type=REPLAY_CROSS_CHAIN_SAME_SLOT,
                    generation=packet.generation,
                    slot=packet.slot,
                    detail=detail,
                    observed_at_ms=packet.arrival_upper_ms,
                ),
            )
            return

    def _handover_tag_ok(
        self, handover: HandoverPacket, anchor_key: bytes
    ) -> bool:
        aad = canonical_aad(
            (
                handover.old_generation,
                handover.anchor_slot,
                handover.new_generation,
                handover.new_commitment,
                handover.new_max_slot,
                handover.new_disclosure_delay,
                handover.new_retention_window,
            )
        )
        return tag_matches(handover.tag, mac_key(anchor_key), aad)

    def _confirm_handover(
        self,
        state: _ChainState,
        handover: HandoverPacket,
        events: list[object],
        buffered: bool,
    ) -> None:
        anchor_key = state.keys.get(handover.anchor_slot)
        assert anchor_key is not None
        if not self._handover_tag_ok(handover, anchor_key):
            self._reject(
                events,
                handover.old_generation,
                handover.anchor_slot,
                REASON_BAD_TAG,
                "换链交接分组 MAC 认证失败，承诺绑定不可信",
            )
            return

        cfg = state.config
        new_config = ChainConfig(
            generation=handover.new_generation,
            commitment=handover.new_commitment,
            slot_length_ms=cfg.slot_length_ms,
            disclosure_delay=handover.new_disclosure_delay,
            retention_window=handover.new_retention_window,
            max_slot=handover.new_max_slot,
        )
        self._chains[handover.new_generation] = _ChainState(new_config)
        state.handover_to = handover.new_generation
        state.handover_anchor = handover.anchor_slot
        self._record(
            events,
            HandoverConfirmedEvent(
                old_generation=handover.old_generation,
                new_generation=handover.new_generation,
                anchor_slot=handover.anchor_slot,
                new_commitment=handover.new_commitment,
                detail=(
                    "缓存交接在锚点密钥披露后补确认"
                    if buffered
                    else "新链承诺与分组世代已绑定到经旧链认证的交接上"
                ),
            ),
        )

    def _drain_pending_handovers(self, events: list[object]) -> None:
        remaining: list[tuple[HandoverPacket, int]] = []
        for handover, _observed_at in self._pending_handovers:
            state = self._chains.get(handover.old_generation)
            if state is None or handover.new_generation in self._chains:
                continue
            if handover.anchor_slot not in state.keys:
                remaining.append((handover, _observed_at))
                continue
            self._confirm_handover(state, handover, events, buffered=True)
        self._pending_handovers = remaining
