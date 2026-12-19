"""Tests for engine.migrate / `career migrate` (example workspace + fictional fixtures only)."""
import contextlib
import io
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

import career  # noqa: E402
from engine import jobnote, migrate, schema  # noqa: E402

EXAMPLE = REPO / "examples" / "workspace"


def run(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = career.main(["migrate", *argv])
    return rc, out.getvalue(), err.getvalue()


def tree(root: Path):
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())


class MigrateCase(unittest.TestCase):
    @staticmethod
    def evidence_rel(vault):
        from engine.paths import Home
        h = Home(vault, "vault", Path("/s"))
        return h.evidence_dir.relative_to("/s").as_posix()

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        t = Path(self._td.name).resolve()  # expand Windows 8.3 short names (RUNNER~1)
        self.ws = t / "ws"
        shutil.copytree(EXAMPLE, self.ws)
        # extra fixture bits: state json, evidence, canary, offers, unknown folder, legacy script
        (self.ws / "jobs" / "ingest-state.json").write_text('{"seen": []}')
        (self.ws / "jobs" / "jd-evidence").mkdir()
        (self.ws / "jobs" / "jd-evidence" / "J-001.html").write_text("<p>raw</p>")
        (self.ws / "jobs" / "canary-phrases.txt").write_text("fictional-canary\n")
        (self.ws / "jobs" / ".vault-sync.json").write_text("{}")
        (self.ws / "offers").mkdir()
        (self.ws / "offers" / "acme.md").write_text("fictional offer")
        (self.ws / "linkedin").mkdir()
        (self.ws / "linkedin" / "x.md").write_text("x")
        (self.ws / "out").mkdir()
        (self.ws / "out" / "r.pdf").write_bytes(b"%PDF")
        (self.ws / "resume" / "build.py").write_text("print(1)")
        self.vault, self.state = t / "vault", t / "state"
        self.args = ["--from", str(self.ws), "--to", str(self.vault), "--state-dir", str(self.state)]

    def snapshot(self):
        return tree(self.ws), {p: (self.ws / p).read_bytes() for p in tree(self.ws)}


class TestDryRun(MigrateCase):
    def test_dry_run_writes_nothing_and_prints_counts(self):
        before = self.snapshot()
        rc, out, _ = run(*self.args)
        self.assertEqual(rc, 0)
        self.assertFalse(self.vault.exists())
        self.assertFalse(self.state.exists())
        self.assertEqual(before, self.snapshot())
        self.assertIn("tracker rows: 9", out)
        self.assertIn("job notes  : create 9", out)
        self.assertIn("rows without a url : 1 (J-004)", out)
        self.assertIn("linkedin/", out)                      # unrecognised, listed
        self.assertIn("build.py (legacy script", out)
        self.assertIn("backfill review rows: 9", out)   # no git history: every row without a labelled found date needs one


