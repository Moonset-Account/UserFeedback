"""输入校验与字典/JSON 序列化往返测试。"""

import json
import unittest

from release_planner import (
    CompatibilityMatrix,
    InvalidProblemError,
    ReadWriteRequirement,
    ReleaseProblem,
    plan_release,
)
from release_planner.io import problem_from_dict, result_to_dict
from release_planner.model import ReplicaSpec

from tests.helpers import (
    VERSION_NEW,
    VERSION_OLD,
    full_matrix,
    make_problem,
    make_replica,
    validate_result,
)

A, C = VERSION_OLD, VERSION_NEW


def _valid_dict() -> dict:
    return {
        "replicas": [
            {
                "name": f"r{i}",
                "initial_version": A,
                "upgrade_edges": [[A, C], [C, A]],
            }
            for i in range(3)
        ],
        "compatibility": {
            f"{A},{A}": True,
            f"{A},{C}": True,
            f"{C},{A}": True,
            f"{C},{C}": True,
        },
        "requirement": {"min_group_size": 2, "required_replicas": []},
        "target_versions": [C, C, C],
        "emergency_versions": [A, A, A],
        "max_rollback_steps": 3,
    }


class ValidationTest(unittest.TestCase):
    def test_matrix_must_cover_every_ordered_pair(self):
        # 矩阵只给了单版本集合；引入第二个版本后缺失的有序对必须被拒绝
        with self.assertRaises(InvalidProblemError):
            CompatibilityMatrix(
                {
                    (A, A): True,
                    (A, C): True,
                    (C, A): True,
                    # 故意缺 (C, C)
                }
            )

    def test_matrix_rejects_non_bool_and_bad_keys(self):
        with self.assertRaises(InvalidProblemError):
            CompatibilityMatrix({(A, A): "yes"})  # type: ignore[dict-item]
        with self.assertRaises(InvalidProblemError):
            CompatibilityMatrix({("only",): True})  # type: ignore[dict-item]

    def test_requirement_rejects_bad_size_and_replicas(self):
        with self.assertRaises(InvalidProblemError):
            ReadWriteRequirement(min_group_size=0)
        with self.assertRaises(InvalidProblemError):
            ReadWriteRequirement(required_replicas=frozenset({-1}))

    def test_duplicate_replica_names_rejected(self):
        specs = [
            make_replica("same", A, [(A, C)]),
            make_replica("same", A, [(A, C)]),
        ]
        with self.assertRaises(InvalidProblemError):
            make_problem(
                specs, full_matrix((A, C)), (C, C), (A, A), max_rollback_steps=2
            )

    def test_unknown_version_in_edges_rejected(self):
        spec = ReplicaSpec(name="r0", initial_version=A, upgrade_edges=((A, "ghost"),))
        with self.assertRaises(InvalidProblemError):
            ReleaseProblem(
                replicas=(spec,),
                matrix=full_matrix((A, C)),
                requirement=ReadWriteRequirement(),
                target_versions=(C,),
                emergency_versions=(A,),
                max_rollback_steps=1,
            )

    def test_combo_length_must_match_replica_count(self):
        specs = (make_replica("r0", A, [(A, C), (C, A)]),)
        with self.assertRaises(InvalidProblemError):
            ReleaseProblem(
                replicas=specs,
                matrix=full_matrix((A, C)),
                requirement=ReadWriteRequirement(),
                target_versions=(C, C),
                emergency_versions=(A,),
                max_rollback_steps=1,
            )

    def test_min_group_size_larger_than_replica_count_rejected(self):
        specs = (make_replica("r0", A, [(A, C)]),)
        with self.assertRaises(InvalidProblemError):
            make_problem(
                list(specs),
                full_matrix((A, C)),
                (C,),
                (A,),
                max_rollback_steps=1,
                min_group_size=2,
            )

    def test_required_replica_index_out_of_range_rejected(self):
        specs = [make_replica("r0", A, [(A, C)])]
        with self.assertRaises(InvalidProblemError):
            make_problem(
                specs,
                full_matrix((A, C)),
                (C,),
                (A,),
                max_rollback_steps=1,
                required_replicas=frozenset({5}),
            )

    def test_negative_rollback_budget_rejected(self):
        specs = [make_replica("r0", A, [(A, C)])]
        with self.assertRaises(InvalidProblemError):
            make_problem(
                specs, full_matrix((A, C)), (C,), (A,), max_rollback_steps=-1
            )

    def test_target_using_undeclared_version_rejected(self):
        # 矩阵里有 D，但该副本的边与初始版本从未声明过 D：目标/应急引用必须拒绝
        matrix = full_matrix((A, C, "D"))
        specs = (make_replica("r0", A, [(A, C), (C, A)]),)
        with self.assertRaises(InvalidProblemError):
            ReleaseProblem(
                replicas=specs,
                matrix=matrix,
                requirement=ReadWriteRequirement(),
                target_versions=("D",),
                emergency_versions=(A,),
                max_rollback_steps=1,
            )
        with self.assertRaises(InvalidProblemError):
            ReleaseProblem(
                replicas=specs,
                matrix=matrix,
                requirement=ReadWriteRequirement(),
                target_versions=(A,),
                emergency_versions=("D",),
                max_rollback_steps=1,
            )
        # 仅声明过的版本组合可以正常构造
        ok = ReleaseProblem(
            replicas=specs,
            matrix=matrix,
            requirement=ReadWriteRequirement(),
            target_versions=(C,),
            emergency_versions=(A,),
            max_rollback_steps=1,
        )
        self.assertEqual(ok.replica_count, 1)


