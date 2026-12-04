"""Schema/loader tests: the closed input format and its rejection modes."""

import json
import os
import tempfile
import unittest

from plugin_guard import ProgramFormatError, load_program, parse_program


def valid_document():
    return {
        "version": 1,
        "entry": 0,
        "slot_count": 2,
        "instructions": [
            {"id": 0, "op": "acquire", "handle": 7, "slot": 0, "next": [1]},
            {"id": 1, "op": "borrow", "handle": 7, "slot": 1, "next": [2]},
            {"id": 2, "op": "end_borrow", "handle": 7, "slot": 1, "next": [3]},
            {"id": 3, "op": "destroy", "handle": 7, "next": [4]},
            {"id": 4, "op": "exit"},
        ],
    }


class ValidSchemaTests(unittest.TestCase):
    def test_minimal_accepted(self):
        program = parse_program(valid_document())
        self.assertEqual(program.entry, 0)
        self.assertEqual(program.slot_count, 2)
        self.assertEqual(len(program.instructions), 5)
        self.assertEqual(program.exit_ids, (4,))

    def test_version_optional(self):
        doc = valid_document()
        del doc["version"]
        self.assertEqual(parse_program(doc).entry, 0)

    def test_all_ops_parse(self):
        doc = {
            "entry": 0,
            "slot_count": 3,
            "instructions": [
                {"id": 0, "op": "acquire", "handle": 1, "slot": 0, "next": [1]},
                {"id": 1, "op": "borrow", "handle": 1, "slot": 2, "next": [2]},
                {"id": 2, "op": "end_borrow", "handle": 1, "slot": 2, "next": [3]},
                {"id": 3, "op": "move", "handle": 1, "to": 1, "next": [4]},
                {"id": 4, "op": "branch", "guard": True, "next": [5, 7]},
                {"id": 5, "op": "throw", "next": [7]},
                {"id": 6, "op": "jump", "next": [7]},
                {"id": 7, "op": "destroy", "handle": 1, "next": [8]},
                {"id": 8, "op": "exit"},
            ],
        }
        program = parse_program(doc)
        self.assertEqual(len(program.instructions), 9)

    def test_non_contiguous_ids_are_fine(self):
        doc = {
            "entry": 10,
            "slot_count": 1,
            "instructions": [
                {"id": 10, "op": "acquire", "handle": 3, "slot": 0, "next": [40]},
                {"id": 40, "op": "destroy", "handle": 3, "next": [99]},
                {"id": 99, "op": "exit"},
            ],
        }
        self.assertEqual(parse_program(doc).entry, 10)


