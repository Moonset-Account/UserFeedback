"""Behavioural tests for the virtual job-control model."""

import json
import unittest

from jobctl import (
    SIGCONT,
    SIGHUP,
    SIGTTIN,
    SIGTTOU,
    SIGTSTP,
    Session,
    SpecError,
)


def build(terminal_foreground=10, tostop=False):
    """A small three-group session used by most tests.

    * group 10: pid 100 (the interactive shell / current foreground job)
    * group 20: pid 200 (pipeline leader) and pid 201 (reader),
      both children of 100
    * group 30: pid 300, child of 100, used as an independent job
    """
    return {
        "session": 900,
        "terminal": {"foreground": terminal_foreground, "tostop": tostop},
        "groups": [{"gid": 10}, {"gid": 20}, {"gid": 30}],
        "processes": [
            {"pid": 100, "group": 10, "parent": 999},
            {"pid": 200, "group": 20, "parent": 100},
            {"pid": 201, "group": 20, "parent": 200},
            {"pid": 300, "group": 30, "parent": 100},
        ],
    }


def group_states(observation):
    return {gid: info["state"] for gid, info in observation["groups"].items()}


def signals(observation):
    return [(sig["signal"], sig["pid"]) for sig in observation["signals"]]


class NormalForegroundTests(unittest.TestCase):
    def test_foreground_read_consumes_input(self):
        session = Session(build())
        obs = session.run([
            {"type": "input", "data": "hello"},
            {"type": "read", "pid": 100, "count": 3},
        ])
        self.assertEqual(obs[0]["terminal"]["unconsumed_input"], "hello")
        detail = obs[1]["detail"]
        self.assertEqual(detail["outcome"], "consumed")
        self.assertEqual(detail["consumed"], "hel")
        self.assertEqual(obs[1]["terminal"]["unconsumed_input"], "lo")
        self.assertEqual(obs[1]["terminal"]["unconsumed_length"], 2)
        self.assertEqual(obs[1]["foreground_group"], 10)

    def test_blocked_foreground_read_consumes_nothing(self):
        session = Session(build())
        obs = session.run([
            {"type": "read", "pid": 100, "count": 4},
        ])
        self.assertEqual(obs[0]["detail"]["outcome"], "blocked")
        self.assertEqual(obs[0]["detail"]["consumed"], "")
        self.assertEqual(obs[0]["terminal"]["unconsumed_input"], "")
        self.assertEqual(group_states(obs[0])["10"], "running")

    def test_read_returns_only_available_bytes(self):
        session = Session(build())
        obs = session.run([
            {"type": "input", "data": "ab"},
            {"type": "read", "pid": 100, "count": 5},
        ])
        self.assertEqual(obs[1]["detail"]["outcome"], "consumed")
        self.assertEqual(obs[1]["detail"]["consumed"], "ab")
        self.assertEqual(obs[1]["terminal"]["unconsumed_input"], "")

    def test_canonical_mode_blocks_until_full_count(self):
        spec = build()
        spec["terminal"]["partial_reads"] = False
        session = Session(spec)
        obs = session.run([
            {"type": "input", "data": "ab"},
            {"type": "read", "pid": 100, "count": 5},
            {"type": "input", "data": "cde"},
            {"type": "read", "pid": 100, "count": 5},
        ])
        self.assertEqual(obs[1]["detail"]["outcome"], "blocked")
        self.assertEqual(obs[1]["detail"]["consumed"], "")
        self.assertEqual(obs[1]["terminal"]["unconsumed_input"], "ab")
        self.assertEqual(obs[3]["detail"]["outcome"], "consumed")
        self.assertEqual(obs[3]["detail"]["consumed"], "abcde")
        self.assertEqual(obs[3]["terminal"]["unconsumed_input"], "")

    def test_zero_length_read_consumes_nothing(self):
        session = Session(build())
        obs = session.run([
            {"type": "input", "data": "abc"},
            {"type": "read", "pid": 100, "count": 0},
        ])
        self.assertEqual(obs[1]["detail"]["outcome"], "empty")
        self.assertEqual(obs[1]["terminal"]["unconsumed_input"], "abc")

    def test_foreground_write_is_written(self):
        session = Session(build())
        obs = session.run([
            {"type": "write", "pid": 100, "data": "prompt> "},
        ])
        self.assertEqual(obs[0]["detail"]["outcome"], "written")
        self.assertTrue(obs[0]["detail"]["foreground"])
        self.assertEqual(obs[0]["signals"], [])


