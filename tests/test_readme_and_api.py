"""Public API smoke test and README documentation guard."""

import unittest
from pathlib import Path

import replay_invites as ri

ROOT = Path(__file__).resolve().parents[1]


class PublicApiTests(unittest.TestCase):
    def test_public_names_exported(self):
        for name in [
            "ReplayEngine", "ReplayState", "load_dataset", "dataset_from_dict",
            "TimezoneRegistry", "ZoneTable", "OffsetRule", "ResolvedInstant",
            "SeriesSpec", "MailMessage", "SealPoint", "Dataset",
            "Status", "TimeDisplay", "CandidateView", "IdentityTrace",
            "SessionView", "DayView", "SealSnapshot",
            "render_day_view", "render_seal_timeline", "render_mail_explanation",
            "LocalTimeGapError", "UnknownZoneError",
        ]:
            self.assertTrue(hasattr(ri, name), f"replay_invites.{name} missing")

    def test_version(self):
        self.assertIsInstance(ri.__version__, str)

    def test_readme_documents_run_command_and_api(self):
        readme_path = ROOT / "README.md"
        self.assertTrue(readme_path.exists(), "README.md is required")
        text = readme_path.read_text(encoding="utf-8")
        self.assertIn("python3 -m unittest discover -s tests -v", text)
        self.assertIn("ReplayEngine", text)
        self.assertIn("day_view", text)
        self.assertIn("seal_timeline", text)
        self.assertIn("early", text)
        self.assertIn("late", text)


if __name__ == "__main__":
    unittest.main()
