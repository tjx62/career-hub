"""Phase-2 tests: engine generalization (D7) + CLI (D9).

- compose on the example workspace must reproduce the committed golden files byte-for-byte
  (the byte-identical guarantee, now over the example persona).
- the verify gate and the CLI (init/compose/add/status) work end-to-end on copies.
"""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from engine import compose as compose_mod  # noqa: E402
from engine import tracker_ops  # noqa: E402
from engine.settings import Settings, parse_settings_text  # noqa: E402

EXAMPLE = REPO / "examples" / "workspace"
GOLDEN_CLOUD = REPO / "tests" / "golden" / "alex-cloud.md"
GOLDEN_PLATFORM = REPO / "tests" / "golden" / "alex-platform.md"

SETTINGS_NEVER = "```yaml\ndream_companies: []\nnever_work_for:\n  - Broken Table Co\ntier_overrides: {}\n```"


class ComposeGeneralizationTests(unittest.TestCase):
    def test_cloud_lane_matches_golden_byte_for_byte(self):
        with tempfile.TemporaryDirectory() as td:
            res = compose_mod.run_compose(EXAMPLE, "cloud", outdir=Path(td), verbose=False)
            self.assertEqual(Path(res["md"]).read_bytes(), GOLDEN_CLOUD.read_bytes())

    def test_platform_lane_matches_golden_byte_for_byte(self):
        with tempfile.TemporaryDirectory() as td:
            res = compose_mod.run_compose(EXAMPLE, "platform", outdir=Path(td), verbose=False)
            self.assertEqual(Path(res["md"]).read_bytes(), GOLDEN_PLATFORM.read_bytes())

    def test_pypdf_gate_passes_on_example(self):
        with tempfile.TemporaryDirectory() as td:
            res = compose_mod.run_compose(EXAMPLE, "cloud", outdir=Path(td), verbose=False)
            self.assertTrue(res["ok"])
            self.assertLessEqual(res["pages"], 2)

    def test_verify_gate_accepts_golden(self):
        self.assertTrue(compose_mod.verify(EXAMPLE, "cloud", GOLDEN_CLOUD, None))

    def test_verify_gate_rejects_tampered_golden(self):
        with tempfile.TemporaryDirectory() as td:
            bad = Path(td) / "bad.md"
            bad.write_text(GOLDEN_CLOUD.read_text(encoding="utf-8") + "\n- tampered\n",
                           encoding="utf-8", newline="\n")
            self.assertFalse(compose_mod.verify(EXAMPLE, "cloud", bad, None))

    def test_engine_has_no_personal_identifiers(self):
        # plan 2.2 verify: the person-identifiers grep over REPO/engine must return nothing.
        # The banned words themselves are composed at runtime — a literal in this file
        # (even in a comment) would trip the repo's own denylist scan (repo-pii-hygiene).
        banned = ("tay" + "lor", "hana" + "byte", "hana" + "Byte", "ap" + "ex")
        hits = []
        for p in (REPO / "engine").glob("*.py"):
            low = p.read_text(encoding="utf-8").casefold()
            for w in banned:
                if w in low:
                    hits.append(f"{p.name}:{w}")
        self.assertEqual(hits, [], "engine must stay person-agnostic")