class TestWrite(MigrateCase):
    def setUp(self):
        super().setUp()
        rc, self.out, _ = run(*self.args, "--write")
        self.assertEqual(rc, 0)

    def test_notes_are_valid_and_complete(self):
        idx = jobnote.build_index(self.vault / "Jobs", strict=True)
        self.assertEqual(sorted(n.id for n in idx.notes),
                         ["J-001", "J-002", "J-003", "J-004", "J-005", "J-006", "J-007", "J-022", "J-024"])
        self.assertEqual(idx.problems, [])
        n = idx.by_id("J-003")
        self.assertEqual(n.fields["status"], "applied")
        self.assertEqual(n.fields["reached"], "applied")
        self.assertEqual(n.fields["applied"].endswith("-12-02"), True)
        self.assertLessEqual(n.fields["found"], n.fields["applied"])
        self.assertNotIn("outcome", n.fields)
        self.assertEqual(n.fields["comp_max_k"], 240)
        self.assertEqual(n.fields["url"], "https://gh.example.com/rocket/eng-42")
        self.assertEqual(idx.by_id("J-001").fields["reached"], "found")
        self.assertIn("Live-verified Dec 1", idx.by_id("J-001").body)
        self.assertEqual(idx.by_id("J-004").fields.get("url"), None)
        li = idx.by_id("J-022").fields["sightings"]
        self.assertIn("https://www.linkedin.com/jobs/view/4458902275", li)

    def test_files_land_in_the_right_homes(self):
        v, s = set(tree(self.vault)), set(tree(self.state))
        self.assertIn("Resume/resume-source.md", v)
        self.assertIn("Resume/tailored/_cloud.md", v)
        self.assertIn("Resume/out/r.pdf", v)
        self.assertIn(".career/canary-phrases.txt", v)
        self.assertNotIn("Resume/build.py", v)
        self.assertEqual(json.loads((self.vault / ".career/schema.json").read_text())["next_id"], 25)
        # floor, offers, agent state: local only
        for rel in ("career.toml", "ingest-state.json", "ingest-log.md", self.evidence_rel(self.vault) + "/J-001.html", "offers/acme.md"):
            self.assertIn(rel, s)
        self.assertIn("comp_floor", (self.state / "career.toml").read_text())
        blob = "".join((self.vault / p).read_text(errors="ignore") for p in v if p.endswith((".md", ".toml", ".json", ".txt")))
        self.assertNotIn("comp_floor", blob)
        self.assertNotIn("fictional offer", blob)
        self.assertFalse(any("vault-sync" in p or "ingest-state" in p for p in v))
        self.assertIn("max_pages", (self.vault / ".career/config.toml").read_text())

    def test_review_list(self):
        text = (self.vault / "Review - Backfill.md").read_text()
        for jid in ("J-002", "J-003"):     # a link that resolves: the real file name, shown as the id
            stem = next((self.vault / "Jobs").glob(f"{jid} *.md")).stem
            self.assertIn(f"[[{stem}|{jid}]]", text)
        self.assertIn("found date unknown", text)

    def test_workspace_untouched(self):
        self.assertEqual(tree(self.ws).count("jobs/tracker.md"), 1)
        self.assertEqual((self.ws / "jobs" / "tracker.md").read_bytes(), (EXAMPLE / "jobs" / "tracker.md").read_bytes())

    def test_idempotent_rerun(self):
        before = (tree(self.vault), tree(self.state))
        rc, out, _ = run(*self.args, "--write")
        self.assertEqual(rc, 0)
        self.assertIn("nothing to do", out)
        self.assertIn("create 0, already migrated 9", out)
        self.assertEqual(before, (tree(self.vault), tree(self.state)))

    def test_changed_row_or_edited_note_is_reported_not_overwritten(self):
        note = next((self.vault / "Jobs").glob("J-002*"))
        edited = note.read_text().replace("status: tailored", "status: applied")
        note.write_text(edited)
        tr = self.ws / "jobs" / "tracker.md"
        tr.write_text(tr.read_text().replace("Dream company", "Dream company, changed"))
        rc, out, _ = run(*self.args, "--write")
        self.assertEqual(rc, 0)
        self.assertIn("J-002: the source row changed", out)
        self.assertEqual(note.read_text(), edited)

    def test_undo_removes_only_unedited(self):
        stamp = [p.name for p in (self.vault / ".career" / "migration").iterdir()][0]
        note = next((self.vault / "Jobs").glob("J-001*"))
        note.write_text(note.read_text() + "\nmy own prose\n")
        rc, out, _ = run("--to", str(self.vault), "--undo", stamp)
        self.assertEqual(rc, 0)
        self.assertIn("KEPT (edited since)", out)
        self.assertTrue(note.exists())
        left = [p for p in tree(self.vault) if not p.startswith(".career/migration")]
        self.assertEqual(left, [note.relative_to(self.vault).as_posix()])
        self.assertEqual(tree(self.state), [])
        # a kept file keeps the manifest, so a re-run can finish once the file is dealt with
        rc, out, _ = run("--to", str(self.vault), "--undo", stamp)
        self.assertIn("KEPT (edited since)", out)
        note.unlink()
        rc, out, _ = run("--to", str(self.vault), "--undo", stamp)
        self.assertIn("complete", out)
        self.assertFalse((self.vault / ".career" / "migration").exists())
        rc, out, err = run("--to", str(self.vault), "--undo", stamp)
        self.assertNotEqual(rc, 0)

    def test_undo_then_migrate_again(self):
        stamp = [p.name for p in (self.vault / ".career" / "migration").iterdir()][0]
        run("--to", str(self.vault), "--undo", stamp)
        rc, out, err = run(*self.args, "--write")
        self.assertEqual(rc, 0, err)
        self.assertEqual(len(list((self.vault / "Jobs").glob("J-*.md"))), 9)


