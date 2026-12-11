"""End-to-end local test suite.

Three layers, all offline and all using synthetic localhost data:

1. PNG structure: internal proofs carry private text; public assets keep the
   exact IHDR dimensions, pHYs density and pixel bytes while every textual
   chunk is gone. Edge fixtures cover tEXt/zTXt/iTXt, ordering and idempotence.
2. HTTP: the static server really serves the sanitized bytes with image/png
   and no-store; no private batch string appears in any public response.
3. Browser: fresh-profile cold loads of each revision at DPR 1, 1.5, 2 and 3.
   Chrome must pick the density-correct single PNG, and the server log must
   show exactly one PNG image body per cold page load - never both.
"""

from __future__ import annotations

import hashlib
import os
import unittest
import urllib.error
import urllib.request
from urllib.parse import urlparse

import pngtool
import browser as browser_mod
import publish
import server as server_mod
from build_fixtures import INTERNAL_DIR, SITE_DIR, REVISIONS, build_all
from make_site import write_pages

CHROME = browser_mod.find_chrome()


def internal_asset(revision: str, density: str) -> str:
    return os.path.join(INTERNAL_DIR, revision, f"proof@{density}.png")


def public_asset(revision: str, density: str) -> str:
    return os.path.join(SITE_DIR, "assets", revision, f"proof@{density}.png")


def file_sha256(path: str) -> str:
    with open(path, "rb") as handle:
        return hashlib.sha256(handle.read()).hexdigest()


def http_get(server: server_mod.LocalServer, path: str):
    with urllib.request.urlopen(server.base_url + path, timeout=10) as resp:
        return resp.read(), dict(resp.headers)


class FixtureStructureTests(unittest.TestCase):
    """Layer 1a: the synthetic inputs match the stated story."""

    def test_internal_pair_shares_rgb_values(self):
        for revision, spec in REVISIONS.items():
            c1 = pngtool.read_chunks(internal_asset(revision, "1x"))
            c2 = pngtool.read_chunks(internal_asset(revision, "2x"))
            w1, h1, rgb1 = pngtool.decode_pixels(c1)
            w2, h2, rgb2 = pngtool.decode_pixels(c2)
            # Same palette of color values; the 2x art is the same colors at
            # twice the physical dimensions.
            self.assertEqual(set(rgb1), set(rgb2))
            self.assertEqual((w1, h1), (48, 48))
            self.assertEqual((w2, h2), (96, 96))
            for value in (*spec["fill"], *spec["border"]):
                self.assertIn(value, rgb1)

    def test_internal_files_carry_private_batch_text(self):
        for revision, spec in REVISIONS.items():
            for density in ("1x", "2x"):
                chunks = pngtool.read_chunks(internal_asset(revision, density))
                self.assertTrue(pngtool.has_keyword(chunks, "Print-Batch-No"))
                joined = b"".join(c.data for c in pngtool.textual_chunks(chunks))
                self.assertIn(spec["batch"].encode(), joined)

    def test_internal_phys_density_matches_scale(self):
        c1 = pngtool.read_chunks(internal_asset("rev-a", "1x"))
        c2 = pngtool.read_chunks(internal_asset("rev-a", "2x"))
        p1 = [pngtool.parse_phys(c) for c in c1 if c.type == pngtool.PHYS][0]
        p2 = [pngtool.parse_phys(c) for c in c2 if c.type == pngtool.PHYS][0]
        self.assertEqual(p1, (pngtool.dpi_to_ppm(72), pngtool.dpi_to_ppm(72), 1))
        self.assertEqual(p2, (pngtool.dpi_to_ppm(144), pngtool.dpi_to_ppm(144), 1))