class RejectedSchemaTests(unittest.TestCase):
    def reject(self, doc, fragment=None):
        with self.assertRaises(ProgramFormatError) as ctx:
            parse_program(doc)
        if fragment is not None:
            self.assertIn(fragment, str(ctx.exception))
        return ctx.exception

    def test_not_an_object(self):
        self.reject([], "must be a JSON object")

    def test_unknown_top_level_key(self):
        doc = valid_document()
        doc["buffer_address"] = "0xdeadbeef"
        self.reject(doc, "unsupported keys")

    def test_unknown_instruction_key(self):
        doc = valid_document()
        doc["instructions"][0]["address"] = 4096
        self.reject(doc, "unsupported keys")

    def test_address_like_handle_rejected(self):
        doc = valid_document()
        doc["instructions"][0]["handle"] = "0x7f00"
        self.reject(doc, "must be an integer")

    def test_float_handle_rejected(self):
        doc = valid_document()
        doc["instructions"][0]["handle"] = 1.0
        self.reject(doc, "must be an integer")

    def test_bool_handle_rejected(self):
        doc = valid_document()
        doc["instructions"][0]["handle"] = True
        self.reject(doc, "must be an integer")

    def test_negative_handle_rejected(self):
        doc = valid_document()
        doc["instructions"][0]["handle"] = -1
        self.reject(doc, "handle must be >= 0")

    def test_missing_version_bad_version(self):
        doc = valid_document()
        doc["version"] = 2
        self.reject(doc, "unsupported program version")

    def test_missing_required_top_level(self):
        doc = valid_document()
        del doc["slot_count"]
        self.reject(doc, "missing required keys")

    def test_zero_slots(self):
        doc = valid_document()
        doc["slot_count"] = 0
        self.reject(doc, "slot_count must be >= 1")

    def test_slot_out_of_range(self):
        doc = valid_document()
        doc["instructions"][0]["slot"] = 2  # slot_count is 2
        self.reject(doc, "out of range")

    def test_move_target_out_of_range(self):
        doc = valid_document()
        doc["instructions"][3]["op"] = "move"
        doc["instructions"][3]["to"] = 5
        self.reject(doc, "out of range")

    def test_duplicate_id(self):
        doc = valid_document()
        doc["instructions"][2]["id"] = 1
        self.reject(doc, "duplicate instruction id")

    def test_unknown_op(self):
        doc = valid_document()
        doc["instructions"][0]["op"] = "read_buffer"
        self.reject(doc, "unsupported op")

    def test_wrong_successor_count(self):
        doc = valid_document()
        doc["instructions"][0]["next"] = [1, 2]
        self.reject(doc, "requires exactly 1 successor")

    def test_branch_needs_two_successors(self):
        doc = valid_document()
        doc["instructions"][1]["op"] = "branch"
        doc["instructions"][1].pop("handle")
        doc["instructions"][1].pop("slot")
        doc["instructions"][1]["next"] = [2]
        self.reject(doc, "requires exactly 2 successor")

    def test_exit_must_not_have_next(self):
        doc = valid_document()
        doc["instructions"][4]["next"] = []
        self.reject(doc, "exit must not declare successors")

    def test_exit_even_empty_next_rejected(self):
        doc = {
            "entry": 0,
            "slot_count": 1,
            "instructions": [{"id": 0, "op": "exit", "next": []}],
        }
        self.reject(doc, "exit must not declare successors")

    def test_missing_payload(self):
        doc = valid_document()
        del doc["instructions"][0]["handle"]
        self.reject(doc, "missing 'handle'")

    def test_duplicate_successors(self):
        doc = valid_document()
        doc["instructions"][0]["next"] = [1, 1]
        self.reject(doc, "requires exactly 1 successor")

    def test_dangling_successor(self):
        doc = valid_document()
        doc["instructions"][0]["next"] = [42]
        self.reject(doc, "unknown instruction 42")

    def test_missing_entry(self):
        doc = valid_document()
        doc["entry"] = 7
        self.reject(doc, "entry id 7 does not exist")

    def test_no_exit(self):
        doc = valid_document()
        doc["instructions"][4]["op"] = "jump"
        doc["instructions"][4]["next"] = [4]
        self.reject(doc, "no exit instruction")

    def test_guard_must_be_bool(self):
        doc = valid_document()
        doc["instructions"][1]["op"] = "branch"
        doc["instructions"][1].pop("handle")
        doc["instructions"][1].pop("slot")
        doc["instructions"][1]["next"] = [2, 3]
        doc["instructions"][1]["guard"] = "yes"
        self.reject(doc, "guard must be a boolean")

    def test_guard_only_on_branch(self):
        doc = valid_document()
        doc["instructions"][0]["guard"] = True
        self.reject(doc, "unsupported keys")

    def test_duplicate_instruction_object_key_order(self):
        # Same id listed twice, even if one is otherwise valid.
        doc = valid_document()
        doc["instructions"].append({"id": 4, "op": "exit"})
        self.reject(doc, "duplicate instruction id")


class LoadFileTests(unittest.TestCase):
    def test_round_trip_file(self):
        doc = valid_document()
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "program.json")
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(doc, handle)
            program = load_program(path)
        self.assertEqual(program.entry, 0)

    def test_invalid_json_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "broken.json")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("{not json")
            with self.assertRaises(ProgramFormatError) as ctx:
                load_program(path)
        self.assertIn("invalid JSON", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
