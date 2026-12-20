"""CH-13 final adversarial pass (Codex, round 1) on the CH-11 fixes: one test per accepted finding (F-nn).
Fictional fixtures only; email-like and path-like strings are built at run time."""
import datetime
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from engine import backup, jobnote, migrate, tracker, tracker_ops as ops, vault_sync as vs  # noqa: E402
from engine.paths import Home  # noqa: E402
from engine.settings import parse_settings_text  # noqa: E402
from tests.test_migrate import MigrateCase, run  # noqa: E402

AT = "@"
SETTINGS = parse_settings_text("```yaml\ndream_companies: []\nnever_work_for: []\ntier_overrides: {}\n```")
TODAY = datetime.date(2026, 12, 18)


def note(cells, today="2026-12-18", first_seen=None, mtime=TODAY):
    row = tracker.Row(5, cells)
    return migrate.build_note(row, mtime, first_seen, today, mtime)


def setUpModule():
    # these tests init repos and commit with `git -c`; init now insists git can author a commit
    p = __import__("unittest.mock", fromlist=["x"]).patch.dict(os.environ, {
        "GIT_AUTHOR_NAME": "T", "GIT_AUTHOR_EMAIL": "t@example.com",
        "GIT_COMMITTER_NAME": "T", "GIT_COMMITTER_EMAIL": "t@example.com"})
    p.start()
    unittest.addModuleCleanup(p.stop)