class BackgroundReadTests(unittest.TestCase):
    def test_background_read_stops_whole_group(self):
        session = Session(build())
        obs = session.run([
            {"type": "input", "data": "typed"},
            {"type": "read", "pid": 201, "count": 5},
        ])
        detail = obs[1]["detail"]
        self.assertEqual(detail["outcome"], "stopped")
        self.assertEqual(detail["signal"], SIGTTIN)
        self.assertEqual(detail["consumed"], "")
        self.assertEqual(signals(obs[1]), [(SIGTTIN, 200), (SIGTTIN, 201)])
        self.assertEqual(group_states(obs[1]),
                         {"10": "running", "20": "stopped", "30": "running"})
        # The group stop is what freezes the pipeline; no input was consumed.
        self.assertEqual(obs[1]["terminal"]["unconsumed_input"], "typed")
        # The foreground group is unaffected.
        self.assertEqual(obs[1]["foreground_group"], 10)

    def test_read_with_masked_ttin_returns_error_without_stopping(self):
        spec = build()
        spec["groups"][1]["blocks_ttin"] = [201]
        session = Session(spec)
        obs = session.run([
            {"type": "input", "data": "typed"},
            {"type": "read", "pid": 201, "count": 5},
        ])
        detail = obs[1]["detail"]
        self.assertEqual(detail["outcome"], "error")
        self.assertEqual(detail["errno"], "EIO")
        self.assertTrue(detail["signal_blocked"])
        self.assertEqual(detail["consumed"], "")
        self.assertEqual(group_states(obs[1])["20"], "running")
        self.assertEqual(obs[1]["terminal"]["unconsumed_input"], "typed")

    def test_process_level_blocked_ttin_also_errors(self):
        spec = build()
        spec["processes"][2]["blocks"] = [SIGTTIN]
        session = Session(spec)
        obs = session.run([
            {"type": "read", "pid": 201, "count": 1},
        ])
        detail = obs[0]["detail"]
        self.assertEqual(detail["outcome"], "error")
        self.assertEqual(group_states(obs[0])["20"], "running")
        self.assertEqual(detail["consumed"], "")

    def test_orphaned_group_read_returns_error(self):
        spec = {
            "session": 900,
            "terminal": {"foreground": 10},
            "groups": [{"gid": 10}, {"gid": 20}],
            "processes": [
                {"pid": 100, "group": 10, "parent": 999},
                # Both members' parents are outside this session / absent.
                {"pid": 200, "group": 20, "parent": 999},
                {"pid": 201, "group": 20, "parent": 999},
            ],
        }
        session = Session(spec)
        obs = session.run([
            {"type": "read", "pid": 201, "count": 1},
        ])
        detail = obs[0]["detail"]
        self.assertTrue(obs[0]["groups"]["20"]["orphaned"])
        self.assertEqual(detail["outcome"], "error")
        self.assertEqual(detail["errno"], "EIO")
        self.assertTrue(detail["orphaned"])
        self.assertEqual(group_states(obs[0])["20"], "running")
        self.assertEqual(obs[0]["signals"], [])

    def test_masked_signal_takes_priority_over_orphan_error(self):
        # Both conditions give an error, but the detail records which one.
        spec = {
            "session": 900,
            "terminal": {"foreground": 10},
            "groups": [{"gid": 10}, {"gid": 20, "blocks_ttin": [201]}],
            "processes": [
                {"pid": 100, "group": 10, "parent": 999},
                {"pid": 201, "group": 20, "parent": 999},
            ],
        }
        obs = Session(spec).run([{"type": "read", "pid": 201, "count": 1}])
        self.assertEqual(obs[0]["detail"]["outcome"], "error")
        self.assertTrue(obs[0]["detail"]["signal_blocked"])


