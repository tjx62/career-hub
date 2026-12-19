"""P4: path resolution (find_home, state_dir, .career/), vault-layout compose, conflict scan."""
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

from engine import compose as compose_mod  # noqa: E402
from engine import paths  # noqa: E402
from engine import posting_hygiene as ph  # noqa: E402
from engine import vault_sync as vs  # noqa: E402

EXAMPLE = REPO / "examples" / "workspace"
GOLDEN_CLOUD = REPO / "tests" / "golden" / "alex-cloud.md"


def make_vault(root: Path) -> Path:
    """Fictional vault fixture: example resume moved under Resume/, marker .career/."""
    shutil.copytree(EXAMPLE / "resume", root / "Resume")
    (root / ".career").mkdir(parents=True)
    return root


class HomeLayoutTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.tmp = Path(self.td.name)
        self.addCleanup(self.td.cleanup)

    def test_vault_detected_and_paths(self):
        v = make_vault(self.tmp / "V")
        h = paths.as_home(v)
        self.assertTrue(h.is_vault)
        self.assertEqual(h.resume_dir, v / "Resume")
        self.assertEqual(h.out_dir, v / "Resume" / "out")
        self.assertEqual(h.canary_file, v / ".career" / "canary-phrases.txt")
        self.assertNotIn(v, h.state_dir.parents)

    def test_legacy_paths_unchanged(self):
        ws = self.tmp / "ws"
        shutil.copytree(EXAMPLE, ws)
        h = paths.as_home(ws)
        self.assertFalse(h.is_vault)
        self.assertEqual(h.resume_dir, ws / "resume")
        self.assertEqual(h.out_dir, ws / "out")
        self.assertEqual(h.canary_file, ws / "jobs" / "canary-phrases.txt")
        self.assertEqual(h.evidence_dir, ws / "jobs" / "jd-evidence")
        self.assertEqual(h.state_dir, ws / "jobs")

    def test_state_dir_env_override(self):
        with mock.patch.dict(os.environ, {"CAREER_STATE_DIR": str(self.tmp / "st")}):
            self.assertEqual(paths.default_state_dir(), self.tmp / "st")
            self.assertEqual(paths.as_home(make_vault(self.tmp / "V")).evidence_dir,
                             paths.as_home(self.tmp / "V").evidence_dir)
            self.assertEqual(paths.as_home(self.tmp / "V").evidence_dir.name, "jd-evidence")
            self.assertTrue(str(paths.as_home(self.tmp / "V").evidence_dir).startswith(str(self.tmp / "st")))
            w = make_vault(self.tmp / "W")
            self.assertNotEqual(paths.as_home(w).evidence_dir, paths.as_home(self.tmp / "V").evidence_dir)

    def test_config_merge_local_wins(self):
        v = make_vault(self.tmp / "V")
        (v / ".career" / "config.toml").write_text("[engine]\nmax_pages = 3\n", encoding="utf-8")
        st = self.tmp / "st"
        st.mkdir()
        (st / "career.toml").write_text("[filters]\ncomp_floor = 100\n", encoding="utf-8")
        with mock.patch.dict(os.environ, {"CAREER_STATE_DIR": str(st)}):
            cfg = paths.as_home(v).load_config()
        self.assertEqual(cfg["engine"]["max_pages"], 3)
        self.assertEqual(cfg["filters"]["comp_floor"], 100)


class FindHomeTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.tmp = Path(self.td.name)
        self.addCleanup(self.td.cleanup)
        self.env = mock.patch.dict(os.environ, {}, clear=False)
        self.env.start()
        self.addCleanup(self.env.stop)
        os.environ.pop("CAREER_VAULT", None)
        os.environ.pop("CAREER_HOME", None)

    def test_home_flag_no_warning(self):
        v = make_vault(self.tmp / "V")
        with mock.patch("sys.stderr") as err:
            self.assertEqual(paths.find_home(None, str(v)).root, v)
        err.write.assert_not_called()

    def test_workspace_flag_warns(self):
        ws = self.tmp / "ws"; ws.mkdir()
        (ws / "career.toml").write_text("", encoding="utf-8")
        r = subprocess.run([sys.executable, "-c",
                            "import sys; sys.path.insert(0, %r); from engine import paths; "
                            "print(paths.find_home(%r).root)" % (str(REPO), str(ws))],
                           capture_output=True, text=True)
        self.assertEqual(r.stdout.strip(), str(ws))
        self.assertIn("deprecated", r.stderr)

    def test_env_vault_and_deprecated_home(self):
        v = make_vault(self.tmp / "V")
        os.environ["CAREER_VAULT"] = str(v)
        self.assertEqual(paths.find_home().root, v)
        del os.environ["CAREER_VAULT"]
        os.environ["CAREER_HOME"] = str(v)
        self.assertEqual(paths.find_home().root, v)

    def test_walk_up_finds_vault_and_legacy(self):
        v = make_vault(self.tmp / "V")
        deep = v / "Jobs" / "x"; deep.mkdir(parents=True)
        old = Path.cwd()
        try:
            os.chdir(deep)
            h = paths.find_home()
            self.assertEqual((h.root.resolve(), h.layout), (v.resolve(), "vault"))
            ws = self.tmp / "ws"; ws.mkdir(); (ws / "career.toml").write_text("")
            os.chdir(ws)
            self.assertEqual(paths.find_home().layout, "legacy")
        finally:
            os.chdir(old)

    def test_nothing_found_exits(self):
        old = Path.cwd()
        try:
            os.chdir(self.tmp)
            with self.assertRaises(SystemExit):
                paths.find_home()
        finally:
            os.chdir(old)


