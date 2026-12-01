"""Program construction validation."""

import unittest

from reinterp import (
    Branch,
    Capture,
    Domain,
    Enter,
    Jump,
    Label,
    Nop,
    Program,
    ProgramBuildError,
)


class TestProgramBuild(unittest.TestCase):
    def test_unknown_domain_in_main_is_rejected(self):
        with self.assertRaises(ProgramBuildError):
            Program([Enter("ghost")], [])

    def test_unknown_domain_in_hook_is_rejected(self):
        domain = Domain("A", enter_hook=[Enter("ghost")], leave_hook=[])
        with self.assertRaises(ProgramBuildError):
            Program([Enter("A")], [domain])

    def test_duplicate_domain_name_rejected(self):
        with self.assertRaises(ProgramBuildError):
            Program(
                [Nop()],
                [
                    Domain("A"),
                    Domain("A"),
                ],
            )

    def test_duplicate_label_rejected(self):
        with self.assertRaises(ProgramBuildError):
            Program([Label("x"), Nop(), Label("x"), Nop()], [])

    def test_branch_unknown_target_rejected(self):
        with self.assertRaises(ProgramBuildError):
            Program([Branch(1, target="nowhere"), Nop()], [])

    def test_branch_negative_bound_rejected(self):
        program_text = [Label("l"), Branch(-1, target="l")]
        with self.assertRaises(ProgramBuildError):
            Program(program_text, [])

    def test_capture_in_hook_rejected(self):
        domain = Domain("A", enter_hook=[Capture("c")], leave_hook=[])
        with self.assertRaises(ProgramBuildError):
            Program([Enter("A")], [domain])

    def test_branch_in_hook_rejected(self):
        domain = Domain("A", enter_hook=[Branch(1, target="x")], leave_hook=[])
        with self.assertRaises(ProgramBuildError):
            Program([Enter("A")], [domain])

    def test_labels_in_hook_rejected(self):
        domain = Domain("A", enter_hook=[Label("x"), Nop()], leave_hook=[])
        with self.assertRaises(ProgramBuildError):
            Program([Enter("A")], [domain])

    def test_duplicate_capture_name_rejected(self):
        with self.assertRaises(ProgramBuildError):
            Program([Capture("k"), Capture("k")], [])

    def test_empty_program_rejected(self):
        with self.assertRaises(ProgramBuildError):
            Program([], [])
        with self.assertRaises(ProgramBuildError):
            Program([Label("only")], [])

    def test_label_resolves_to_concrete_pc(self):
        program = Program(
            [Nop(), Label("target"), Nop(), Branch(1, target="target")],
            [],
        )
        branch = program.instructions[-1]
        self.assertIsInstance(branch, Branch)
        self.assertEqual(branch.target, 1)
        self.assertEqual(program.labels["target"], 1)

    def test_jump_without_name_rejected(self):
        with self.assertRaises(ProgramBuildError):
            Program([Jump("")], [])


if __name__ == "__main__":
    unittest.main()
