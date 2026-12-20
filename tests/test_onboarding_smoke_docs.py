"""Fails if a `python career.py ...` command in docs/onboarding.md is not run by the smoke test."""
import importlib.util
import re
import shlex
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def _smoke():
    spec = importlib.util.spec_from_file_location("onboarding_smoke", REPO / "scripts" / "onboarding_smoke.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def doc_commands(text: str) -> list[str]:
    """`python career.py ...` lines inside fenced code blocks, trailing `# comment` removed."""
    cmds, fenced = [], False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            fenced = not fenced
            continue
        if fenced and line.startswith("python career.py"):
            cmds.append(re.sub(r"\s+#\s.*$", "", line).strip())
    return cmds


class OnboardingSmokeCoverage(unittest.TestCase):
    def test_every_doc_command_is_in_the_smoke_test(self):
        text = (REPO / "docs" / "onboarding.md").read_text(encoding="utf-8")
        cmds = doc_commands(text)
        self.assertTrue(cmds, "parsed no commands from docs/onboarding.md")
        covered = {s.doc for s in _smoke().STEPS if s.doc}
        missing = [c for c in cmds if c not in covered and "<" not in c]
        self.assertEqual(missing, [], "docs/onboarding.md commands not covered by scripts/onboarding_smoke.py "
                                      "(add a Step with doc=<exact command>): %s" % missing)

    def test_step_arguments_are_what_the_doc_says(self):
        for s in _smoke().STEPS:
            if s.doc:
                self.assertEqual(shlex.split(s.doc)[:2], ["python", "career.py"], s.doc)
                self.assertEqual(shlex.split(s.doc)[2:], s.args, "smoke step runs different args than its doc line")

    def test_doc_mentions_smoke_test(self):
        text = (REPO / "docs" / "onboarding.md").read_text(encoding="utf-8")
        self.assertIn("scripts/onboarding_smoke.py", text)

    def test_smoke_doc_entries_exist_in_docs(self):
        text = (REPO / "docs" / "onboarding.md").read_text(encoding="utf-8")
        stale = [s.doc for s in _smoke().STEPS if s.doc and s.doc not in text]
        self.assertEqual(stale, [], "smoke steps cite doc commands that are no longer in the docs")


if __name__ == "__main__":
    unittest.main()