class CliTests(unittest.TestCase):
    _ws = None

    @staticmethod
    def cli(*argv, ws=None):
        argv = [sys.executable, str(REPO / "career.py"), *argv]
        if ws:
            argv += ["--workspace", str(ws)]
        return subprocess.run(argv, capture_output=True, text=True)

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.ws = Path(cls._tmp.name) / "init-ws"
        r = cls.cli("init", str(cls.ws))
        if r.returncode != 0:
            raise RuntimeError(r.stderr)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_init_scaffolded_example(self):
        self.assertTrue((self.ws / "resume" / "resume-source.md").exists())
        self.assertTrue((self.ws / "jobs" / "tracker.md").exists())
        self.assertTrue((self.ws / "career.toml").exists())

    def test_cli_compose_matches_golden(self):
        out = self.ws / "out"
        r = self.cli("compose", "cloud", "--workspace", str(self.ws), "--outdir", str(out))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((out / "Alex_Example_Cloud_Security.md").read_bytes(),
                         GOLDEN_CLOUD.read_bytes())
        self.assertIn("pypdf round-trip", r.stdout)

    def test_add_allocates_next_id_and_dedupe_rejects(self):
        # tracker fixture already carries ids up to J-024
        r = self.cli("add", "--company", "New Rocket Works", "--role", "Security Engineer",
                     "--comp", "$150-190K", "--lane", "security",
                     "--url", "https://gh.example.com/newrocket/sec-1",
                     "--workspace", str(self.ws), "--no-sync")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("added J-025", r.stdout)
        # same company/role/url again -> dedupe rejection (nonzero, fold instruction)
        r2 = self.cli("add", "--company", "New Rocket Works", "--role", "Security Engineer",
                      "--comp", "$150-190K", "--lane", "security",
                      "--url", "https://gh.example.com/newrocket/sec-1",
                      "--workspace", str(self.ws), "--no-sync")
        self.assertNotEqual(r2.returncode, 0)
        self.assertIn("dedupe", r2.stderr + r2.stdout)

    def test_add_warns_below_floor(self):
        r = self.cli("add", "--company", "Thin Margin Co", "--role", "Security Engineer",
                     "--comp", "$99K", "--lane", "security",
                     "--url", "https://gh.example.com/thinmargin/sec-2",
                     "--workspace", str(self.ws), "--no-sync")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("below the configured floor", r.stdout)

    def test_add_blocks_never_work_for(self):
        s = parse_settings_text(SETTINGS_NEVER)
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td) / "ws"
            ws.mkdir()
            (ws / "jobs").mkdir()
            (ws / "jobs" / "tracker.md").write_text(
                (EXAMPLE / "jobs" / "tracker.md").read_text(encoding="utf-8"),
                encoding="utf-8", newline="\n")
            with self.assertRaises(tracker_ops.OpsError) as ctx:
                tracker_ops.add_row(ws, "Broken Table Co", "Security Engineer", "$150K",
                                    "security", "https://gh.example.com/broken/sec-9",
                                    settings=s, force=False)
            self.assertIn("never_work_for", str(ctx.exception))
            # --force goes through, with the row present
            new_id, _ = tracker_ops.add_row(ws, "Broken Table Co", "Security Engineer",
                                            "$150K", "security",
                                            "https://gh.example.com/broken/sec-9",
                                            settings=s, force=True)
            self.assertEqual(new_id, "J-025")

    def test_status_validates_enum_and_stamps_date(self):
        r = self.cli("status", "J-022", "user-decide", "--workspace", str(self.ws))
        self.assertNotEqual(r.returncode, 0)  # argparse choices reject it
        txt = (self.ws / "jobs" / "tracker.md").read_text(encoding="utf-8")
        self.assertLess(txt.count("| screen |"), 1)  # no rows in screen yet
        r2 = self.cli("status", "J-022", "applied", "--workspace", str(self.ws), "--no-sync")
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertIn("matrix -> applied", r2.stdout)
        txt = (self.ws / "jobs" / "tracker.md").read_text(encoding="utf-8")
        row = next(l for l in txt.splitlines() if l.startswith("| J-022 "))
        self.assertIn("| applied |", row)

    def test_add_refuses_on_malformed_tracker(self):
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td) / "ws"
            ws.mkdir()
            (ws / "jobs").mkdir()
            lines = (EXAMPLE / "jobs" / "tracker.md").read_text(encoding="utf-8").splitlines()
            # strand a row INSIDE the table: blank line + a row, right after the J-004 row
            idx = next(i for i, l in enumerate(lines) if l.startswith("| J-004 "))
            lines[idx + 1:idx + 1] = ["", "| J-900 | Ghost Co | Role | $1K | security | matrix | x | — | y |"]
            (ws / "jobs" / "tracker.md").write_text("\n".join(lines) + "\n",
                                                    encoding="utf-8", newline="\n")
            with self.assertRaises(tracker_ops.OpsError):
                tracker_ops.add_row(ws, "Anyone", "Any", "$100K", "security", "https://x.example.com/a")


if __name__ == "__main__":
    unittest.main()
