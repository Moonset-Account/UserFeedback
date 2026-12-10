"""Real HTTP tests for the local Range/ETag/If-Range demo server.

The suite spawns the actual server.py process on an ephemeral port and talks
to it over 127.0.0.1 with the standard-library http.client. No mocking, no
external hosts, no third-party packages.

Run:
    python3 -m unittest -v tests.test_server
"""

from __future__ import annotations

import http.client
import json
import subprocess
import sys
import time
import unittest
from email.utils import formatdate
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LENGTH = 4096
HAVE = 3072
TAIL = LENGTH - HAVE  # 1024
BUDGET = TAIL + LENGTH  # 5120

OLD = bytes((i + 1) % 251 for i in range(LENGTH))
NEW = bytes((i + 2) % 251 for i in range(LENGTH))
OLD_ETAG = '"old-rev-4096"'
NEW_ETAG = '"new-rev-4096"'


class ServerSession:
    def __init__(self) -> None:
        self.proc = subprocess.Popen(
            [sys.executable, "-I", str(ROOT / "server.py"), "--port", "0"],
            cwd=ROOT,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        self.port = self._read_port()

    def _read_port(self) -> int:
        assert self.proc.stdout is not None
        deadline = time.time() + 10
        line = ""
        while time.time() < deadline:
            line = self.proc.stdout.readline()
            if not line:
                break
            if line.startswith("Serving on "):
                return int(line.strip().rsplit(":", 1)[1])
            if self.proc.poll() is not None:
                raise RuntimeError(f"server exited early: {line}")
        raise RuntimeError("could not read server port")

    def close(self) -> None:
        self.proc.terminate()
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()


def request(port: int, method: str = "GET", path: str = "/image.bin",
            headers: dict[str, str] | None = None, body: bytes | None = None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        conn.request(method, path, body=body, headers=headers or {})
        resp = conn.getresponse()
        data = resp.read()
        return resp.status, dict(resp.getheaders()), data
    finally:
        conn.close()


def set_revision(port: int, revision: str) -> None:
    status, _, data = request(
        port,
        method="POST",
        path="/control/revision",
        headers={"Content-Type": "application/json"},
        body=json.dumps({"revision": revision}).encode("utf-8"),
    )
    assert status == 200, (status, data)


def header(headers: dict[str, str], name: str) -> str | None:
    lowered = {k.lower(): v for k, v in headers.items()}
    return lowered.get(name.lower())


class ProtocolTests(unittest.TestCase):
    session: ServerSession
    port: int

    @classmethod
    def setUpClass(cls) -> None:
        cls.session = ServerSession()
        cls.port = cls.session.port

    @classmethod
    def tearDownClass(cls) -> None:
        cls.session.close()

    def setUp(self) -> None:
        set_revision(self.port, "old")

    # -- full representation ----------------------------------------------

    def test_01_full_old_representation_is_4096_synthetic_bytes(self):
        status, headers, data = request(self.port)
        self.assertEqual(status, 200)
        self.assertEqual(len(data), LENGTH)
        self.assertEqual(data, OLD)
        self.assertEqual(header(headers, "Content-Length"), str(LENGTH))
        self.assertEqual(header(headers, "Accept-Ranges"), "bytes")
        self.assertEqual(header(headers, "ETag"), OLD_ETAG)
        self.assertIsNotNone(header(headers, "Last-Modified"))

    def test_02_full_new_representation_uses_new_formula_only(self):
        set_revision(self.port, "new")
        status, headers, data = request(self.port)
        self.assertEqual(status, 200)
        self.assertEqual(len(data), LENGTH)
        self.assertEqual(data, NEW)
        for i, byte in enumerate(data):
            self.assertEqual(byte, (i + 2) % 251)
        self.assertEqual(header(headers, "ETag"), NEW_ETAG)
        # At every index where the two formulas actually differ, the served
        # byte must not be the old byte.
        for i, byte in enumerate(data):
            if OLD[i] != NEW[i]:
                self.assertNotEqual(byte, OLD[i])

    # -- range basics ------------------------------------------------------

    def test_03_single_range_returns_206_with_content_range(self):
        status, headers, data = request(
            self.port, headers={"Range": f"bytes={HAVE}-{LENGTH - 1}"}
        )
        self.assertEqual(status, 206)
        self.assertEqual(len(data), TAIL)
        self.assertEqual(data, OLD[HAVE:])
        self.assertEqual(
            header(headers, "Content-Range"), f"bytes {HAVE}-{LENGTH - 1}/{LENGTH}"
        )

    def test_04_open_ended_range_is_clamped_to_end(self):
        status, headers, data = request(self.port, headers={"Range": f"bytes={HAVE}-"})
        self.assertEqual(status, 206)
        self.assertEqual(len(data), TAIL)
        self.assertEqual(data, OLD[HAVE:])
        self.assertEqual(header(headers, "Content-Range"), f"bytes {HAVE}-{LENGTH - 1}/{LENGTH}")

    def test_05_suffix_range_returns_last_n_bytes(self):
        status, _, data = request(self.port, headers={"Range": "bytes=-1024"})
        self.assertEqual(status, 206)
        self.assertEqual(data, OLD[LENGTH - 1024:])
        self.assertEqual(len(data), 1024)

    def test_06_suffix_larger_than_size_returns_whole_body(self):
        status, headers, data = request(self.port, headers={"Range": "bytes=-9999"})
        self.assertEqual(status, 206)
        self.assertEqual(len(data), LENGTH)
        self.assertEqual(data, OLD)
        self.assertEqual(header(headers, "Content-Range"), f"bytes 0-{LENGTH - 1}/{LENGTH}")

    def test_07_range_end_beyond_size_is_clamped(self):
        status, headers, data = request(self.port, headers={"Range": "bytes=3072-9999"})
        self.assertEqual(status, 206)
        self.assertEqual(len(data), TAIL)
        self.assertEqual(header(headers, "Content-Range"), f"bytes {HAVE}-{LENGTH - 1}/{LENGTH}")

    def test_08_first_and_last_byte_ranges(self):
        status, _, data = request(self.port, headers={"Range": "bytes=0-0"})
        self.assertEqual((status, data), (206, OLD[:1]))
        status, _, data = request(self.port, headers={"Range": "bytes=4095-4095"})
        self.assertEqual((status, data), (206, OLD[-1:]))

    def test_09_multi_range_returns_multipart_byteranges(self):
        status, headers, data = request(
            self.port, headers={"Range": "bytes=0-9,4090-4095"}
        )
        self.assertEqual(status, 206)
        ctype = header(headers, "Content-Type") or ""
        self.assertTrue(ctype.startswith("multipart/byteranges; boundary="))
        boundary = ctype.split("boundary=", 1)[1]
        self.assertIn(f"--{boundary}".encode(), data)
        self.assertIn(b"Content-Range: bytes 0-9/4096", data)
        self.assertIn(b"Content-Range: bytes 4090-4095/4096", data)
        self.assertTrue(data.endswith(f"--{boundary}--\r\n".encode()))
        self.assertIn(OLD[0:10], data)
        self.assertIn(OLD[4090:4096], data)

    # -- unsatisfiable / malformed ranges ----------------------------------

    def test_10_unsatisfiable_range_returns_416(self):
        status, headers, data = request(self.port, headers={"Range": "bytes=4096-"})
        self.assertEqual(status, 416)
        self.assertEqual(data, b"")
        self.assertEqual(header(headers, "Content-Range"), f"bytes */{LENGTH}")

    def test_11_suffix_zero_is_unsatisfiable(self):
        status, headers, _ = request(self.port, headers={"Range": "bytes=-0"})
        self.assertEqual(status, 416)
        self.assertEqual(header(headers, "Content-Range"), f"bytes */{LENGTH}")

    def test_12_inverted_range_returns_416(self):
        status, _, _ = request(self.port, headers={"Range": "bytes=100-50"})
        self.assertEqual(status, 416)

    def test_13_malformed_range_is_ignored_full_200(self):
        for bad in ("bytes=abc", "bytes=10", "bytes=-", "bytes=,", "items=0-10"):
            with self.subTest(bad=bad):
                status, _, data = request(self.port, headers={"Range": bad})
                self.assertEqual(status, 200)
                self.assertEqual(len(data), LENGTH)

    # -- If-Range ----------------------------------------------------------

    def test_14_if_range_matching_etag_allows_206_tail(self):
        status, headers, data = request(
            self.port,
            headers={
                "Range": f"bytes={HAVE}-{LENGTH - 1}",
                "If-Range": OLD_ETAG,
            },
        )
        self.assertEqual(status, 206)
        self.assertEqual(len(data), TAIL)
        self.assertEqual(data, OLD[HAVE:])
        self.assertEqual(header(headers, "ETag"), OLD_ETAG)

    def test_15_scenario_same_revision_reconnect_costs_1024(self):
        # Reader already holds old [0,3072); revision unchanged.
        status, _, data = request(
            self.port,
            headers={
                "Range": f"bytes={HAVE}-{LENGTH - 1}",
                "If-Range": OLD_ETAG,
            },
        )
        self.assertEqual(status, 206)
        self.assertEqual(len(data), 1024)
        self.assertEqual(data, OLD[3072:4096])

    def test_16_scenario_changed_revision_returns_full_new_4096(self):
        # Reconnect carries the reader's stale old ETag after revision flips.
        set_revision(self.port, "new")
        status, headers, data = request(
            self.port,
            headers={
                "Range": f"bytes={HAVE}-{LENGTH - 1}",
                "If-Range": OLD_ETAG,
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(len(data), LENGTH)
        self.assertEqual(data, NEW)
        self.assertEqual(header(headers, "ETag"), NEW_ETAG)
        self.assertIsNone(header(headers, "Content-Range"))

    def test_17_full_session_body_budget_is_at_most_5120(self):
        # Reconnect 1: same revision -> 1024 bytes.
        s1, _, d1 = request(
            self.port,
            headers={"Range": f"bytes={HAVE}-{LENGTH - 1}", "If-Range": OLD_ETAG},
        )
        self.assertEqual(s1, 206)
        # Revision flips before reconnect 2.
        set_revision(self.port, "new")
        s2, _, d2 = request(
            self.port,
            headers={"Range": f"bytes={HAVE}-{LENGTH - 1}", "If-Range": OLD_ETAG},
        )
        self.assertEqual(s2, 200)
        total = len(d1) + len(d2)
        self.assertEqual(total, BUDGET)
        self.assertLessEqual(total, 5120)
        # Reassembled final document must be entirely the new revision.
        self.assertEqual(d2, NEW)

    def test_18_if_range_weak_etag_is_ignored_range_still_applies(self):
        status, _, data = request(
            self.port,
            headers={
                "Range": f"bytes={HAVE}-{LENGTH - 1}",
                "If-Range": 'W/"old-rev-4096"',
            },
        )
        self.assertEqual(status, 206)
        self.assertEqual(len(data), TAIL)

    def test_19_if_range_date_fresh_allows_range(self):
        # If-Range date later than Last-Modified -> representation unchanged.
        future = formatdate(1_800_000_000, usegmt=True)
        status, _, data = request(
            self.port,
            headers={"Range": f"bytes={HAVE}-", "If-Range": future},
        )
        self.assertEqual(status, 206)
        self.assertEqual(len(data), TAIL)

    def test_20_if_range_date_stale_returns_full_200(self):
        # If-Range date before the current Last-Modified -> changed.
        ancient = formatdate(1_600_000_000, usegmt=True)
        status, _, data = request(
            self.port,
            headers={"Range": f"bytes={HAVE}-", "If-Range": ancient},
        )
        self.assertEqual(status, 200)
        self.assertEqual(len(data), LENGTH)

    def test_21_if_range_garbage_falls_back_to_full_200(self):
        status, _, data = request(
            self.port,
            headers={"Range": f"bytes={HAVE}-", "If-Range": "not-a-validator"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(len(data), LENGTH)

    # -- conditional GET ---------------------------------------------------

    def test_22_if_none_match_returns_304_without_body(self):
        status, headers, data = request(
            self.port, headers={"If-None-Match": OLD_ETAG}
        )
        self.assertEqual(status, 304)
        self.assertEqual(data, b"")
        self.assertEqual(header(headers, "ETag"), OLD_ETAG)

    def test_23_if_none_match_star_returns_304(self):
        status, _, data = request(self.port, headers={"If-None-Match": "*"})
        self.assertEqual(status, 304)
        self.assertEqual(data, b"")

    def test_24_if_none_match_mismatch_returns_full_200(self):
        status, _, data = request(
            self.port, headers={"If-None-Match": NEW_ETAG}
        )
        self.assertEqual(status, 200)
        self.assertEqual(len(data), LENGTH)

    def test_25_head_request_has_headers_but_no_body(self):
        status, headers, data = request(
            self.port, method="HEAD", headers={"Range": f"bytes={HAVE}-{LENGTH - 1}"}
        )
        self.assertEqual(status, 206)
        self.assertEqual(data, b"")
        self.assertEqual(header(headers, "Content-Length"), str(TAIL))
        self.assertEqual(
            header(headers, "Content-Range"), f"bytes {HAVE}-{LENGTH - 1}/{LENGTH}"
        )

    def test_25b_range_without_if_range_still_applies(self):
        status, headers, data = request(
            self.port, headers={"Range": "bytes=0-99"}
        )
        self.assertEqual(status, 206)
        self.assertEqual(len(data), 100)
        self.assertEqual(data, OLD[:100])
        self.assertEqual(header(headers, "Content-Range"), f"bytes 0-99/{LENGTH}")

    def test_25c_head_multipart_range_advertises_parts_without_body(self):
        status, headers, data = request(
            self.port, method="HEAD", headers={"Range": "bytes=0-9,4090-4095"}
        )
        self.assertEqual(status, 206)
        self.assertEqual(data, b"")
        self.assertTrue(
            (header(headers, "Content-Type") or "").startswith("multipart/byteranges")
        )
        self.assertGreater(int(header(headers, "Content-Length")), 0)

    # -- static entry / control plane --------------------------------------

    def test_26_browser_entry_is_served(self):
        status, headers, data = request(self.port, path="/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", header(headers, "Content-Type") or "")
        self.assertIn(b"4096", data)

    def test_27_path_traversal_is_blocked(self):
        status, _, _ = request(self.port, path="/../server.py")
        self.assertEqual(status, 404)

    def test_28_control_plane_rejects_unknown_revision(self):
        status, _, _ = request(
            self.port,
            method="POST",
            path="/control/revision",
            headers={"Content-Type": "application/json"},
            body=json.dumps({"revision": "middle"}).encode(),
        )
        self.assertEqual(status, 400)

    def test_29_repeated_full_session_keeps_stable_5120_budget(self):
        budgets = []
        for _ in range(5):
            set_revision(self.port, "old")
            s1, _, d1 = request(
                self.port,
                headers={"Range": f"bytes={HAVE}-{LENGTH - 1}", "If-Range": OLD_ETAG},
            )
            set_revision(self.port, "new")
            s2, _, d2 = request(
                self.port,
                headers={"Range": f"bytes={HAVE}-{LENGTH - 1}", "If-Range": OLD_ETAG},
            )
            self.assertEqual((s1, s2), (206, 200))
            budgets.append(len(d1) + len(d2))
        self.assertTrue(all(b == BUDGET for b in budgets), budgets)


if __name__ == "__main__":
    unittest.main(verbosity=2)