class TestGuards(MigrateCase):
    def test_vault_inside_workspace_refused(self):
        rc, _, err = run("--from", str(self.ws), "--to", str(self.ws / "v"), "--state-dir", str(self.state))
        self.assertEqual(rc, 2)

    def test_state_dir_inside_vault_refused(self):
        rc, _, err = run("--from", str(self.ws), "--to", str(self.vault), "--state-dir", str(self.vault / "s"))
        self.assertEqual(rc, 2)
        self.assertIn("outside the vault", err)

    def test_not_a_workspace(self):
        rc, _, err = run("--from", str(self.state), "--to", str(self.vault), "--state-dir", str(self.state / "x"))
        self.assertEqual(rc, 2)

    def test_tracker_errors_block_write(self):
        tr = self.ws / "jobs" / "tracker.md"
        tr.write_text(tr.read_text().replace("| J-007 |", "\n| J-007 |", 1))
        rc, out, err = run(*self.args, "--write")
        self.assertEqual(rc, 2)
        self.assertFalse(self.vault.exists())

    def test_existing_resume_file_is_kept(self):
        (self.vault / "Resume").mkdir(parents=True)
        (self.vault / "Resume" / "resume-source.md").write_text("mine")
        rc, out, _ = run(*self.args, "--write")
        self.assertEqual(rc, 0)
        self.assertEqual((self.vault / "Resume" / "resume-source.md").read_text(), "mine")
        self.assertIn("differs, kept destination: vault:Resume/resume-source.md", out)


class TestMoreGuards(MigrateCase):
    def test_same_destination_from_two_sources(self):
        (self.ws / "resume" / "out").mkdir()
        (self.ws / "resume" / "out" / "r.pdf").write_bytes(b"%PDF")      # same bytes as out/r.pdf
        (self.ws / "resume" / "out" / "z.pdf").write_bytes(b"A")
        (self.ws / "out" / "z.pdf").write_bytes(b"B")                     # differing twin
        rc, out, err = run(*self.args, "--write")
        self.assertEqual(rc, 0, err)
        self.assertIn("two different sources", out)
        self.assertEqual((self.vault / "Resume/out/r.pdf").read_bytes(), b"%PDF")


class TestNoLinksAnywhere(MigrateCase):
    """One blanket rule: any symlink under / at / above a root makes migrate and undo refuse."""

    def link(self, where: Path, target: Path):
        where.parent.mkdir(parents=True, exist_ok=True)
        where.symlink_to(target)

    def assert_refused(self, *argv, expect_path: Path):
        before = (self.snapshot(), tree(self.vault) if self.vault.exists() else None,
                  tree(self.state) if self.state.exists() else None)
        rc, _, err = run(*argv)
        self.assertEqual(rc, 2, err)
        self.assertIn("symlink/junction", err)
        self.assertIn(str(expect_path), err)
        after = (self.snapshot(), tree(self.vault) if self.vault.exists() else None,
                 tree(self.state) if self.state.exists() else None)
        self.assertEqual(before, after)

    def test_each_root_nested_and_dry_run_too(self):
        elsewhere = self.ws.parent / "elsewhere"
        elsewhere.mkdir()
        (elsewhere / "f.md").write_text("x")
        for root_name in ("ws", "vault", "state"):
            with self.subTest(root=root_name):
                root = getattr(self, root_name)
                root.mkdir(exist_ok=True)
                lk = root / "deep" / "er" / "link.md"
                self.link(lk, elsewhere / "f.md")
                for extra in ([], ["--write"]):
                    self.assert_refused(*self.args, *extra, expect_path=lk)
                lk.unlink()
                shutil.rmtree(root / "deep")
                if root_name != "ws":
                    root.rmdir()

    def test_link_at_the_root_itself(self):
        real = self.ws.parent / "real_vault"
        real.mkdir()
        self.vault.symlink_to(real)
        self.assert_refused(*self.args, expect_path=self.vault)
        self.assert_refused(*self.args, "--write", expect_path=self.vault)

    def test_link_along_the_root_path(self):
        real = self.ws.parent / "real_parent"
        real.mkdir()
        parent_link = self.ws.parent / "parent_link"
        parent_link.symlink_to(real)
        args = ["--from", str(self.ws), "--to", str(parent_link / "vault"), "--state-dir", str(self.state)]
        self.assert_refused(*args, "--write", expect_path=parent_link)

    def test_link_to_a_directory_inside_workspace(self):
        self.link(self.ws / "resume" / "alias", self.ws / "jobs")
        self.assert_refused(*self.args, "--write", expect_path=self.ws / "resume" / "alias")

    def test_undo_refuses_when_a_link_appears_later(self):
        rc, _, _ = run(*self.args, "--write")
        self.assertEqual(rc, 0)
        stamp = [p.name for p in (self.vault / ".career" / "migration").iterdir()][0]
        for root in (self.vault, self.state, self.ws):
            with self.subTest(root=root.name):
                lk = root / "late-link"
                self.link(lk, self.ws.parent)
                rc, _, err = run("--to", str(self.vault), "--undo", stamp)
                self.assertEqual(rc, 2, err)
                self.assertIn(str(lk), err)
                self.assertTrue((self.vault / "Resume" / "resume-source.md").exists())
                lk.unlink()
        rc, out, _ = run("--to", str(self.vault), "--undo", stamp)
        self.assertEqual(rc, 0)

    def test_undo_refuses_redirected_vault_and_state(self):
        run(*self.args, "--write")
        stamp = [p.name for p in (self.vault / ".career" / "migration").iterdir()][0]
        moved = self.vault.parent / "moved"
        self.vault.rename(moved)
        self.vault.symlink_to(moved)
        rc, _, err = run("--to", str(self.vault), "--undo", stamp)
        self.assertEqual(rc, 2)
        self.assertEqual(len(tree(moved)) > 0, True)


