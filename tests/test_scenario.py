"""End-to-end replay of examples/stalled_pipeline.json.

The scenario is the narrative from the problem statement: a background
pipeline reads the keyboard, stops, the user brings it to the foreground,
resumes it, and it reads the buffered line. A separate background job is
affected by TOSTOP only while the flag is on.
"""

import json
import os
import unittest

from jobctl import replay_document

HERE = os.path.dirname(os.path.abspath(__file__))
SCENARIO = os.path.join(HERE, "..", "examples", "stalled_pipeline.json")


def outcomes(observations):
    return [o["detail"].get("outcome") for o in observations]


class StalledPipelineScenarioTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(SCENARIO, "r", encoding="utf-8") as handle:
            cls.document = json.load(handle)
        cls.observations = replay_document(cls.document)

    def test_event_count_and_numbering(self):
        self.assertEqual(len(self.observations), 13)
        self.assertEqual([o["event"] for o in self.observations],
                         list(range(1, 14)))

    def test_read_stops_the_pipeline_group_while_shell_continues(self):
        obs = self.observations[1]
        self.assertEqual(obs["event_type"], "read")
        self.assertEqual(obs["detail"]["outcome"], "stopped")
        self.assertEqual(obs["detail"]["signal"], "SIGTTIN")
        self.assertEqual(obs["groups"]["20"]["state"], "stopped")
        self.assertEqual(obs["groups"]["10"]["state"], "running")
        # Nothing was consumed: the read never completed.
        self.assertEqual(obs["detail"]["consumed"], "")
        self.assertEqual(obs["terminal"]["unconsumed_input"],
                         "sudo password\n")
        self.assertEqual(obs["foreground_group"], 10)

    def test_shell_read_still_works_while_job_is_stopped(self):
        obs = self.observations[2]
        self.assertEqual(obs["detail"]["outcome"], "consumed")
        self.assertEqual(obs["detail"]["consumed"], "sudo")
        self.assertEqual(obs["terminal"]["unconsumed_input"], " password\n")
        # The stopped job is unaffected by the shell's read.
        self.assertEqual(obs["groups"]["20"]["state"], "stopped")

    def test_foreground_transfer_alone_does_not_resume(self):
        obs = self.observations[3]
        self.assertEqual(obs["event_type"], "foreground")
        self.assertEqual(obs["foreground_group"], 20)
        self.assertEqual(obs["detail"]["previous"], 10)
        self.assertEqual(obs["groups"]["20"]["state"], "stopped")
        self.assertEqual(obs["signals"], [])

    def test_read_while_foreground_but_stopped_is_deferred(self):
        obs = self.observations[4]
        self.assertEqual(obs["detail"]["outcome"], "deferred")
        self.assertEqual(obs["detail"]["reason"], "not_scheduled")
        self.assertEqual(obs["detail"]["consumed"], "")
        self.assertEqual(obs["terminal"]["unconsumed_input"], " password\n")

    def test_continue_then_read_consumes_the_buffered_line(self):
        cont = self.observations[5]
        self.assertEqual(cont["event_type"], "continue")
        self.assertEqual(cont["detail"]["resumed"], [20, 21])
        self.assertEqual(cont["groups"]["20"]["state"], "running")

        read = self.observations[6]
        self.assertEqual(read["detail"]["outcome"], "consumed")
        self.assertEqual(read["detail"]["consumed"], " password")
        self.assertEqual(read["detail"]["requested"], 9)
        self.assertEqual(read["terminal"]["unconsumed_input"], "\n")

    def test_foreground_write_completes(self):
        obs = self.observations[7]
        self.assertEqual(obs["detail"]["outcome"], "written")
        self.assertTrue(obs["detail"]["foreground"])

    def test_background_write_stops_group_only_with_tostop(self):
        tostop_on = self.observations[8]
        self.assertEqual(tostop_on["detail"]["outcome"], "stopped")
        self.assertEqual(tostop_on["detail"]["signal"], "SIGTTOU")
        self.assertEqual(tostop_on["groups"]["30"]["state"], "stopped")
        self.assertEqual(tostop_on["detail"]["stopped"], [30, 31])

        # The stopped group is not scheduled, so its next write is deferred.
        deferred = self.observations[9]
        self.assertEqual(deferred["detail"]["outcome"], "deferred")
        self.assertEqual(deferred["detail"]["reason"], "not_scheduled")

        tostop_off = self.observations[10]
        self.assertFalse(tostop_off["terminal"]["tostop"])

        # Once resumed with TOSTOP off, the background write completes.
        resumed = self.observations[11]
        self.assertEqual(resumed["detail"]["resumed"], [30, 31])

        final = self.observations[12]
        self.assertEqual(final["detail"]["outcome"], "written")
        self.assertTrue(final["detail"]["background"])

    def test_unconsumed_input_reported_after_every_event(self):
        expected = [
            "sudo password\n",   # 1 input
            "sudo password\n",   # 2 stopped read consumed nothing
            " password\n",       # 3 shell read consumed "sudo"
            " password\n",       # 4 foreground transfer
            " password\n",       # 5 deferred read
            " password\n",       # 6 continue
            "\n",                # 7 read consumed "password"
            "\n",                # 8 foreground write
            "\n",                # 9 stopped background write
            "\n",                # 10 deferred write
            "\n",                # 11 flag toggle
            "\n",                # 12 continue of group 30
            "\n",                # 13 background write completes
        ]
        actual = [o["terminal"]["unconsumed_input"] for o in self.observations]
        self.assertEqual(actual, expected)


if __name__ == "__main__":
    unittest.main()
