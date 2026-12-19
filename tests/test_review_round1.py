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


class Tmp(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.tmp = Path(self._td.name)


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
        self.assertIn("not understood", (self.vault / "Review - Backfill.md").read_text(encoding="utf-8"))
        self.assertIn("not understood", out)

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

        def spy(dest, data):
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
        real_open = os.fdopen

        def boom(fd, *a, **k):
            os.close(fd)
            raise OSError("disk full")
        with mock.patch.object(os, "link", side_effect=OSError("no hard links")), \
                mock.patch.object(os, "fdopen", boom):
            with self.assertRaises(OSError):
                migrate._install(dest, b"data")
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

    def test_B10_two_processes_cannot_both_update_the_same_revision(self):
        jid = self.add()
        note = jobnote.build_index(self.vault / "Jobs").by_id(jid)
        script = (
            "import sys; sys.path.insert(0, %r)\n"
            "from engine import jobnote, tracker_ops as ops\n"
            "from pathlib import Path\n"
            "try:\n"
            "    ops.set_status(Path(%r), %r, sys.argv[1])\n"
            "    print('ok')\n"
            "except Exception as e:\n"
            "    print('refused', type(e).__name__)\n") % (str(REPO), str(self.vault), jid)
        procs = [subprocess.Popen([sys.executable, "-c", script, st], stdout=subprocess.PIPE, text=True)
                 for st in ("tailored", "applied")]
        outs = [p.communicate()[0].strip() for p in procs]
        self.assertTrue(all(o in ("ok", "refused ConflictError", "refused OpsError") for o in outs), outs)
        n = jobnote.build_index(self.vault / "Jobs").by_id(jid)
        self.assertIn(n.fields["status"], ("tailored", "applied"))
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
        text = "# Co\n\n## Application record\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n## More\nx\n"
        new, what = vs.apply_company_block(text, f"{vs.BEGIN}\nX\n{vs.END}")
        self.assertEqual(what, "wrapped")
        self.assertNotIn("| 1 | 2 |", new)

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

    def test_M26_pipe_in_a_company_note_name_never_becomes_a_link_target(self):
        j = vs.Job(id="J-001", company="A | B", role="r", stem="J-001 A | B - r")
        self.assertEqual(j.link, "J-001")

    def test_M17_company_notes_for_different_non_latin_names_do_not_match(self):
        row = vs.Job(id="J-001", company="東京", role="r")
        self.assertEqual(vs._company_link(row, {"大阪"}), "東京")
        self.assertEqual(vs._company_link(row, {"東京"}), "[[東京]]")


# ---------------------------------------------------------------- backup
class BackupFix(Tmp):
    def vault(self):
        v = self.tmp / "V"
        shutil.copytree(REPO / "examples" / "vault", v)
        return v

    def cfg(self, v, body):
        (v / ".career").mkdir(exist_ok=True)
        (v / ".career" / "config.toml").write_text(body, encoding="utf-8")

    def test_B26_quoted_booleans_do_not_enable_auto_push(self):
        v = self.vault()
        self.cfg(v, '[backup]\nauto_push = "false"\n')
        s = backup.load_settings(v)
        self.assertFalse(s["auto_push"])
        self.assertFalse(s["auto_commit"])
        self.cfg(v, '[backup]\nauto_commit = "false"\n')
        self.assertFalse(backup.load_settings(v)["auto_commit"])
        self.cfg(v, "[backup]\nauto_commit = true\nauto_push = true\n")
        self.assertEqual((backup.load_settings(v)["auto_commit"], backup.load_settings(v)["auto_push"]), (True, True))
        self.cfg(v, "[backup\nbroken")
        self.assertEqual(backup.load_settings(v), {"auto_commit": False, "auto_push": False, "remote": None})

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
