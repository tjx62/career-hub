"""Every `python career.py <cmd> ...` shown in user-facing docs names a real subcommand and real flags,
and no example uses the deprecated --workspace."""
import re
import shlex
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

import career  # noqa: E402

# Historical records keep whatever was true when they were written.
HISTORICAL = {"docs/onboarding-test.md"}
CMD = re.compile(r"python career\.py\b([^`\n]*)")


def doc_files() -> list[Path]:
    out = [REPO / "README.md", REPO / "AGENTS.md", REPO / "CLAUDE.md"]
    out += sorted((REPO / "docs").glob("*.md"))
    out += sorted((REPO / "docs" / "intake").rglob("*.md"))
    for sub in ("templates", "examples", "skills"):
        out += sorted(p for p in (REPO / sub).rglob("*.md"))
    return [p for p in out if p.is_file() and p.relative_to(REPO).as_posix() not in HISTORICAL]


def doc_commands(text: str) -> list[list[str]]:
    """Token lists (after `career.py`) for each command line; prose after a comment/arrow/ellipsis is cut."""
    text = re.sub(r"\\\n\s*", " ", text)      # join backslash-continued lines
    cmds = []
    for m in CMD.finditer(text):
        rest = re.split(r"\s+#\s|\s+->|\s+…|\.\.\.|\s+\(", m.group(1))[0].strip()
        rest = rest.replace("\\", " ")
        try:
            toks = shlex.split(rest)
        except ValueError:
            continue
        toks = [t for t in toks if t != "|"]
        if toks and re.match(r"[a-z][a-z-]*$", toks[0]):
            cmds.append(toks)
    return cmds


class DocCommandsExist(unittest.TestCase):
    def setUp(self):
        self.parser = career.build_parser()
        sub = next(a for a in self.parser._actions if a.choices and isinstance(a.choices, dict))
        self.subs = sub.choices

    def test_commands_and_flags_exist(self):
        seen = 0
        for f in doc_files():
            for toks in doc_commands(f.read_text(encoding="utf-8")):
                where = f"{f.relative_to(REPO)}: python career.py {' '.join(toks)}"
                self.assertIn(toks[0], self.subs, f"unknown subcommand in {where}")
                flags = {o for a in self.subs[toks[0]]._actions for o in a.option_strings}
                for t in toks[1:]:
                    if t.startswith("--"):
                        self.assertIn(t.split("=")[0], flags, f"unknown flag {t} in {where}")
                        self.assertNotEqual(t, "--workspace", f"deprecated --workspace in {where}")
                seen += 1
        self.assertGreater(seen, 20, "parsed suspiciously few doc commands")

    def test_continuation_lines_are_validated(self):
        got = doc_commands("python career.py add --company X \\\n    --lane y --bogus\n")
        self.assertEqual(got, [["add", "--company", "X", "--lane", "y", "--bogus"]])

    def test_extractor_finds_inline_and_fenced(self):
        got = doc_commands("run `python career.py add --company X --force` then\n    python career.py sync-vault --write  # x\n")
        self.assertEqual(got, [["add", "--company", "X", "--force"], ["sync-vault", "--write"]])


class SkillIsChecked(unittest.TestCase):
    def test_skill_files_are_in_the_scan_and_well_formed(self):
        files = {p.relative_to(REPO).as_posix() for p in doc_files()}
        self.assertIn("skills/career-hub/SKILL.md", files)
        text = (REPO / "skills/career-hub/SKILL.md").read_text(encoding="utf-8")
        self.assertTrue(text.startswith("---\nname: career-hub\ndescription: "))
        cmds = {t[0] for t in doc_commands(text)}
        for needed in ("check", "add", "check-jd", "sync-vault", "backup", "status", "outcome", "compose"):
            self.assertIn(needed, cmds)
        self.assertNotIn("--workspace", text.replace("deprecated `--workspace`", ""))


class GuideNoteHint(unittest.TestCase):
    def test_check_flags_retired_terms_only(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            v = Path(d)
            (v / "Apply Workflow.md").write_text("run it against jobs/tracker.md\n", encoding="utf-8")
            (v / "Find Jobs.md").write_text("clean\n", encoding="utf-8")
            self.assertEqual(career.retired_terms_in_guides(v), [("Apply Workflow.md", ["tracker.md"])])
        for sub in ("templates/vault", "examples/vault"):
            self.assertEqual(career.retired_terms_in_guides(REPO / sub), [], sub)


if __name__ == "__main__":
    unittest.main()