class SanitizationTests(unittest.TestCase):
    """Layer 1b: publication strips text and preserves everything else."""

    def test_public_assets_have_no_textual_chunks(self):
        for revision in REVISIONS:
            for density in ("1x", "2x"):
                chunks = pngtool.read_chunks(public_asset(revision, density))
                self.assertEqual(pngtool.textual_chunks(chunks), [])
                for forbidden in (pngtool.TEXT, pngtool.ZTEXT, pngtool.ITEXT):
                    self.assertNotIn(forbidden, pngtool.chunk_types(chunks))

    def test_public_keeps_dimensions_phys_and_pixels(self):
        for revision in REVISIONS:
            for density in ("1x", "2x"):
                src = pngtool.read_chunks(internal_asset(revision, density))
                dst = pngtool.read_chunks(public_asset(revision, density))
                self.assertEqual(
                    pngtool.parse_ihdr(next(c for c in src if c.type == pngtool.IHDR)),
                    pngtool.parse_ihdr(next(c for c in dst if c.type == pngtool.IHDR)),
                )
                self.assertEqual(
                    [pngtool.parse_phys(c) for c in src if c.type == pngtool.PHYS],
                    [pngtool.parse_phys(c) for c in dst if c.type == pngtool.PHYS],
                )
                self.assertEqual(
                    pngtool.decode_pixels(src), pngtool.decode_pixels(dst)
                )
                # Non-textual ancillary chunk survives the publication.
                self.assertIn(pngtool.GAMA, pngtool.chunk_types(dst))

    def test_private_batch_string_absent_from_public_bytes(self):
        for revision, spec in REVISIONS.items():
            for density in ("1x", "2x"):
                with open(public_asset(revision, density), "rb") as handle:
                    blob = handle.read()
                self.assertNotIn(spec["batch"].encode(), blob)
                self.assertNotIn(b"Print-Batch-No", blob)
                self.assertNotIn(b"PRESS-LINE", blob)

    def test_sanitizer_is_idempotent_on_clean_file(self):
        clean_disk = os.path.join(SITE_DIR, "assets", "edge", "clean.png")
        republished = os.path.join(SITE_DIR, "assets", "edge", "clean-repub.png")
        before = file_sha256(clean_disk)
        report = publish.publish_png(
            os.path.join(INTERNAL_DIR, "edge", "clean.png"), republished
        )
        try:
            self.assertEqual(report["removed_chunks"], [])
            self.assertEqual(before, file_sha256(republished))
        finally:
            os.remove(republished)

    def test_all_textual_flavors_removed_including_unicode(self):
        path = os.path.join(SITE_DIR, "assets", "edge", "all-text-types.png")
        chunks = pngtool.read_chunks(path)
        self.assertEqual(pngtool.textual_chunks(chunks), [])
        with open(path, "rb") as handle:
            blob = handle.read()
        self.assertNotIn(b"BATCH-EDGE", blob)
        self.assertNotIn("印工批号".encode("utf-8"), blob)
        phys = [pngtool.parse_phys(c) for c in chunks if c.type == pngtool.PHYS]
        self.assertEqual(phys, [(pngtool.dpi_to_ppm(96), pngtool.dpi_to_ppm(96), 1)])
        w, h, _ = pngtool.decode_pixels(chunks)
        self.assertEqual((w, h), (16, 16))

    def test_text_chunk_before_phys_is_stripped_with_order_intact(self):
        path = os.path.join(SITE_DIR, "assets", "edge", "text-before-phys.png")
        chunks = pngtool.read_chunks(path)
        types = pngtool.chunk_types(chunks)
        self.assertNotIn(pngtool.TEXT, types)
        self.assertEqual(types[0], pngtool.IHDR)
        self.assertEqual(types[1], pngtool.PHYS)
        self.assertEqual(types[-1], pngtool.IEND)

    def test_anisotropic_phys_preserved(self):
        chunks = pngtool.read_chunks(
            os.path.join(SITE_DIR, "assets", "edge", "anisotropic.png")
        )
        phys = [pngtool.parse_phys(c) for c in chunks if c.type == pngtool.PHYS][0]
        self.assertEqual(phys, (pngtool.dpi_to_ppm(120), pngtool.dpi_to_ppm(96), 1))


class HttpServingTests(unittest.TestCase):
    """Layer 2: real HTTP responses from the localhost static server."""

    server: server_mod.LocalServer | None = None

    @classmethod
    def setUpClass(cls):
        cls.server = server_mod.LocalServer()
        cls.server.__enter__()

    @classmethod
    def tearDownClass(cls):
        cls.server.__exit__(None, None, None)

    def test_png_content_type_and_no_store(self):
        body, headers = http_get(self.server, "/assets/rev-a/proof@2x.png")
        self.assertTrue(body.startswith(pngtool.PNG_SIGNATURE))
        self.assertEqual(headers.get("Content-Type"), "image/png")
        self.assertIn("no-store", headers.get("Cache-Control", ""))

    def test_served_bytes_equal_public_file(self):
        for revision in REVISIONS:
            for density in ("1x", "2x"):
                body, _ = http_get(
                    self.server, f"/assets/{revision}/proof@{density}.png"
                )
                self.assertEqual(
                    hashlib.sha256(body).hexdigest(),
                    file_sha256(public_asset(revision, density)),
                )

    def test_served_png_has_no_private_batch_and_keeps_phys(self):
        # Chunk *types* are authoritatively checked by parsing in
        # SanitizationTests; here we assert over the real network body that no
        # private payload survives, while the density and pixel chunks do.
        for revision, spec in REVISIONS.items():
            body, _ = http_get(self.server, f"/assets/{revision}/proof@2x.png")
            self.assertNotIn(spec["batch"].encode(), body)
            self.assertNotIn(b"Print-Batch-No", body)
            self.assertNotIn(spec["press"].encode(), body)
            self.assertIn(b"pHYs", body)
            self.assertIn(b"IDAT", body)
            self.assertTrue(body.startswith(pngtool.PNG_SIGNATURE))

    def test_pages_reference_only_public_assets(self):
        for page in ("rev-a.html", "rev-b.html"):
            body, headers = http_get(self.server, "/" + page)
            text = body.decode("utf-8")
            self.assertIn("text/html", headers.get("Content-Type", ""))
            self.assertNotIn("internal", text)
            self.assertNotIn("Print-Batch-No", text)
            for spec in REVISIONS.values():
                self.assertNotIn(spec["batch"], text)

    def test_404_for_nonexistent_asset(self):
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            http_get(self.server, "/assets/rev-a/does-not-exist.png")
        self.assertEqual(ctx.exception.code, 404)


