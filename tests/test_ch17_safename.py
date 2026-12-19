"""CH-17: safe note file names on Windows and phones (fictional fixtures only)."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from engine import jobnote, rename_unsafe, safename  # noqa: E402
from engine import vault_sync as vs  # noqa: E402


class SafeStem(unittest.TestCase):
    def test_each_illegal_character(self):
        for ch in '<>:"/\\|?*':
            out = safename.safe_stem(f"Acme{ch}Works")
            self.assertTrue(safename.is_safe_stem(out), ch)
            self.assertNotIn(ch, out)
            self.assertTrue(out.startswith("Acme") and out.endswith("Works"), (ch, out))

    def test_readable(self):
        self.assertEqual(safename.safe_stem("Re:Build Manufacturing"), "Re-Build Manufacturing")
        self.assertEqual(safename.safe_stem("Acme: Rockets"), "Acme - Rockets")
        self.assertEqual(safename.safe_stem("Why? Co"), "Why Co")
        self.assertEqual(safename.safe_stem("Fine Name"), "Fine Name")

    def test_control_chars_and_trailing(self):
        self.assertEqual(safename.safe_stem("Ac\x00me\x1f Co"), "Ac me Co")
        self.assertEqual(safename.safe_stem("Acme Co. . "), "Acme Co")
        self.assertEqual(safename.safe_stem("???"), "_")
        self.assertEqual(safename.safe_stem("Re\ue03aBuild"), "Re-Build")      # WSL private-use form

    def test_reserved(self):
        for n in ("CON", "nul", "Aux", "PRN", "COM1", "LPT9", "con.txt"):
            out = safename.safe_stem(n)
            self.assertFalse(safename.is_reserved(out), (n, out))
            self.assertTrue(out.upper().startswith(n.split(".")[0].upper()))
        self.assertEqual(safename.safe_stem("Console"), "Console")
        self.assertEqual(safename.safe_stem("CON"), "CON_")

    def test_is_safe(self):
        self.assertTrue(safename.is_safe_stem("Acme Rocket Works"))
        self.assertFalse(safename.is_safe_stem("Re:Build"))
        self.assertIn(":", safename.unsafe_reason("Re:Build"))
        self.assertIsNone(safename.unsafe_reason("Fine"))

    def test_job_note_filename_uses_it(self):
        fn = jobnote.note_filename("J-042", "Re:Build Manufacturing", "Eng/Sec: Lead")
        self.assertTrue(safename.is_safe_filename(fn), fn)
        self.assertNotIn(":", fn)


class Matching(unittest.TestCase):
    def test_safe_and_original_match(self):
        self.assertTrue(vs.company_matches("Re:Build Manufacturing", "Re-Build Manufacturing"))
        self.assertTrue(vs.company_matches("Re:Build Manufacturing", "Re:Build Manufacturing"))
        self.assertTrue(vs.company_matches("CON", "CON_"))
        self.assertFalse(vs.company_matches("Acme", "Acme Rocket Works"))
        self.assertTrue(vs._stem_variants("Re:Build") & vs._stem_variants("Re-Build"))

    def test_company_link(self):
        row = type("R", (), {"company": "Re:Build Manufacturing"})()
        self.assertEqual(vs._company_link(row, {"Re-Build Manufacturing"}), "[[Re-Build Manufacturing]]")


def make_vault(tmp: Path) -> Path:
    v = tmp / "v"
    (v / "Companies").mkdir(parents=True)
    (v / "Jobs").mkdir()
    (v / "Companies" / "Re:Build Manufacturing.md").write_text("# Re:Build\n", encoding="utf-8")
    (v / "Companies" / "Fine Co.md").write_text("# Fine\n", encoding="utf-8")
    (v / "Hub.md").write_text(
        "[[Re:Build Manufacturing]] [[Re:Build Manufacturing|Re]] [[Companies/Re:Build Manufacturing#Notes]] "
        "![[Re:Build Manufacturing]] [[Fine Co]] [[Re:Build Manufacturing\\|tbl]]\r\n", encoding="utf-8", newline="")
    return v


@unittest.skipIf(os.name == "nt", "Windows cannot create files with illegal characters")
class RenameUnsafe(unittest.TestCase):
    def test_plan_dry_run_changes_nothing(self):
        with tempfile.TemporaryDirectory() as t:
            v = make_vault(Path(t))
            plan = rename_unsafe.make_plan(v)
            self.assertEqual([(o.name, n.name) for o, n in plan.renames],
                             [("Re:Build Manufacturing.md", "Re-Build Manufacturing.md")])
            self.assertEqual(plan.links[v / "Hub.md"], 5)
            self.assertTrue((v / "Companies" / "Re:Build Manufacturing.md").exists())

    def test_write_renames_and_updates_links(self):
        with tempfile.TemporaryDirectory() as t:
            v = make_vault(Path(t))
            plan = rename_unsafe.make_plan(v)
            self.assertTrue(rename_unsafe.apply(plan, v)[0])
            self.assertFalse((v / "Companies" / "Re:Build Manufacturing.md").exists())
            self.assertTrue((v / "Companies" / "Re-Build Manufacturing.md").exists())
            hub = (v / "Hub.md").read_bytes().decode("utf-8")
            self.assertNotIn("Re:Build", hub)
            self.assertIn("[[Companies/Re-Build Manufacturing#Notes]]", hub)
            self.assertIn("[[Re-Build Manufacturing\\|tbl]]", hub)
            self.assertIn("[[Fine Co]]", hub)
            self.assertTrue(hub.endswith("\r\n"))           # newline style kept
            self.assertEqual(rename_unsafe.make_plan(v).renames, [])

    def test_collision_is_skipped(self):
        with tempfile.TemporaryDirectory() as t:
            v = make_vault(Path(t))
            (v / "Companies" / "Re-Build Manufacturing.md").write_text("x", encoding="utf-8")
            plan = rename_unsafe.make_plan(v)
            self.assertEqual(plan.renames, [])
            self.assertEqual(len(plan.skipped), 1)

    def test_untracked_destination_is_never_replaced(self):
        with tempfile.TemporaryDirectory() as t:
            v = make_vault(Path(t))
            (v / "Companies" / "Re-Build Manufacturing.md").write_text("mine", encoding="utf-8")
            self.assertEqual(rename_unsafe.make_plan(v).renames, [])
            self.assertEqual((v / "Companies" / "Re-Build Manufacturing.md").read_text(), "mine")

    def test_folder_qualified_links_keep_their_folder(self):
        with tempfile.TemporaryDirectory() as t:
            v = make_vault(Path(t))
            (v / "Hub.md").write_text("[[Archive/Re:Build Manufacturing]] [[Companies/Re:Build Manufacturing]]\n")
            (v / "Archive").mkdir()
            (v / "Archive" / "Re:Build Manufacturing.md").write_text("old", encoding="utf-8")
            plan = rename_unsafe.make_plan(v)
            self.assertEqual(plan.renames, [])          # same bare name in two folders: not safe, reported
            self.assertEqual(len(plan.skipped), 2)
            (v / "Archive" / "Re:Build Manufacturing.md").unlink()
            (v / "Archive" / "Other.md").write_text("x")
            plan = rename_unsafe.make_plan(v)
            rename_unsafe.apply(plan, v)
            hub = (v / "Hub.md").read_text()
            self.assertIn("[[Archive/Re:Build Manufacturing]]", hub)        # no such note: untouched
            self.assertIn("[[Companies/Re-Build Manufacturing]]", hub)

    def test_pipe_and_backslash_names_are_noted(self):
        with tempfile.TemporaryDirectory() as t:
            v = make_vault(Path(t))
            (v / "Companies" / "Acme|Works.md").write_text("x")
            lines = rename_unsafe.format_plan(rename_unsafe.make_plan(v), v)
            self.assertTrue(any(l.startswith("NOTE") and "Acme|Works" in l for l in lines))

    def test_link_conflict_aborts_before_any_rename(self):
        from unittest import mock
        with tempfile.TemporaryDirectory() as t:
            v = make_vault(Path(t))
            plan = rename_unsafe.make_plan(v)
            with mock.patch.object(jobnote, "atomic_write", side_effect=jobnote.ConflictError("x")):
                ok, log = rename_unsafe.apply(plan, v)
            self.assertFalse(ok)
            self.assertTrue((v / "Companies" / "Re:Build Manufacturing.md").exists())
            self.assertEqual(len(rename_unsafe.make_plan(v).renames), 1)

    def test_hint_names_the_fix(self):
        with tempfile.TemporaryDirectory() as t:
            v = make_vault(Path(t))
            (bad,) = rename_unsafe.unsafe_notes(v)
            hint = rename_unsafe.rename_hint(v, bad)
            self.assertIn("Re-Build Manufacturing.md", hint)
            self.assertIn("rename-unsafe", hint)


@unittest.skipIf(os.name == "nt", "Windows cannot create files with illegal characters")
class Cli(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        tmp = Path(self._tmp.name)
        self.v = tmp / "vault"
        shutil.copytree(REPO / "examples" / "vault", self.v)
        (self.v / "Companies" / "Re:Build Manufacturing.md").write_text("# Re:Build\n", encoding="utf-8")
        (self.v / "Companies" / "Example Cloud Co.md").write_text(
            (self.v / "Companies" / "Example Cloud Co.md").read_text(encoding="utf-8")
            + "\nsee [[Re:Build Manufacturing]]\n", encoding="utf-8")
        self.env = {**os.environ, "CAREER_STATE_DIR": str(tmp / "state")}

    def cli(self, *args):
        return subprocess.run([sys.executable, str(REPO / "career.py"), *args, "--home", str(self.v)],
                              capture_output=True, text=True, env=self.env)

    def test_check_warns_with_fix(self):
        r = self.cli("check")
        self.assertIn("[warning] unsafe note name: Companies/Re:Build Manufacturing.md", r.stdout)
        self.assertIn("Re-Build Manufacturing.md", r.stdout)

    def test_dry_run_then_write(self):
        old = self.v / "Companies" / "Re:Build Manufacturing.md"
        r = self.cli("rename-unsafe")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("RENAME Companies/Re:Build Manufacturing.md -> Companies/Re-Build Manufacturing.md", r.stdout)
        self.assertIn("dry-run", r.stdout)
        self.assertTrue(old.exists())
        r = self.cli("rename-unsafe", "--write")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(old.exists())
        self.assertTrue((self.v / "Companies" / "Re-Build Manufacturing.md").exists())
        self.assertIn("[[Re-Build Manufacturing]]",
                      (self.v / "Companies" / "Example Cloud Co.md").read_text(encoding="utf-8"))
        self.assertNotIn("unsafe note name", self.cli("check").stdout)


if __name__ == "__main__":
    unittest.main()
