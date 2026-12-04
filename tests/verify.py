"""Independent checker for :class:`handwriting_order.Solution` objects.

The checker deliberately re-derives every rule from the raw problem rather
than trusting the solver's internal bookkeeping, so tests confirm the
timeline actually satisfies the paper constraints.
"""

from __future__ import annotations


def verify(problem, solution):
    timeline = solution.timeline
    pos = {}
    for index, event in enumerate(timeline):
        assert event not in pos, f"event {event!r} appears twice"
        pos[event] = index

    stroke_by_id = problem.stroke_index()

    # 1. every stroke's own chain: down .. passes (in chosen direction) .. up
    for stroke in problem.strokes:
        assert ("down", stroke.id) in pos
        assert ("up", stroke.id) in pos
        direction = solution.direction_choices.get(stroke.id, 0)
        ordered = (
            list(stroke.crossings)
            if direction == 0
            else list(reversed(stroke.crossings))
        )
        down_t = pos[("down", stroke.id)]
        up_t = pos[("up", stroke.id)]
        assert down_t < up_t, f"stroke {stroke.id} up before down"
        pass_times = [pos[("pass", stroke.id, cid)] for cid in ordered]
        for t in pass_times:
            assert down_t < t < up_t, (
                f"stroke {stroke.id}: pass at {t} outside ({down_t},{up_t})"
            )
        assert pass_times == sorted(pass_times), (
            f"stroke {stroke.id}: passes out of direction order"
        )

    # 2. one stroke per writer at any time => strokes of a writer are ordered
    writers = {}
    for stroke in problem.strokes:
        writers.setdefault(stroke.writer, []).append(stroke.id)
    assert set(solution.writer_orders) == set(writers)
    for writer, ids in writers.items():
        order = list(solution.writer_orders[writer])
        assert sorted(order) == sorted(ids), (
            f"writer {writer}: order {order} is not a permutation of {ids}"
        )
        for first, second in zip(order, order[1:]):
            assert pos[("up", first)] < pos[("down", second)], (
                f"writer {writer}: {first} and {second} overlap in time"
            )

    # 3. known pen-up / pen-down precedences
    for known in problem.known_orders:
        before = pos[(known.before_event, known.before_stroke)]
        after = pos[(known.after_event, known.after_stroke)]
        assert before < after, (
            f"known order violated: {known.before_stroke}.{known.before_event} "
            f"@ {before} vs {known.after_stroke}.{known.after_event} @ {after}"
        )

    # 4. trusted crossings: observed upper stroke must pass second
    for crossing in problem.crossings:
        verdict = solution.verdicts[crossing.id]
        assert verdict.observed_upper == crossing.observed_upper
        if verdict.trusted:
            upper_t = pos[("pass", crossing.observed_upper, crossing.id)]
            other_t = pos[("pass", verdict.other_stroke, crossing.id)]
            assert other_t < upper_t, (
                f"crossing {crossing.id}: trusted but upper stroke did not "
                "pass second"
            )

    # 5. cost accounting: total is exactly the sum of deferred observations
    expected_cost = sum(
        c.defer_cost for c in problem.crossings if c.id in solution.deferred
    )
    assert solution.total_cost == expected_cost, (
        f"declared cost {solution.total_cost} != {expected_cost}"
    )
    assert set(solution.deferred) == {
        cid for cid, v in solution.verdicts.items() if not v.trusted
    }
    return True