class BackgroundWriteTests(unittest.TestCase):
    def test_background_write_without_tostop_completes(self):
        session = Session(build(tostop=False))
        obs = session.run([
            {"type": "write", "pid": 200, "data": "job output"},
        ])
        detail = obs[0]["detail"]
        self.assertEqual(detail["outcome"], "written")
        self.assertTrue(detail["background"])
        self.assertEqual(group_states(obs[0])["20"], "running")
        self.assertEqual(obs[0]["signals"], [])

    def test_background_write_with_tostop_stops_group(self):
        session = Session(build(tostop=True))
        obs = session.run([
            {"type": "write", "pid": 200, "data": "job output"},
        ])
        detail = obs[0]["detail"]
        self.assertEqual(detail["outcome"], "stopped")
        self.assertEqual(detail["signal"], SIGTTOU)
        self.assertEqual(detail["stopped"], [200, 201])
        self.assertEqual(group_states(obs[0])["20"], "stopped")
        self.assertEqual(signals(obs[0]), [(SIGTTOU, 200), (SIGTTOU, 201)])

    def test_writer_masking_ttou_completes_write(self):
        spec = build(tostop=True)
        spec["processes"][1]["blocks"] = [SIGTTOU]
        session = Session(spec)
        obs = session.run([
            {"type": "write", "pid": 200, "data": "job output"},
        ])
        detail = obs[0]["detail"]
        self.assertEqual(detail["outcome"], "written")
        self.assertTrue(detail["background"])
        self.assertEqual(detail["signal_blocked"], SIGTTOU)
        self.assertEqual(group_states(obs[0])["20"], "running")
        # The attempt is recorded, but the signal was not delivered.
        self.assertEqual(signals(obs[0]), [(SIGTTOU, 200)])
        self.assertFalse(obs[0]["signals"][0]["delivered"])
        self.assertEqual(obs[0]["signals"][0]["reason"], "blocked")

    def test_tostop_can_be_toggled_mid_run(self):
        session = Session(build(tostop=False))
        obs = session.run([
            {"type": "write", "pid": 200, "data": "allowed"},
            {"type": "terminal_flag", "flag": "tostop", "enabled": True},
            {"type": "write", "pid": 200, "data": "blocked"},
        ])
        self.assertEqual(obs[0]["detail"]["outcome"], "written")
        self.assertTrue(obs[1]["terminal"]["tostop"])
        self.assertEqual(obs[2]["detail"]["outcome"], "stopped")
        self.assertEqual(group_states(obs[2])["20"], "stopped")


class ForegroundTransferTests(unittest.TestCase):
    def test_foreground_transfer_and_resume_are_separate_steps(self):
        session = Session(build())
        obs = session.run([
            {"type": "input", "data": "line\n"},
            {"type": "read", "pid": 201, "count": 5},      # stops group 20
            {"type": "foreground", "gid": 20},             # transfer only
        ])
        self.assertEqual(obs[2]["foreground_group"], 20)
        self.assertEqual(obs[2]["detail"]["previous"], 10)
        # Transfer alone does not resume the stopped group.
        self.assertEqual(group_states(obs[2])["20"], "stopped")
        self.assertEqual(obs[2]["signals"], [])

        # A read while the (now foreground) group is still stopped is
        # deferred and consumes nothing.
        obs2 = session.run([
            {"type": "read", "pid": 201, "count": 5},
        ])
        self.assertEqual(obs2[0]["detail"]["outcome"], "deferred")
        self.assertEqual(obs2[0]["detail"]["consumed"], "")
        self.assertEqual(obs2[0]["terminal"]["unconsumed_input"], "line\n")

        # Resume, then the same read now completes and consumes.
        obs3 = session.run([
            {"type": "continue", "gid": 20},
            {"type": "read", "pid": 201, "count": 5},
        ])
        self.assertEqual(obs3[0]["detail"]["resumed"], [200, 201])
        self.assertEqual(signals(obs3[0]), [(SIGCONT, 200), (SIGCONT, 201)])
        self.assertEqual(obs3[1]["detail"]["outcome"], "consumed")
        self.assertEqual(obs3[1]["detail"]["consumed"], "line\n")
        self.assertEqual(obs3[1]["terminal"]["unconsumed_input"], "")
        self.assertEqual(group_states(obs3[1])["20"], "running")

    def test_resuming_while_still_background_read_stops_again(self):
        session = Session(build())
        obs = session.run([
            {"type": "input", "data": "abc"},
            {"type": "read", "pid": 201, "count": 3},
            {"type": "continue", "gid": 20},   # resume, still background
            {"type": "read", "pid": 201, "count": 3},  # stops again
            {"type": "foreground", "gid": 20},
            {"type": "continue", "gid": 20},
            {"type": "read", "pid": 201, "count": 3},
        ])
        self.assertEqual(obs[2]["detail"]["resumed"], [200, 201])
        self.assertEqual(obs[3]["detail"]["outcome"], "stopped")
        self.assertEqual(group_states(obs[3])["20"], "stopped")
        self.assertEqual(obs[3]["terminal"]["unconsumed_input"], "abc")
        self.assertEqual(obs[5]["detail"]["resumed"], [200, 201])
        self.assertEqual(obs[6]["detail"]["consumed"], "abc")
        self.assertEqual(obs[6]["terminal"]["unconsumed_input"], "")

    def test_foreground_group_reads_do_not_stop_the_job(self):
        session = Session(build())
        obs = session.run([
            {"type": "foreground", "gid": 20},
            {"type": "input", "data": "zz"},
            {"type": "read", "pid": 201, "count": 2},
            {"type": "write", "pid": 201, "data": "ok"},
        ])
        self.assertEqual(obs[2]["detail"]["outcome"], "consumed")
        self.assertEqual(obs[3]["detail"]["outcome"], "written")
        self.assertTrue(obs[3]["detail"]["foreground"])
        self.assertEqual(group_states(obs[3])["20"], "running")
        self.assertEqual(obs[3]["signals"], [])


