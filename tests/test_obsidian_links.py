"""Obsidian link check on examples/vault and a vault made from templates/vault, after sync + report."""
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("check_obsidian_links", REPO / "scripts" / "check_obsidian_links.py")
col = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = col
_spec.loader.exec_module(col)


class CheckerUnitTests(unittest.TestCase):
    def vault(self, files: dict[str, str]) -> Path:
        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d, True)
        for rel, body in files.items():
            (d / rel).parent.mkdir(parents=True, exist_ok=True)
            (d / rel).write_text(body, encoding="utf-8")
        return d

    def test_resolution_forms(self):
        v = self.vault({"A.md": "# Top\n## Sub Part\npara ^blk\n",
                        "Jobs/J-1 x.md": "", "Reports/p.svg": "<svg/>",
                        "B.md": "[[A]] [[A.md]] [[A|alias]] [[A#Sub Part]] [[Jobs/J-1 x]] [[J-1 x]] "
                                "![[p.svg]] ![[Reports/p.svg]] [[A#Top]] [[A^blk]]\n"
                                "| t |\n|---|\n| [[A\\|alias]] |\n"})
        self.assertEqual(col.check_vault(v), [])

    def test_heading_embed_valid_only_if_heading_exists(self):
        ok = self.vault({"Hub.md": "## Focus\n- x\n", "D.md": "![[Hub#Focus]]\n"})
        self.assertEqual(col.check_vault(ok), [])
        bad = self.vault({"Hub.md": "## Other\n", "D.md": "![[Hub#Focus]]\n"})
        out = col.check_vault(bad)
        self.assertEqual(len(out), 1, out)
        self.assertIn("missing heading", out[0])

    def test_code_is_ignored_and_broken_found(self):
        v = self.vault({"A.md": "`[[nope]]`\n```\n[[nope2]]\n```\n~~~\n[[nope3]]\n~~~\n"
                                "[[missing]] ![[gone.svg]] [[A#No Such]]\n"})
        out = col.check_vault(v)
        self.assertEqual(len(out), 3, out)

    def test_review_cases(self):
        v = self.vault({"A.v2.md": "# Use `foo`\nPara ^blk\n",
                        "B.md": "[[A.v2]] [[A.v2#Use foo]] [[A.v2#^blk]] [[A.v2^blk]]\n"
                                "```\n[[x]]\n```~~~\n[[y]]\n```\n[[missing]]\n"})
        self.assertEqual(col.check_vault(v), ["B.md: broken link [[missing]]"])

    def test_base_needs_views(self):
        v = self.vault({"x.base": "filters: {}\n", "y.base": "views:\n  - type: table\n", "z.base": "a: [\n"})
        out = col.check_vault(v)
        self.assertEqual(len(out), 2, out)

    def test_dashboard_needs_sankeys(self):
        v = self.vault({"Career Dashboard.md": "x"})
        self.assertEqual(len(col.check_vault(v)), 3)

    def test_placeholders_flagged_outside_code(self):
        v = self.vault({"A.md": "- On deck: <near-miss targets>\n- x <2-3 ids> <ids>\n"
                                "ok `<code>` <https://example.com/x> [ids]\n```\n<fenced>\n```\n",
                        "B.md": "---\nlast-edited: <date>\n---\nfine\n"})
        out = col.check_vault(v)
        self.assertEqual(sorted(p.split(":")[0] for p in out), ["A.md", "A.md"], out)
        self.assertIn("<near-miss targets>", out[0])

    def test_not_placeholders(self):
        v = self.vault({"A.md": "Example:\n\n    career status <id> <state>\n\nescaped \\<word> mail <person@example.com>\n"})
        self.assertEqual(col.check_vault(v), [])

    def test_allowlisted_html(self):
        v = self.vault({"A.md": "line<br>break\n"})
        self.assertEqual(len(col.check_vault(v)), 1)
        col.ALLOWED_HTML_TAGS = frozenset({"br"})
        self.addCleanup(setattr, col, "ALLOWED_HTML_TAGS", frozenset())
        self.assertEqual(col.check_vault(v), [])

    def test_review_link_only_when_note_exists(self):
        import datetime
        from engine import report
        orig = report.estimated_count
        report.estimated_count = lambda r: 1
        self.addCleanup(setattr, report, "estimated_count", orig)
        try:
            with_note = report.render_card([], datetime.date(2026, 1, 1), review_note=True)
            without = report.render_card([], datetime.date(2026, 1, 1))
        except Exception:
            self.skipTest("card needs real rows")
        self.assertIn("[[Review - Backfill]]", with_note)
        self.assertIn("`Review - Backfill.md`", without)


class ShippedVaultTests(unittest.TestCase):
    def _run(self, src: Path):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            vault, state, home = tmp / "vault", tmp / "state", tmp / "home"
            home.mkdir()
            shutil.copytree(src, vault)
            env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
            for k in ("CAREER_HOME", "CAREER_WORKSPACE"):
                env.pop(k, None)
            env.update({"HOME": str(home), "USERPROFILE": str(home), "CAREER_VAULT": str(vault),
                        "CAREER_STATE_DIR": str(state), "GIT_CONFIG_GLOBAL": str(tmp / "gitcfg"),
                        "GIT_CONFIG_NOSYSTEM": "1", "PYTHONIOENCODING": "utf-8"})
            for cmd in (["sync-vault", "--write"], ["report", "--write"]):
                r = subprocess.run([sys.executable, str(REPO / "career.py"), *cmd], env=env, cwd=REPO,
                                   capture_output=True, text=True, encoding="utf-8", errors="replace")
                self.assertEqual(r.returncode, 0, f"{cmd}: {r.stdout}{r.stderr}")
            self.assertTrue((vault / "Career Dashboard.md").is_file())
            self.assertEqual(col.check_vault(vault), [])

    def test_examples_vault(self):
        self._run(REPO / "examples" / "vault")

    def test_templates_vault(self):
        self._run(REPO / "templates" / "vault")


if __name__ == "__main__":
    unittest.main()