class Base(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.tmp = Path(self._td.name)

    def vault(self):
        v = self.tmp / "V"
        shutil.copytree(REPO / "examples" / "vault", v)
        return v

    def cfg(self, v, body):
        (v / ".career").mkdir(exist_ok=True)
        (v / ".career" / "config.toml").write_text(body, encoding="utf-8")


class Company(unittest.TestCase):
    def test_F01_adjacent_table_without_blank_line_is_refused(self):
        for nl in ("\n", "\r\n"):
            text = nl.join(["# Co", "", "## Application record", "",
                            "| Date | Role (ID) | Variant | Status | Outcome |", "|---|---|---|---|---|",
                            "| *(none yet)* | | | | |", "| Contact | Follow up |", "|---|---|", "| Jo | call |", ""])
            with self.assertRaises(vs.CompanyBlockError):
                vs.apply_company_block(text, f"{vs.BEGIN}\nX\n{vs.END}")


class Redaction(unittest.TestCase):
    def test_F06_floor_in_an_old_warning_is_redacted(self):
        out = vs.redact("warning: posted comp max $120K is below the configured floor $177K (job added)")
        self.assertNotIn("177", out)
        self.assertIn("120K", out)

    def test_F07_url_encoded_email_and_url_phone_are_redacted(self):
        out = vs.redact("https://jobs.example.com/apply?email=ada%40example.org&phone=" + "415" + "5550123")
        self.assertNotIn("example.org", out)
        self.assertNotIn("415" + "5550123", out)

    def test_F08_unc_volumes_and_spaced_users_paths(self):
        unc = "\\\\" + "NAS\\Private\\Ada\\Resume.docx"
        self.assertNotIn("Ada", vs.redact("Dev " + unc))
        self.assertNotIn("Ada", vs.redact("/Volumes/Private/Ada/Resume.pdf"))
        self.assertNotIn("Lovelace", vs.redact("/" + "Users/Ada Lovelace/Documents/notes"))


class Notes(unittest.TestCase):
    def test_F12_rejected_future_posted_date_does_not_anchor_rollover(self):
        f, *_ = note(["J-009", "Acme", "Eng", "", "", "closed", "Posted 2027-01-01", "Jun 5", ""])
        self.assertEqual(f["applied"], "2026-06-05")

    def test_F13_negation_contractions_and_no_response(self):
        f, *_ = note(["J-009", "Acme", "Eng", "", "", "closed", "", "didn't apply - deadline 2026-11-01", ""])
        self.assertNotEqual(f.get("applied"), "2026-11-01")
        f, *_ = note(["J-010", "Acme", "Eng", "", "", "closed", "", "2026-09-01 - no response", ""])
        self.assertEqual(f.get("applied"), "2026-09-01")

    def test_F14_words_around_the_applied_date_are_kept(self):
        f, body, why, _ = note(["J-011", "Acme", "Eng", "", "", "closed", "", "2026-08-03 (withdrew after referral)", ""])
        self.assertIn("withdrew after referral", body)
        self.assertIn("applied date", why)

    def test_F14b_plain_applied_label_is_not_noise(self):
        f, body, why, _ = note(["J-012", "Acme", "Eng", "", "", "applied", "", "applied 2026-08-03", ""])
        self.assertNotIn("applied date", why)


class Mig(MigrateCase):
    def test_F04_shared_config_values_must_have_the_right_type(self):
        p = self.ws / "career.toml"
        p.write_text('[jobs]\nsave_jd = "/data/private/postings"\n[engine]\nmax_pages = 2\n', encoding="utf-8")
        rc, out, _ = run(*self.args, "--write")
        self.assertEqual(rc, 0, out)
        shared = (self.vault / ".career" / "config.toml").read_text(encoding="utf-8")
        self.assertNotIn("postings", shared)
        self.assertIn("max_pages", shared)

    def test_F05_resume_toml_and_email_named_files_are_not_copied(self):
        (self.ws / "resume" / "career.toml").write_text("[filters]\ncomp_floor = 190\n")
        (self.ws / "resume" / ("ada" + AT + "example.org.md")).write_text("x")
        rc, out, _ = run(*self.args, "--write")
        self.assertEqual(rc, 0, out)
        names = [p.name for p in (self.vault / "Resume").rglob("*")]
        self.assertNotIn("career.toml", names)
        self.assertFalse([n for n in names if AT in n])

    def test_F15_counter_covers_ids_already_in_the_destination(self):
        (self.vault / "Jobs").mkdir(parents=True)
        (self.vault / ".career").mkdir()
        (self.vault / ".career" / "schema.json").write_text('{"schema": 1}')
        jobnote.create_note(self.vault / "Jobs" / "J-077 Other - Role.md",
                            {"schema": 1, "id": "J-077", "company": "Other", "role": "Role", "status": "matrix",
                             "reached": "found", "found": "2026-01-01", "updated": "2026-01-01",
                             "jd_flag": "unverified", "aliases": ["J-077"], "tags": ["job"]}, "")
        rc, out, _ = run(*self.args, "--write")
        self.assertEqual(rc, 0, out)
        self.assertGreaterEqual(json.loads((self.vault / ".career" / "schema.json").read_text())["next_id"], 78)

    def test_F17_overflow_row_also_blocks_legacy_add(self):
        p = self.ws / "jobs" / "tracker.md"
        text = p.read_text(encoding="utf-8")
        row = next(l for l in text.splitlines() if l.startswith("| J-001 |"))
        p.write_text(text.replace(row, row[:-1] + " | extra |"), encoding="utf-8")
        v = self.vault
        v.mkdir()
        (v / "Career Settings.md").write_text("```yaml\ndream_companies: []\nnever_work_for: []\ntier_overrides: {}\n```")
        r = subprocess.run([sys.executable, str(REPO / "career.py"), "add", "--company", "F", "--role", "E",
                            "--comp", "$1K", "--lane", "x", "--url", "https://b.example.com/1",
                            "--home", str(self.ws), "--vault", str(v)],
                           capture_output=True, text=True, env={**os.environ, "CAREER_STATE_DIR": str(self.state)})
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)


class Counter(Base):
    def test_F16_duplicate_counter_keys_are_refused(self):
        v = self.vault()
        (v / ".career").mkdir(exist_ok=True)
        (v / ".career" / "schema.json").write_text('{"schema":1,"next_id":90,"next_id":2}')
        with self.assertRaises(ops.OpsError):
            ops.counter_floor(v)

    def test_F10_a_jobs_link_into_the_checkout_is_refused(self):
        if os.name == "nt":
            self.skipTest("symlinks")
        target = REPO / "examples" / ("scratch-jobs-" + str(os.getpid()))
        target.mkdir()
        self.addCleanup(shutil.rmtree, target, True)
        v = self.tmp / "V"
        v.mkdir()
        os.symlink(target, v / "Jobs")
        with self.assertRaises(ops.OpsError):
            ops.jobs_dir(v)