class VaultComposeTests(unittest.TestCase):
    def test_compose_on_vault_matches_golden(self):
        with tempfile.TemporaryDirectory() as td:
            v = make_vault(Path(td) / "V")
            res = compose_mod.run_compose(v, "cloud", verbose=False)
            self.assertTrue(res["ok"])
            out = v / "Resume" / "out" / "Alex_Example_Cloud_Security.md"
            self.assertEqual(out.read_bytes(), GOLDEN_CLOUD.read_bytes())

    def test_canary_in_dot_career_blocks_compose(self):
        with tempfile.TemporaryDirectory() as td:
            v = make_vault(Path(td) / "V")
            (v / ".career" / "canary-phrases.txt").write_text("# t\nKubernetes\n", encoding="utf-8")
            self.assertEqual(ph.load_canary_phrases(v), ["Kubernetes"])
            with self.assertRaises(SystemExit):
                compose_mod.run_compose(v, "cloud", verbose=False)


class ConflictScanTests(unittest.TestCase):
    def test_scans_whole_tree_but_skips_tool_dirs(self):
        with tempfile.TemporaryDirectory() as td:
            v = Path(td)
            for rel in ["Career Hub - LAPTOP-AB1.md", "Jobs/J-042 Role - LAPTOP-AB1.md",
                        "Resume/tailored/_x (1).md", "Jobs/J-001 Fine.md", ".career/canary-phrases (1).txt",
                        ".obsidian/plugins/a - B-C.md", ".git/x (1).md"]:
                f = v / rel; f.parent.mkdir(parents=True, exist_ok=True); f.write_text("x")
            got = sorted(p.relative_to(v).as_posix() for p in
                         paths.find_conflict_copies(v, vs.is_conflict_copy))
            self.assertEqual(got, [".career/canary-phrases (1).txt", "Career Hub - LAPTOP-AB1.md", "Jobs/J-042 Role - LAPTOP-AB1.md",
                                   "Resume/tailored/_x (1).md"])


class VaultCliTests(unittest.TestCase):
    def test_check_in_vault_reports_nested_conflict_and_compose_works(self):
        with tempfile.TemporaryDirectory() as td:
            v = make_vault(Path(td) / "V")
            (v / "Career Settings.md").write_text(
                "```yaml\ndream_companies: []\nnever_work_for: []\ntier_overrides: {}\n```",
                encoding="utf-8")
            (v / "Jobs").mkdir()
            (v / "Companies").mkdir()
            (v / "Companies" / "Acme - HOST-NAME1.md").write_text("x")
            env = {**os.environ, "CAREER_STATE_DIR": str(Path(td) / "st")}
            r = subprocess.run([sys.executable, str(REPO / "career.py"), "check", "--home", str(v)],
                               capture_output=True, text=True, env=env)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("conflict-copy suspicious: Companies/Acme - HOST-NAME1.md", r.stdout)
            r = subprocess.run([sys.executable, str(REPO / "career.py"), "compose", "cloud",
                                "--home", str(v)], capture_output=True, text=True, env=env)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertTrue((v / "Resume" / "out" / "Alex_Example_Cloud_Security.md").exists())

    def test_job_commands_run_on_vault_layout(self):
        import os
        with tempfile.TemporaryDirectory() as td:
            v = make_vault(Path(td) / "V")
            (v / "Career Settings.md").write_text(
                "```yaml\ndream_companies: []\nnever_work_for: []\ntier_overrides: {}\n```",
                encoding="utf-8")
            env = dict(os.environ, CAREER_STATE_DIR=str(Path(td) / "state"))
            run = lambda *a: subprocess.run([sys.executable, str(REPO / "career.py"), *a,
                                             "--home", str(v)], capture_output=True, text=True, env=env)
            r = run("add", "--company", "Example Co", "--role", "Engineer", "--comp", "$150K",
                    "--lane", "platform", "--url", "https://boards.example.com/x/1")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertTrue(list((v / "Jobs").glob("J-001 *.md")))
            self.assertEqual(run("status", "J-001", "applied").returncode, 0)
            self.assertEqual(run("outcome", "J-001", "withdrew").returncode, 0)
            self.assertTrue((Path(td) / "state" / "locks").exists())


if __name__ == "__main__":
    unittest.main()
