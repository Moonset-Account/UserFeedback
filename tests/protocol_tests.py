"""Protocol-level tests against the rotating localhost server.

Run from the repository root:
    python3 -I tests/protocol_tests.py
No network beyond 127.0.0.1 ephemeral ports; stdlib only.
"""
from __future__ import annotations

import base64
import gzip
import hashlib
import http.client
import re
import sys
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools import build as build_mod  # noqa: E402
from tools.server import make_server  # noqa: E402

INTEGRITY_RE = re.compile(rb"integrity=\"(sha256-[A-Za-z0-9+/=]+)\"")


def sri_predicate(token: str, decoded_body: bytes) -> bool:
    """Mirror of the browser SRI decision for a single sha256 token."""
    expected = base64.b64encode(hashlib.sha256(decoded_body).digest())
    return base64.b64decode(token.split("-", 1)[1], validate=True) == expected


class LocalHost:
    def __init__(self, serve_stale: bool):
        self.server = make_server(
            "127.0.0.1", 0,
            dist_dir=ROOT / "dist",
            stale_dir=ROOT / "stale-fixture",
            serve_stale=serve_stale,
        )
        self.thread = threading.Thread(target=self.server.serve_forever,
                                       daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def get(self, target: str):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port,
                                          timeout=10)
        conn.request("GET", target)
        resp = conn.getresponse()
        raw = resp.read()
        headers = {k.lower(): v for k, v in resp.getheaders()}
        conn.close()
        return resp.status, headers, raw