class OrphanRuleTests(unittest.TestCase):
    def test_parent_in_another_group_keeps_group_non_orphaned(self):
        session = Session(build())
        obs = session.run([{"type": "input", "data": ""}])
        # 200's parent 100 is in group 10, still alive.
        self.assertFalse(obs[0]["groups"]["20"]["orphaned"])

    def test_group_with_no_cross_group_parent_is_orphaned(self):
        spec = build()
        # 100 (the shell) leaves the session.
        session = Session(spec)
        obs = session.run([{"type": "exit", "pid": 100}])
        self.assertTrue(obs[0]["groups"]["20"]["orphaned"])
        self.assertTrue(obs[0]["groups"]["30"]["orphaned"])

    def test_parent_in_same_group_does_not_prevent_orphaning(self):
        spec = {
            "session": 900,
            "terminal": {"foreground": 10},
            "groups": [{"gid": 10}, {"gid": 20}],
            "processes": [
                {"pid": 100, "group": 10, "parent": 999},
                {"pid": 200, "group": 20, "parent": 100},
                {"pid": 201, "group": 20, "parent": 200},
            ],
        }
        session = Session(spec)
        obs = session.run([
            {"type": "exit", "pid": 100},
            {"type": "exit", "pid": 200},
        ])
        # 201's parent 200 was in the same group, so it never counted.
        self.assertTrue(obs[1]["groups"]["20"]["orphaned"])

    def test_undescribed_parent_does_not_prevent_orphaning(self):
        spec = {
            "session": 900,
            "terminal": {"foreground": 10},
            "groups": [{"gid": 10}, {"gid": 20}],
            "processes": [
                {"pid": 100, "group": 10, "parent": 999},
                {"pid": 200, "group": 20, "parent": 4242},
            ],
        }
        obs = Session(spec).run([{"type": "input", "data": ""}])
        self.assertTrue(obs[0]["groups"]["20"]["orphaned"])

    def test_parent_outside_session_does_not_prevent_orphaning(self):
        spec = build()
        spec["processes"][2]["session"] = 901  # 201 belongs elsewhere
        spec["processes"][1]["session"] = 901  # 200 too
        # With no in-session cross-group parent left, group 20 is orphaned.
        obs = Session(spec).run([{"type": "input", "data": ""}])
        self.assertTrue(obs[0]["groups"]["20"]["orphaned"])


