"""Intake provenance: `add --source`, `add --seen-at` (sightings + fold on a duplicate) and the
per-source report. See docs/intake/README.md."""
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from engine import jobnote, report, tracker_ops as ops, vault_sync  # noqa: E402
from engine.settings import Settings  # noqa: E402

URL = "https://boards.example.com/exampleco/1"
ALERT = "https://jobs.example.org/view/123"


class AddSourceTests(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.vault = Path(t.name) / "vault"
        self.vault.mkdir()
        self.locks = Path(t.name) / "locks"

    def add(self, url=URL, **kw):
        return ops.add_job(self.vault, self.locks, "Example Co", "Engineer", "$150-200K", "platform",
                           url, on_date="2026-01-05", settings=Settings(), **kw)[0]

    def fields(self, jid):
        return jobnote.build_index(self.vault / "Jobs").by_id(jid).fields

    def test_source_defaults_to_manual(self):
        self.assertEqual(self.fields(self.add())["source"], "manual")

    def test_source_is_recorded(self):
        for n, src in enumerate(("ingest", "referral")):
            self.assertEqual(self.fields(self.add(url=f"{URL}{n}", source=src))["source"], src)

    def test_unknown_source_refused_before_any_write(self):
        with self.assertRaises(ops.OpsError):
            self.add(source="linkedin")
        self.assertFalse((self.vault / "Jobs").exists() and any((self.vault / "Jobs").iterdir()))

    def test_seen_at_lands_in_sightings(self):
        f = self.fields(self.add(seen_at=ALERT + "/"))
        self.assertEqual(f["sightings"], [ALERT])

    def test_seen_at_equal_to_url_is_not_a_sighting(self):
        self.assertNotIn("sightings", self.fields(self.add(seen_at=URL)))

    def test_seen_at_must_be_http(self):
        with self.assertRaises(ops.OpsError):
            self.add(seen_at="javascript:alert(1)")

    def test_duplicate_without_seen_at_still_refused(self):
        self.add()
        with self.assertRaises(ops.OpsError) as cm:
            self.add()
        self.assertNotIsInstance(cm.exception, ops.Folded)
        self.assertIn("dedupe", str(cm.exception))

    def test_duplicate_with_seen_at_folds_once(self):
        jid = self.add(seen_at=ALERT)
        other = "https://alerts.example.net/job/9"
        with self.assertRaises(ops.Folded) as cm:
            self.add(seen_at=other)
        self.assertEqual((cm.exception.jid, cm.exception.added), (jid, True))
        self.assertEqual(self.fields(jid)["sightings"], [ALERT, other])
        with self.assertRaises(ops.Folded) as cm:       # the same alert again: idempotent
            self.add(seen_at=other)
        self.assertFalse(cm.exception.added)
        self.assertEqual(self.fields(jid)["sightings"], [ALERT, other])
        self.assertEqual(len(list((self.vault / "Jobs").glob("J-*.md"))), 1)

    def test_seen_at_is_redacted(self):
        f = self.fields(self.add(seen_at="https://jobs.example.org/view/1?ref=someone@example.com"))
        self.assertNotIn("someone@example.com", f["sightings"][0])


class BySourceTests(unittest.TestCase):
    def job(self, n, source, status="matrix", reached="found"):
        return vault_sync.job_from_fields({"id": f"J-{n:03d}", "company": "C", "role": "R", "status": status,
                                           "reached": reached, "found": "2026-01-01", "source": source})

    def test_groups_in_enum_order_with_unset_last(self):
        rows = [self.job(1, "referral", "interview", "interview"), self.job(2, ""), self.job(3, "ingest"),
                self.job(4, "ingest", "applied", "applied"), self.job(5, "bogus")]
        got = [(s, k.found, k.applied, k.interviewed) for s, k in report.by_source(rows)]
        self.assertEqual(got, [("ingest", 2, 1, 0), ("referral", 1, 1, 1), ("unset", 2, 0, 0)])

    def test_card_shows_sources_only_when_there_is_more_than_one(self):
        today = date(2026, 1, 10)
        one = report.render_card([self.job(1, "manual"), self.job(2, "manual")], today)
        self.assertNotIn("By source", one)
        two = report.render_card([self.job(1, "manual"), self.job(2, "ingest")], today)
        self.assertIn("By source · all time", two)
        self.assertIn("| ingest | 1 | 0 |", two)


class CliTests(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.state = Path(t.name) / "state"
        self.vault = Path(t.name) / "vault"
        (self.vault / ".career").mkdir(parents=True)
        (self.vault / ".career" / "schema.json").write_text('{"schema": 1, "next_id": 1}\n', encoding="utf-8")
        (self.vault / "Career Settings.md").write_text(
            "```yaml\ndream_companies: []\nnever_work_for: []\ntier_overrides: {}\n```", encoding="utf-8")

    def cli(self, *argv):
        return subprocess.run([sys.executable, str(REPO / "career.py"), *argv, "--home", str(self.vault)],
                              capture_output=True, text=True, env={**os.environ, "CAREER_STATE_DIR": str(self.state)})

    def add(self, *extra):
        return self.cli("add", "--company", "Example Co", "--role", "Engineer", "--comp", "$150-200K",
                        "--lane", "platform", "--url", URL, *extra)

    def test_add_fold_exit_codes(self):
        r = self.add("--source", "ingest", "--seen-at", ALERT)
        self.assertEqual(r.returncode, 0, r.stderr)
        note = next((self.vault / "Jobs").glob("J-*.md")).read_text(encoding="utf-8")
        self.assertIn("source: ingest", note)
        self.assertIn(ALERT, note)
        r = self.add("--source", "ingest", "--seen-at", "https://alerts.example.net/job/9")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("folded into J-001: recorded sighting", r.stdout)
        r = self.add("--source", "ingest", "--seen-at", "https://alerts.example.net/job/9")
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "folded into J-001: sighting already recorded"))
        r = self.add()
        self.assertEqual(r.returncode, 1)
        self.assertIn("dedupe: J-001 already covers", r.stderr)

    def test_bad_source_is_a_usage_error(self):
        r = self.add("--source", "linkedin")
        self.assertEqual(r.returncode, 2)
        self.assertFalse((self.vault / "Jobs").exists())

    def test_report_prints_by_source(self):
        self.add("--source", "referral")
        r = self.cli("report")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("All time by source:", r.stdout)
        self.assertIn("  referral (1 found, 0 applied)", r.stdout)


if __name__ == "__main__":
    unittest.main()
