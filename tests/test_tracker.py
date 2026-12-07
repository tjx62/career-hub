"""Tests for engine.tracker: valid showcase fixture + injected-broken variants (plan 1.2)."""
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from engine.tracker import normalize, parse_tracker, STATUS_ENUM  # noqa: E402

FIXTURE = REPO / "examples" / "workspace" / "jobs" / "tracker.md"


def parse_variant(mutation: str):
    """Write a mutated copy of the fixture to a temp file and parse it."""
    text = FIXTURE.read_text(encoding="utf-8")
    if mutation == "stranded_row":
        lines = text.splitlines()
        idx = next(i for i, l in enumerate(lines) if l.lstrip().startswith("| J-007 "))
        lines.insert(idx, "")
        text = "\n".join(lines) + "\n"
    elif mutation == "bad_status":
        text = text.replace("| security | matrix | verify comp floor",
                            "| security | pending | verify comp floor")
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "tracker.md"
        p.write_text(text, encoding="utf-8", newline="\n")
        return parse_tracker(p)


class TrackerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rep = parse_tracker(FIXTURE)
        cls.by_id = {r.id: r for r in cls.rep.rows}

    def test_row_count(self):
        self.assertEqual(len(self.rep.rows), 9)

    def test_no_duplicate_ids_in_fixture_rows(self):
        ids = [r.id for r in self.rep.rows]
        self.assertEqual(len(ids), len(set(ids)))

    def test_clean_fixture_has_no_errors(self):
        self.assertEqual(self.rep.errors, [], f"showcase fixture must be clean: {self.rep.errors}")

    def test_fixture_warns_dedupe_cases(self):
        codes = {f[1] for f in self.rep.findings}
        self.assertIn("W-DUPURL", codes)
        self.assertIn("W-SAMEROLE", codes)
        self.assertIn("W-LINKEDIN", codes)

    def test_excluded_row_parsed(self):
        self.assertEqual(self.by_id["J-004"].status, "excluded")

    def test_escalation_statuses_supported(self):
        self.assertEqual(self.by_id["J-003"].status, "applied")
        self.assertEqual(self.by_id["J-002"].status, "tailored")

    def test_status_matches_enum(self):
        for r in self.rep.rows:
            self.assertIn(r.status, STATUS_ENUM)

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

    # ---- injected broken variants (temp files) --------------------------------
    def test_contiguity_error_for_stranded_row(self):
        rep = parse_variant("stranded_row")
        codes = [f[1] for f in rep.findings]
        self.assertIn("E-CONTIGUITY", codes)
        self.assertIn("J-007", {r.id for r in rep.rows})

    def test_unknown_status_error(self):
        rep = parse_variant("bad_status")
        detail = [d for s, c, d in rep.findings if c == "E-STATUS"]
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
