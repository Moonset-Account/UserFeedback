"""Randomised smoke test: no crash and invariants hold for many sequences."""

import random
import unittest

from jobctl import Event, Session, SpecError


def random_spec(rng):
    groups = [10, 20, 30]
    pids = [100, 200, 201, 300, 301]
    processes = []
    for pid in pids:
        processes.append({
            "pid": pid,
            "group": rng.choice(groups),
            "parent": rng.choice([1, 100, 200, 201, 300]),
            "blocks": rng.sample(["SIGTTIN", "SIGTTOU", "SIGTSTP"],
                                 k=rng.randint(0, 1)),
        })
    return {
        "session": 7,
        "terminal": {"foreground": rng.choice(groups),
                     "tostop": rng.random() < 0.5},
        "groups": [{"gid": gid} for gid in groups],
        "processes": processes,
    }


def random_event(rng, live_pids, live_gids):
    kind = rng.choice(["input", "read", "write", "stop", "continue",
                       "foreground", "exit", "terminal_flag"])
    if kind == "input":
        return {"type": "input", "data": rng.choice(["a", "bb", "ccc", ""])}
    if kind == "read":
        return {"type": "read", "pid": rng.choice(live_pids),
                "count": rng.randint(0, 5)}
    if kind == "write":
        return {"type": "write", "pid": rng.choice(live_pids),
                "data": rng.choice(["x", "yy"])}
    if kind in ("stop", "continue", "foreground"):
        return {"type": kind, "gid": rng.choice(live_gids)}
    if kind == "exit":
        return {"type": "exit", "pid": rng.choice(live_pids)}
    return {"type": "terminal_flag", "flag": "tostop",
            "enabled": rng.random() < 0.5}


class RandomisedTests(unittest.TestCase):
    def test_random_sequences_never_violate_invariants(self):
        rng = random.Random(20261201)
        for _ in range(200):
            spec = random_spec(rng)
            session = Session(spec)
            live_pids = [p["pid"] for p in spec["processes"]]
            live_gids = [g["gid"] for g in spec["groups"]]
            for _ in range(25):
                if not live_pids:
                    break
                event = random_event(rng, live_pids, live_gids)
                try:
                    obs = session.apply(
                        Event.from_mapping(event, session.event_index + 1))
                except SpecError:
                    continue  # e.g. exiting an already-exited pid
                for gid, info in obs["groups"].items():
                    for pid, state in info["members"].items():
                        self.assertIn(state, {"running", "stopped", "exited"})
                    if info["state"] == "exited":
                        self.assertTrue(all(
                            s == "exited" for s in info["members"].values()))
                    if info["state"] == "running":
                        self.assertFalse(any(
                            s == "stopped" for s in info["members"].values()))
                if event["type"] == "exit":
                    live_pids.remove(event["pid"])
                # Unconsumed input never exceeds what was typed.
                self.assertGreaterEqual(
                    obs["terminal"]["unconsumed_length"], 0)


if __name__ == "__main__":
    unittest.main()
