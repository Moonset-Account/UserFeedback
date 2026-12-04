"""Tests for input model normalization and validation."""

import unittest

from recovery_drill import (
    DrillInputError,
    DrillRequest,
    Guardian,
    OutageScenario,
    ProofRequirement,
)
from recovery_drill.synthetic import PROOF_ADDR, PROOF_ID, PROOF_KIN


class GuardianValidationTests(unittest.TestCase):
    def test_proof_types_are_normalized_to_frozenset(self):
        g = Guardian("g1", ["id", "kin"])
        self.assertIsInstance(g.proof_types, frozenset)
        self.assertEqual(g.proof_types, {"id", "kin"})

    def test_empty_guardian_id_rejected(self):
        with self.assertRaises(DrillInputError):
            Guardian("   ", {"id"})

    def test_empty_proof_type_rejected(self):
        with self.assertRaises(DrillInputError):
            Guardian("g1", {"id", ""})

    def test_negative_cost_rejected(self):
        with self.assertRaises(DrillInputError):
            Guardian("g1", {"id"}, maintenance_cost=-1)

    def test_non_numeric_cost_rejected(self):
        with self.assertRaises(DrillInputError):
            Guardian("g1", {"id"}, maintenance_cost="cheap")  # type: ignore[arg-type]

    def test_zero_cost_allowed(self):
        g = Guardian("g1", {"id"}, maintenance_cost=0)
        self.assertEqual(g.maintenance_cost, 0)


class RequirementValidationTests(unittest.TestCase):
    def test_count_must_be_positive_int(self):
        with self.assertRaises(DrillInputError):
            ProofRequirement("id", 0)
        with self.assertRaises(DrillInputError):
            ProofRequirement("id", 1.5)  # type: ignore[arg-type]
        with self.assertRaises(DrillInputError):
            ProofRequirement("id", True)  # type: ignore[arg-type]


class RequestValidationTests(unittest.TestCase):
    def _base_kwargs(self):
        return dict(
            guardians=[Guardian("a", {PROOF_ID}), Guardian("b", {PROOF_KIN})],
            requirements=[ProofRequirement(PROOF_ID, 1), ProofRequirement(PROOF_KIN, 1)],
        )

    def test_duplicate_guardian_ids_rejected(self):
        guardians = [Guardian("a", {PROOF_ID}), Guardian("a", {PROOF_KIN})]
        with self.assertRaisesRegex(DrillInputError, "duplicate guardian id"):
            DrillRequest(guardians=guardians, requirements=[])

    def test_duplicate_scenario_ids_rejected(self):
        with self.assertRaisesRegex(DrillInputError, "duplicate outage scenario"):
            DrillRequest(
                **self._base_kwargs(),
                outages=[OutageScenario("s", {"a"}), OutageScenario("s", {"b"})],
            )

    def test_conflict_unknown_endpoint_rejected(self):
        with self.assertRaisesRegex(DrillInputError, "not in the confirmed"):
            DrillRequest(**self._base_kwargs(), conflicts=[("a", "ghost")])

    def test_self_conflict_rejected(self):
        with self.assertRaisesRegex(DrillInputError, "self-conflict"):
            DrillRequest(**self._base_kwargs(), conflicts=[("a", "a")])

    def test_malformed_conflict_pair_rejected(self):
        with self.assertRaises(DrillInputError):
            DrillRequest(**self._base_kwargs(), conflicts=[("a",)])  # type: ignore[list-item]

    def test_conflicts_normalized_undirected_and_deduped(self):
        req = DrillRequest(
            **self._base_kwargs(),
            conflicts=[("b", "a"), ("a", "b"), ("a", "b")],
        )
        self.assertEqual(req.conflicts, (("a", "b"),))

    def test_repeated_proof_types_merge_counts(self):
        req = DrillRequest(
            guardians=[Guardian("a", {PROOF_ID})],
            requirements=[
                ProofRequirement(PROOF_ID, 2),
                ProofRequirement(PROOF_ID, 3),
            ],
        )
        self.assertEqual(req.requirements, (ProofRequirement(PROOF_ID, 5),))
        slots = req.slots()
        self.assertEqual(len(slots), 5)
        self.assertEqual([s.slot_id for s in slots], [
            f"{PROOF_ID}#1", f"{PROOF_ID}#2", f"{PROOF_ID}#3",
            f"{PROOF_ID}#4", f"{PROOF_ID}#5",
        ])
        self.assertEqual({s.proof_type for s in slots}, {PROOF_ID})

    def test_mapping_requirements_supported(self):
        req = DrillRequest(
            guardians=[Guardian("a", {PROOF_ID, PROOF_KIN, PROOF_ADDR})],
            requirements={PROOF_ID: 2, PROOF_KIN: 1, PROOF_ADDR: 1},
        )
        self.assertEqual(len(req.slots()), 4)

    def test_empty_request_without_positions_is_valid_boundary(self):
        req = DrillRequest(
            guardians=[],
            requirements=[],
            outages=[OutageScenario("empty", frozenset())],
        )
        self.assertEqual(req.slots(), [])
        self.assertEqual(req.guardian_index(), {})

    def test_from_mapping_round_trip(self):
        data = {
            "name": "dict 输入",
            "guardians": [
                {"id": "a", "proof_types": [PROOF_ID, PROOF_KIN], "maintenance_cost": 10,
                 "name": "甲"},
                {"id": "b", "proof_types": [PROOF_KIN], "maintenance_cost": 3},
            ],
            "requirements": [
                {"proof_type": PROOF_ID, "required_witnesses": 1},
                {"proof_type": PROOF_KIN, "required_witnesses": 2},
            ],
            "conflicts": [["a", "b"]],
            "outages": [{"id": "s1", "unavailable": ["b", "member_z"], "label": "x"}],
        }
        req = DrillRequest.from_mapping(data)
        self.assertEqual(req.name, "dict 输入")
        self.assertEqual(req.guardians[0].proof_types, {PROOF_ID, PROOF_KIN})
        self.assertEqual(req.requirements[1].required_witnesses, 2)
        self.assertEqual(req.conflicts, (("a", "b"),))
        self.assertEqual(req.outages[0].unavailable, {"b", "member_z"})

    def test_plan_drill_accepts_plain_mapping(self):
        # Feasible two-slot instance: cheapest roster is c(id,4)+b(kin,3)=7;
        # the outage removes b, leaving only c -> kin position cannot fill.
        data = {
            "guardians": [
                {"id": "a", "proof_types": [PROOF_ID, PROOF_KIN], "maintenance_cost": 10},
                {"id": "b", "proof_types": [PROOF_KIN], "maintenance_cost": 3},
                {"id": "c", "proof_types": [PROOF_ID], "maintenance_cost": 4},
            ],
            "requirements": {PROOF_ID: 1, PROOF_KIN: 1},
            "conflicts": [["a", "b"]],
            "outages": [{"id": "s1", "unavailable": ["b", "member_z"]}],
        }
        from recovery_drill import plan_drill

        plan = plan_drill(data)
        self.assertEqual(plan.roster.roster_ids, ("b", "c"))
        self.assertEqual(plan.roster.total_maintenance_cost, 7)
        result = plan.scenario("s1")
        self.assertFalse(result.feasible)
        self.assertEqual(result.max_fillable, 1)
        self.assertEqual(result.assignments, {f"{PROOF_ID}#1": "c"})
        self.assertEqual(result.ignored_member_ids, ("member_z",))


if __name__ == "__main__":
    unittest.main()