class TestGuardEdges(MigrateCase):
    def test_dotdot_in_root_refused(self):
        rc, _, err = run("--from", str(self.ws), "--to", str(self.vault.parent / "x" / ".." / "vault"), "--state-dir", str(self.state))
        self.assertEqual(rc, 2)
        self.assertIn("..", err)

    def test_undo_dotdot_vault_refused(self):
        rc, _, err = run("--to", str(self.vault.parent / "x" / ".." / "vault"), "--undo", "20260101T000000Z")
        self.assertEqual(rc, 2)
        self.assertIn("..", err)

    def test_default_state_dir_is_the_engines(self):
        from engine import paths
        self.assertIs(career.paths.default_state_dir, paths.default_state_dir)

    def test_repeat_undo_still_checks_links(self):
        run(*self.args, "--write")
        stamp = [p.name for p in (self.vault / ".career" / "migration").iterdir()][0]
        run("--to", str(self.vault), "--undo", stamp)
        (self.state).mkdir(exist_ok=True)
        (self.state / "l").symlink_to(self.ws)
        rc, _, err = run("--to", str(self.vault), "--undo", stamp)
        self.assertEqual(rc, 2)

    def test_unreadable_dir_fails_closed(self):
        import os
        if os.name == "nt" or os.geteuid() == 0:
            self.skipTest("permissions not enforceable here")
        d = self.ws / "resume" / "locked"
        d.mkdir()
        d.chmod(0)
        self.addCleanup(lambda: d.chmod(0o755))
        rc, _, err = run(*self.args)
        self.assertEqual(rc, 2)
        self.assertIn("cannot inspect", err)


class TestGitDates(unittest.TestCase):
    def test_first_seen_from_history(self):
        import subprocess
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            (ws / "jobs").mkdir()
            tr = ws / "jobs" / "tracker.md"
            tr.write_text("| ID | Company |\n|---|---|\n")
            env = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com", "GIT_COMMITTER_NAME": "t",
                   "GIT_COMMITTER_EMAIL": "t@example.com", "GIT_AUTHOR_DATE": "2024-02-01T12:00:00Z",
                   "GIT_COMMITTER_DATE": "2024-02-01T12:00:00Z", "PATH": __import__("os").environ["PATH"]}
            g = lambda *a: subprocess.run(["git", "-C", td, *a], check=True, env=env, capture_output=True)
            g("init", "-q")
            g("add", "-A")
            g("commit", "-q", "-m", "x")
            tr.write_text(tr.read_text() + "| J-001 | Example Co |\n")
            g("add", "-A")
            g("commit", "-q", "-m", "y")
            from datetime import date
            self.assertEqual(migrate._first_seen_by_row(ws).get("J-001"), date(2024, 2, 1))


class TestDates(unittest.TestCase):
    def test_parse(self):
        from datetime import date
        ref = date(2026, 12, 10)
        self.assertEqual(migrate._parse_date("seen 2026-11-03", ref), (date(2026, 11, 3), True))
        self.assertEqual(migrate._parse_date("Live-verified Dec 1", ref), (date(2026, 12, 1), False))
        self.assertEqual(migrate._parse_date("posted Dec 30", date(2026, 1, 10))[0], date(2025, 12, 30))
        self.assertEqual(migrate._parse_date("nothing", ref), (None, False))
        self.assertEqual(migrate._parse_date("Feb 29", date(2024, 1, 1)), (None, False))   # no leap day in 2023

    def test_dangling_link_root_refused(self):
        with tempfile.TemporaryDirectory() as td:
            lk = Path(td) / "dangling"
            lk.symlink_to(Path(td) / "missing")
            with self.assertRaises(migrate.MigrateError):
                migrate.assert_no_links(lk)


if __name__ == "__main__":
    unittest.main()
