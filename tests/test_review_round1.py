"""CH-11 adversarial review (Codex, round 1): one regression test per accepted finding.

Finding ids (B##/M##) refer to the review log in the CH-11 proof. Fictional fixtures only."""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

import career  # noqa: E402
from engine import backup, jobnote, migrate, schema, tracker, tracker_ops as ops, vault_sync as vs  # noqa: E402
from engine.paths import Home  # noqa: E402
from engine.settings import Settings, SettingsError, parse_settings_text  # noqa: E402
from tests.test_migrate import MigrateCase, run, tree  # noqa: E402

SETTINGS = "```yaml\ndream_companies: []\nnever_work_for: %s\ntier_overrides: {}\n```"


def settings(never="[]"):
    return parse_settings_text(SETTINGS % never)


def setUpModule():
    # these tests init repos and commit with `git -c`; init now insists git can author a commit
    p = __import__("unittest.mock", fromlist=["x"]).patch.dict(os.environ, {
        "GIT_AUTHOR_NAME": "T", "GIT_AUTHOR_EMAIL": "t@example.com",
        "GIT_COMMITTER_NAME": "T", "GIT_COMMITTER_EMAIL": "t@example.com"})
    p.start()
    unittest.addModuleCleanup(p.stop)


class Tmp(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.tmp = Path(os.path.realpath(self._td.name))   # macOS temp dirs sit under the /var symlink


# ---------------------------------------------------------------- migrate: silent data loss
class MigrateInputs(MigrateCase):
    def tracker_path(self):
        return self.ws / "jobs" / "tracker.md"

    def edit_tracker(self, fn):
        p = self.tracker_path()
        p.write_text(fn(p.read_text(encoding="utf-8")), encoding="utf-8")

    def test_B02_row_without_leading_pipe_is_a_blocking_error(self):
        self.edit_tracker(lambda t: t.replace("| J-002 |", " J-002 |", 1))
        rc, out, err = run(*self.args, "--write")
        self.assertEqual(rc, 2)
        self.assertIn("E-STRANDED", out)
        self.assertFalse(self.vault.exists())

    def test_B03_reordered_header_is_refused(self):
        def swap(t):
            return t.replace("| Company | Role |", "| Role | Company |", 1)
        self.edit_tracker(swap)
        rc, out, _ = run(*self.args, "--write")
        self.assertEqual(rc, 2)
        self.assertIn("E-HEADER", out)
        self.assertFalse(self.vault.exists())

    def test_M01_skipped_row_blocks_write(self):
        self.edit_tracker(lambda t: t.replace("| matrix |", "| bogus |", 1))
        rc, out, _ = run(*self.args, "--write")
        self.assertEqual(rc, 2)
        self.assertFalse((self.vault / "Jobs").exists())

    def test_M45_four_digit_ids_are_valid_in_both_layouts(self):
        self.assertTrue(tracker.ID_RE.match("J-1000"))
        self.assertTrue(schema.ID_RE.match("J-1000"))

    def test_B04_unparseable_applied_date_is_kept_and_reviewed(self):
        lines = self.tracker_path().read_text(encoding="utf-8").splitlines()
        row = next(l for l in lines if l.startswith("| J-003 |"))
        cells = row.split("|")
        cells[8] = " 12/02/2026 "           # Applied date column
        self.edit_tracker(lambda t: t.replace(row, "|".join(cells)))
        rc, out, _ = run(*self.args, "--write")
        self.assertEqual(rc, 0, out)
        note = next((self.vault / "Jobs").glob("J-003 *.md")).read_text(encoding="utf-8")
        self.assertIn("12/02/2026", note)                     # the original text survives
        self.assertIn("reached: applied", note)
        self.assertIn("not fully understood", (self.vault / "Review - Backfill.md").read_text(encoding="utf-8"))
        self.assertIn("not fully understood", out)

    def test_B05_deadline_in_next_action_is_not_the_found_date(self):
        row = tracker.Row(5, ["J-009", "Acme", "Eng", "", "", "matrix", "apply by 2027-01-01", "", ""])
        import datetime
        f, _, _, est = migrate.build_note(row, datetime.date(2026, 10, 1), datetime.date(2026, 10, 1),
                                          "2026-12-18", datetime.date(2026, 10, 1))
        self.assertEqual(f["found"], "2026-10-01")
        self.assertTrue(est)
        row2 = tracker.Row(5, ["J-009", "Acme", "Eng", "", "", "matrix", "", "", "found 2026-09-15 on a board"])
        f2, *_ = migrate.build_note(row2, datetime.date(2026, 10, 1), None, "2026-12-18", datetime.date(2026, 10, 1))
        self.assertEqual(f2["found"], "2026-09-15")

    def test_B18_only_named_harmless_config_keys_reach_the_vault(self):
        (self.ws / "career.toml").write_text(
            '[engine]\nmax_pages = 2\n[jobs]\nsave_jd = false\ningest_email = "a@example.com"\n'
            '[filters]\ncomp_floor = 150\n', encoding="utf-8")
        self.assertEqual(run(*self.args, "--write")[0], 0)
        shared = (self.vault / ".career" / "config.toml").read_text(encoding="utf-8")
        self.assertIn("max_pages", shared)
        self.assertNotIn("ingest_email", shared)
        self.assertNotIn("comp_floor", shared)
        self.assertNotIn("example.com", shared)
        local = (self.state / "career.toml").read_text(encoding="utf-8")
        self.assertIn("ingest_email", local)
        self.assertIn("comp_floor", local)

    def test_B19_private_resume_files_are_not_copied_to_the_vault(self):
        (self.ws / "resume" / "negotiation.md").write_text("fictional ask: 999")
        (self.ws / "resume" / "evidence").mkdir()
        (self.ws / "resume" / "evidence" / "flags.md").write_text("raw posting")
        rc, out, _ = run(*self.args, "--write")
        self.assertEqual(rc, 0)
        files = " ".join(tree(self.vault))
        self.assertNotIn("negotiation", files)
        self.assertNotIn("flags.md", files)
        self.assertIn("private by name", out)

    def test_B20_email_in_tracker_notes_is_redacted_in_the_note(self):
        self.edit_tracker(lambda t: t.replace("| J-001 |", "| J-001 |", 1))
        row = next(l for l in self.tracker_path().read_text(encoding="utf-8").splitlines()
                   if l.startswith("| J-001 |"))
        self.edit_tracker(lambda t: t.replace(row, row[:-1] + " recruiter jane@example.com |"))
        self.assertEqual(run(*self.args, "--write")[0], 0)
        note = next((self.vault / "Jobs").glob("J-001 *.md")).read_text(encoding="utf-8")
        self.assertNotIn("jane@example.com", note)

    def test_M04_legacy_sync_ledger_is_not_copied(self):
        self.assertEqual(run(*self.args, "--write")[0], 0)
        self.assertNotIn(".vault-sync.json", " ".join(tree(self.state)))

    def test_M02_unreadable_note_in_destination_blocks_write(self):
        (self.vault / "Jobs").mkdir(parents=True)
        (self.vault / "Jobs" / "J-001 Renamed.md").write_text("not front matter")
        rc, out, _ = run(*self.args, "--write")
        self.assertEqual(rc, 2)
        self.assertEqual(len(list((self.vault / "Jobs").glob("J-*.md"))), 1)

    def test_M19_duplicate_postings_are_reported(self):
        _, out, _ = run(*self.args)
        self.assertIn("W-DUPURL", out)

    def test_M05_wrong_agent_state_shape_is_flagged(self):
        _, out, _ = run(*self.args)
        self.assertIn("missing processed_thread_ids", out)

    def test_B06_manifest_exists_before_the_first_file_is_installed(self):
        plan = migrate.make_plan(self.ws, self.vault, self.state)
        seen = {}
        real = migrate._install

        def spy(dest, data, mode=None):
            m = list((self.vault / migrate.MIG_DIR).glob("*/manifest.json"))
            seen["manifests"] = len(m)
            seen["entries"] = len(json.loads(m[0].read_text())["files"])
            raise KeyboardInterrupt            # a kill right at the first file
        with mock.patch.object(migrate, "_install", spy):
            with self.assertRaises(KeyboardInterrupt):
                migrate.apply_plan(plan)
        self.assertEqual(seen["manifests"], 1)
        self.assertGreaterEqual(seen["entries"], 1)       # journalled before it was written

    def test_B07_two_runs_cannot_share_a_manifest_directory(self):
        plan = migrate.make_plan(self.ws, self.vault, self.state)
        (self.vault / migrate.MIG_DIR / "20260101T000000Z").mkdir(parents=True)   # another run got there first
        with self.assertRaises(migrate.MigrateError):
            migrate.apply_plan(plan, stamp="20260101T000000Z")
        self.assertFalse((self.vault / "Jobs").exists())       # and it wrote nothing
        s = migrate.apply_plan(plan)                             # an automatic stamp just takes a free one
        self.assertTrue((self.vault / migrate.MIG_DIR / s / "manifest.json").is_file())

    def test_B08_failed_fallback_write_leaves_no_stub(self):
        dest = self.vault / "x.md"
        dest.parent.mkdir(parents=True)
        real = os.fdopen
        calls = []

        def second_fails(fd, *a, **k):
            calls.append(fd)
            if len(calls) == 1:
                return real(fd, *a, **k)          # the temp file is written normally
            os.close(fd)
            raise OSError("disk full")            # the exclusive-create fallback dies mid-write
        with mock.patch.object(os, "link", side_effect=OSError("no hard links")) as link, \
                mock.patch.object(os, "fdopen", second_fails):
            with self.assertRaises(OSError):
                migrate._install(dest, b"data")
        self.assertTrue(link.called)
        self.assertEqual(len(calls), 2)
        self.assertFalse(dest.exists())

    def test_M06_template_counter_is_raised_and_undo_restores_it(self):
        (self.vault / ".career").mkdir(parents=True)
        tpl = REPO / "templates" / "vault" / ".career" / "schema.json"
        shutil.copyfile(tpl, self.vault / ".career" / "schema.json")
        before = (self.vault / ".career" / "schema.json").read_bytes()
        rc, out, _ = run(*self.args, "--write")
        self.assertEqual(rc, 0, out)
        self.assertGreater(json.loads((self.vault / ".career" / "schema.json").read_text())["next_id"], 1)
        stamp = next((self.vault / ".career" / "migration").iterdir()).name
        run("--to", str(self.vault), "--undo", stamp)
        self.assertEqual((self.vault / ".career" / "schema.json").read_bytes(), before)


# ---------------------------------------------------------------- writes: locks, ids, perms
class Writes(Tmp):
    def setUp(self):
        super().setUp()
        self.vault = self.tmp / "v"
        self.vault.mkdir()
        self.locks = self.tmp / "locks"

    def add(self, n=1, **kw):
        return ops.add_job(self.vault, self.locks, f"Co {n}", "Eng", "$150K", "x",
                           f"https://boards.example.com/{n}", settings=kw.pop("settings", settings()), **kw)[0]

    def test_B10_two_processes_holding_the_same_revision_one_wins_one_conflicts(self):
        jid = self.add()
        note = jobnote.build_index(self.vault / "Jobs").by_id(jid)
        go = self.tmp / "go"
        script = (
            "import sys, time; sys.path.insert(0, %r)\n"
            "from engine import jobnote\n"
            "from pathlib import Path\n"
            "p = Path(%r)\n"
            "while not Path(%r).exists(): time.sleep(0.005)\n"
            "try:\n"
            "    jobnote.update_note(p, {'status': sys.argv[1]}, expected_rev=%r)\n"
            "    print('ok')\n"
            "except jobnote.ConflictError:\n"
            "    print('conflict')\n") % (str(REPO), str(note.path), str(go), note.rev)
        procs = [subprocess.Popen([sys.executable, "-c", script, st], stdout=subprocess.PIPE, text=True)
                 for st in ("tailored", "applied")]
        go.write_text("go")
        outs = sorted(p.communicate()[0].strip() for p in procs)
        self.assertEqual(outs, ["conflict", "ok"])           # never two successes (a lost update)
        self.assertFalse(list((self.vault / "Jobs").glob(".*.lock")))       # lock always released

    def test_B10_stale_lock_from_a_crashed_writer_is_broken(self):
        jid = self.add()
        p = jobnote.build_index(self.vault / "Jobs").by_id(jid).path
        lock = p.with_name(f".{p.name}.lock")
        lock.write_text("999999")
        old = os.stat(lock).st_mtime - 3600
        os.utime(lock, (old, old))
        ops.set_status(self.vault, jid, "tailored")
        self.assertFalse(lock.exists())

    @unittest.skipIf(os.name == "nt", "POSIX modes")
    def test_B11_update_keeps_a_private_note_private(self):
        jid = self.add()
        p = jobnote.build_index(self.vault / "Jobs").by_id(jid).path
        os.chmod(p, 0o600)
        ops.set_status(self.vault, jid, "tailored")
        self.assertEqual(os.stat(p).st_mode & 0o777, 0o600)

    def test_B29_deleted_note_ids_are_never_reissued(self):
        a, b = self.add(1), self.add(2)
        for p in (self.vault / "Jobs").glob(f"{b} *.md"):
            p.unlink()
        self.assertEqual(self.add(3), "J-003")        # not J-002 again

    def test_B29_migrated_counter_is_a_floor(self):
        (self.vault / ".career").mkdir()
        (self.vault / ".career" / "schema.json").write_text('{"schema": 1, "next_id": 25}')
        self.assertEqual(self.add(), "J-025")

    def test_M06_next_id_preview_matches_the_allocator(self):
        self.add(1)
        want = ops.next_id(self.vault, self.locks)
        self.assertEqual(want, "J-002")
        self.assertEqual(self.add(2), want)

    def test_B31_file_name_must_carry_the_note_id(self):
        jid = self.add()
        p = jobnote.build_index(self.vault / "Jobs").by_id(jid).path
        p.write_text(p.read_text(encoding="utf-8").replace("id: J-001", "id: J-009"), encoding="utf-8")
        idx = jobnote.build_index(self.vault / "Jobs")
        self.assertTrue(any("does not start with its id" in x for x in idx.problems))
        with self.assertRaises(ops.OpsError):
            self.add(2)

    def test_M14_schema_problem_anywhere_blocks_add(self):
        self.add()
        p = next((self.vault / "Jobs").glob("J-001 *.md"))
        p.write_text(p.read_text(encoding="utf-8").replace("status: matrix", "status: nonsense"), encoding="utf-8")
        with self.assertRaises(ops.OpsError):
            self.add(2)

    def test_M13_add_without_settings_fails_closed(self):
        with self.assertRaises(ops.OpsError):
            ops.add_job(self.vault, self.locks, "Co", "Eng", "", "x", "https://b.example.com/1")
        with self.assertRaises(ops.OpsError):
            ops.add_job(self.vault, self.locks, "Co", "Eng", "", "x", "https://b.example.com/1", settings=None)
        self.assertFalse((self.vault / "Jobs").exists() and list((self.vault / "Jobs").glob("J-*.md")))

    def test_M16_impossible_calendar_dates_are_invalid(self):
        self.assertTrue(schema.valid_date("2026-02-28"))
        self.assertFalse(schema.valid_date("2026-02-31"))
        self.assertTrue(any("real" in p for p in schema.validate(
            {"schema": 1, "id": "J-001", "company": "a", "role": "b", "status": "matrix", "found": "2026-02-31"})))
        with self.assertRaises(ops.OpsError):
            self.add(on_date="2026-13-40")

    def test_M21_comp_ranges_and_floor_is_not_printed(self):
        self.assertEqual(schema.comp_max_k("$120K-$210K"), 210)
        self.assertEqual(schema.comp_max_k("$120,000 - $210,000"), 210)
        self.assertEqual(schema.comp_max_k("$150-195K"), 195)
        self.assertIsNone(schema.comp_max_k("TBD"))
        _, warns = ops.add_job(self.vault, self.locks, "Thin", "Eng", "$90K", "x", "https://b.example.com/9",
                               settings=settings(), comp_floor_k=137.0)
        self.assertTrue(warns)
        self.assertFalse(any("137" in w for w in warns), warns)

    def test_M17_non_latin_names_do_not_collapse_together(self):
        self.assertNotEqual(tracker.normalize("東京"), tracker.normalize("大阪"))
        self.assertNotEqual(tracker.normalize("東京"), "")
        self.assertEqual(tracker.normalize("Café  Co."), tracker.normalize("cafe co"))
        a = ops.add_job(self.vault, self.locks, "東京", "Eng", "", "x", "https://b.example.com/a", settings=settings())[0]
        b = ops.add_job(self.vault, self.locks, "大阪", "Eng", "", "x", "https://b.example.com/b", settings=settings())[0]
        self.assertNotEqual(a, b)

    def test_M12_never_work_for_survives_comments_and_non_ascii(self):
        s = parse_settings_text(SETTINGS % "\n  - Acme # no consulting\n  - 東京")
        self.assertEqual(s.tier("Acme"), "never")
        self.assertEqual(s.tier("東京"), "never")
        self.assertEqual(s.tier("大阪"), "normal")
        self.assertEqual(parse_settings_text(SETTINGS % "\n  - Café").tier("Cafe"), "never")

    def test_B33_status_closed_does_not_erase_the_old_status_stage(self):
        jid = self.add()
        p = jobnote.build_index(self.vault / "Jobs").by_id(jid).path
        p.write_text(p.read_text(encoding="utf-8").replace("status: matrix", "status: interview"), encoding="utf-8")
        ops.set_status(self.vault, jid, "closed")
        self.assertEqual(jobnote.build_index(self.vault / "Jobs").by_id(jid).fields["reached"], "interview")

    def test_M23_accepting_without_an_offer_is_refused(self):
        jid = self.add()
        with self.assertRaises(ops.OpsError):
            ops.set_outcome(self.vault, jid, "accepted")
        ops.set_status(self.vault, jid, "offer")
        ops.set_outcome(self.vault, jid, "accepted")

    def test_M25_reopening_clears_the_old_outcome(self):
        jid = self.add()
        ops.set_status(self.vault, jid, "applied")
        ops.set_outcome(self.vault, jid, "ghosted")
        ops.set_status(self.vault, jid, "interview")
        f = jobnote.build_index(self.vault / "Jobs").by_id(jid).fields
        self.assertFalse(f.get("outcome"))
        self.assertFalse(f.get("closed"))

    def test_m02_file_names_stay_under_the_byte_limit(self):
        name = jobnote.note_filename("J-001", "🚀" * 75, "Eng")
        self.assertLessEqual(len(name.encode("utf-8")), 160)


# ---------------------------------------------------------------- state placement, CLI
class Cli(Tmp):
    def cli(self, *argv, env=None):
        e = {**os.environ, "CAREER_STATE_DIR": str(self.tmp / "state"), **(env or {})}
        return subprocess.run([sys.executable, str(REPO / "career.py"), *argv], capture_output=True,
                              text=True, env=e, cwd=str(self.tmp))

    def vault(self):
        v = self.tmp / "V"
        shutil.copytree(REPO / "examples" / "vault", v)
        return v

    def test_B16_jid_cannot_point_outside_the_evidence_folder(self):
        v = self.vault()
        f = self.tmp / "p.html"
        f.write_text("<html><body><p>Fictional role.</p></body></html>")
        r = self.cli("check-jd", "--file", str(f), "--home", str(v), "--write", "--jid", str(self.tmp / "evil"))
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertFalse((self.tmp / "evil").exists())
        r = self.cli("check-jd", "--file", str(f), "--home", str(v), "--write", "--jid", "../../x")
        self.assertEqual(r.returncode, 2)

    def test_B17_state_dir_inside_the_vault_is_refused(self):
        v = self.vault()
        r = self.cli("check", "--home", str(v), env={"CAREER_STATE_DIR": str(v / "state")})
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("inside the vault", r.stderr)
        with self.assertRaises(SystemExit):
            Home(v, "vault", v / ".career" / "x").state_dir

    def test_M29_check_jd_json_stdout_is_one_json_document(self):
        v = self.vault()
        f = self.tmp / "p.html"
        f.write_text("<html><body><p>Fictional role at Example Co.</p></body></html>")
        r = self.cli("check-jd", "--file", str(f), "--home", str(v), "--write", "--json", "--jid", "J-001")
        self.assertIn(r.returncode, (0, 4, 1))
        json.loads(r.stdout)              # nothing else on stdout

    def test_M06_next_id_command_is_read_only_and_matches_add(self):
        v = self.vault()
        first = self.cli("next-id", "--home", str(v))
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(first.stdout.strip(), self.cli("next-id", "--home", str(v)).stdout.strip())
        r = self.cli("add", "--company", "Fict Co", "--role", "Eng", "--comp", "$150K", "--lane", "x",
                     "--url", "https://boards.example.com/z/1", "--home", str(v), "--no-sync")
        self.assertIn(f"added {first.stdout.strip()}", r.stdout, r.stderr)

    def test_M07_check_fails_on_a_broken_job_note(self):
        v = self.vault()
        bad = v / "Jobs" / "J-099 Broken - Note.md"
        bad.write_text("---\nschema: 1\nid: J-099\nstatus: nonsense\n---\n")
        r = self.cli("check", "--home", str(v))
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("J-099", r.stdout)

    def test_M08_check_prints_skip_for_a_hand_edited_generated_note_and_stale_for_settings(self):
        v = self.vault()
        self.assertEqual(self.cli("sync-vault", "--home", str(v), "--write").returncode, 0)
        r = self.cli("check", "--home", str(v))
        self.assertIn("vault-mirror: fresh", r.stdout)
        self.assertNotIn("SKIP", r.stdout)
        dash = v / "Career Dashboard.md"
        dash.write_text(dash.read_text(encoding="utf-8") + "\nmy own note\n", encoding="utf-8")
        r = self.cli("check", "--home", str(v))
        self.assertIn("SKIP Career Dashboard.md", r.stdout)

    def test_M09_settings_change_makes_the_mirror_stale(self):
        v = self.vault()
        for rel in ("Career Dashboard.md",):
            (v / rel).unlink(missing_ok=True)
        self.assertEqual(self.cli("sync-vault", "--home", str(v), "--write").returncode, 0)
        self.assertIn("vault-mirror: fresh", self.cli("check", "--home", str(v)).stdout)
        s = v / "Career Settings.md"
        s.write_text(s.read_text(encoding="utf-8").replace("never_work_for: []", "never_work_for:\n  - Zed Corp"), encoding="utf-8")
        r = self.cli("check", "--home", str(v))
        self.assertEqual(r.returncode, 3, r.stdout)
        self.assertIn("STALE", r.stdout)

    def test_B30_add_to_a_legacy_workspace_whose_tracker_is_not_migrated_is_refused(self):
        ws = self.tmp / "ws"
        shutil.copytree(REPO / "examples" / "workspace", ws)
        vault = self.tmp / "V"
        vault.mkdir()
        (vault / "Career Settings.md").write_text(SETTINGS % "[]", encoding="utf-8")
        r = self.cli("add", "--company", "Fict Co", "--role", "Eng", "--comp", "$150K", "--lane", "x",
                     "--url", "https://boards.example.com/z/1", "--home", str(ws), "--vault", str(vault))
        self.assertEqual(r.returncode, 1)
        self.assertIn("career migrate", r.stderr)
        self.assertFalse((vault / "Jobs").exists() and list((vault / "Jobs").glob("J-*.md")))


# ---------------------------------------------------------------- vault sync
class Sync(Tmp):
    def test_B13_unwrapped_section_followed_by_a_heading_keeps_the_next_section(self):
        text = "# Co\n\n## Application record\n\n## More\nkeep this\n"
        new, what = vs.apply_company_block(text, f"{vs.BEGIN}\nX\n{vs.END}")
        self.assertIn("## More\nkeep this", new)
        self.assertEqual(what, "wrapped")

    def test_B13_personal_prose_under_the_heading_is_never_deleted(self):
        text = "# Co\n\n## Application record\n\nMy private thoughts about them.\n\n## More\nx\n"
        with self.assertRaises(vs.CompanyBlockError):
            vs.apply_company_block(text, f"{vs.BEGIN}\nX\n{vs.END}")

    def test_B13_legacy_table_is_still_wrapped(self):
        text = ("# Co\n\n## Application record\n\n| Date | Role (ID) | Variant | Status | Outcome |\n"
                "|---|---|---|---|---|\n| *(none yet)* | | | | |\n\n## More\nx\n")
        new, what = vs.apply_company_block(text, f"{vs.BEGIN}\nX\n{vs.END}")
        self.assertEqual(what, "wrapped")
        self.assertNotIn("none yet", new)

    def test_R2_05_your_own_table_under_the_heading_is_never_replaced(self):
        text = "# Co\n\n## Application record\n\n| Contact | Decision |\n|---|---|\n| Mentor | Keep in touch |\n"
        with self.assertRaises(vs.CompanyBlockError):
            vs.apply_company_block(text, f"{vs.BEGIN}\nX\n{vs.END}")

    def test_M11_deleted_generated_file_is_regenerated(self):
        v = self.tmp / "V"
        shutil.copytree(REPO / "examples" / "vault", v)
        state = self.tmp / "st"
        home = Home(v, "vault", state)
        ctx = vs.load_context(home, v)
        vs.sync(ctx, write=True)
        (v / "Career Dashboard.md").unlink()
        log = []
        skipped = vs.sync(vs.load_context(home, v), write=True, log=log)
        self.assertTrue((v / "Career Dashboard.md").exists(), log)
        self.assertEqual(skipped, 0, log)

    def test_B12_a_note_that_is_not_generated_is_not_overwritten_on_first_sync(self):
        v = self.tmp / "V"
        shutil.copytree(REPO / "examples" / "vault", v)
        (v / "Career Dashboard.md").write_text("# my own dashboard\n", encoding="utf-8")
        home = Home(v, "vault", self.tmp / "st")
        log = []
        n = vs.sync(vs.load_context(home, v), write=True, log=log)
        self.assertEqual((v / "Career Dashboard.md").read_text(encoding="utf-8"), "# my own dashboard\n")
        self.assertGreaterEqual(n, 1)
        self.assertTrue(any("not a generated note" in l for l in log))

    def test_B21_redaction_covers_posix_home_paths_and_phone_formats(self):
        for s in ("/home/alex/private/x", "see /Users/alex/Documents/a", "C:\\" + "us" + "ers\\alex\\private",
                  "call (555) 010-9999", "call 555.010.9999", "call 555 010 9999"):
            out = vs.redact(s)
            self.assertNotIn("alex", out, s)
            self.assertNotIn("9999", out, s)
        self.assertEqual(vs.redact("https://x.example.com/home/page"), "https://x.example.com/home/page")

    def test_M47_a_sync_that_only_changes_the_timestamp_rewrites_nothing(self):
        v = self.tmp / "V"
        shutil.copytree(REPO / "examples" / "vault", v)
        home = Home(v, "vault", self.tmp / "st")
        vs.sync(vs.load_context(home, v), write=True)
        before = (v / "Career Dashboard.md").read_bytes()
        with mock.patch.object(vs, "now_local", return_value="2099-01-01T00:00:00+00:00"):
            log = []
            vs.sync(vs.load_context(home, v), write=True, log=log)
        self.assertEqual((v / "Career Dashboard.md").read_bytes(), before)
        self.assertTrue(any(l.startswith("OK   Career Dashboard.md") for l in log), log)

    def test_M24_an_applied_date_counts_as_applied(self):
        from engine import report
        row = vs.Job(id="J-001", company="a", role="b", status="closed", applied="2026-12-01",
                     outcome="not-selected", reached="")
        k = report.kpis([row])
        self.assertEqual((k.applied, k.responded), (1, 1))

    def test_R2_49_company_link_with_a_pipe_in_the_note_name_is_plain_text(self):
        row = vs.Job(id="J-001", company="A B", role="r")
        self.assertEqual(vs._company_link(row, {"A | B"}), "A B")

    def test_R2_37_company_notes_with_windows_line_endings_are_still_synced(self):
        v = self.tmp / "V"
        shutil.copytree(REPO / "examples" / "vault", v)
        note = v / "Companies" / "Acme Rocket Works.md"
        note.write_bytes(note.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
        log = []
        n = vs.sync_companies(vs.load_context(Home(v, "vault", self.tmp / "st"), v), write=True, log=log)
        self.assertEqual(n, 0, log)
        data = note.read_bytes()
        self.assertIn(vs.BEGIN.encode(), data)
        self.assertNotIn(b"\n", data.replace(b"\r\n", b""))        # still CRLF throughout

    def test_R2_38_a_bare_owner_key_does_not_crash_sync(self):
        new, owned = vs.add_owner_frontmatter("---\ncompany: X\nowner:\n---\n# X\n", set())
        self.assertFalse(owned)

    def test_R2_35_a_peer_machine_that_only_changed_the_timestamp_is_not_a_hand_edit(self):
        v = self.tmp / "V"
        shutil.copytree(REPO / "examples" / "vault", v)
        home_a, home_b = Home(v, "vault", self.tmp / "A"), Home(v, "vault", self.tmp / "B")
        vs.sync(vs.load_context(home_a, v), write=True)
        with mock.patch.object(vs, "now_local", return_value="2099-01-01T00:00:00+00:00"):
            log_b = []
            self.assertEqual(vs.sync(vs.load_context(home_b, v), write=True, log=log_b), 0, log_b)
        log_a = []
        self.assertEqual(vs.sync(vs.load_context(home_a, v), write=True, log=log_a), 0, log_a)

    def test_R2_45_a_dream_employer_is_not_pushed_out_of_the_queue(self):
        s = parse_settings_text("```yaml\ndream_companies:\n  - Dream Co\nnever_work_for: []\ntier_overrides: {}\n```")
        rows = [vs.Job(id=f"J-{i:03d}", company=f"Co{i}", role="r", status="matrix", comp_max_k=200,
                       url=f"https://boards.greenhouse.io/c{i}/1", stem=f"J-{i:03d}") for i in range(1, 21)]
        rows.append(vs.Job(id="J-099", company="Dream Co", role="r", status="matrix", comp="TBD", stem="J-099"))
        ctx = vs.SyncContext(home=Home(self.tmp, "vault", self.tmp / "st"), vault=self.tmp, settings=s,
                             jobs_hash="0" * 64, rows=rows)
        self.assertIn("J-099", vs.render_dashboard(ctx, set()))

    def test_M26_pipe_in_a_company_note_name_never_becomes_a_link_target(self):
        j = vs.Job(id="J-001", company="A | B", role="r", stem="J-001 A | B - r")
        self.assertEqual(j.link, "J-001")

    def test_M17_company_notes_for_different_non_latin_names_do_not_match(self):
        row = vs.Job(id="J-001", company="東京", role="r")
        self.assertEqual(vs._company_link(row, {"大阪"}), "東京")
        self.assertEqual(vs._company_link(row, {"東京"}), "[[東京]]")


class Round2(Tmp):
    def test_R2_46_each_end_of_a_comp_range_is_read_on_its_own(self):
        self.assertEqual(schema.comp_max_k("$100K - $130,000"), 130)
        self.assertEqual(schema.comp_max_k("$5K bonus + $140K-$180K base"), 180)
        self.assertIsNone(schema.comp_max_k("$5K signing bonus"))

    def test_R2_31_quote_aware_comments_and_no_nested_lists(self):
        s = parse_settings_text(SETTINGS % '\n  - "Acme #1" # never')
        self.assertEqual(s.tier("Acme #1"), "never")
        with self.assertRaises(SettingsError):
            parse_settings_text(SETTINGS % "\n  - [Acme, Beta]")

    def test_R2_33_yaml_lookalike_names_are_quoted(self):
        for name in ("Null", "TRUE", "+13", "0x10", "Yes", "~"):
            text = jobnote.render_new({"schema": 1, "id": "J-001", "company": name, "role": "r", "status": "matrix"})
            self.assertEqual(jobnote.parse_front_matter(text, "x")[0]["company"], name)
            self.assertIn(f'company: "{name}"', text, name)

    def test_R2_15_more_phone_and_path_shapes_are_redacted(self):
        for s in ("+15550109999", "+44 20 7946 0958", "D:\\Private\\a.xlsx", "C:\\" + "Us" + "ers\\Alex Smith\\Tax\\x"):
            out = vs.redact(s)
            self.assertNotIn("Smith", out)
            self.assertNotIn("Private", out)
            self.assertNotIn("7946", out)
            self.assertNotIn("5550109999", out)

    def test_R2_01_an_extra_tracker_column_is_refused(self):
        p = self.tmp / "t.md"
        p.write_text("| ID | Company | Role | Comp | Lane variant | Status | Next action | Applied date | Notes | Private offer |\n"
                     "|---|---|---|---|---|---|---|---|---|---|\n"
                     "| J-001 | A | B | | | matrix | | | n | $200K |\n", encoding="utf-8")
        rep = tracker.parse_tracker(p)
        self.assertTrue(any(c == "E-HEADER" for _, c, _ in rep.errors))

    def test_R2_19_a_row_above_the_header_is_a_stranded_error(self):
        p = self.tmp / "t.md"
        hdr = "| ID | Company | Role | Comp | Lane variant | Status | Next action | Applied date | Notes |\n|---|---|---|---|---|---|---|---|---|\n"
        p.write_text("| J-001 | A | B | | | matrix | | | |\n\n" + hdr + "| J-002 | A | C | | | matrix | | | |\n", encoding="utf-8")
        rep = tracker.parse_tracker(p)
        self.assertTrue(any(c == "E-STRANDED" for _, c, _ in rep.errors), rep.findings)

    def test_R2_16_non_numeric_floor_is_a_field_error_without_the_value(self):
        v = self.tmp / "V"
        shutil.copytree(REPO / "examples" / "vault", v)
        st = self.tmp / "st"
        st.mkdir()
        (st / "career.toml").write_text('[filters]\ncomp_floor = "$157K"\n', encoding="utf-8")
        r = subprocess.run([sys.executable, str(REPO / "career.py"), "add", "--company", "F Co", "--role", "E",
                            "--comp", "$100K", "--lane", "x", "--url", "https://boards.example.com/f/1", "--home", str(v)],
                           capture_output=True, text=True, env={**os.environ, "CAREER_STATE_DIR": str(st)})
        self.assertEqual(r.returncode, 2)
        self.assertNotIn("157", r.stdout + r.stderr)

    def test_R2_17_a_file_journalled_but_never_installed_is_not_removed_by_undo(self):
        td = self.tmp
        vault, state = td / "v", td / "s"
        (vault / ".career" / "migration" / "20260101T000000Z").mkdir(parents=True)
        victim = vault / "Jobs" / "J-001 X.md"
        victim.parent.mkdir()
        victim.write_bytes(b"data")
        man = {"schema": 2, "created": "20260101T000000Z", "workspace": str(td / "w"), "vault": str(vault.resolve()),
               "state_dir": str(state), "dirs": [],
               "files": [{"root": "vault", "rel": "Jobs/J-001 X.md", "sha256": migrate.sha(b"data"),
                          "kind": "note"}]}                     # journalled, but no "installed": true
        (vault / ".career" / "migration" / "20260101T000000Z" / "manifest.json").write_text(json.dumps(man))
        log = migrate.undo(vault, "20260101T000000Z")
        self.assertTrue(victim.exists(), log)

    def test_R2_41_a_narrow_stdout_does_not_crash_the_command(self):
        v = self.tmp / "V"
        shutil.copytree(REPO / "examples" / "vault", v)
        env = {**os.environ, "CAREER_STATE_DIR": str(self.tmp / "st"), "PYTHONIOENCODING": "cp1252"}
        r = subprocess.run([sys.executable, str(REPO / "career.py"), "add", "--company", "東京", "--role", "E",
                            "--comp", "$100K", "--lane", "x", "--url", "https://boards.example.com/t/1", "--home", str(v)],
                           capture_output=True, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(list((v / "Jobs").glob("J-* 東京*.md")))

    def test_R2_14_state_files_are_created_private(self):
        p = self.tmp / "f"
        migrate._install(p, b"x", mode=0o600)
        if os.name != "nt":
            self.assertEqual(os.stat(p).st_mode & 0o777, 0o600)

    def test_R2_13_state_dir_inside_the_checkout_is_refused(self):
        ws = self.tmp / "ws"
        shutil.copytree(REPO / "examples" / "workspace", ws)
        with self.assertRaises(migrate.MigrateError):
            migrate.make_plan(ws, self.tmp / "v", REPO / "examples" / "state")

    def test_R2_11_state_dir_reached_through_a_link_into_the_vault_is_refused(self):
        v = self.tmp / "V"
        v.mkdir()
        (v / ".career").mkdir()
        link = self.tmp / "link"
        try:
            os.symlink(v, link, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks unavailable")
        with self.assertRaises(SystemExit):
            Home(v, "vault", link / "state").state_dir

    def test_R2_12_a_folder_inside_a_vault_is_not_taken_for_a_workspace(self):
        v = self.tmp / "V"
        (v / ".career").mkdir(parents=True)
        (v / "Notes").mkdir()
        with self.assertRaises(SystemExit):
            paths_find = __import__("engine.paths", fromlist=["x"]).find_home(None, str(v / "Notes"))

    def test_R2_21_not_posted_due_date_is_not_a_found_date(self):
        self.assertEqual(migrate._found_text("not posted, due 2027-01-01"), "")
        self.assertEqual(migrate._found_text("posted 2026-09-15 on a board"), "2026-09-15")
        self.assertEqual(migrate._found_text("found: Nov 7, 2026"), "Nov 7, 2026")

    def test_R2_22_not_applicable_applied_cell_does_not_promote_the_stage(self):
        import datetime
        row = tracker.Row(5, ["J-009", "Acme", "Eng", "", "", "closed", "", "N/A", ""])
        f, *_ = migrate.build_note(row, datetime.date(2026, 10, 1), None, "2026-12-18", datetime.date(2026, 10, 1))
        self.assertEqual(f["reached"], "found")
        self.assertNotIn("applied", f)

    def test_R2_23_config_keys_are_quoted_and_nested_tables_stay_local(self):
        out = migrate._toml_dump({"filters": {"custom key": "hi", "nested": {"a": 1}}})
        import tomllib
        self.assertEqual(tomllib.loads(out)["filters"]["custom key"], "hi")
        self.assertEqual(tomllib.loads(out)["filters"]["nested"], {"a": 1})

    def test_R2_03_urls_and_review_text_are_redacted(self):
        import datetime
        row = tracker.Row(5, ["J-009", "Acme", "Eng", "", "", "matrix", "https://example.org/apply?email=alice@example.com", "ask jane@example.org", ""])
        f, body, why, _ = migrate.build_note(row, datetime.date(2026, 10, 1), None, "2026-12-18", datetime.date(2026, 10, 1))
        self.assertNotIn("alice@example.com", json.dumps(f))
        self.assertNotIn("jane@example.org", why + body)

    def test_R2_24_unsupported_counter_schema_blocks_migration(self):
        ws = self.tmp / "ws"
        shutil.copytree(REPO / "examples" / "workspace", ws)
        v = self.tmp / "v"
        (v / ".career").mkdir(parents=True)
        (v / ".career" / "schema.json").write_text('{"schema": 2, "other": 1}')
        plan = migrate.make_plan(ws, v, self.tmp / "st")
        self.assertTrue(plan.blockers)
        (v / ".career" / "schema.json").write_text("{not json")
        with self.assertRaises(ops.OpsError):
            ops.counter_floor(v)

    def test_R2_30_a_note_whose_file_name_disagrees_with_its_id_is_not_updated(self):
        vault, locks = self.tmp / "v", self.tmp / "l"
        vault.mkdir()
        jid = ops.add_job(vault, locks, "Co", "Eng", "", "x", "https://b.example.com/1", settings=settings())[0]
        p = next((vault / "Jobs").glob("J-001 *.md"))
        p.rename(p.with_name("J-009 Wrong.md"))
        with self.assertRaises(ops.OpsError):
            ops.set_status(vault, jid, "applied")

    def test_R2_26_the_same_vault_shares_id_claims_from_any_layout(self):
        import career as c
        vault = self.tmp / "V"
        vault.mkdir()
        with mock.patch.dict(os.environ, {"CAREER_STATE_DIR": str(self.tmp / "st")}):
            as_vault = c._locks_dir(Home(vault, "vault"), vault)
            as_legacy = c._locks_dir(Home(self.tmp / "ws", "legacy"), vault)
        self.assertEqual(as_vault, as_legacy)

    def test_R2_44_accepted_outcome_implies_the_offer_stage(self):
        from engine import report
        row = vs.Job(id="J-001", company="a", role="b", status="closed", reached="interview", outcome="accepted")
        k = report.kpis([row])
        self.assertEqual((k.applied, k.offers), (1, 1))

    def test_R2_28_check_reports_duplicate_postings(self):
        v = self.tmp / "V"
        shutil.copytree(REPO / "examples" / "vault", v)
        src = next((v / "Jobs").glob("J-001 *.md"))
        text = src.read_text(encoding="utf-8")
        (v / "Jobs" / "J-077 Dup - Copy.md").write_text(text.replace("id: J-001", "id: J-077"), encoding="utf-8")
        r = subprocess.run([sys.executable, str(REPO / "career.py"), "check", "--home", str(v)], capture_output=True,
                           text=True, env={**os.environ, "CAREER_STATE_DIR": str(self.tmp / "st")})
        self.assertIn("duplicate postings", r.stdout)
        self.assertIn("J-001, J-077", r.stdout)

    def test_R2_54_a_lock_that_cannot_be_removed_still_times_out(self):
        vault = self.tmp / "v"
        vault.mkdir()
        p = vault / "J-001 X.md"
        p.write_text("x")
        lock = p.with_name(f".{p.name}.lock")
        lock.write_text("1")
        old = os.stat(lock).st_mtime - 3600
        os.utime(lock, (old, old))
        with mock.patch.object(Path, "unlink", side_effect=PermissionError), \
                mock.patch.object(jobnote, "LOCK_WAIT_SECONDS", 0.2):
            with self.assertRaises(jobnote.ConflictError):
                with jobnote._process_lock(p):
                    pass

    def test_R2_53_renames_in_the_dry_run_preview_are_not_split(self):
        v = self.tmp / "V"
        shutil.copytree(REPO / "examples" / "vault", v)
        backup.init_repo(v)
        subprocess.run(["git", "-C", str(v), "-c", "user.name=t", "-c", "user.email=t@example.com", "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(v), "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "x"], check=True)
        j = next((v / "Jobs").glob("J-001 *.md"))
        j.rename(j.with_name("J-001 Renamed.md"))
        subprocess.run(["git", "-C", str(v), "add", "-A"], check=True)
        res = backup.Result()
        backup._commit(v, "m", False, res)
        self.assertFalse(any(l.strip().startswith("s/") or l.strip() == "old.md" for l in res.lines), res.lines)
        self.assertTrue(all("J-001" in l or "changed file" in l for l in res.lines), res.lines)


class Round3(Tmp):
    def test_R3_01_a_table_with_other_columns_is_never_wrapped(self):
        text = "# Co\n\n## Application record\n\n| Date | Contact | Follow-up |\n|---|---|---|\n| 1 | Jo | call |\n"
        with self.assertRaises(vs.CompanyBlockError):
            vs.apply_company_block(text, f"{vs.BEGIN}\nX\n{vs.END}")

    def test_R3_03_a_tenth_unnamed_tracker_column_is_refused(self):
        p = self.tmp / "t.md"
        p.write_text("| ID | Company | Role | Comp | Lane variant | Status | Next action | Applied date | Notes | |\n"
                     "|---|---|---|---|---|---|---|---|---|---|\n"
                     "| J-001 | A | B | | | matrix | | | n | Offer $181K |\n", encoding="utf-8")
        self.assertTrue(any(c == "E-HEADER" for _, c, _ in tracker.parse_tracker(p).errors))

    def test_R3_04_structured_fields_and_file_names_are_redacted(self):
        import datetime
        row = tracker.Row(5, ["J-009", "Acme", "Dev (apply via jobs" + "@" + "company.example)", "", "", "matrix", "", "", ""])
        f, *_ = migrate.build_note(row, datetime.date(2026, 10, 1), None, "2026-12-18", datetime.date(2026, 10, 1))
        self.assertNotIn("jobs" + "@" + "company.example", f["role"])

    def test_R3_05_add_redacts_before_dedupe_and_storage(self):
        vault, locks = self.tmp / "v", self.tmp / "l"
        vault.mkdir()
        ops.add_job(vault, locks, "Co", "Eng", "", "x", "https://b.example.com/p?email=alice@example.org", settings=settings())
        with self.assertRaises(ops.OpsError):       # the same posting again is a duplicate, not a leak
            ops.add_job(vault, locks, "Co", "Eng", "", "x", "https://b.example.com/p?email=alice@example.org", settings=settings())
        self.assertNotIn("alice@example.org", next((vault / "Jobs").glob("J-*.md")).read_text(encoding="utf-8"))

    def test_R3_07_floor_in_the_shared_config_is_refused(self):
        v = self.tmp / "V"
        (v / ".career").mkdir(parents=True)
        (v / ".career" / "config.toml").write_text("[filters]\ncomp_floor = 177\n")
        with self.assertRaises(SystemExit):
            Home(v, "vault", self.tmp / "st").load_config()

    def test_R3_08_remote_false_and_backup_array_are_refused(self):
        v = self.tmp / "V"
        (v / ".career").mkdir(parents=True)
        for body in ("[backup]\nauto_push = true\nremote = false\n", "[[backup]]\nauto_push = true\n"):
            (v / ".career" / "config.toml").write_text(body)
            with self.assertRaises(backup.BackupError):
                backup.load_settings(v)

    def test_R3_09_fallback_install_is_private(self):
        p = self.tmp / "f"
        with mock.patch.object(os, "link", side_effect=OSError("no hard links")):
            migrate._install(p, b"x", mode=0o600)
        if os.name != "nt":
            self.assertEqual(os.stat(p).st_mode & 0o777, 0o600)

    def test_R3_10_mapping_shaped_and_escaped_exclusions_are_refused(self):
        for item in ("- Acme: former employer", '- "Acme\\u0020Corp"'):
            with self.assertRaises(SettingsError):
                parse_settings_text(SETTINGS % ("\n  " + item))

    def test_R3_11_every_home_route_is_validated(self):
        from engine import paths
        v = self.tmp / "V"
        (v / ".career").mkdir(parents=True)
        (v / "Resume").mkdir()
        with mock.patch.dict(os.environ, {"CAREER_VAULT": str(v / "Resume")}):
            with self.assertRaises(SystemExit):
                paths.find_home()

    def test_R3_12_state_dir_inside_the_checkout_is_refused_for_commands(self):
        v = self.tmp / "V"
        (v / ".career").mkdir(parents=True)
        with self.assertRaises(SystemExit):
            Home(v, "vault", REPO / "examples" / "state").state_dir

    def test_R3_13_unreadable_jobs_dir_is_not_an_empty_pipeline(self):
        with mock.patch("os.listdir", side_effect=PermissionError("denied")):
            with self.assertRaises(PermissionError):
                jobnote.build_index(self.tmp)
        self.assertEqual(jobnote.list_job_files(self.tmp / "nope"), [])

    def test_R3_16_conflicting_home_and_vault_are_refused(self):
        import argparse
        import career as c
        a, b = self.tmp / "a", self.tmp / "b"
        (a / ".career").mkdir(parents=True)
        b.mkdir()
        with self.assertRaises(SystemExit):
            c.resolve_vault(argparse.Namespace(vault=str(b)), {}, home=Home(a, "vault"))

    def test_R3_18_counter_below_the_legacy_tracker_does_not_unlock_add(self):
        ws = self.tmp / "ws"
        shutil.copytree(REPO / "examples" / "workspace", ws)
        vault = self.tmp / "V"
        (vault / ".career").mkdir(parents=True)
        (vault / ".career" / "schema.json").write_text('{"schema": 1, "next_id": 2}')
        (vault / "Career Settings.md").write_text(SETTINGS % "[]", encoding="utf-8")
        r = subprocess.run([sys.executable, str(REPO / "career.py"), "add", "--company", "F", "--role", "E", "--comp", "$1K",
                            "--lane", "x", "--url", "https://b.example.com/1", "--home", str(ws), "--vault", str(vault)],
                           capture_output=True, text=True, env={**os.environ, "CAREER_STATE_DIR": str(self.tmp / "st")})
        self.assertEqual(r.returncode, 1)
        self.assertIn("career migrate", r.stderr)

    def test_R3_19_counter_never_goes_down(self):
        vault = self.tmp / "v"
        (vault / ".career").mkdir(parents=True)
        ops._bump_counter(vault, 26)
        ops._bump_counter(vault, 25)
        self.assertEqual(json.loads((vault / ".career" / "schema.json").read_text())["next_id"], 27)

    def test_R3_20_a_text_counter_is_an_error_not_zero(self):
        vault = self.tmp / "v"
        (vault / ".career").mkdir(parents=True)
        (vault / ".career" / "schema.json").write_text('{"schema": 1, "next_id": "100"}')
        with self.assertRaises(ops.OpsError):
            ops.counter_floor(vault)

    def test_R3_23_a_january_application_after_a_december_discovery_is_next_year(self):
        import datetime
        row = tracker.Row(5, ["J-009", "Acme", "Eng", "", "", "applied", "Posted 2025-12-27", "Jan 2", ""])
        f, *_ = migrate.build_note(row, datetime.date(2026, 1, 10), datetime.date(2025, 12, 27), "2026-01-10",
                                   datetime.date(2026, 1, 10))
        self.assertEqual((f["found"], f["applied"]), ("2025-12-27", "2026-01-02"))

    def test_R3_24_a_second_applied_date_is_not_silently_dropped(self):
        import datetime
        row = tracker.Row(5, ["J-009", "Acme", "Eng", "", "", "applied", "", "2026-11-15, 2026-12-02", ""])
        f, body, why, _ = migrate.build_note(row, datetime.date(2026, 12, 18), None, "2026-12-18", datetime.date(2026, 12, 18))
        self.assertIn("2026-12-02", body)
        self.assertIn("not fully understood", why)

    def test_R3_25_missing_posting_file_with_json_still_prints_json(self):
        v = self.tmp / "V"
        shutil.copytree(REPO / "examples" / "vault", v)
        r = subprocess.run([sys.executable, str(REPO / "career.py"), "check-jd", "--home", str(v), "--json", "--file",
                            str(self.tmp / "missing.html")], capture_output=True, text=True,
                           env={**os.environ, "CAREER_STATE_DIR": str(self.tmp / "st")})
        self.assertEqual(r.returncode, 1)
        self.assertEqual(json.loads(r.stdout)["verdict"], "unverified")

    def test_R3_28_a_skipped_company_note_is_not_modified(self):
        v = self.tmp / "V"
        shutil.copytree(REPO / "examples" / "vault", v)
        note = v / "Companies" / "Plain.md"
        note.write_text("---\ncompany: Plain\n---\n# Plain\nno record section\n", encoding="utf-8")
        before = note.read_bytes()
        vs.sync_companies(vs.load_context(Home(v, "vault", self.tmp / "st"), v), write=True)
        self.assertEqual(note.read_bytes(), before)


class Round4(MigrateCase):
    def test_R4_01_review_file_uses_the_redacted_name(self):
        row = tracker.Row(5, ["J-001", "Acme", "Dev (apply via jobs" + "@" + "company.example)", "", "", "matrix", "", "", ""])
        plan = migrate.Plan(self.ws, self.vault, self.state)
        plan.review = [("J-001", "why")]
        self.assertNotIn("company.example", migrate.render_review(plan, [row]))

    def test_R4_03_a_second_table_under_the_heading_is_never_wrapped(self):
        text = ("# Co\n\n## Application record\n\n| Date | Role (ID) | Variant | Status | Outcome |\n|---|---|---|---|---|\n"
                "| *(none yet)* | | | | |\n\n| Contact | Follow up |\n|---|---|\n| Jo | call |\n")
        with self.assertRaises(vs.CompanyBlockError):
            vs.apply_company_block(text, f"{vs.BEGIN}\nX\n{vs.END}")

    def test_R4_04_old_application_with_a_guessed_found_date_stays_in_its_year(self):
        import datetime
        row = tracker.Row(5, ["J-009", "Acme", "Eng", "", "", "applied", "", "Jun 5", ""])
        f, *_ = migrate.build_note(row, datetime.date(2026, 12, 18), None, "2026-12-18", datetime.date(2026, 12, 18))
        self.assertLessEqual(f["applied"], "2026-12-18")

    def test_R4_05_extra_cells_in_a_row_block_migration(self):
        p = self.ws / "jobs" / "tracker.md"
        text = p.read_text(encoding="utf-8")
        row = next(l for l in text.splitlines() if l.startswith("| J-001 |"))
        p.write_text(text.replace(row, row[:-1] + " | Offer $181K |"), encoding="utf-8")
        rc, out, _ = run(*self.args, "--write")
        self.assertEqual(rc, 2)
        self.assertIn("W-OVERFLOW", out)

    def test_R4_07_malformed_legacy_tracker_does_not_unlock_add(self):
        p = self.ws / "jobs" / "tracker.md"
        p.write_text(p.read_text(encoding="utf-8").replace("| Role |", "| Position |", 1), encoding="utf-8")
        v = self.vault
        v.mkdir()
        (v / "Career Settings.md").write_text(SETTINGS % "[]", encoding="utf-8")
        r = subprocess.run([sys.executable, str(REPO / "career.py"), "add", "--company", "F", "--role", "E", "--comp", "$1K",
                            "--lane", "x", "--url", "https://b.example.com/1", "--home", str(self.ws), "--vault", str(v)],
                           capture_output=True, text=True, env={**os.environ, "CAREER_STATE_DIR": str(self.state)})
        self.assertEqual(r.returncode, 1)
        self.assertFalse(list((v / "Jobs").glob("J-*.md")) if (v / "Jobs").exists() else [])

    def test_R4_08_upper_case_extension_is_still_indexed(self):
        d = self.tmp_dir = Path(self._td.name) / "jobs"
        d.mkdir()
        (d / "J-040 Globex.MD").write_text("x")
        self.assertEqual([p.name for p in jobnote.list_job_files(d)], ["J-040 Globex.MD"])

    def test_R4_10_add_redacts_comp_and_lane(self):
        vault, locks = Path(self._td.name) / "v2", Path(self._td.name) / "l2"
        vault.mkdir()
        ops.add_job(vault, locks, "Co", "Eng", "$150K via hiring" + "@" + "example.com", "/Us" + "ers/Pat/Resume",
                    "https://b.example.com/1", settings=settings())
        note = next((vault / "Jobs").glob("J-*.md")).read_text(encoding="utf-8")
        self.assertNotIn("hiring", note)
        self.assertNotIn("Pat", note)

    def test_R4_11_tab_mapping_and_nested_list_exclusions_are_refused(self):
        for item in ("- Acme:\tformer employer", "- - [Acme, Beta]"):
            with self.assertRaises(SettingsError):
                parse_settings_text(SETTINGS % ("\n  " + item))

    def test_R4_12_a_malformed_counter_file_blocks_migration(self):
        (self.vault / ".career").mkdir(parents=True)
        for body in ("{bad", "[]"):
            (self.vault / ".career" / "schema.json").write_text(body)
            self.assertTrue(migrate.make_plan(self.ws, self.vault, self.state).blockers, body)

    def test_R4_13_a_negated_applied_cell_does_not_count_as_applied(self):
        import datetime
        row = tracker.Row(5, ["J-009", "Acme", "Eng", "", "", "closed", "", "not applied - deadline 2026-11-01", ""])
        f, *_ = migrate.build_note(row, datetime.date(2026, 12, 18), None, "2026-12-18", datetime.date(2026, 12, 18))
        self.assertNotIn("applied", f)
        self.assertEqual(f["reached"], "found")

    def test_R4_15_a_vault_inside_the_checkout_is_not_written_to(self):
        r = subprocess.run([sys.executable, str(REPO / "career.py"), "next-id", "--home", str(REPO / "examples" / "vault")],
                           capture_output=True, text=True, env={**os.environ, "CAREER_STATE_DIR": str(self.state)})
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("inside the engine checkout", r.stderr)

    def test_R4_17_check_refuses_conflicting_home_and_vault(self):
        v1, v2 = Path(self._td.name) / "a", Path(self._td.name) / "b"
        for v in (v1, v2):
            (v / ".career").mkdir(parents=True)
        r = subprocess.run([sys.executable, str(REPO / "career.py"), "check", "--home", str(v1), "--vault", str(v2)],
                           capture_output=True, text=True, env={**os.environ, "CAREER_STATE_DIR": str(self.state)})
        self.assertNotEqual(r.returncode, 0)

    def test_R4_18_a_directory_given_as_the_posting_still_prints_json(self):
        r = subprocess.run([sys.executable, str(REPO / "career.py"), "check-jd", "--home", str(self.vault), "--json",
                            "--file", str(self.ws)], capture_output=True, text=True,
                           env={**os.environ, "CAREER_STATE_DIR": str(self.state)})
        self.assertEqual(r.returncode, 1)

    def test_R4_20_crlf_checkout_of_a_generated_file_is_not_a_hand_edit(self):
        self.assertEqual(vs._untimed_text("a\r\nb *x · synced 2026*"), vs._untimed_text("a\nb *x · synced 2027*"))

    def test_R4_22_explicit_k_amounts_above_999_are_kept(self):
        self.assertEqual(schema.comp_max_k("$1,100K"), 1100)
        self.assertEqual(schema.comp_max_k("$950K - $1,200K"), 1200)


# ---------------------------------------------------------------- backup
class BackupFix(Tmp):
    def vault(self):
        v = self.tmp / "V"
        shutil.copytree(REPO / "examples" / "vault", v)
        return v

    def cfg(self, v, body):
        (v / ".career").mkdir(exist_ok=True)
        (v / ".career" / "config.toml").write_text(body, encoding="utf-8")

    def test_B26_quoted_booleans_are_refused_not_guessed(self):
        v = self.vault()
        self.cfg(v, '[backup]\nauto_push = "false"\n')
        with self.assertRaises(backup.BackupError):
            backup.load_settings(v)
        self.cfg(v, '[backup]\nauto_commit = "false"\n')
        with self.assertRaises(backup.BackupError):
            backup.load_settings(v)
        self.cfg(v, "[backup]\nauto_commit = true\nauto_push = true\n")
        s = backup.load_settings(v)
        self.assertEqual((s["auto_commit"], s["auto_push"]), (True, True))
        self.cfg(v, "[backup\nbroken")
        with self.assertRaises(backup.BackupError):
            backup.load_settings(v)

    def test_R2_08_broken_config_commits_nothing_and_never_falls_back_to_another_remote(self):
        v = self.vault()
        backup.init_repo(v)
        self.cfg(v, '[backup]\nremote = "private"\nauto_push = "false"\n')
        with self.assertRaises(backup.BackupError):
            backup.run_backup(v)
        self.assertNotEqual(subprocess.run(["git", "-C", str(v), "rev-parse", "--verify", "-q", "HEAD"],
                                           capture_output=True).returncode, 0)        # no commit was made

    def test_R4_02_backup_refuses_a_floor_in_the_shared_config(self):
        v = self.vault()
        self.cfg(v, "[filters]\ncomp_floor = 177\n[backup]\nauto_push = true\n")
        with self.assertRaises(backup.BackupError):
            backup.load_settings(v)

    def test_R2_09_build_output_in_history_is_refused(self):
        for p in ("Resume/out/a.md", "Resume/a.pdf", ".obsidian/workspace.json", "Resume/latex-out/a.tex", "x.docx"):
            self.assertTrue(backup._forbidden(p), p)
        self.assertFalse(backup._forbidden("Resume/latex-templates/a.tex"))

    def test_B25_evidence_and_ingest_log_anywhere_are_forbidden(self):
        for p in ("evidence/J-001/flags.md", "x/evidence/a.md", "ingest-log.md", ".career/ingest-log.md",
                  "vaults/abc/jd-evidence/J-001/flags.md", ".career/ingest-state.json"):
            self.assertTrue(backup._forbidden(p), p)
        self.assertFalse(backup._forbidden("Ingest Log.md"))
        gi = (REPO / "templates" / "vault" / ".gitignore").read_text(encoding="utf-8")
        self.assertIn("evidence/", gi)
        self.assertIn("ingest-log.md", gi)

    def test_M31_a_configured_remote_that_does_not_exist_is_an_error(self):
        v = self.vault()
        backup.init_repo(v)
        self.cfg(v, '[backup]\nremote = "private"\n')
        subprocess.run(["git", "-C", str(v), "remote", "add", "origin", "https://example.invalid/x.git"], check=True)
        with self.assertRaises(backup.BackupError):
            backup._remote(v, backup.load_settings(v))

    def test_M30_dry_run_lists_every_candidate_path(self):
        v = self.vault()
        backup.init_repo(v)
        res = backup.Result()
        backup._commit(v, "m", False, res)
        self.assertTrue(any("Jobs/" in l for l in res.lines), res.lines)


if __name__ == "__main__":
    unittest.main()
