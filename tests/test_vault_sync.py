"""Tests for engine.vault_sync (plan D5 / task 1.4)."""
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from engine import vault_sync as vs  # noqa: E402
from engine.settings import parse_settings_text  # noqa: E402

FIXTURE_TRACKER = REPO / "examples" / "workspace" / "jobs" / "tracker.md"

SETTINGS = ("```yaml\ndream_companies:\n  - Example Cloud Co\nnever_work_for: []\n"
            "tier_overrides:\n  Broken Table Co: hold\n```")


def make_workspace(tmp: Path) -> tuple[Path, Path]:
    ws = tmp / "ws"
    (ws / "jobs").mkdir(parents=True)
    (ws / "jobs" / "tracker.md").write_text(FIXTURE_TRACKER.read_text(encoding="utf-8"))
    vault = tmp / "vault"
    (vault / "Companies").mkdir(parents=True)
    (vault / "Career Settings.md").write_text(
        "---\nlast-edited: never\n---\n# Career Settings\n\n```yaml\n" +
        SETTINGS.removeprefix("```yaml\n").removesuffix("```") + "```", encoding="utf-8")
    (vault / "Companies" / "Example Cloud Co.md").write_text(
        "---\ncompany: Example Cloud Co\n---\n# Example Cloud Co\n\n## About\nFictional.\n\n"
        "## Why me\nAdjacent depth only.\n\n"
        "## Application record\n| Date | Role (ID) | Variant | Status | Outcome |\n|---|---|---|---|---|\n"
        "| *(none yet)* | | | | |\n", encoding="utf-8")
    return ws, vault


def ctx_for(ws: Path, vault: Path) -> vs.SyncContext:
    # use the module-level loader but point settings at our synthetic vault
    return vs.load_context(ws, vault)


class VaultSyncTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        tmp = Path(self._tmp.name)
        self.ws, self.vault = make_workspace(tmp)
        self.ctx = ctx_for(self.ws, self.vault)

    def tearDown(self):
        self._tmp.cleanup()

    # ---- pure renderers ------------------------------------------------------
    def test_footnote_contains_tracker_hash12(self):
        fn = vs.footnote(self.ctx.tracker_hash)
        self.assertIn(f"tracker sha256:{self.ctx.tracker_hash[:12]}", fn)

    def test_redaction_backstop(self):
        # sample PII is composed from fragments so the committed source contains
        # nothing scannable by the repo's own pre-commit hooks (D10)
        email = "jane" + "@" + "secretcorp.example"
        phone = "555" + "-" + "010" + "-" + "9999"  # reserved fictional range
        path = "C:" + "/Users" + "/who/ever"
        dirty = f"ping {email} or {path} about {phone}"
        clean = vs.redact(dirty)
        self.assertNotIn("@", clean)
        self.assertNotIn(phone, clean)
        self.assertNotIn("/Users", clean)

    def test_comp_max_parsing(self):
        self.assertEqual(vs.comp_max_k("$205–231K + options"), 231.0)
        self.assertEqual(vs.comp_max_k("TBD (not posted)"), None)

    def test_classify_captured_pending_excluded(self):
        captured, pending, excluded = vs.classify(self.ctx.rows, self.ctx.settings)
        ids_cap = [r.id for r in captured]
        # J-002: dream tier, employer URL, posted comp -> captured and FIRST in queue
        self.assertEqual(ids_cap[0], "J-002")
        for jid in ("J-001", "J-003", "J-006", "J-022", "J-024"):
            self.assertIn(jid, ids_cap)
        # only the comp-TBD row stays pending (its tier is 'hold')
        self.assertEqual([r.id for r in pending], ["J-007"])
        # J-004 is excluded (consulting; status excluded)
        self.assertIn("J-004", [r.id for r in excluded])

    def test_conflict_copy_detection(self):
        self.assertTrue(vs.is_conflict_copy(Path("Career Hub - TAYLOR-DESKTOP.md")))
        self.assertTrue(vs.is_conflict_copy(Path("Career Reference (1).md")))
        self.assertFalse(vs.is_conflict_copy(Path("Slack - Salesforce.md")))
        self.assertFalse(vs.is_conflict_copy(Path("Career Hub.md")))

    def test_dream_tier_sorts_first(self):
        caps, _, _ = vs.classify(self.ctx.rows, self.ctx.settings)
        self.assertEqual(caps[0].company, "Example Cloud Co")

    def test_dashboard_renders_and_redacts(self):
        out = vs.render_dashboard(self.ctx, {"Example Cloud Co", "Acme Rocket Works"})
        self.assertIn("# Career Dashboard", out)
        self.assertIn("[[Example Cloud Co]]", out)
        self.assertIn("## Application queue", out)
        users_path = "C:" + "/Users"
        for bad in ("@", users_path):
            self.assertNotIn(bad, out)

    def test_pipeline_sections(self):
        out = vs.render_pipeline(self.ctx, set())
        self.assertIn("## Canonical ATS captured", out)
        self.assertIn("## Canonical pending", out)
        self.assertIn("## Excluded", out)

    def test_company_block_wraps_and_is_replaceable(self):
        row = [r for r in self.ctx.rows if r.id == "J-002"][0]
        self.assertTrue(row)  # J-002 has rows for Example Cloud Co
        block = vs.render_company_block(self.ctx, "Example Cloud Co")
        self.assertTrue(block.startswith(vs.BEGIN))
        note = (self.vault / "Companies" / "Example Cloud Co.md").read_text("utf-8")
        new_text, what = vs.apply_company_block(note, block)
        self.assertEqual(what, "wrapped")
        self.assertIn(vs.BEGIN, new_text)
        # second application replaces, not doubles
        again, what2 = vs.apply_company_block(new_text, block)
        self.assertEqual(what2, "updated")
        self.assertEqual(again.count(vs.BEGIN), 1)

    def test_company_without_rows_keeps_noneyet_row(self):
        block = vs.render_company_block(self.ctx, "Empty Rocket Works")
        self.assertIn("| *(none yet)* |", block)

    def test_add_owner_frontmatter(self):
        note = "---\ncompany: Example Cloud Co\n---\n# X\n"
        new, added = vs.add_owner_frontmatter(note, set())
        self.assertTrue(added)
        self.assertIn("owner: user", new)

    # ---- file layer ----------------------------------------------------------
    def test_dry_run_default_then_write_and_hand_edit_detection(self):
        log = []
        vs.sync(self.ctx, write=False, log=log)
        self.assertFalse((self.vault / "Career Dashboard.md").exists())
        vs.sync(self.ctx, write=True, log=log)
        dash = self.vault / "Career Dashboard.md"
        self.assertTrue(dash.exists())
        ledger = json.loads((self.ws / "jobs" / ".vault-sync.json").read_text("utf-8"))
        self.assertIn(
            "Career Dashboard.md",
            ledger["vaults"][str(self.vault.resolve())]["files"])
        # hand-edit the generated file outside the sync -> next dry-run must SKIP it
        dash.write_text("# Career Dashboard\nhand-edited\n", encoding="utf-8", newline="\n")
        log2 = []
        vs.sync(self.ctx, write=True, log=log2)
        self.assertTrue(any(l.startswith("SKIP Career Dashboard.md") for l in log2))
        self.assertIn("hand-edited", dash.read_text("utf-8"))  # untouched

    def test_settings_file_never_written(self):
        before = (self.vault / "Career Settings.md").read_bytes()
        vs.sync(self.ctx, write=True, log=None)
        vs.sync_companies(self.ctx, write=True, log=None)
        self.assertEqual(before, (self.vault / "Career Settings.md").read_bytes())

    def test_conflict_copy_reported(self):
        (self.vault / "Career Hub - TAYLOR-DESKTOP.md").write_text("x", encoding="utf-8")
        (self.vault / "Slack - Salesforce.md").write_text("x", encoding="utf-8")
        log = []
        vs.sync(self.ctx, write=False, log=log)
        self.assertTrue(any("CONFLICT-COPY" in l and "Career Hub - TAYLOR-DESKTOP.md" in l for l in log))
        self.assertFalse(any("Slack - Salesforce.md" in l for l in log))

    def test_staleness_check(self):
        vs.sync(self.ctx, write=True, log=None)
        self.assertFalse(vs.staleness(self.vault, self.ctx.tracker_hash))
        self.assertTrue(vs.staleness(self.vault, "deadbeefcafe"))

    def test_ingest_log_mirror_redacts(self):
        sample = ("# Ingest Log\n- thread forwarded from jane" + "@" +
                  "secretcorpx.io about role abc\n")
        (self.ws / "jobs" / "ingest-log.md").write_text(sample, encoding="utf-8",
                                                        newline="\n")
        out = vs.render_ingest_log(self.ctx)
        self.assertNotIn("@", out)


if __name__ == "__main__":
    unittest.main()