class BackupGuards(Base):
    def git(self, v, *a):
        subprocess.run(["git", "-C", str(v), "-c", "user.name=t", "-c", "user.email=t" + AT + "x.invalid", *a],
                       check=True, capture_output=True)

    def test_F02_floor_removed_from_config_later_is_still_in_history(self):
        v = self.vault()
        backup.init_repo(v)
        self.cfg(v, "[filters]\ncomp_floor = 177\n")
        self.git(v, "add", "-A")
        self.git(v, "commit", "-m", "one")
        self.cfg(v, "[backup]\nauto_push = false\n")
        self.git(v, "add", "-A")
        self.git(v, "commit", "-m", "two")
        with self.assertRaises(backup.BackupError) as cm:
            backup.run_backup(v, push=False)
        self.assertIn("history", str(cm.exception))

    def test_F03_private_keys_outside_filters_are_refused_in_shared_config(self):
        v = self.vault()
        self.cfg(v, '[jobs]\ningest_email = "' + "ada" + AT + 'example.org"\ncomp_floor = 180\n')
        with self.assertRaises(backup.BackupError):
            backup.load_settings(v)
        with self.assertRaises(SystemExit):
            Home(v, "vault", self.tmp / "st").load_config()
        self.cfg(v, "[engine]\nmax_pages = 2\n[jobs]\nsave_jd = true\n[backup]\nauto_push = false\n")
        backup.load_settings(v)

    def test_F11_backup_init_refuses_a_legacy_workspace(self):
        ws = self.tmp / "old"
        (ws / "jobs").mkdir(parents=True)
        (ws / "jobs" / "tracker.md").write_text("| x |\n")
        with self.assertRaises(backup.BackupError):
            backup.init_repo(ws)
        self.assertFalse((ws / ".git").exists())