class IoRoundTripTest(unittest.TestCase):
    def test_dict_input_plans_and_serializes(self):
        problem = problem_from_dict(_valid_dict())
        result = plan_release(problem)
        validate_result(self, problem, result)

        dumped = result_to_dict(result)
        # 纯 JSON 可序列化
        encoded = json.dumps(dumped)
        decoded = json.loads(encoded)
        self.assertEqual(decoded["length"], result.length)
        self.assertEqual(decoded["steps"][0]["versions"], [A, A, A])
        self.assertEqual(decoded["steps"][-1]["versions"], [C, C, C])
        self.assertIn("rollback", decoded["steps"][-1])
        self.assertIn("available_groups", decoded["steps"][0])

    def test_tuple_style_matrix_keys_accepted(self):
        # 程序化构造的字典可以直接用元组键（JSON 文本不支持元组键，
        # 字符串键的往返由 test_dict_input_plans_and_serializes 覆盖）
        data = _valid_dict()
        data["compatibility"] = {
            (A, A): True,
            (A, C): True,
            (C, A): True,
            (C, C): True,
        }
        problem = problem_from_dict(data)
        result = plan_release(problem)
        validate_result(self, problem, result)

    def test_required_replicas_field_is_parsed(self):
        data = _valid_dict()
        data["requirement"] = {"min_group_size": 1, "required_replicas": [0]}
        # 目标等于初始：无需离线切换，必含副本规则可以满足
        data["target_versions"] = [A, A, A]
        data["max_rollback_steps"] = 0
        problem = problem_from_dict(data)
        self.assertEqual(problem.requirement.required_replicas, frozenset({0}))
        result = plan_release(problem)
        validate_result(self, problem, result)
        self.assertEqual(result.length, 0)

    def test_bad_string_matrix_key_rejected(self):
        data = _valid_dict()
        data["compatibility"] = {"old-old": True}
        with self.assertRaises(InvalidProblemError):
            problem_from_dict(data)

    def test_missing_top_level_field_rejected(self):
        data = _valid_dict()
        del data["target_versions"]
        with self.assertRaises(KeyError):
            problem_from_dict(data)

    def test_non_mapping_input_rejected(self):
        with self.assertRaises(InvalidProblemError):
            problem_from_dict([])  # type: ignore[arg-type]

    def test_duplicate_edges_are_deduplicated(self):
        spec = ReplicaSpec(
            name="r0",
            initial_version=A,
            upgrade_edges=((A, C), (A, C), (C, A)),
        )
        self.assertEqual(spec.upgrade_edges, ((A, C), (C, A)))


if __name__ == "__main__":
    unittest.main()
