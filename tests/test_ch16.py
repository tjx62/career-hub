"""CH-16: fixes from the switch-over rehearsal (P1 estimated dates, P2 full undo, P4 init, P7 hints)."""
import contextlib
import io
import os
import shutil
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

import career  # noqa: E402
from engine import backup, jobnote, report, vault_sync as vs  # noqa: E402
from tests.test_migrate import MigrateCase, run  # noqa: E402

LEGACY_COMPANY = ("---\ntitle: Example Cloud Co\n---\n# Example Cloud Co\n\n## Application record\n\n"
                  "| Date | Role (ID) | Variant | Status | Outcome |\n|---|---|---|---|---|\n"
                  "| — | old row | | | — |\n\n## Notes\n\nmy own text\n")


def cli(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = career.main(list(argv))
    return rc, out.getvalue(), err.getvalue()


def snap(root: Path):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


class P1EstimatedDates(MigrateCase):
    def setUp(self):
        super().setUp()
        rc, _, _ = run(*self.args, "--write")
        self.assertEqual(rc, 0)

    def test_notes_are_marked_and_valid(self):
        idx = jobnote.build_index(self.vault / "Jobs")
        self.assertEqual(idx.errors + idx.problems, [])
        est = [n for n in idx.notes if n.fields.get("found_estimated") is True]
        self.assertTrue(est)
        self.assertEqual(len(est), sum("found_estimated: true" in p.read_text(encoding="utf-8")
                                       for p in (self.vault / "Jobs").glob("J-*.md")))

    def test_review_note_groups_every_estimate_by_day(self):
        text = (self.vault / "Review - Backfill.md").read_text(encoding="utf-8")
        self.assertIn("## Estimated found dates", text)
        idx = jobnote.build_index(self.vault / "Jobs")
        by_day = {}
        for n in idx.notes:
            if n.fields.get("found_estimated") is True:
                by_day.setdefault(n.fields["found"], []).append(n.id)
        for day, ids in by_day.items():
            line = next(l for l in text.splitlines() if f"**{day}**" in l)
            self.assertIn(f"({len(ids)} job", line)
            for i in ids:
                self.assertIn(f"|{i}]]", line)

    def test_dry_run_lists_days(self):
        shutil.rmtree(self.vault)
        shutil.rmtree(self.state)
        _, out, _ = run(*self.args)
        self.assertIn("estimated found dates, by day", out)

    def test_report_leaves_estimates_out_of_dated_windows(self):
        mk = lambda i, est: vs.Job(id=f"J-00{i}", company="C", role="R", status="matrix", reached="found",
                                   found="2026-12-10", found_estimated=est)
        rows = [mk(1, False), mk(2, True), mk(3, True)]
        today = date(2026, 12, 19)
        self.assertEqual([r.id for r in report.select(rows, today, 30)], ["J-001"])
        self.assertEqual(len(report.select(rows, today, None)), 3)
        card = report.render_card(rows, today)
        self.assertIn("2 jobs with an estimated found date are left out of this window", card)
        self.assertEqual(card.count("left out of this window"), 2)      # 30d and 90d, not All time
        self.assertNotIn("left out", report.render_card([mk(1, False)], today))


class P2FullUndo(MigrateCase):
    def setUp(self):
        super().setUp()
        shutil.copytree(REPO / "templates" / "vault", self.vault)
        (self.vault / "Companies").mkdir()
        (self.vault / "Companies" / "Example Cloud Co.md").write_text(LEGACY_COMPANY, encoding="utf-8")
        p = mock.patch.dict(os.environ, {"CAREER_STATE_DIR": str(self.state)})
        p.start()
        self.addCleanup(p.stop)
        self.before = snap(self.vault)
        rc, _, _ = run(*self.args, "--write")
        self.assertEqual(rc, 0)
        self.stamp = next((self.vault / ".career" / "migration").iterdir()).name

    def sync(self):
        rc, out, err = cli("sync-vault", "--home", str(self.vault), "--write")
        self.assertEqual(rc, 0, out + err)
        return out

    def test_rehearsal_migrate_sync_undo_is_byte_identical(self):
        self.sync()
        self.assertTrue((self.vault / "Career Dashboard.md").exists())
        self.assertNotEqual((self.vault / "Companies" / "Example Cloud Co.md").read_text(encoding="utf-8"), LEGACY_COMPANY)
        self.sync()      # a second sync of its own output must not lose the original
        rc, out, _ = run("--to", str(self.vault), "--undo", self.stamp)
        self.assertEqual(rc, 0, out)
        self.assertIn("complete", out)
        self.assertEqual(snap(self.vault), self.before)
        self.assertEqual(snap(self.state) if self.state.exists() else {}, {})
        self.assertFalse((self.vault / ".career" / "migration").exists())
        self.assertFalse((self.vault / "Reports").exists())

    def test_edited_generated_file_and_unproven_files_are_kept(self):
        self.sync()
        dash = self.vault / "Career Dashboard.md"
        dash.write_text(dash.read_text(encoding="utf-8") + "\nmy dashboard note\n", encoding="utf-8")
        mine = self.vault / "Reports" / "mine.svg"
        mine.write_text("<svg/>", encoding="utf-8")
        rc, out, _ = run("--to", str(self.vault), "--undo", self.stamp)
        self.assertEqual(rc, 0)
        self.assertIn("KEPT (edited since sync-vault): vault:Career Dashboard.md", out)
        self.assertTrue(dash.exists() and mine.exists())
        self.assertFalse((self.vault / "Ingest Log.md").exists())
        self.assertTrue((self.vault / ".career" / "migration" / self.stamp / "manifest.json").exists())

    def test_without_a_ledger_nothing_generated_is_removed(self):
        self.sync()
        (self.state / ".vault-sync.json").unlink()
        run("--to", str(self.vault), "--undo", self.stamp)
        self.assertTrue((self.vault / "Career Dashboard.md").exists())

    def test_skeleton_file_sync_did_not_create_is_left(self):
        base = self.vault / "Jobs" / "Jobs.base"
        self.assertTrue(base.exists())
        self.sync()
        run("--to", str(self.vault), "--undo", self.stamp)
        self.assertTrue(base.exists())
        self.assertEqual(snap(self.vault), self.before)


class UndoGuards(P2FullUndo):
    def test_sync_that_predates_the_migration_is_not_reversed(self):
        self.sync()                                   # synced BEFORE the second migration run
        dash = (self.vault / "Career Dashboard.md").read_bytes()
        comp = (self.vault / "Companies" / "Example Cloud Co.md").read_bytes()
        (self.ws / "resume" / "extra.md").write_text("one more fictional file\n", encoding="utf-8")
        rc, _, _ = run(*self.args, "--write")
        self.assertEqual(rc, 0)
        stamp2 = max(p.name for p in (self.vault / ".career" / "migration").iterdir())
        self.assertNotEqual(stamp2, self.stamp)
        _, out, _ = run("--to", str(self.vault), "--undo", stamp2)
        self.assertIn("left (synced before the migration): vault:Career Dashboard.md", out)
        self.assertFalse((self.vault / "Resume" / "extra.md").exists())
        self.assertEqual((self.vault / "Career Dashboard.md").read_bytes(), dash)
        self.assertEqual((self.vault / "Companies" / "Example Cloud Co.md").read_bytes(), comp)
        self.assertTrue((self.state / ".vault-sync.json").exists())

    def test_later_sync_of_a_pre_synced_vault_is_reversed_where_provable(self):
        self.sync()
        comp_path = self.vault / "Companies" / "Example Cloud Co.md"
        comp0 = comp_path.read_bytes()
        (self.ws / "resume" / "extra.md").write_text("one more fictional file\n", encoding="utf-8")
        run(*self.args, "--write")
        stamp2 = max(p.name for p in (self.vault / ".career" / "migration").iterdir())
        # a job note added after the second migration, then a sync that rewrites everything
        note = next((self.vault / "Jobs").glob("J-001*"))
        note.write_text(note.read_text(encoding="utf-8").replace("status: matrix", "status: tailored", 1), encoding="utf-8")
        self.sync()
        self.assertNotEqual(comp_path.read_bytes(), comp0)
        _, out, _ = run("--to", str(self.vault), "--undo", stamp2)
        self.assertIn("restored (as it was when migrated): vault:Companies/Example Cloud Co.md", out)
        self.assertEqual(comp_path.read_bytes(), comp0)
        self.assertIn("run sync-vault --write to refresh it", out)
        self.assertTrue((self.vault / "Career Dashboard.md").exists())

    def test_user_prose_added_after_migration_survives_undo(self):
        self.sync()
        comp_path = self.vault / "Companies" / "Example Cloud Co.md"
        (self.ws / "resume" / "extra.md").write_text("one more fictional file\n", encoding="utf-8")
        run(*self.args, "--write")
        stamp2 = max(p.name for p in (self.vault / ".career" / "migration").iterdir())
        comp_path.write_text(comp_path.read_text(encoding="utf-8") + "\nMy own research on this company.\n", encoding="utf-8")
        note = next((self.vault / "Jobs").glob("J-001*"))
        note.write_text(note.read_text(encoding="utf-8").replace("status: matrix", "status: tailored", 1), encoding="utf-8")
        self.sync()
        _, out, _ = run("--to", str(self.vault), "--undo", stamp2)
        self.assertIn("KEPT (changed outside sync-vault after the migration)", out)
        self.assertIn("My own research on this company.", comp_path.read_text(encoding="utf-8"))
        self.assertTrue((self.vault / ".career" / "migration" / stamp2 / "manifest.json").exists())

    def test_baseline_is_recorded_from_an_existing_ledger(self):
        import json
        m = json.loads((self.vault / ".career" / "migration" / self.stamp / "manifest.json").read_text(encoding="utf-8"))
        self.assertIn("sync_baseline", m)
        self.assertEqual(m["sync_baseline"], {})            # no ledger existed before this migration

    def test_old_manifest_without_baseline_leaves_sync_output_alone(self):
        import json
        self.sync()
        man = self.vault / ".career" / "migration" / self.stamp / "manifest.json"
        m = json.loads(man.read_text(encoding="utf-8"))
        del m["sync_baseline"]
        man.write_text(json.dumps(m), encoding="utf-8")
        _, out, _ = run("--to", str(self.vault), "--undo", self.stamp)
        self.assertIn("does not record the sync state", out)
        self.assertTrue((self.vault / "Career Dashboard.md").exists())

    def test_retry_after_partial_undo_does_not_flag_restored_files(self):
        note = next((self.vault / "Jobs").glob("J-001*"))
        note.write_text(note.read_text(encoding="utf-8") + "\nmine\n", encoding="utf-8")
        _, out, _ = run("--to", str(self.vault), "--undo", self.stamp)
        self.assertIn("restored: vault:.career/schema.json", out)
        note.unlink()
        _, out, _ = run("--to", str(self.vault), "--undo", self.stamp)
        self.assertNotIn("KEPT", out)
        self.assertIn("complete", out)
        self.assertEqual(snap(self.vault), self.before)


class P4BackupInit(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.vault = Path(td.name) / "Career"
        shutil.copytree(REPO / "examples" / "vault", self.vault)
        self.noid = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull,
                     "GIT_AUTHOR_NAME": "", "GIT_COMMITTER_NAME": "",
                     "GIT_AUTHOR_EMAIL": "x@example.com", "GIT_COMMITTER_EMAIL": "x@example.com",
                     "CAREER_STATE_DIR": str(Path(td.name) / "state")}

    def test_no_identity_fails_before_touching_anything(self):
        with mock.patch.dict(os.environ, self.noid):
            rc, out, err = cli("backup", "--init", "--home", str(self.vault))
        self.assertEqual(rc, 1)
        self.assertEqual(len(err.strip().splitlines()), 1)
        self.assertIn("config user.name", err)
        self.assertIn("config user.email", err)
        self.assertFalse((self.vault / ".git").exists())
        self.assertFalse((self.vault / ".gitignore").exists())

    def test_rerun_after_fixing_identity_and_again(self):
        with mock.patch.dict(os.environ, self.noid):
            self.assertEqual(cli("backup", "--init", "--home", str(self.vault))[0], 1)
            backup._git(self.vault, "init", "-q")      # as the one-line fix says
            backup._git(self.vault, "config", "user.name", "T")
            backup._git(self.vault, "config", "user.email", "t@example.com")
            backup._git(self.vault, "config", "commit.gpgsign", "false")
        with mock.patch.dict(os.environ, {**self.noid, "GIT_AUTHOR_NAME": "", "GIT_COMMITTER_NAME": ""}):
            for k in ("GIT_AUTHOR_NAME", "GIT_COMMITTER_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_EMAIL"):
                os.environ.pop(k)
            rc, out, err = cli("backup", "--init", "--no-push", "--home", str(self.vault))
            self.assertEqual(rc, 0, err)
            rc, out, _ = cli("backup", "--init", "--no-push", "--home", str(self.vault))     # safe to re-run
            self.assertEqual(rc, 0)
            self.assertIn("already a git repo", out)
            self.assertIn("nothing to commit", out)

    @unittest.skipIf(sys.platform == "win32", "needs POSIX bash and an empty git identity")
    def test_fix_line_is_valid_shell(self):
        import subprocess
        with mock.patch.dict(os.environ, self.noid):
            msg = backup.check_identity(self.vault)
        cmd = msg.split("fix: ", 1)[1]
        self.assertEqual(subprocess.run(["bash", "-n", "-c", cmd]).returncode, 0)

    @unittest.skipIf(sys.platform == "win32", "Windows git derives an identity from the account")
    def test_identity_only_in_a_parent_repo_does_not_count(self):
        parent = self.vault.parent / "parent"
        parent.mkdir()
        backup._git(parent, "init", "-q")
        backup._git(parent, "config", "user.name", "P")
        backup._git(parent, "config", "user.email", "p@example.com")
        inner = parent / "Career"
        shutil.move(str(self.vault), inner)
        # useConfigOnly: macOS git would otherwise derive a name from the account
        only = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "user.useConfigOnly", "GIT_CONFIG_VALUE_0": "true"}
        with mock.patch.dict(os.environ, {**self.noid, **only}):
            for k in ("GIT_AUTHOR_NAME", "GIT_COMMITTER_NAME"):
                os.environ.pop(k)
            self.assertIsNotNone(backup.check_identity(inner))
            self.assertFalse((inner / ".git").exists())

    def test_plain_backup_checks_identity_before_staging(self):
        with mock.patch.dict(os.environ, self.noid):
            backup._git(self.vault, "init", "-q")
            shutil.copyfile(backup.TEMPLATE_GITIGNORE, self.vault / ".gitignore")
            rc, _, err = cli("backup", "--no-push", "--home", str(self.vault))
            self.assertEqual(rc, 1)
            self.assertIn("config user.name", err)
            self.assertEqual(backup._git(self.vault, "diff", "--cached", "--name-only").stdout.strip(), "")


class P7NextSteps(MigrateCase):
    def test_migrate_write_ends_with_next_step_and_check_says_how_to_clear_stale(self):
        shutil.copytree(REPO / "templates" / "vault", self.vault)
        with mock.patch.dict(os.environ, {"CAREER_STATE_DIR": str(self.state)}):
            rc, out, _ = run(*self.args, "--write")
            tail = out.split("written (undo")[-1]
            self.assertIn("sync-vault --home", tail)
            self.assertIn("--write", tail)
            self.assertIn("career.py check --home", tail)
            rc, out, _ = cli("check", "--home", str(self.vault))
            self.assertIn("not generated yet (run sync-vault --write", out)
            cli("sync-vault", "--home", str(self.vault), "--write")
            note = next((self.vault / "Jobs").glob("J-001*"))
            note.write_text(note.read_text(encoding="utf-8") + "\nedit\n", encoding="utf-8")
            rc, out, _ = cli("check", "--home", str(self.vault))
            self.assertEqual(rc, 3)
            self.assertIn("STALE (run sync-vault --write, then check)", out)


if __name__ == "__main__":
    unittest.main()
