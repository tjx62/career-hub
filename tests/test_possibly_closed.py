"""CH-33: dashboard 'Possibly closed' section and queue filter for live: gone."""
import re
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from engine import schema, vault_sync as vs  # noqa: E402
from engine.paths import Home  # noqa: E402
from engine.settings import parse_settings_text  # noqa: E402

BLOCK = "```yaml\ndream_companies: []\nnever_work_for: []\ntier_overrides: {}\n%s```"


def job(n, live="", checked="", status="matrix", queue_size=None):
    return vs.Job(id=f"J-{n:03d}", company=f"Co{n}", role=f"Role {n}", status=status,
                  comp="$200K", comp_max_k=200.0, stem=f"J-{n:03d}", live=live, live_checked=checked,
                  url=f"https://boards.greenhouse.io/c{n}/1")


def render(rows, extra=""):
    with tempfile.TemporaryDirectory() as d:
        ctx = vs.SyncContext(home=Home(Path(d), "vault", Path(d) / "st"), vault=Path(d),
                             settings=parse_settings_text(BLOCK % extra), jobs_hash="0" * 64, rows=rows)
        return vs.render_dashboard(ctx, set())


def queue_ids(out):
    sec = out.split("## Application queue")[1].split("\n## ")[0]
    return re.findall(r"\| \[\[J-(\d+)", sec)


class PossiblyClosed(unittest.TestCase):
    def test_schema_knows_the_fields(self):
        self.assertEqual(schema.LIVE_ENUM, ["open", "gone", "unknown"])
        self.assertIn("live", schema.FIELD_ORDER)
        self.assertIn("live_checked", schema.DATE_FIELDS)

    def test_gone_job_listed_with_close_command(self):
        out = render([job(1, "gone", "2026-12-18"), job(2, "open")])
        sec = out.split("## Possibly closed")[1].split("\n## ")[0]
        self.assertIn("J-001", sec)
        self.assertIn("2026-12-18", sec)
        self.assertIn("`python career.py outcome J-001 not-selected`", sec)
        self.assertNotIn("J-002", sec)

    def test_gone_job_not_in_queue(self):
        out = render([job(1, "gone", "2026-12-18"), job(2, "open")])
        self.assertEqual(queue_ids(out), ["002"])

    def test_gone_frees_a_queue_slot(self):
        rows = [job(1, "gone", "2026-12-18"), job(2), job(3)]
        self.assertEqual(queue_ids(render(rows, "queue_size: 2\n")), ["002", "003"])

    def test_unknown_open_and_absent_stay_in_queue_and_no_section(self):
        out = render([job(1, "unknown", "2026-12-18"), job(2, "open"), job(3)])
        self.assertEqual(queue_ids(out), ["001", "002", "003"])
        self.assertNotIn("Possibly closed", out)

    def test_closed_or_excluded_gone_job_not_listed(self):
        out = render([job(1, "gone", "2026-12-18", status="closed"),
                      job(2, "gone", "2026-12-18", status="excluded"), job(3)])
        self.assertNotIn("Possibly closed", out)

    def test_job_from_fields_reads_live(self):
        j = vs.job_from_fields({"id": "J-009", "company": "A", "role": "B", "status": "matrix",
                                "live": "gone", "live_checked": "2026-12-18"})
        self.assertEqual((j.live, j.live_checked), ("gone", "2026-12-18"))


if __name__ == "__main__":
    unittest.main()