class OrphanTransitionSignalsTests(unittest.TestCase):
    def _spec(self):
        return {
            "session": 900,
            "terminal": {"foreground": 10},
            "groups": [{"gid": 10}, {"gid": 20}],
            "processes": [
                {"pid": 100, "group": 10, "parent": 999},
                {"pid": 200, "group": 20, "parent": 100},
                {"pid": 201, "group": 20, "parent": 100},
            ],
        }

    def test_stopped_group_becoming_orphaned_records_hup_then_cont(self):
        session = Session(self._spec())
        obs = session.run([
            {"type": "stop", "gid": 20},
            {"type": "exit", "pid": 100},   # last cross-group parent leaves
        ])
        self.assertEqual(group_states(obs[0])["20"], "stopped")
        exit_obs = obs[1]
        self.assertTrue(exit_obs["groups"]["20"]["orphaned"])
        self.assertEqual(signals(exit_obs),
                         [(SIGHUP, 200), (SIGHUP, 201),
                          (SIGCONT, 200), (SIGCONT, 201)])
        self.assertEqual(group_states(exit_obs)["20"], "running")
        self.assertEqual(
            [entry["signal"] for entry in exit_obs["signal_history"]][-4:],
            [SIGHUP, SIGHUP, SIGCONT, SIGCONT])

    def test_running_group_becoming_orphaned_emits_no_signals(self):
        session = Session(self._spec())
        obs = session.run([
            {"type": "exit", "pid": 100},
        ])
        self.assertTrue(obs[0]["groups"]["20"]["orphaned"])
        self.assertEqual(obs[0]["signals"], [])

    def test_hup_cont_pair_emitted_only_once(self):
        session = Session(self._spec())
        obs = session.run([
            {"type": "stop", "gid": 20},
            {"type": "exit", "pid": 100},
            {"type": "continue", "gid": 20},
        ])
        self.assertEqual(len(obs[1]["signals"]), 4)
        # Second continue after the transition has nothing to resume.
        self.assertEqual(obs[2]["detail"]["resumed"], [])

    def test_exit_of_leader_triggers_orphan_transition_for_remainder(self):
        spec = {
            "session": 900,
            "terminal": {"foreground": 10},
            "groups": [{"gid": 10}, {"gid": 20}],
            "processes": [
                {"pid": 100, "group": 10, "parent": 999},
                {"pid": 200, "group": 20, "parent": 100},
                {"pid": 201, "group": 20, "parent": 200},
            ],
        }
        session = Session(spec)
        obs = session.run([
            {"type": "stop", "gid": 20},
            {"type": "exit", "pid": 200},
        ])
        detail = obs[1]["detail"]
        self.assertEqual(detail["group"], 20)
        self.assertFalse(detail["group_finished"])
        self.assertEqual(detail["members_left"], [201])
        self.assertTrue(obs[1]["groups"]["20"]["orphaned"])
        self.assertEqual(signals(obs[1]), [(SIGHUP, 201), (SIGCONT, 201)])
        self.assertEqual(group_states(obs[1])["20"], "running")
        self.assertEqual(obs[1]["processes"]["200"]["state"], "exited")
        self.assertEqual(obs[1]["processes"]["201"]["state"], "running")


class PipelineLeaderExitTests(unittest.TestCase):
    def test_leader_exit_leaves_group_alive(self):
        session = Session(build())
        obs = session.run([
            {"type": "exit", "pid": 200},
        ])
        detail = obs[0]["detail"]
        self.assertFalse(detail["group_finished"])
        self.assertEqual(detail["members_left"], [201])
        self.assertEqual(obs[0]["groups"]["20"]["state"], "running")
        self.assertEqual(obs[0]["groups"]["20"]["members"],
                         {"200": "exited", "201": "running"})
        self.assertEqual(obs[0]["foreground_group"], 10)

    def test_group_finishes_only_after_last_member_exits(self):
        session = Session(build())
        obs = session.run([
            {"type": "exit", "pid": 200},
            {"type": "exit", "pid": 201},
        ])
        self.assertFalse(obs[0]["detail"]["group_finished"])
        self.assertTrue(obs[1]["detail"]["group_finished"])
        self.assertEqual(obs[1]["groups"]["20"]["state"], "exited")

    def test_reader_alive_keeps_background_read_working_after_leader_exit(self):
        spec = build()
        # Make the surviving reader a child of the shell, so losing the
        # pipeline leader does not orphan the group.
        spec["processes"][2]["parent"] = 100
        session = Session(spec)
        obs = session.run([
            {"type": "exit", "pid": 200},
            {"type": "input", "data": "xy"},
            {"type": "read", "pid": 201, "count": 2},
        ])
        self.assertFalse(obs[0]["detail"]["group_finished"])
        self.assertFalse(obs[2]["groups"]["20"]["orphaned"])
        self.assertEqual(obs[2]["detail"]["outcome"], "stopped")
        self.assertEqual(group_states(obs[2])["20"], "stopped")
        self.assertEqual(obs[2]["terminal"]["unconsumed_input"], "xy")