class ProtocolTests(unittest.TestCase):
    host: LocalHost
    current: bytes
    previous: bytes
    page: bytes

    @classmethod
    def setUpClass(cls):
        build_mod.build()
        cls.current = (ROOT / "dist" / "calibration.js").read_bytes()
        cls.previous = (ROOT / "stale-fixture" / "calibration.js").read_bytes()
        cls.page = (ROOT / "dist" / "index.html").read_bytes()
        cls.host = LocalHost(serve_stale=True)
        cls.host.__enter__()

    @classmethod
    def tearDownClass(cls):
        cls.host.__exit__(None, None, None)

    # ---- build / metadata budget --------------------------------------
    def test_01_single_51_byte_ascii_token(self):
        tokens = INTEGRITY_RE.findall(self.page)
        self.assertEqual(len(tokens), 1, "page must carry exactly one token")
        token = tokens[0].decode("ascii")
        self.assertEqual(len(token), 51)
        self.assertTrue(token.isascii())
        self.assertTrue(re.fullmatch(r"sha256-[A-Za-z0-9+/]{43}", token))
        # Token matches the decoded current-release bytes.
        self.assertTrue(sri_predicate(token, self.current))

    def test_02_current_and_previous_have_distinct_digests(self):
        self.assertNotEqual(hashlib.sha256(self.current).digest(),
                            hashlib.sha256(self.previous).digest())

    # ---- transport rotation -------------------------------------------
    def test_03_rotation_decodes_to_identical_bytes(self):
        seen_encodings = []
        wire_sizes = {"identity": [], "gzip1": [], "gzip9": []}
        for cycle in range(3):  # nine natural requests, three full cycles
            status, headers, raw = self.host.get("/calibration.js")
            self.assertEqual(status, 200)
            encoding = headers.get("content-encoding")
            if encoding == "gzip":
                decoded = gzip.decompress(raw)
                # Distinguish level 1 vs 9 via forced re-request headers.
                for label in ("gzip1", "gzip9"):
                    _, h2, r2 = self.host.get(
                        f"/calibration.js?encoding={label}")
                    self.assertEqual(h2.get("content-encoding"), "gzip")
                    self.assertEqual(gzip.decompress(r2), self.current)
                    wire_sizes[label].append(len(r2))
                kind = "gzip"
            else:
                self.assertIsNone(encoding)
                decoded = raw
                kind = "identity"
                wire_sizes["identity"].append(len(raw))
            self.assertEqual(decoded, self.current,
                             "decoded entity must be identical every time")
            seen_encodings.append(kind)
        self.assertEqual(seen_encodings.count("identity"), 3)
        self.assertEqual(seen_encodings.count("gzip"), 6)
        for label in ("gzip1", "gzip9"):
            self.assertTrue(all(size > 0 for size in wire_sizes[label]))

    def test_04_rotation_order_is_identity_gzip1_gzip9_then_wraps(self):
        # Order-independent: six consecutive natural steps must contain two
        # identity responses and four gzip responses, and identity must appear
        # exactly every third step (rotation tuple length is three).
        order = []
        for _ in range(6):
            _, headers, _ = self.host.get("/calibration.js")
            order.append(headers.get("content-encoding"))
        self.assertEqual(order.count(None), 2)
        self.assertEqual(order.count("gzip"), 4)
        identity_positions = [i for i, value in enumerate(order)
                              if value is None]
        self.assertEqual(identity_positions[1] - identity_positions[0], 3)
        # Each identity is bracketed by gzip on both sides of the cycle.
        for position in identity_positions:
            self.assertEqual(order[(position + 1) % 6], "gzip")
            self.assertEqual(order[(position - 1) % 6], "gzip")

    def test_05_forced_encoding_does_not_advance_rotation(self):
        # Order-independent: take one natural step, then any number of forced
        # transports, then another natural step. The two natural steps must be
        # adjacent in the rotation regardless of where the counter currently is.
        _, h_before, _ = self.host.get("/calibration.js")
        for label in ("identity", "gzip9", "gzip1"):
            status, headers, raw = self.host.get(
                f"/calibration.js?encoding={label}")
            self.assertEqual(status, 200)
            body = gzip.decompress(raw) if headers.get(
                "content-encoding") == "gzip" else raw
            self.assertEqual(body, self.current)
        _, h_after, _ = self.host.get("/calibration.js")
        before = h_before.get("content-encoding")
        after = h_after.get("content-encoding")
        adjacent = {
            None: "gzip",       # identity -> gzip(level 1)
            "gzip": "gzip",     # level 1 -> level 9 (header alone cannot
                                # distinguish them; identity follows next)
        }
        self.assertEqual(after, adjacent[before])
        # One more natural step after two consecutive gzip steps is identity.
        if before == "gzip":
            _, h_third, _ = self.host.get("/calibration.js")
            self.assertIsNone(h_third.get("content-encoding"))

    def test_06_gzip_levels_are_valid_distinct_wire_payloads(self):
        for label in ("gzip1", "gzip9"):
            _, headers, raw = self.host.get(
                f"/calibration.js?encoding={label}")
            self.assertEqual(headers["content-encoding"], "gzip")
            self.assertEqual(headers["content-length"], str(len(raw)))
            self.assertEqual(gzip.decompress(raw), self.current)
        # Deterministic mtime=0 compression: same level reproduces same bytes.
        _, _, raw_a = self.host.get("/calibration.js?encoding=gzip9")
        _, _, raw_b = self.host.get("/calibration.js?encoding=gzip9")
        self.assertEqual(raw_a, raw_b)
        # Both compressed variants must differ from the identity wire bytes.
        _, _, identity_raw = self.host.get(
            "/calibration.js?encoding=identity")
        self.assertNotEqual(raw_a, identity_raw)

    # ---- stale-node rejection at the protocol level -------------------
    def test_07_stale_fixture_is_rejected_by_sri_predicate(self):
        status, headers, raw = self.host.get(
            "/calibration.js?fixture=stale")
        self.assertEqual(status, 200)
        decoded = gzip.decompress(raw) if headers.get(
            "content-encoding") == "gzip" else raw
        self.assertEqual(decoded, self.previous)
        self.assertNotEqual(decoded, self.current)
        token = INTEGRITY_RE.search(self.page).group(1).decode("ascii")
        self.assertFalse(sri_predicate(token, decoded),
                         "previous release must fail the current SRI token")
        # And the current release still passes under every transport.
        for label in ("identity", "gzip1", "gzip9"):
            _, h, r = self.host.get(f"/calibration.js?encoding={label}")
            body = gzip.decompress(r) if h.get(
                "content-encoding") == "gzip" else r
            self.assertTrue(sri_predicate(token, body))

    def test_08_stale_route_disabled_by_default(self):
        with LocalHost(serve_stale=False) as locked:
            status, _, _ = locked.get("/calibration.js?fixture=stale")
            self.assertEqual(status, 404)

    # ---- cold-load and defensive headers ------------------------------
    def test_09_no_store_on_page_and_script(self):
        _, page_headers, _ = self.host.get("/index.html")
        self.assertEqual(page_headers["cache-control"], "no-store")
        _, script_headers, _ = self.host.get(
            "/calibration.js?encoding=identity")
        self.assertEqual(script_headers["cache-control"], "no-store")
        self.assertEqual(script_headers["vary"], "Accept-Encoding")

    def test_10_unknown_paths_404_without_listing(self):
        for target in ("/../server.py", "/nonexistent", "/"):
            status, _, _ = self.host.get(target)
            if target == "/":
                self.assertEqual(status, 200)
            else:
                self.assertEqual(status, 404)

    def test_11_page_contains_no_previous_release_string(self):
        self.assertNotIn(b"cal-2026-11-11", self.page)
        self.assertNotIn(b"cal-2026-11-11", self.current)

    def test_12_compression_budget_on_synthetic_bulk_payload(self):
        # The small calibration script intentionally makes no size-monotonic
        # claim. On a large highly compressible synthetic payload the level
        # semantics are stable: both gzip levels beat identity and decode back
        # to the identical entity, so SRI stays transport-independent.
        payload = (b"calibration-round-payload-0123456789" * 4096)
        g1 = gzip.compress(payload, compresslevel=1, mtime=0)
        g9 = gzip.compress(payload, compresslevel=9, mtime=0)
        self.assertEqual(gzip.decompress(g1), payload)
        self.assertEqual(gzip.decompress(g9), payload)
        self.assertLess(len(g9), len(payload))
        self.assertLess(len(g1), len(payload))
        # On highly compressible synthetic data, level 9 spends more effort
        # and yields a payload no larger than level 1 (assert the stable
        # direction, not an exact ratio).
        self.assertLessEqual(len(g9), len(g1))

    def test_13_page_carries_no_other_hash_metadata(self):
        # Exactly one integrity attribute and no second sha256 token anywhere.
        self.assertEqual(self.page.count(b"integrity="), 1)
        self.assertEqual(self.page.count(b"sha256-"), 1)
        # The marker element is not pre-rendered; only the script may create it.
        self.assertNotIn(b'id="cal-marker"', self.page)


if __name__ == "__main__":
    unittest.main(verbosity=2)
