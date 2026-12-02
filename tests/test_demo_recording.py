"""Preserved two-microphone subtraction recording and end-to-end fixture."""

import unittest
import wave
from pathlib import Path

from mixing_authorization import is_in_row_space
from mixing_authorization.audio import (
    DEMO_ALLOWED,
    DEMO_MATRIX,
    DEMO_MIXED_WAV_PATH,
    DEMO_WAV_PATH,
    create_demo_fixtures,
    read_mono_int32_wav,
    read_stereo_int16_wav,
    verify_demo_fixture,
)

ROOT = Path(__file__).resolve().parents[1]
FIXTURE_DIR = ROOT / "fixtures"


class PreservedSubtractionRecordingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        # Ensure the preserved artifact exists even in a fresh test checkout.
        create_demo_fixtures()

    def test_fixture_files_are_preserved_in_workspace(self):
        self.assertTrue(DEMO_WAV_PATH.is_file(), DEMO_WAV_PATH)
        self.assertTrue(DEMO_MIXED_WAV_PATH.is_file(), DEMO_MIXED_WAV_PATH)
        self.assertTrue((FIXTURE_DIR / "demo_authorization_report.json").is_file())

        with wave.open(str(DEMO_WAV_PATH), "rb") as wav:
            self.assertEqual(wav.getnchannels(), 2)
            self.assertEqual(wav.getsampwidth(), 2)
            self.assertEqual(wav.getframerate(), 22050)
            self.assertGreater(wav.getnframes(), 20000)

    def test_two_mics_alone_are_unlicensed_but_subtraction_is_authorized(self):
        left, right, sample_rate = read_stereo_int16_wav(DEMO_WAV_PATH)
        self.assertEqual(sample_rate, 22050)
        self.assertEqual(len(left), len(right))
        self.assertGreater(len(left), 0)

        # Exact PCM-row relation: published voice = 1*mic_left - 1*mic_right.
        subtraction = tuple(l - r for l, r in zip(left, right))
        self.assertTrue(any(sample != 0 for sample in subtraction))

        mixed_pcm, mixed_rate = read_mono_int32_wav(DEMO_MIXED_WAV_PATH)
        self.assertEqual(mixed_rate, sample_rate)
        self.assertEqual(mixed_pcm, subtraction)

        verification = verify_demo_fixture()
        self.assertEqual(verification["mix_coefficients"], (1, -1))
        self.assertFalse(verification["mic_one_permitted"])
        self.assertFalse(verification["mic_two_permitted"])
        self.assertTrue(verification["permitted_publishable"])

    def test_demo_matrix_matches_narrative_linear_story(self):
        # e0 and e1 are the two individual microphone rows.
        self.assertEqual(DEMO_MATRIX, ((1, 0), (0, 1)))
        # The only licensed speaker combination is e0 - e1.
        self.assertEqual(DEMO_ALLOWED, ((1, -1),))

        # Neither individual microphone coefficient vector is a multiple of
        # (1, -1), while their difference is exactly the licensed row.
        from mixing_authorization import is_in_row_space

        self.assertFalse(is_in_row_space((1, 0), DEMO_ALLOWED))
        self.assertFalse(is_in_row_space((0, 1), DEMO_ALLOWED))
        self.assertTrue(is_in_row_space((1, -1), DEMO_ALLOWED))


if __name__ == "__main__":
    unittest.main()
