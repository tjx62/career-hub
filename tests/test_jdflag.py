"""CH-29: the check-jd verdict lives on the job note (jd_flag), carries over scan-before-add,
backfills from saved evidence, never downgrades flagged, and gates compose."""
import json
import re
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from engine import jdflag, jobnote, paths  # noqa: E402

CANARY = REPO / "examples" / "postings" / "canary-flagged.html"
CLEAN_HTML = "<html><body><ul><li>Ordinary visible list item for a role.</li></ul></body></html>"


class JdFlagCliTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.addCleanup(self._t.cleanup)
        root = Path(self._t.name)
        self.vault = root / "vault"
        shutil.copytree(REPO / "examples" / "vault", self.vault)
        self.state = root / "state"
        self.state.mkdir()
        self.clean = root / "clean.html"
        self.clean.write_text(CLEAN_HTML, encoding="utf-8")
        self.env = {**os.environ, "CAREER_STATE_DIR": str(self.state)}
        self.env.pop("CAREER_VAULT", None)
        patcher = mock.patch.dict(os.environ, {"CAREER_STATE_DIR": str(self.state)})
        patcher.start()
        self.addCleanup(patcher.stop)

    def cli(self, *argv):
        return subprocess.run([sys.executable, str(REPO / "career.py"), *argv, "--home", str(self.vault)],
                              capture_output=True, text=True, env=self.env)

    def flag(self, jid):
        n = jobnote.build_index(self.vault / "Jobs").by_id(jid)
        return n.fields.get("jd_flag"), n.fields.get("updated"), n.raw

    def evidence(self):
        return paths.find_home(None, str(self.vault)).evidence_dir

    def add(self, n=1):
        r = self.cli("add", "--company", f"Fixture Co {n}", "--role", "Engineer", "--comp", "$150-200K",
                     "--lane", "cloud", "--url", f"https://boards.example.com/fx{n}/1")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout.split()[1], r

    def test_write_sets_flag_on_existing_note_and_dry_run_does_not(self):
        jid, _ = self.add()
        _, _, before = self.flag(jid)
        r = self.cli("check-jd", "--file", str(CANARY), "--jid", jid)
        self.assertEqual(r.returncode, 4)
        self.assertEqual(self.flag(jid)[2], before)             # dry-run: untouched
        r = self.cli("check-jd", "--file", str(CANARY), "--jid", jid, "--write")
        self.assertEqual(r.returncode, 4, r.stdout + r.stderr)
        self.assertEqual(self.flag(jid)[0], "flagged")
        self.assertIn(f"jd_flag: {jid} unverified -> flagged", r.stdout)

    def test_clean_scan_sets_clean_and_updated(self):
        flag, upd, _ = self.flag("J-001")
        r = self.cli("check-jd", "--file", str(self.clean), "--jid", "J-024", "--write")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.flag("J-024")[0], "clean")
        jid, _ = self.add()
        self.cli("check-jd", "--file", str(self.clean), "--jid", jid, "--write")
        flag, upd, _ = self.flag(jid)
        self.assertEqual(flag, "clean")
        self.assertRegex(upd, r"^\d{4}-\d{2}-\d{2}$")

    def test_flagged_is_never_downgraded_by_a_clean_scan(self):
        jid, _ = self.add()
        self.cli("check-jd", "--file", str(CANARY), "--jid", jid, "--write")
        r = self.cli("check-jd", "--file", str(self.clean), "--jid", jid, "--write")
        self.assertEqual(r.returncode, 0)
        self.assertEqual(self.flag(jid)[0], "flagged")
        self.assertIn("never downgraded", r.stdout)

    def test_scan_before_add_carries_over(self):
        nid = self.cli("next-id").stdout.strip()
        r = self.cli("check-jd", "--file", str(CANARY), "--jid", nid, "--write")
        self.assertEqual(r.returncode, 4)
        self.assertIn("no note yet", r.stdout)
        jid, r = self.add()
        self.assertEqual(jid, nid)
        self.assertEqual(self.flag(jid)[0], "flagged")
        self.assertIn("hand-write", r.stdout)

    def test_clean_rescan_before_add_keeps_the_flag(self):
        nid = self.cli("next-id").stdout.strip()
        self.cli("check-jd", "--file", str(CANARY), "--jid", nid, "--write")
        self.cli("check-jd", "--file", str(self.clean), "--jid", nid, "--write")
        self.assertEqual(self.flag(self.add()[0])[0], "flagged")

    def test_repeat_scan_refreshes_updated(self):
        jid, _ = self.add()
        self.cli("check-jd", "--file", str(self.clean), "--jid", jid, "--write")
        p = jobnote.build_index(self.vault / "Jobs").by_id(jid).path
        p.write_text(re.sub(r"(?m)^updated: .*$", "updated: 2020-01-01", p.read_text("utf-8")),
                     encoding="utf-8")
        self.cli("check-jd", "--file", str(self.clean), "--jid", jid, "--write")
        self.assertNotEqual(self.flag(jid)[1], "2020-01-01")

    URL = "https://boards.example.com/fx1/1"            # what add(1) uses

    def scan_before_add(self, page, *url):
        nid = self.cli("next-id").stdout.strip()
        r = self.cli("check-jd", *url, "--file", str(page), "--jid", nid, "--write")
        return nid, r

    def test_scan_before_add_clean_carries_over(self):          # the offline --file path
        nid, r = self.scan_before_add(self.clean, self.URL)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("`add` will apply it", r.stdout)
        jid, r = self.add()
        self.assertEqual(jid, nid)
        self.assertEqual(self.flag(jid)[0], "clean")
        self.assertIn("jd_flag: clean", r.stdout)

    def test_sync_vault_dry_run_reports_identical_company_blocks_unchanged(self):
        self.assertEqual(self.cli("sync-vault", "--write").returncode, 0)
        r = self.cli("sync-vault")
        lines = [l for l in r.stdout.splitlines() if "Companies/" in l]
        self.assertTrue(lines, r.stdout)
        self.assertTrue(all(l.endswith(": unchanged") for l in lines), lines)

    def test_url_match_ignores_tracking_and_apply_suffix(self):
        self.scan_before_add(self.clean, self.URL + "/apply?utm_source=x")
        self.assertEqual(self.flag(self.add()[0])[0], "clean")

    def test_fragment_routed_postings_are_different_postings(self):
        base = "https://careers.example.com/#/jobs/"
        self.assertNotEqual(jdflag.norm_url(base + "100"), jdflag.norm_url(base + "200"))
        self.assertEqual(jdflag.norm_url(self.URL + "#app"), jdflag.norm_url(self.URL))

    def test_clean_scan_of_another_posting_is_not_applied(self):
        self.scan_before_add(self.clean, "https://boards.example.com/other/9")
        jid, r = self.add()
        self.assertEqual(self.flag(jid)[0], "unverified")
        self.assertIn("different posting", r.stdout)
        b = self.cli("backfill-flags", "--write")                # backfill keeps refusing it
        self.assertIn(f"SKIP {jid}: a saved clean scan is for a different posting", b.stdout)
        self.assertEqual(self.flag(jid)[0], "unverified")

    def test_flagged_scan_of_another_posting_is_not_applied(self):
        self.scan_before_add(CANARY, "https://boards.example.com/other/9")
        jid, r = self.add()
        self.assertEqual(self.flag(jid)[0], "unverified")
        self.assertIn("a saved flagged scan is for a different posting", r.stdout)

    def test_flag_for_another_posting_does_not_stick_to_a_later_clean_one(self):
        self.scan_before_add(CANARY, "https://boards.example.com/other/9")
        self.scan_before_add(self.clean, self.URL)
        self.assertEqual(self.flag(self.add()[0])[0], "clean")

    def test_flagged_offline_scan_before_add_survives_a_clean_rescan(self):
        self.scan_before_add(CANARY, self.URL)
        self.scan_before_add(self.clean, self.URL)
        self.assertEqual(self.flag(self.add()[0])[0], "flagged")

    def test_offline_clean_scan_without_url_is_not_applied_and_says_so(self):
        nid, r = self.scan_before_add(self.clean)
        self.assertIn("will NOT apply", r.stderr)
        jid, r = self.add()
        self.assertEqual(self.flag(jid)[0], "unverified")
        self.assertIn("no posting URL", r.stdout)
        self.cli("check-jd", "--file", str(self.clean), "--jid", jid, "--write")   # note exists now
        self.assertEqual(self.flag(jid)[0], "clean")

    def test_failed_fetch_before_add_is_unverified(self):
        nid = self.cli("next-id").stdout.strip()
        r = self.cli("check-jd", self.URL, "--jid", nid, "--write")   # host not in the allowlist
        self.assertEqual(r.returncode, 1)
        self.assertFalse((self.evidence() / nid).exists())
        self.assertEqual(self.flag(self.add()[0])[0], "unverified")

    def test_failed_rescan_voids_a_pending_clean_but_not_a_flag(self):
        for page, expected in ((self.clean, "unverified"), (CANARY, "flagged")):
            nid, _ = self.scan_before_add(page, self.URL)
            r = self.cli("check-jd", self.URL, "--jid", nid, "--write")   # fetch refused
            self.assertEqual(r.returncode, 1)
            self.assertEqual(jdflag.judge(self.evidence(), nid, self.URL)[0] or "unverified", expected)
            shutil.rmtree(self.evidence() / nid)

    def test_older_evidence_is_bound_to_its_source_and_can_be_voided(self):
        for jid, verdict in (("J-901", "clean"), ("J-902", "flagged")):
            d = self.evidence() / jid
            d.mkdir(parents=True)
            (d / "flags.json").write_text(json.dumps({"verdict": verdict, "source": self.URL}), encoding="utf-8")
            (d / "verdict.json").write_text(json.dumps({"jd_flag": verdict}), encoding="utf-8")
        verdict, rejected = jdflag.judge(self.evidence(), "J-902", self.URL + "2")
        self.assertIsNone(verdict)
        self.assertTrue(rejected)
        self.assertTrue(jdflag.void_clean(self.evidence(), "J-901"))
        self.assertIsNone(jdflag.judge(self.evidence(), "J-901", self.URL)[0])

    def test_dry_run_scan_says_it_was_not_recorded(self):
        nid = self.cli("next-id").stdout.strip()
        r = self.cli("check-jd", "--file", str(self.clean), "--jid", nid)
        self.assertIn("not recorded", r.stderr)
        self.assertEqual(self.flag(self.add()[0])[0], "unverified")

    def test_clean_scan_of_another_url_does_not_clear_an_existing_note(self):
        jid, _ = self.add()
        r = self.cli("check-jd", "https://boards.example.com/other/9", "--file", str(self.clean),
                     "--jid", jid, "--write")
        self.assertIn("not the note's url", r.stderr)
        self.assertEqual(self.flag(jid)[0], "unverified")

    def test_evidence_saved_before_urls_were_kept_is_matched_by_its_source(self):
        d = self.evidence() / "J-900"
        d.mkdir(parents=True)
        (d / "flags.json").write_text(json.dumps({"verdict": "clean", "source": self.URL}), encoding="utf-8")
        self.assertEqual(jdflag.judge(self.evidence(), "J-900", self.URL)[0], "clean")
        self.assertIsNone(jdflag.judge(self.evidence(), "J-900", self.URL + "2")[0])

    def test_add_without_scan_writes_unverified_explicitly(self):
        jid, _ = self.add()
        self.assertEqual(self.flag(jid)[0], "unverified")
        n = jobnote.build_index(self.vault / "Jobs").by_id(jid)
        self.assertIn(b"jd_flag: unverified", n.raw)

    def test_backfill_from_fixture_evidence(self):
        ev = self.evidence()
        for jid, verdict in (("J-001", "flagged"), ("J-002", "clean"), ("J-003", "unverified")):
            d = ev / jid
            d.mkdir(parents=True)
            (d / "flags.json").write_text(json.dumps({"verdict": verdict}), encoding="utf-8")
        (ev / "J-004").mkdir()                                  # folder without a record: ignored
        (ev / "J-005").mkdir()
        (ev / "J-005" / "flags.json").write_text("{not json", encoding="utf-8")
        # J-002 starts flagged by hand: a clean record must not clear it
        jdflag.set_flag(self.vault, "J-002", "flagged")
        # J-001 starts as clean (hand-set earlier); a flagged record must win
        r = self.cli("backfill-flags")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("DRY SET J-001: jd_flag clean -> flagged", r.stdout)
        self.assertNotIn("J-002", r.stdout)
        self.assertEqual(self.flag("J-001")[0], "clean")        # dry-run changed nothing
        r = self.cli("backfill-flags", "--write")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.flag("J-001")[0], "flagged")
        self.assertEqual(self.flag("J-002")[0], "flagged")      # never downgraded
        self.assertEqual(self.flag("J-003")[0], "clean")        # unverified record: left as is
        again = self.cli("backfill-flags", "--write")           # idempotent
        self.assertIn("updated 0 note(s)", again.stdout)

    def test_backfill_adds_missing_property(self):
        jid, _ = self.add()
        p = jobnote.build_index(self.vault / "Jobs").by_id(jid).path
        p.write_text(p.read_text("utf-8").replace("jd_flag: unverified\n", ""), encoding="utf-8")
        d = self.evidence() / jid
        d.mkdir(parents=True)
        (d / "flags.json").write_text(json.dumps({"verdict": "clean"}), encoding="utf-8")
        self.assertEqual(self.cli("backfill-flags", "--write").returncode, 0)
        self.assertEqual(self.flag(jid)[0], "clean")

    def test_dashboard_marks_flagged_and_jobs_base_has_column(self):
        for jid in ("J-001", "J-002"):
            self.cli("check-jd", "--file", str(CANARY), "--jid", jid, "--write")
        r = self.cli("sync-vault", "--write")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        dash = (self.vault / "Career Dashboard.md").read_text("utf-8")
        marked = [l for l in dash.splitlines() if "hand-write" in l]
        self.assertTrue(marked, dash)
        self.assertTrue(all(("J-001" in l or "J-002" in l) for l in marked))
        self.assertIn("jd_flag", (self.vault / "Jobs" / "Jobs.base").read_text("utf-8"))

    def _compose_setup(self):
        tl = self.vault / "Resume" / "tailored"
        shutil.copy(tl / "_cloud.md", tl / "J-006.md")

    def test_compose_refuses_flagged_job_unless_allowed(self):
        self._compose_setup()
        self.cli("check-jd", "--file", str(CANARY), "--jid", "J-006", "--write")
        self.assertEqual(self.flag("J-006")[0], "flagged")
        out = self.vault / "out1"
        r = self.cli("compose", "J-006", "--outdir", str(out))
        self.assertEqual(r.returncode, 4, r.stdout + r.stderr)
        self.assertIn("jd_flag: flagged", r.stderr)
        self.assertIn("--allow-flagged", r.stderr)
        self.assertFalse(out.exists())
        r = self.cli("compose", "J-006", "--outdir", str(out), "--allow-flagged")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue((out / "alex-cloud.md").exists() or any(out.glob("*.md")))

    def test_compose_lane_and_clean_jobs_are_not_refused(self):
        self._compose_setup()
        self.assertEqual(self.cli("compose", "cloud", "--outdir", str(self.vault / "o2")).returncode, 0)
        self.assertEqual(self.cli("compose", "J-006", "--outdir", str(self.vault / "o3")).returncode, 0)

    def test_compose_jid_option_gates_a_lane_name(self):
        self.cli("check-jd", "--file", str(CANARY), "--jid", "J-001", "--write")
        r = self.cli("compose", "cloud", "--jid", "J-001", "--outdir", str(self.vault / "o4"))
        self.assertEqual(r.returncode, 4)


if __name__ == "__main__":
    unittest.main()