class EventValidationTests(unittest.TestCase):
    def test_events_are_numbered_in_order(self):
        session = Session(build())
        obs = session.run([
            {"type": "input", "data": "a"},
            {"type": "input", "data": "b"},
        ])
        self.assertEqual([o["event"] for o in obs], [1, 2])

    def test_explicit_seq_must_match_position(self):
        session = Session(build())
        with self.assertRaises(SpecError):
            session.run([{"seq": 2, "type": "input", "data": "a"}])

    def test_unknown_event_type_rejected(self):
        with self.assertRaises(SpecError):
            Session(build()).run([{"type": "bogus"}])

    def test_read_requires_count(self):
        with self.assertRaises(SpecError):
            Session(build()).run([{"type": "read", "pid": 100}])

    def test_unknown_pid_rejected(self):
        with self.assertRaises(SpecError):
            Session(build()).run([{"type": "read", "pid": 999, "count": 1}])

    def test_double_exit_rejected(self):
        session = Session(build())
        session.run([{"type": "exit", "pid": 200}])
        with self.assertRaises(SpecError):
            session.run([{"type": "exit", "pid": 200}])

    def test_bad_session_specs_rejected(self):
        with self.assertRaises(SpecError):
            Session({"groups": [{"gid": 10}],
                     "processes": [{"pid": 1, "group": 11}]})
        with self.assertRaises(SpecError):
            Session({"terminal": {"foreground": 99}, "groups": [{"gid": 10}]})
        with self.assertRaises(SpecError):
            Session({"groups": [{"gid": 10}, {"gid": 10}]})

    def test_unknown_signal_flag_rejected(self):
        with self.assertRaises(SpecError):
            Session(build()).run([
                {"type": "terminal_flag", "flag": "nope", "enabled": True}])

    def test_observation_is_json_serialisable(self):
        obs = Session(build()).run([
            {"type": "input", "data": "a"},
            {"type": "read", "pid": 201, "count": 1},
        ])
        for observation in obs:
            json.dumps(observation)


