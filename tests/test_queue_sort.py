"""CH-28: queue_sort / queue_size in Career Settings and comp_min_k."""
import re
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from engine import schema, vault_sync as vs  # noqa: E402
from engine.paths import Home  # noqa: E402
from engine.settings import SettingsError, parse_settings_text  # noqa: E402

BLOCK = "```yaml\ndream_companies: []\nnever_work_for: []\ntier_overrides: {}\n%s```"


def settings(extra=""):
    return parse_settings_text(BLOCK % extra)


class CompMin(unittest.TestCase):
    def test_table(self):
        cases = [
            ("$120K-$210K", 120, 210),
            ("$120-210K", 120, 210),
            ("$100-500K", 100, 500),
            ("$263,600-$395,400", 263.6, 395.4),
            ("$170-195K + equity", 170, 195),
            ("$150K base", 150, 150),
            ("$200K", 200, 200),
            ("$100K - $130,000", 100, 130),
            ("$5K bonus + $140K-$180K base", 140, 180),
            ("CAD $120K-$160K", 120, 160),
            ("TBD", None, None),
            ("", None, None),
            ("$5K signing bonus", None, None),
        ]
        for text, lo, hi in cases:
            with self.subTest(text):
                self.assertEqual(schema.comp_min_k(text), lo)
                self.assertEqual(schema.comp_max_k(text), hi)


class SettingsParse(unittest.TestCase):
    def test_defaults(self):
        s = settings()
        self.assertEqual((s.queue_sort, s.queue_size), ("max", 15))
        self.assertTrue(s.is_default)

    def test_values_and_comments(self):
        s = settings("queue_sort: mid      # middle\nqueue_size: 7   # few\n")
        self.assertEqual((s.queue_sort, s.queue_size), ("mid", 7))
        self.assertFalse(s.is_default)
        self.assertEqual(settings('queue_sort: "min"\n').queue_sort, "min")

    def test_invalid_values_are_errors(self):
        for bad in ("queue_sort: avg\n", "queue_sort:\n", "queue_size: 0\n", "queue_size: 101\n",
                    "queue_size: ten\n", "queue_size: 1.5\n", "queue_size: -3\n", "queue_size:\n",
                    "queue_sort: max\nqueue_sort: min\n"):
            with self.subTest(bad), self.assertRaises(SettingsError):
                settings(bad)


def job(n, comp, company=None):
    return vs.Job(id=f"J-{n:03d}", company=company or f"Co{n}", role="r", status="matrix",
                  comp=comp, comp_max_k=schema.comp_max_k(comp), stem=f"J-{n:03d}",
                  url=f"https://boards.greenhouse.io/c{n}/1")


class QueueOrder(unittest.TestCase):
    def render(self, s, rows):
        with tempfile.TemporaryDirectory() as d:
            ctx = vs.SyncContext(home=Home(Path(d), "vault", Path(d) / "st"), vault=Path(d), settings=s,
                                 jobs_hash="0" * 64, rows=rows)
            return vs.render_dashboard(ctx, set())

    def order(self, out):
        sec = out.split("## Application queue")[1]
        return re.findall(r"\| \[\[J-(\d+)", sec) or re.findall(r"\| J-(\d+) ", sec)

    ROWS = [job(1, "$100-500K"),      # wide: max 500, mid 300, min 100
            job(2, "$280-320K"),      # narrow: max 320, mid 300, min 280 (J-001 ties mid; id breaks it)
            job(3, "$290-330K"),      # max 330, mid 310, min 290
            job(4, "TBD")]

    def test_max_mid_min(self):
        self.assertEqual(self.order(self.render(settings(), self.ROWS)), ["001", "003", "002", "004"])
        self.assertEqual(self.order(self.render(settings("queue_sort: mid\n"), self.ROWS)),
                         ["003", "001", "002", "004"])
        self.assertEqual(self.order(self.render(settings("queue_sort: min\n"), self.ROWS)),
                         ["003", "002", "001", "004"])

    def test_heading_names_the_rule(self):
        self.assertIn("settings tier → posted comp max", self.render(settings(), self.ROWS))
        self.assertIn("settings tier → posted comp midpoint", self.render(settings("queue_sort: mid\n"), self.ROWS))
        self.assertIn("settings tier → posted comp min ", self.render(settings("queue_sort: min\n"), self.ROWS))

    def test_stored_max_without_parseable_min_falls_back(self):
        odd = vs.Job(id="J-009", company="Odd", role="r", status="matrix", comp="see posting",
                     comp_max_k=250.0, stem="J-009", url="https://boards.greenhouse.io/o/1")
        for how in ("max", "mid", "min"):
            self.assertEqual(odd.queue_pay_k(how), 250.0)

    def test_tier_still_beats_pay(self):
        s = settings("queue_sort: min\n").__class__(dream_companies=("Co4",), queue_sort="min")
        self.assertEqual(self.order(self.render(s, self.ROWS))[0], "004")

    def test_queue_size(self):
        rows = [job(i, "$200K") for i in range(1, 21)]
        self.assertEqual(len(self.order(self.render(settings(), rows))), 15)
        self.assertEqual(len(self.order(self.render(settings("queue_size: 3\n"), rows))), 3)
        self.assertEqual(len(self.order(self.render(settings("queue_size: 20\n"), rows))), 20)


if __name__ == "__main__":
    unittest.main()
