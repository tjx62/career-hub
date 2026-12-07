"""Tests for engine.tracker against the fictional example fixture (plan 1.2)."""
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from engine.tracker import normalize, parse_tracker, STATUS_ENUM  # noqa: E402

FIXTURE = REPO / "examples" / "workspace" / "jobs" / "tracker.md"


class TrackerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rep = parse_tracker(FIXTURE)
        cls.by_id = {r.id: r for r in cls.rep.rows}

    def test_row_count(self):
        self.assertEqual(len(self.rep.rows), 8)

    def test_no_duplicate_ids_in_fixture_rows(self):
        ids = [r.id for r in self.rep.rows]
        self.assertEqual(len(ids), len(set(ids)))

    def test_contiguity_error_for_stranded_row(self):
        # J-007 sits after a blank line and must be flagged
        codes = [f[1] for f in self.rep.findings]
        self.assertIn("E-CONTIGUITY", codes)

    def test_row_after_blank_is_still_parsed(self):
        self.assertIn("J-007", self.by_id)

    def test_duplicate_url_warning(self):
        detail = [d for s, c, d in self.rep.findings if c == "W-DUPURL"]
        self.assertTrue(detail)
        self.assertIn("J-002", detail[0])
        self.assertIn("J-006", detail[0])

    def test_same_company_title_warning(self):
        detail = [d for s, c, d in self.rep.findings if c == "W-SAMEROLE"]
        self.assertTrue(any("J-002" in d and "J-005" in d for d in detail))

    def test_shared_linkedin_id_warning(self):
        detail = [d for s, c, d in self.rep.findings if c == "W-LINKEDIN"]
        self.assertTrue(any("4458902275" in d for d in detail))

    def test_unknown_status_error(self):
        detail = [d for s, c, d in self.rep.findings if c == "E-STATUS"]
        self.assertTrue(any("pending" in d for d in detail))

    def test_status_enum_shape(self):
        for s in ["matrix", "tailored", "applied", "screen", "interview",
                  "offer", "closed", "excluded", "hold"]:
            self.assertIn(s, STATUS_ENUM)
        self.assertNotIn("user-decide", STATUS_ENUM)

    def test_normalize(self):
        self.assertEqual(normalize("Example Cloud Co"), normalize("example cloud co"))
        self.assertNotEqual(normalize("Acme Rocket Works"), normalize("Example Cloud Co"))

    def test_escaped_pipe_cell(self):
        # a row whose notes contain an escaped pipe keeps both cells
        row = self.by_id.get("J-003")
        self.assertEqual(row.company, "Acme Rocket Works")
        self.assertEqual(row.status, "applied")


if __name__ == "__main__":
    unittest.main()
