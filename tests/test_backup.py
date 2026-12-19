"""P7: `career backup` — vault-as-git-repo commit/push, allowlist template, never forced."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

import career  # noqa: E402
from engine import backup  # noqa: E402

ENV = {"GIT_AUTHOR_NAME": "T", "GIT_AUTHOR_EMAIL": "t@example.com",
       "GIT_COMMITTER_NAME": "T", "GIT_COMMITTER_EMAIL": "t@example.com",
       "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}


def git(cwd, *a):
    return subprocess.run(["git", "-C", str(cwd), *a], capture_output=True, text=True,
                          env={**os.environ, **ENV}, check=True).stdout


def make_vault(root: Path) -> Path:
    shutil.copytree(REPO / "examples" / "vault", root)
    return root


class BackupTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.tmp = Path(self.td.name)
        self.addCleanup(self.td.cleanup)
        p = mock.patch.dict(os.environ, {**ENV, "CAREER_STATE_DIR": str(self.tmp / "state")})
        p.start()
        self.addCleanup(p.stop)
        self.vault = make_vault(self.tmp / "Career")

    def init(self):
        backup.init_repo(self.vault)
        git(self.vault, "config", "commit.gpgsign", "false")

    def tracked(self):
        return git(self.vault, "ls-files").splitlines()

    def test_refuses_without_repo_or_gitignore(self):
        with self.assertRaises(backup.BackupError):
            backup.run_backup(self.vault)
        git(self.vault, "init", "-q")   # a repo but no allowlist: fail closed
        with self.assertRaises(backup.BackupError):
            backup.run_backup(self.vault)

    def test_parent_repo_is_never_used(self):
        git(self.tmp, "init", "-q")
        (self.tmp / ".gitignore").write_text("")
        with self.assertRaises(backup.BackupError):
            backup.run_backup(self.vault)
        self.assertEqual(git(self.tmp, "ls-files").strip(), "")

    def test_init_installs_template_and_adds_no_remote(self):
        lines = backup.init_repo(self.vault)
        self.assertTrue((self.vault / ".git").is_dir())
        self.assertEqual((self.vault / ".gitignore").read_text(),
                         (REPO / "templates" / "vault" / ".gitignore").read_text())
        self.assertEqual(git(self.vault, "remote").strip(), "")
        self.assertTrue(any("none added" in l for l in lines))

    def test_commit_excludes_private_and_generated(self):
        self.init()
        (self.vault / "career.toml").write_text("[filters]\ncomp_floor = 1\n")
        (self.vault / "Offers").mkdir()
        (self.vault / "Offers" / "o.md").write_text("offer")
        (self.vault / "Private").mkdir()
        (self.vault / "Private" / "p.md").write_text("x")
        (self.vault / ".career").mkdir(exist_ok=True)
        (self.vault / ".career" / "ingest-state.json").write_text("{}")
        (self.vault / ".career" / "ats-board-state.json").write_text("{}")
        (self.vault / "Resume" / "out").mkdir(parents=True, exist_ok=True)
        (self.vault / "Resume" / "out" / "r.pdf").write_bytes(b"%PDF")
        (self.vault / "Resume" / "out" / "r.md").write_text("x")
        (self.vault / "Reports").mkdir(exist_ok=True)
        (self.vault / "Reports" / "a.svg").write_text("<svg/>")
        (self.vault / ".career" / "migration" / "x").mkdir(parents=True)
        (self.vault / ".career" / "migration" / "x" / "manifest.json").write_text("{}")
        (self.vault / ".obsidian").mkdir()
        (self.vault / ".obsidian" / "workspace.json").write_text("{}")
        res = backup.run_backup(self.vault)
        self.assertTrue(res.committed)
        files = self.tracked()
        for bad in ("career.toml", "Offers/o.md", "Private/p.md", ".career/ingest-state.json",
                    ".career/ats-board-state.json", "Resume/out/r.pdf", "Resume/out/r.md",
                    ".obsidian/workspace.json", ".career/migration/x/manifest.json"):
            self.assertNotIn(bad, files)
        self.assertTrue(any(f.startswith("Jobs/J-001 ") for f in files))
        self.assertIn("Reports/a.svg", files)   # the dashboard embeds it; the phone needs it
        self.assertIn("Career Settings.md", files)
        self.assertIn(".career/schema.json", files)
        self.assertIn("Resume/resume-source.md", files)

    def test_hyphenated_job_note_is_kept(self):
        self.init()
        (self.vault / "Jobs" / "J-099 Acme - Cloud-Security Engineer - Platform.md").write_text("x")
        backup.run_backup(self.vault)
        self.assertIn("Jobs/J-099 Acme - Cloud-Security Engineer - Platform.md", self.tracked())

    def test_weak_gitignore_is_refused(self):
        git(self.vault, "init", "-q")
        (self.vault / ".gitignore").write_text("")
        with self.assertRaises(backup.BackupError):
            backup.run_backup(self.vault)
        (self.vault / ".gitignore").write_text("*\n!*/\n!*.md\n")   # allows Offers/*.md etc.
        with self.assertRaises(backup.BackupError):
            backup.run_backup(self.vault)
        self.assertEqual(git(self.vault, "ls-files").strip(), "")

    def test_forbidden_file_in_history_blocks_even_if_untracked_now(self):
        self.init()
        (self.vault / "career.toml").write_text("x")
        git(self.vault, "add", "-f", "career.toml")
        git(self.vault, "commit", "-q", "-m", "oops")
        git(self.vault, "rm", "-q", "--cached", "career.toml")
        with self.assertRaises(backup.BackupError) as cm:
            backup.run_backup(self.vault)
        self.assertIn("history", str(cm.exception))

    def test_nested_private_dirs_are_forbidden(self):
        for f in ("nested/Offers/o.md", "a/b/Private/p.md", "x/jd-evidence/J-1/flags.json",
                  "sub/career.toml", ".career/migration/t/manifest.json"):
            self.assertTrue(backup._forbidden(f), f)
        for f in ("Jobs/J-001 Acme - Role.md", "Resume/resume-source.md", "Companies/Private Co.md"):
            self.assertFalse(backup._forbidden(f), f)

    def test_unfinished_merge_in_a_worktree_is_refused(self):
        self.init()
        backup.run_backup(self.vault)
        wt = self.tmp / "wt"
        git(self.vault, "worktree", "add", "-q", "-b", "other", str(wt))
        gp = git(wt, "rev-parse", "--git-path", "MERGE_HEAD").strip()
        (wt / gp).write_text(git(wt, "rev-parse", "HEAD"))
        self.assertTrue((wt / ".git").is_file())
        with self.assertRaises(backup.BackupError):
            backup.run_backup(wt)

    def test_unfinished_merge_is_refused(self):
        self.init()
        backup.run_backup(self.vault)
        (self.vault / ".git" / "MERGE_HEAD").write_text(git(self.vault, "rev-parse", "HEAD"))
        (self.vault / "Jobs" / "J-077 A - B.md").write_text("<<<<<<<")
        with self.assertRaises(backup.BackupError):
            backup.run_backup(self.vault)
        self.assertNotIn("Jobs/J-077 A - B.md", self.tracked())

    def test_tracked_forbidden_file_aborts(self):
        self.init()
        (self.vault / "career.toml").write_text("x")
        git(self.vault, "add", "-f", "career.toml")
        with self.assertRaises(backup.BackupError):
            backup.run_backup(self.vault)

    def test_second_run_is_a_noop(self):
        self.init()
        backup.run_backup(self.vault)
        res = backup.run_backup(self.vault)
        self.assertFalse(res.committed)
        n = len(git(self.vault, "log", "--oneline").splitlines())
        self.assertEqual(n, 1)

    def test_dry_run_changes_nothing(self):
        self.init()
        res = backup.run_backup(self.vault, write=False)
        self.assertFalse(res.committed)
        self.assertEqual(self.tracked(), [])

    def test_push_to_bare_remote_and_never_forces(self):
        self.init()
        bare = self.tmp / "remote.git"
        git(self.tmp, "init", "-q", "--bare", str(bare))
        git(self.vault, "remote", "add", "origin", str(bare))
        git(self.vault, "checkout", "-q", "-b", "main")
        res = backup.run_backup(self.vault)
        self.assertTrue(res.pushed, res.lines)
        self.assertEqual(git(bare, "rev-parse", "main").strip(), git(self.vault, "rev-parse", "HEAD").strip())
        # remote moves ahead (as if from the phone): our push is rejected and never forced
        other = self.tmp / "phone"
        git(self.tmp, "clone", "-q", str(bare), str(other))
        git(other, "config", "commit.gpgsign", "false")
        git(other, "checkout", "-q", "-B", "main", "origin/main")
        (other / "Phone.md").write_text("note")
        git(other, "add", "-A")
        git(other, "commit", "-q", "-m", "phone")
        git(other, "push", "-q", "origin", "main")
        remote_head = git(bare, "rev-parse", "main").strip()
        (self.vault / "Local.md").write_text("n")
        res = backup.run_backup(self.vault)
        self.assertTrue(res.committed)
        self.assertFalse(res.pushed)
        self.assertFalse(res.ok)
        self.assertEqual(git(bare, "rev-parse", "main").strip(), remote_head)   # untouched

    def test_push_argv_has_no_force(self):
        self.init()
        git(self.vault, "remote", "add", "origin", str(self.tmp / "nowhere.git"))
        seen = []
        real = backup._git

        def spy(vault, *a, **k):
            seen.append(a)
            return real(vault, *a, **k)
        with mock.patch.object(backup, "_git", spy):
            backup.run_backup(self.vault)
        pushes = [a for a in seen if a[0] == "push"]
        self.assertEqual(len(pushes), 1)
        for a in pushes[0]:
            self.assertFalse(a.startswith("-f") or a.startswith("--force") or a.startswith("+"), a)

    def test_no_remote_means_local_only(self):
        self.init()
        res = backup.run_backup(self.vault)
        self.assertTrue(any("no remote" in l for l in res.lines))
        self.assertTrue(res.ok)

    def test_auto_commit_follows_engine_write_and_respects_config(self):
        self.init()
        backup.run_backup(self.vault)
        (self.vault / "Jobs" / "J-050 Acme - New.md").write_text("x")
        backup.auto_commit(self.vault, "career: add J-050")
        self.assertEqual(git(self.vault, "log", "-1", "--format=%s").strip(), "career: add J-050")
        (self.vault / ".career" / "config.toml").write_text("[backup]\nauto_commit = false\n")
        (self.vault / "Jobs" / "J-051 Acme - Other.md").write_text("x")
        backup.auto_commit(self.vault, "career: add J-051")
        self.assertEqual(git(self.vault, "log", "-1", "--format=%s").strip(), "career: add J-050")

    def test_auto_commit_noop_when_not_a_repo_and_never_raises(self):
        backup.auto_commit(self.vault, "x")          # no .git: silent no-op
        backup.auto_commit(None, "x")
        (self.vault / ".git").write_text("gitdir: /nonexistent")   # broken repo: must not raise
        backup.auto_commit(self.vault, "x")

    def test_cli_add_commits(self):
        self.init()
        backup.run_backup(self.vault)
        rc = career.main(["add", "--home", str(self.vault), "--company", "Example Cloud Co",
                          "--role", "Brand New Role", "--comp", "$150-180K", "--lane", "cloud",
                          "--url", "https://boards.example.com/ecc/brand-new-1"])
        self.assertEqual(rc, 0)
        msg = git(self.vault, "log", "-1", "--format=%s").strip()
        self.assertTrue(msg.startswith("career: add J-"), msg)
        self.assertEqual(git(self.vault, "status", "--porcelain").strip(), "")

    def test_cli_backup_command(self):
        rc = career.main(["backup", "--home", str(self.vault), "--init", "--no-push"])
        self.assertEqual(rc, 0)
        self.assertTrue((self.vault / ".git").is_dir())
        self.assertEqual(career.main(["backup", "--home", str(self.vault), "--dry-run"]), 0)

    def test_cli_init_dry_run_previews(self):
        self.assertEqual(career.main(["backup", "--home", str(self.vault), "--init", "--dry-run"]), 0)
        self.assertFalse((self.vault / ".git").exists())


class TemplateTests(unittest.TestCase):
    def test_template_denies_private_names(self):
        txt = (REPO / "templates" / "vault" / ".gitignore").read_text()
        for needle in ("career.toml", "Offers/", "Private/", "*-state.json", "jd-evidence/",
                       ".vault-sync.json", ".obsidian/"):
            self.assertIn(needle, txt)


if __name__ == "__main__":
    unittest.main()
