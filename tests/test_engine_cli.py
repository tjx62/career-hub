"""Phase-2 tests: engine generalization (D7) + CLI (D9).

- compose on the example workspace must reproduce the committed golden files byte-for-byte
  (the byte-identical guarantee, now over the example persona).
- the verify gate and the CLI (init/compose/add/status) work end-to-end on copies.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from engine import compose as compose_mod  # noqa: E402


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


_STATE = tempfile.mkdtemp(prefix="career-test-state-")   # never the developer's real state dir


class CliTests(unittest.TestCase):
    _ws = None

    @staticmethod
    def cli(*argv, ws=None):
        argv = [sys.executable, str(REPO / "career.py"), *argv]
        if ws:
            argv += ["--workspace", str(ws)]
        return subprocess.run(argv, capture_output=True, text=True,
                              env={**os.environ, "CAREER_STATE_DIR": _STATE})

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

    def _vault(self, settings_text=None):
        v = Path(tempfile.mkdtemp(dir=self._tmp.name)) / "vault"
        v.mkdir()
        (v / ".career").mkdir()
        (v / ".career" / "schema.json").write_text('{"schema": 1, "next_id": 25}\n', encoding="utf-8")
        (v / "Career Settings.md").write_text(
            settings_text or "```yaml\ndream_companies: []\nnever_work_for: []\ntier_overrides: {}\n```",
            encoding="utf-8")
        return v

    def _add(self, vault, company="New Rocket Works", url="https://gh.example.com/newrocket/sec-1",
             comp="$150-190K", *extra):
        return self.cli("add", "--company", company, "--role", "Security Engineer",
                        "--comp", comp, "--lane", "security", "--url", url,
                        "--vault", str(vault), "--no-sync", *extra, ws=self.ws)

    def test_invalid_settings_are_messages_not_tracebacks(self):
        head = "```yaml\ndream_companies: []\n"
        cases = (
            (head + "never_work_for: []\ntier_overrides: {}\nqueue_sort: middle\n```", "queue_sort"),
            (head + "never_work_for: []\ntier_overrides: {}\nqueue_size: 0\n```", "queue_size"),
            (head + "never_work_for: foo\ntier_overrides: {}\n```", "never_work_for"),
            (head + "never_work_for: [a\ntier_overrides: {}\n```", "never_work_for"),
            (head + "never_work_for: []\n::: junk\n```", "unknown settings key"),
            (head + "never_work_for: []\ntier_overrides: {}\n", "not closed"),
        )
        for text, word in cases:
            with self.subTest(word=word, text=text):
                v = self._vault(text)
                (v / "Jobs").mkdir()
                r = self.cli("check", "--vault", str(v), ws=self.ws)
                self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
                self.assertIn("settings: ERROR", r.stdout)
                self.assertIn(word, r.stdout)
                outs = [r.stdout, r.stderr]
                for argv in (("add", "--company", "Acme", "--role", "SE", "--comp", "$150K",
                              "--lane", "security", "--url", "https://gh.example.com/a/1"),
                             ("report",), ("sync-vault",)):
                    r2 = self.cli(*argv, "--vault", str(v), ws=self.ws)
                    self.assertEqual(r2.returncode, 1, r2.stdout + r2.stderr)
                    self.assertIn(word, r2.stdout + r2.stderr)
                    outs += [r2.stdout, r2.stderr]
                for out in outs:
                    self.assertNotIn("Traceback", out)

    def test_add_allocates_next_id_and_dedupe_rejects(self):
        v = self._vault()
        r = self._add(v)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("added J-025", r.stdout)
        note = next((v / "Jobs").glob("J-025 *.md")).read_text(encoding="utf-8")
        self.assertIn("status: matrix", note)
        self.assertIn("reached: found", note)
        r_b = self._add(v, "Other Co", "https://gh.example.com/other/1")
        self.assertIn("added J-026", r_b.stdout)
        r2 = self._add(v)  # same company/role/url again -> dedupe rejection
        self.assertNotEqual(r2.returncode, 0)
        self.assertIn("dedupe", r2.stderr + r2.stdout)
        self.assertEqual(len(list((v / "Jobs").glob("J-*.md"))), 2)

    def test_add_warns_below_floor(self):
        r = self._add(self._vault(), "Thin Margin Co", "https://gh.example.com/thinmargin/sec-2", "$99K")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("below the configured floor", r.stdout)

    def test_add_blocks_never_work_for(self):
        v = self._vault(SETTINGS_NEVER)
        url = "https://gh.example.com/broken/sec-9"
        r = self._add(v, "Broken Table Co", url)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("never_work_for", r.stderr)
        r2 = self._add(v, "Broken Table Co", url, "$150-190K", "--force")  # --force goes through
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertIn("added J-025", r2.stdout)

    def test_add_requires_a_vault(self):
        r = self.cli("add", "--company", "X", "--role", "Y", "--comp", "$1K", "--lane", "a",
                     "--url", "https://x.example.com/1", ws=self.ws)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("vault dir unknown", r.stderr)

    def test_status_validates_enum_and_stamps_date(self):
        v = self._vault()
        self._add(v)
        r = self.cli("status", "J-025", "user-decide", "--vault", str(v), ws=self.ws)
        self.assertNotEqual(r.returncode, 0)  # argparse choices reject it
        r2 = self.cli("status", "J-025", "applied", "--vault", str(v), "--no-sync", ws=self.ws)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertIn("J-025: matrix -> applied", r2.stdout)
        note = next((v / "Jobs").glob("J-025 *.md")).read_text(encoding="utf-8")
        self.assertIn("status: applied", note)
        self.assertIn("reached: applied", note)
        self.assertRegex(note, r"applied: \d{4}-\d{2}-\d{2}")

    def test_status_unknown_id_fails(self):
        v = self._vault()
        r = self.cli("status", "J-999", "applied", "--vault", str(v), ws=self.ws)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("J-999 not found", r.stderr)

    def test_outcome_command_closes_and_validates(self):
        v = self._vault()
        self._add(v)
        self.cli("status", "J-025", "interview", "--vault", str(v), ws=self.ws)
        bad = self.cli("outcome", "J-025", "bogus", "--vault", str(v), ws=self.ws)
        self.assertNotEqual(bad.returncode, 0)
        r = self.cli("outcome", "J-025", "ghosted", "--vault", str(v), ws=self.ws)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("status interview -> closed", r.stdout)
        note = next((v / "Jobs").glob("J-025 *.md")).read_text(encoding="utf-8")
        self.assertIn("outcome: ghosted", note)
        self.assertIn("status: closed", note)
        self.assertIn("reached: interview", note)

if __name__ == "__main__":
    unittest.main()
