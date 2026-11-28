import unittest

from stackplan import Event, InvalidEventError, parse_events


class ParseTests(unittest.TestCase):
    def test_text_with_semicolons_and_newlines(self):
        events = parse_events("run A; enter f\nreturn; pause A\n")
        self.assertEqual([e.kind for e in events], ["run", "enter", "return", "pause"])
        self.assertEqual(events[0].task, "A")
        self.assertEqual(events[1].call, "f")
        self.assertEqual([e.seq for e in events], [1, 2, 3, 4])

    def test_comments_and_blank_lines_ignored(self):
        events = parse_events("# header\n\nrun A  # the only task\n")
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].task, "A")

    def test_list_of_command_strings(self):
        events = parse_events(["run A", "branch cb fast", "expect 128"])
        self.assertEqual([e.kind for e in events], ["run", "branch", "expect"])
        self.assertEqual(events[1].branch, "fast")
        self.assertEqual(events[2].amount, 128)

    def test_list_of_tuples(self):
        events = parse_events([("run", "A"), ("tail", "loop"), ("return",)])
        self.assertEqual([e.kind for e in events], ["run", "tail", "return"])
        self.assertEqual(events[1].call, "loop")

    def test_tuple_with_multiple_tokens_in_one_field(self):
        events = parse_events([("branch cb", "fast")])
        self.assertEqual((events[0].call, events[0].branch), ("cb", "fast"))

    def test_event_objects_are_validated_by_type(self):
        self.assertIsInstance(parse_events([("return",)])[0], Event)

    def test_unknown_event(self):
        with self.assertRaises(InvalidEventError):
            parse_events("jump A")

    def test_wrong_arity(self):
        for trace in ("run", "return A", "branch cb", "expect", "spawn a b"):
            with self.subTest(trace=trace):
                with self.assertRaises(InvalidEventError):
                    parse_events(trace)

    def test_bad_expect_amount(self):
        for trace in ("expect -1", "expect abc", "expect True"):
            with self.subTest(trace=trace):
                with self.assertRaises(InvalidEventError):
                    parse_events(trace)

    def test_non_string_source(self):
        with self.assertRaises(InvalidEventError):
            parse_events(12345)

    def test_non_string_tuple_field(self):
        with self.assertRaises(InvalidEventError):
            parse_events([("run", 7)])

    def test_empty_source_parses_to_nothing(self):
        self.assertEqual(parse_events("   \n # only comments\n"), [])


if __name__ == "__main__":
    unittest.main()
