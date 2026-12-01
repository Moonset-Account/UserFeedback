"""Local synthetic evidence scenarios for validation and demos.

Every scenario is generated from a known integer-second ground truth and then
"observed" through the exact rounding/offset pipeline of :mod:`forensic_ts.rounding`.
The scenarios deliberately cover:

* a normal three-media batch with missing items and a true ``cp-p`` story;
* a genuine manifest-order reversal that rounding/offset slack cannot absorb;
* a joint failure caused by one fixed medium offset shared across files whose
  per-file explanations exist independently (rounding/clock-alignment class);
* interleaved transfer intervals and a sequential-channel ordering conflict.

Nothing here contacts the network or reads external evidence.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from .compile import Explanation, Witness
from .model import (
    Anchor,
    Batch,
    BUILTIN_TOOL_BY_ID,
    CopyTool,
    Field,
    Interval,
    MediumProfile,
    Observation,
    RuleKind,
)
from .rounding import RoundingMode, RoundingSpec

# A fixed reference epoch base so synthetic timestamps look like real seconds.
R0 = 1_700_000_000


def emit(spec: RoundingSpec, true_time: int, offset: int) -> int:
    """Produce the displayed observation for a true reference time + offset."""
    return spec.round_value(true_time + offset)


@dataclass
class Scenario:
    name: str
    description: str
    batch: Batch
    truth: Dict[str, Any] = field(default_factory=dict)

    def ground_truth_explanation(self, tool: Optional[CopyTool] = None) -> Explanation:
        """Build an :class:`Explanation` from the generating truth.

        Used by tests to prove the synthetic data itself is consistent with
        the model (independent of the solver's chosen witness).
        """
        t = self.truth
        tool = tool or BUILTIN_TOOL_BY_ID[t["tool_id"]]
        witness = Witness(
            offsets=dict(t["offsets"]),
            starts=dict(t["starts"]),
            ends=dict(t["ends"]),
            anchor_values=dict(t.get("anchor_values", {})),
        )
        return Explanation(
            channel=t["channel"],
            tool_id=tool.id,
            tool=tool,
            session_start=Interval(min(t["starts"].values()), min(t["starts"].values())),
            session_end=Interval(max(t["ends"].values()), max(t["ends"].values())),
            outer_range=Interval(min(t["starts"].values()), max(t["ends"].values())),
            witness=witness,
            variable_bounds={},
            verified=False,
        )


# ----------------------------------------------------------------- normal


def _three_media_profiles() -> List[MediumProfile]:
    return [
        MediumProfile(
            id="M1-SRC",
            created=RoundingSpec(RoundingMode.FLOOR, 1),
            modified=RoundingSpec(RoundingMode.FLOOR, 2),
            offset=Interval(-2, 2),
        ),
        MediumProfile(
            id="M2-DST",
            created=RoundingSpec(RoundingMode.FLOOR, 1),
            modified=RoundingSpec(RoundingMode.FLOOR, 2),
            offset=Interval(-5, 5),
        ),
        MediumProfile(
            id="M3-IMG",
            created=RoundingSpec(RoundingMode.FLOOR, 1),
            modified=RoundingSpec(RoundingMode.FLOOR, 10),
            offset=Interval(-60, 60),
        ),
    ]


def build_consistent_three_media_scenario() -> Scenario:
    """Four files, three media, one ``cp-p``-style session, sparse missing rows."""
    media = _three_media_profiles()
    files = ["report.pdf", "photo.jpg", "log.txt", "sqlite.db"]
    src, dst, img = media[0].id, media[1].id, media[2].id

    d_truth = {src: 0, dst: 3, img: -25}

    x_created: Dict[str, int] = {}
    x_modified: Dict[str, int] = {}
    starts: Dict[str, int] = {}
    ends: Dict[str, int] = {}
    for i, fid in enumerate(files):
        x_created[fid] = R0 - 10 * 86400 + i * 37
        x_modified[fid] = R0 - 2 * 86400 + i * 1000
        starts[fid] = R0 + 100 + i * 240
        ends[fid] = starts[fid] + 12 + i * 7

    observations: List[Observation] = []

    def add(fid: str, mid: str, fld: Field, value: Optional[int]) -> None:
        observations.append(Observation(file=fid, medium=mid, field=fld, value=value))

    # Ground-truth-derived readings on all three media.
    for i, fid in enumerate(files):
        # Source medium: original field times.
        add(fid, src, Field.CREATED,
            emit(media[0].created, x_created[fid], d_truth[src]))
        add(fid, src, Field.MODIFIED,
            emit(media[0].modified, x_modified[fid], d_truth[src]))
        # Destination (cp-p: created -> transfer start; modified -> preserved).
        add(fid, dst, Field.CREATED,
            emit(media[1].created, starts[fid], d_truth[dst]))
        add(fid, dst, Field.MODIFIED,
            emit(media[1].modified, x_modified[fid], d_truth[dst]))
        # Third medium: independent image/listing of the source field times.
        add(fid, img, Field.CREATED,
            emit(media[2].created, x_created[fid], d_truth[img]))
        add(fid, img, Field.MODIFIED,
            emit(media[2].modified, x_modified[fid], d_truth[img]))

    # Missing-item perturbations required by the statement:
    #  - explicit missing field value on the last file's DST modified time;
    #  - wholly absent directory rows (M3 created for photo.jpg;
    #    M1 created for sqlite.db).
    observations = [
        o for o in observations
        if not (o.medium == img and o.file == "photo.jpg" and o.field is Field.CREATED)
        and not (o.medium == src and o.file == "sqlite.db" and o.field is Field.CREATED)
    ]
    for o in observations:
        if (o.medium == dst and o.file == "sqlite.db" and o.field is Field.MODIFIED):
            object.__setattr__(o, "value", None)

    batch = Batch(
        media=media,
        files=files,
        observations=observations,
        tools=None,  # enumerate the built-in catalogue
        channel=(src, dst),
        extra_links={
            img: {Field.CREATED: Anchor.SOURCE_FIELD, Field.MODIFIED: Anchor.SOURCE_FIELD}
        },
        require_completion_order=True,
    )

    anchor_values = {
        f"x|{fid}|{Field.CREATED.value}": x_created[fid] for fid in files
    }
    anchor_values.update({
        f"x|{fid}|{Field.MODIFIED.value}": x_modified[fid] for fid in files
    })
    truth = {
        "channel": (src, dst),
        "tool_id": "cp-p",
        "offsets": d_truth,
        "starts": starts,
        "ends": ends,
        "anchor_values": anchor_values,
        "x_created": x_created,
        "x_modified": x_modified,
    }
    return Scenario(
        name="consistent-three-media",
        description="三介质、四文件、缺项；真值为 cp-p（created=start, modified=preserve）同一次复制",
        batch=batch,
        truth=truth,
    )


# ----------------------------------------------------------------- reversal


def build_reversal_conflict_scenario() -> Scenario:
    """Each file is individually explainable; manifest order is genuinely reversed."""
    src = MediumProfile("M1-SRC", RoundingSpec(RoundingMode.EXACT, 1),
                        RoundingSpec(RoundingMode.EXACT, 1), Interval(0, 0))
    dst = MediumProfile("M2-DST", RoundingSpec(RoundingMode.FLOOR, 2),
                        RoundingSpec(RoundingMode.FLOOR, 2), Interval(0, 0))
    third = MediumProfile("M3-X", RoundingSpec(RoundingMode.FLOOR, 10),
                          RoundingSpec(RoundingMode.FLOOR, 10), Interval(-10, 10))
    media = [src, dst, third]
    files = ["first-in-list", "second-in-list"]
    tool = BUILTIN_TOOL_BY_ID["cp-default"]  # created=START, modified=END

    observations: List[Observation] = []

    def add(fid: str, mid: str, fld: Field, value: int) -> None:
        observations.append(Observation(file=fid, medium=mid, field=fld, value=value))

    # Decisive destination readings (offset exactly 0, 2-second floor grid):
    # first file's end bucket [R+102, R+103] is entirely AFTER second's
    # end bucket [R+100, R+101] -> completion order forced reversed by >=1s.
    add("first-in-list", dst.id, Field.CREATED, R0 + 100)   # s1 in [R+100,R+101]
    add("first-in-list", dst.id, Field.MODIFIED, R0 + 102)  # e1 in [R+102,R+103]
    add("second-in-list", dst.id, Field.CREATED, R0 + 98)   # s2 in [R+98,R+99]
    add("second-in-list", dst.id, Field.MODIFIED, R0 + 100)  # e2 in [R+100,R+101]

    # Consistent source-media rows (anchor original fields; tool does not use
    # them for destination stamping, but they are part of the evidence).
    add("first-in-list", src.id, Field.CREATED, R0 - 5000)
    add("first-in-list", src.id, Field.MODIFIED, R0 - 4000)
    add("second-in-list", src.id, Field.CREATED, R0 - 4900)
    add("second-in-list", src.id, Field.MODIFIED, R0 - 3900)

    # Sparse third-media row, generated from a source-field truth.
    add("first-in-list", third.id, Field.MODIFIED,
        emit(third.modified, R0 - 4000, 0))

    batch = Batch(
        media=media,
        files=files,
        observations=observations,
        tools=[tool],
        channel=(src.id, dst.id),
        extra_links={third.id: {Field.CREATED: Anchor.SOURCE_FIELD,
                                Field.MODIFIED: Anchor.SOURCE_FIELD}},
    )
    return Scenario(
        name="reversal-order-conflict",
        description="单文件均可解释；清单完成顺序被时间戳强制倒序至少 1 秒（非舍入假象）",
        batch=batch,
        truth={"channel": (src.id, dst.id), "tool_id": tool.id},
    )


# ----------------------------------------------------------------- rounding/offset


def build_rounding_conflict_scenario() -> Scenario:
    """Per-file offset choices disagree; one fixed session offset cannot serve both."""
    src = MediumProfile("M1-SRC", RoundingSpec(RoundingMode.EXACT, 1),
                        RoundingSpec(RoundingMode.EXACT, 1), Interval(0, 0))
    dst = MediumProfile("M2-DST", RoundingSpec(RoundingMode.FLOOR, 1),
                        RoundingSpec(RoundingMode.FLOOR, 10), Interval(0, 100))
    third = MediumProfile("M3-IMG", RoundingSpec(RoundingMode.FLOOR, 5),
                          RoundingSpec(RoundingMode.FLOOR, 5), Interval(-50, 50))
    media = [src, dst, third]
    files = ["file-alpha", "file-beta"]
    tool = BUILTIN_TOOL_BY_ID["cp-p"]  # modified preserved; created rule unused (missing)

    x0 = R0 + 1000
    x1 = R0 + 1100
    observations: List[Observation] = [
        # Source exact clocks pin the preserved modified true times.
        Observation("file-alpha", src.id, Field.MODIFIED, x0),
        Observation("file-beta", src.id, Field.MODIFIED, x1),
        # Destination 10s floor buckets require offset d in [0,9] for alpha
        # and d in [20,29] for beta -- disjoint, though each file alone picks
        # its own d inside the [0,100] offset interval.
        Observation("file-alpha", dst.id, Field.MODIFIED, R0 + 1000),
        Observation("file-beta", dst.id, Field.MODIFIED, R0 + 1120),
        # Third medium corroborates the source field times with coarse rounding.
        Observation("file-alpha", third.id, Field.MODIFIED,
                    emit(third.modified, x0, 0)),
        Observation("file-beta", third.id, Field.MODIFIED,
                    emit(third.modified, x1, 0)),
    ]
    # All created-field observations are missing on every medium.
    batch = Batch(
        media=media,
        files=files,
        observations=observations,
        tools=[tool],
        channel=(src.id, dst.id),
        extra_links={third.id: {Field.CREATED: Anchor.SOURCE_FIELD,
                                 Field.MODIFIED: Anchor.SOURCE_FIELD}},
    )
    return Scenario(
        name="rounding-offset-conflict",
        description="各文件单独可解释；会话固定偏移+分辨率舍入网络合起来无解（rounding 类）",
        batch=batch,
        truth={"channel": (src.id, dst.id), "tool_id": tool.id,
               "offset_alpha": 5, "offset_beta": 25},
    )


# ----------------------------------------------------------------- interleaving


def build_interleaved_scenario(*, sequential: bool = False) -> Scenario:
    """Three files with overlapping transfer intervals but ordered completion.

    With ``sequential=True`` the same data violates the non-overlap channel
    rule (``e_i <= s_{i+1}``) and yields a channel-interleaving reversal.
    """
    src = MediumProfile("M1-SRC", RoundingSpec(RoundingMode.EXACT, 1),
                        RoundingSpec(RoundingMode.EXACT, 1), Interval(0, 0))
    dst = MediumProfile("M2-DST", RoundingSpec(RoundingMode.FLOOR, 1),
                        RoundingSpec(RoundingMode.FLOOR, 1), Interval(0, 0))
    media = [src, dst]
    files = ["f0", "f1", "f2"]
    tool = BUILTIN_TOOL_BY_ID["cp-default"]

    starts = {"f0": R0 + 100, "f1": R0 + 120, "f2": R0 + 140}
    ends = {"f0": R0 + 130, "f1": R0 + 150, "f2": R0 + 160}

    observations: List[Observation] = []
    for fid in files:
        observations.append(Observation(fid, dst.id, Field.CREATED, starts[fid]))
        observations.append(Observation(fid, dst.id, Field.MODIFIED, ends[fid]))
        observations.append(Observation(fid, src.id, Field.CREATED, R0 - 9000 + len(fid)))
        observations.append(Observation(fid, src.id, Field.MODIFIED, R0 - 8000 + len(fid)))

    batch = Batch(
        media=media,
        files=files,
        observations=observations,
        tools=[tool],
        channel=(src.id, dst.id),
        require_completion_order=True,
        sequential_channel=sequential,
    )
    return Scenario(
        name="interleaved-sequential-conflict" if sequential else "interleaved-consistent",
        description=(
            "三段传输区间交错重叠、完成时刻按清单递增"
            if not sequential else
            "同样的交错数据在串行通道约束下无解（交错倒序）"
        ),
        batch=batch,
        truth={"channel": (src.id, dst.id), "tool_id": tool.id,
               "starts": starts, "ends": ends},
    )


def all_scenarios() -> List[Scenario]:
    return [
        build_consistent_three_media_scenario(),
        build_reversal_conflict_scenario(),
        build_rounding_conflict_scenario(),
        build_interleaved_scenario(sequential=False),
        build_interleaved_scenario(sequential=True),
    ]