class InterleavingTests(unittest.TestCase):
    def test_stopped_job_does_not_freeze_other_jobs(self):
        session = Session(build())
        obs = session.run([
            {"type": "input", "data": "foreground text"},
            {"type": "read", "pid": 201, "count": 1},   # stops group 20
            {"type": "read", "pid": 100, "count": 5},   # group 10 continues
            {"type": "write", "pid": 300, "data": "tick"},  # group 30 writes
        ])
        self.assertEqual(group_states(obs[1])["20"], "stopped")
        self.assertEqual(obs[2]["detail"]["outcome"], "consumed")
        self.assertEqual(obs[2]["detail"]["consumed"], "foreg")
        self.assertEqual(obs[3]["detail"]["outcome"], "written")
        self.assertEqual(group_states(obs[3]),
                         {"10": "running", "20": "stopped", "30": "running"})
        self.assertEqual(obs[3]["terminal"]["unconsumed_input"], "round text")

    def test_deferred_write_from_stopped_group_is_not_output(self):
        session = Session(build(tostop=True))
        obs = session.run([
            {"type": "write", "pid": 200, "data": "x"},  # stops group 20
            {"type": "write", "pid": 201, "data": "y"},  # still stopped
        ])
        self.assertEqual(obs[0]["detail"]["outcome"], "stopped")
        self.assertEqual(obs[1]["detail"]["outcome"], "deferred")
        self.assertEqual(obs[1]["detail"]["reason"], "not_scheduled")

    def test_continue_resumes_every_stopped_member(self):
        session = Session(build())
        obs = session.run([
            {"type": "stop", "gid": 20},
            {"type": "continue", "gid": 20},
        ])
        self.assertEqual(obs[0]["detail"]["stopped"], [200, 201])
        self.assertEqual(obs[1]["detail"]["resumed"], [200, 201])
        self.assertEqual(signals(obs[1]), [(SIGCONT, 200), (SIGCONT, 201)])
        self.assertEqual(group_states(obs[1])["20"], "running")

    def test_member_blocking_tstp_keeps_running(self):
        spec = build()
        spec["processes"][2]["blocks"] = [SIGTSTP]
        session = Session(spec)
        obs = session.run([
            {"type": "stop", "gid": 20},
        ])
        self.assertEqual(obs[0]["detail"]["stopped"], [200])
        self.assertEqual(obs[0]["groups"]["20"]["members"],
                         {"200": "stopped", "201": "running"})
        self.assertEqual(group_states(obs[0])["20"], "mixed")
        blocked = [s for s in obs[0]["signals"] if s["reason"] == "blocked"]
        self.assertEqual([(s["signal"], s["pid"]) for s in blocked],
                         [(SIGTSTP, 201)])

    def test_read_stops_only_unblocked_members_and_group_is_mixed(self):
        spec = build()
        spec["groups"][1]["blocks_ttin"] = [201]
        session = Session(spec)
        obs = session.run([
            {"type": "read", "pid": 200, "count": 1},
        ])
        # The reader masks SIGTTIN... but a *different* member (200) was the
        # one asking, so it stops; the masking member is untouched.
        self.assertEqual(obs[0]["detail"]["outcome"], "stopped")
        self.assertEqual(obs[0]["detail"]["stopped"], [200])
        self.assertEqual(group_states(obs[0])["20"], "mixed")
        self.assertEqual(obs[0]["groups"]["20"]["members"],
                         {"200": "stopped", "201": "running"})

    def test_signals_accumulate_in_history(self):
        session = Session(build())
        session.run([
            {"type": "stop", "gid": 20},
            {"type": "continue", "gid": 20},
        ])
        self.assertEqual(
            [entry["signal"] for entry in session.signal_history],
            [SIGTSTP, SIGTSTP, SIGCONT, SIGCONT])


class InitialStateTests(unittest.TestCase):
    def test_initial_stopped_member_is_reflected_before_any_event(self):
        spec = build()
        spec["processes"][1]["state"] = "stopped"
        session = Session(spec)
        snapshot = session.observe()
        self.assertEqual(snapshot["groups"]["20"]["members"],
                         {"200": "stopped", "201": "running"})
        self.assertEqual(snapshot["groups"]["20"]["state"], "mixed")
        self.assertEqual(snapshot["signals"], [])

    def test_initially_stopped_group_gets_hup_on_orphan_transition(self):
        spec = {
            "session": 900,
            "terminal": {"foreground": 10},
            "groups": [{"gid": 10}, {"gid": 20}],
            "processes": [
                {"pid": 100, "group": 10, "parent": 999},
                {"pid": 200, "group": 20, "parent": 100, "state": "stopped"},
            ],
        }
        session = Session(spec)
        self.assertEqual(session.observe()["groups"]["20"]["state"],
                         "stopped")
        obs = session.run([{"type": "exit", "pid": 100}])
        self.assertTrue(obs[0]["groups"]["20"]["orphaned"])
        self.assertEqual(signals(obs[0]), [(SIGHUP, 200), (SIGCONT, 200)])
        self.assertEqual(group_states(obs[0])["20"], "running")

    def test_group_orphaned_before_being_stopped_gets_no_hangup(self):
        spec = {
            "session": 900,
            "terminal": {"foreground": 10},
            "groups": [{"gid": 10}, {"gid": 20}],
            "processes": [
                {"pid": 100, "group": 10, "parent": 999},
                {"pid": 200, "group": 20, "parent": 999},
            ],
        }
        session = Session(spec)
        obs = session.run([
            {"type": "stop", "gid": 20},
            {"type": "continue", "gid": 20},
        ])
        self.assertTrue(obs[0]["groups"]["20"]["orphaned"])
        self.assertEqual(signals(obs[0]), [(SIGTSTP, 200)])
        self.assertEqual(signals(obs[1]), [(SIGCONT, 200)])


if __name__ == "__main__":
    unittest.main()