# Which candidate each DPR must resolve to given only 1x and 2x descriptors.
DPR_MATRIX = (
    (1.0, "1x", 48),
    (1.5, "2x", 96),
    (2.0, "2x", 96),
    (3.0, "2x", 96),  # boundary: nothing above 2x exists, 2x stays selected
)


@unittest.skipUnless(CHROME, "no Chrome/Chromium binary found on this machine")
class BrowserColdLoadTests(unittest.TestCase):
    """Layer 3: real browser selection on a cold cache, one PNG per load."""

    server: server_mod.LocalServer | None = None

    @classmethod
    def setUpClass(cls):
        cls.server = server_mod.LocalServer()
        cls.server.__enter__()

    @classmethod
    def tearDownClass(cls):
        cls.server.__exit__(None, None, None)
        browser_mod.cleanup_probes()

    def _cold_load(self, revision: str, dpr: float):
        self.server.reset_log()
        data = browser_mod.cold_load(
            self.server.base_url, revision, dpr, CHROME
        )
        return data, self.server.png_requests()

    def test_density_matrix_for_both_revisions(self):
        for revision in REVISIONS:
            for dpr, expected_density, expected_width in DPR_MATRIX:
                with self.subTest(revision=revision, dpr=dpr):
                    data, png_requests = self._cold_load(revision, dpr)
                    self.assertNotIn("error", data, data)
                    wanted = f"/assets/{revision}/proof@{expected_density}.png"
                    self.assertTrue(
                        data["currentSrc"].endswith(wanted),
                        f"currentSrc={data['currentSrc']} wanted suffix {wanted}",
                    )
                    self.assertEqual(data["dpr"], dpr)
                    self.assertEqual(data["naturalWidth"], expected_width)
                    self.assertEqual(data["naturalHeight"], expected_width)
                    self.assertTrue(data["complete"])

    def test_exactly_one_png_body_per_cold_load(self):
        for revision in REVISIONS:
            for dpr, _, _ in DPR_MATRIX:
                with self.subTest(revision=revision, dpr=dpr):
                    _, png_requests = self._cold_load(revision, dpr)
                    self.assertEqual(
                        len(png_requests), 1,
                        f"cold load fetched {png_requests}",
                    )

    def test_unselected_density_is_never_requested(self):
        for revision in REVISIONS:
            _, png_requests = self._cold_load(revision, 1.0)
            self.assertEqual(png_requests, [f"/assets/{revision}/proof@1x.png"])
            self.assertNotIn(f"/assets/{revision}/proof@2x.png", png_requests)

            _, png_requests = self._cold_load(revision, 2.0)
            self.assertEqual(png_requests, [f"/assets/{revision}/proof@2x.png"])
            self.assertNotIn(f"/assets/{revision}/proof@1x.png", png_requests)

    def test_revisions_do_not_cross_contaminate(self):
        for revision, other in (("rev-a", "rev-b"), ("rev-b", "rev-a")):
            data, png_requests = self._cold_load(revision, 2.0)
            self.assertIn(f"/assets/{revision}/", data["currentSrc"])
            self.assertTrue(all(other not in req for req in png_requests))
            body, _ = http_get(self.server, urlparse(data["currentSrc"]).path)
            self.assertNotIn(REVISIONS[revision]["batch"].encode(), body)

    def test_served_selection_matches_file_hash(self):
        for revision in REVISIONS:
            data, _ = self._cold_load(revision, 2.0)
            rel = urlparse(data["currentSrc"]).path.lstrip("/")
            body, _ = http_get(self.server, "/" + rel)
            disk = os.path.join(SITE_DIR, rel)
            self.assertEqual(
                hashlib.sha256(body).hexdigest(), file_sha256(disk)
            )


def build_pipeline() -> None:
    build_all()
    publish.publish_all()
    write_pages()


def main() -> int:
    build_pipeline()
    loader = unittest.TestLoader()
    suite = unittest.TestSuite(
        loader.loadTestsFromTestCase(cls)
        for cls in (
            FixtureStructureTests,
            SanitizationTests,
            HttpServingTests,
            BrowserColdLoadTests,
        )
    )
    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)
    browser_mod.cleanup_probes()
    print()
    print("=" * 68)
    print(f"tests run     : {result.testsRun}")
    print(f"failures      : {len(result.failures)}")
    print(f"errors        : {len(result.errors)}")
    print(f"skipped       : {len(result.skipped)}")
    print(f"chrome binary : {CHROME or 'not found'}")
    print("=" * 68)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