class CheckJd(Base):
    def test_F09_check_jd_write_into_the_checkout_is_refused(self):
        page = self.tmp / "p.html"
        page.write_text("<p>hello</p>")
        r = subprocess.run([sys.executable, str(REPO / "career.py"), "check-jd", "--home",
                            str(REPO / "examples" / "workspace"), "--file", str(page), "--jid", "J-001", "--write"],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertFalse((REPO / "examples" / "workspace" / "jobs" / "jd-evidence" / "J-001").exists())


# ---------------------------------------------------------------- round 2 (G-nn)
class Round2(Base):
    def git(self, v, *a):
        subprocess.run(["git", "-C", str(v), "-c", "user.name=t", "-c", "user.email=t" + AT + "x.invalid", *a],
                       check=True, capture_output=True)

    def test_G01_shared_config_values_are_checked_not_only_keys(self):
        v = self.vault()
        for body in ('[jobs]\nsave_jd = "/data/private"\n', "[jobs.save_jd]\ncomp_floor = 1\n", "[engine]\nmax_pages = true\n"):
            self.cfg(v, body)
            with self.assertRaises(backup.BackupError):
                backup.load_settings(v)

    def test_G02_dotted_keys_in_history_are_caught(self):
        v = self.vault()
        backup.init_repo(v)
        self.cfg(v, "filters.comp_floor = 177\n")
        self.git(v, "add", "-A")
        self.git(v, "commit", "-m", "one")
        self.cfg(v, "[backup]\nauto_push = false\n")
        self.git(v, "add", "-A")
        self.git(v, "commit", "-m", "two")
        with self.assertRaises(backup.BackupError):
            backup.run_backup(v, push=False)

    @unittest.skipIf(os.name == "nt" or sys.platform == "darwin", "needs a case-sensitive FS: example vault has Jobs/, test adds jobs/")
    def test_G03_deleted_raw_tracker_in_history_blocks_backup(self):
        v = self.vault()
        backup.init_repo(v)
        (v / "jobs").mkdir()
        (v / "jobs" / "tracker.md").write_text("x")
        self.git(v, "add", "-f", "-A")
        self.git(v, "commit", "-m", "one")
        self.git(v, "rm", "-q", "-r", "jobs")
        self.git(v, "commit", "-m", "two")
        with self.assertRaises(backup.BackupError):
            backup.run_backup(v, push=False)

    def test_G05_dashed_url_phone_is_fully_redacted(self):
        for ph in ("415-" + "555-0123", "415." + "555.0123"):
            out = vs.redact("https://jobs.example.com/a?phone=" + ph)
            self.assertNotIn("555", out)
            self.assertNotIn("0123", out)
        self.assertIn("mobile=1", vs.redact("https://jobs.example.com/a?mobile=1"))

    def test_G06_encoded_dot_email(self):
        self.assertNotIn("zzz", vs.redact("https://jobs.acme.test/apply?email=ada%40mail%2Ezzz"))

    def test_G07_spaced_unc_and_volume_paths(self):
        for p in ("\\\\NAS\\Shared Drive\\Ada Lovelace\\Resume.docx", "/Volumes/External SSD/Ada Lovelace/Resume.pdf"):
            out = vs.redact("see " + p)
            self.assertNotIn("Lovelace", out)
            self.assertNotIn("SSD", out)

    def test_G09_partial_legacy_table_does_not_unlock_wrapping(self):
        text = ("# Co\n\n## Application record\n\n| Date | Role (ID) | Variant | Status | Outcome |\n"
                "| Contact | Follow up |\n|---|---|\n| Jo | call |\n")
        with self.assertRaises(vs.CompanyBlockError):
            vs.apply_company_block(text, f"{vs.BEGIN}\nX\n{vs.END}")

    def test_G10_floor_word_in_an_employer_name_is_not_redacted(self):
        for name in ("Floor 42 Labs", "Shop Floor 4.0 Lead", "Floor 2 Supervisor"):
            self.assertEqual(vs.redact(name), name)

    def test_G11_fragment_route_urls_are_untouched(self):
        u = "https://jobs.example.org/#/media/editor/42"
        self.assertEqual(vs.redact(u), u)

    def test_G12_first_seen_bounds_rollover_when_posted_date_is_rejected(self):
        f, *_ = note(["J-009", "Acme", "Eng", "", "", "applied", "Posted 2026-12-27", "Jan 2", ""],
                     today="2026-01-10", first_seen=datetime.date(2025, 12, 27), mtime=datetime.date(2026, 1, 10))
        self.assertEqual(f["applied"], "2026-01-02")
        self.assertEqual(f["found"], "2025-12-27")

    def test_G13_deadline_is_not_an_application(self):
        f, body, why, _ = note(["J-009", "Acme", "Eng", "", "", "excluded", "Found 2026-09-01", "apply by 2026-11-15", ""])
        self.assertNotIn("applied", f)

    def test_G14_non_ascii_annotation_is_kept(self):
        f, body, why, _ = note(["J-009", "Acme", "Eng", "", "", "closed", "", "2026-08-03 (\u8f9e\u9000)", ""])
        self.assertIn("\u8f9e\u9000", body)

    def test_G15_typographic_apostrophe_and_hear_back(self):
        f, *_ = note(["J-009", "Acme", "Eng", "", "", "closed", "", "didn\u2019t apply - deadline 2026-11-01", ""])
        self.assertNotIn("applied", f)
        f, *_ = note(["J-010", "Acme", "Eng", "", "", "closed", "", "2026-09-01 - didn't hear back", ""])
        self.assertEqual(f.get("applied"), "2026-09-01")

    def test_G18_sync_refuses_a_jobs_link_into_the_checkout(self):
        if os.name == "nt":
            self.skipTest("symlinks")
        target = REPO / "examples" / ("scratch-sync-" + str(os.getpid()))
        target.mkdir()
        self.addCleanup(shutil.rmtree, target, True)
        v = self.vault()
        shutil.rmtree(v / "Jobs", ignore_errors=True)
        os.symlink(target, v / "Jobs")
        with self.assertRaises(ValueError):
            vs.load_context(Home(v, "vault", self.tmp / "st"), v)

    def test_G20_oversized_destination_id_is_not_a_crash(self):
        with self.assertRaises(ValueError):
            schema_id = __import__("engine.schema", fromlist=["x"]).id_number("J-" + "9" * 4301)
        # migration planning guards it (see migrate.plan counter loop)


class Round2Mig(MigrateCase):
    def test_G04_toml_backups_are_not_copied(self):
        for n in ("career.toml.bak", "career.toml~", "career.toml.md"):
            (self.ws / "resume" / n).write_text("[filters]\ncomp_floor = 177\n")
        rc, out, _ = run(*self.args, "--write")
        self.assertEqual(rc, 0, out)
        names = [p.name for p in (self.vault / "Resume").rglob("*")]
        self.assertFalse([n for n in names if "toml" in n], names)

    def test_G19_ordinary_at_2x_assets_still_copy(self):
        (self.ws / "resume" / ("logo" + AT + "2x.png")).write_bytes(b"x")
        rc, out, _ = run(*self.args, "--write")
        self.assertEqual(rc, 0, out)
        self.assertTrue((self.vault / "Resume" / ("logo" + AT + "2x.png")).exists())


if __name__ == "__main__":
    unittest.main()
