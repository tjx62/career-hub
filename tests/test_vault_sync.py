"""Tests for engine.vault_sync (plan D5 / P5): job notes in, generated notes out."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from engine import jobnote, paths, vaultkey  # noqa: E402
from engine import vault_sync as vs  # noqa: E402
from engine.settings import parse_settings_text  # noqa: E402

EXAMPLE_VAULT = REPO / "examples" / "vault"
TEMPLATE_VAULT = REPO / "templates" / "vault"
GOLDEN = REPO / "tests" / "golden" / "vault"
FROZEN_NOW = "2026-12-18T09:00:00+00:00"
FROZEN_TODAY = date(2026, 12, 18)


def make_vault(tmp: Path) -> tuple[Path, Path]:
    """Copy the fictional example vault; returns (vault, state_dir)."""
    vault = tmp / "vault"
    shutil.copytree(EXAMPLE_VAULT, vault)
    return vault, tmp / "state"


def load(vault: Path, state: Path) -> vs.SyncContext:
    return vs.load_context(paths.as_home(vault, state))


class VaultSyncTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.vault, self.state = make_vault(Path(self._tmp.name))
        self.ctx = load(self.vault, self.state)
        for name, value in (("now_local", FROZEN_NOW), ("today_local", FROZEN_TODAY)):
            p = mock.patch.object(vs, name, return_value=value)
            p.start()
            self.addCleanup(p.stop)

    # ---- pure renderers ------------------------------------------------------
    def test_footnote_contains_jobs_hash12(self):
        fn = vs.footnote(self.ctx.jobs_hash)
        self.assertIn(f"jobs sha256:{self.ctx.jobs_hash[:12]}", fn)

    def test_jobs_hash_changes_with_any_note(self):
        before = vs.jobs_hash(self.vault / "Jobs")
        note = next((self.vault / "Jobs").glob("J-007 *.md"))
        note.write_text(note.read_text("utf-8") + "\nmore prose\n", encoding="utf-8")
        self.assertNotEqual(before, vs.jobs_hash(self.vault / "Jobs"))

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

    def test_load_reads_every_job_note(self):
        self.assertEqual([j.id for j in self.ctx.rows],
                         ["J-001", "J-002", "J-003", "J-004", "J-005", "J-006", "J-007", "J-008",
                          "J-022", "J-024"])
        j8 = [j for j in self.ctx.rows if j.id == "J-008"][0]
        self.assertEqual((j8.status, j8.reached, j8.outcome), ("closed", "screen", "not-selected"))

    def test_classify_captured_pending_excluded(self):
        captured, pending, excluded = vs.classify(self.ctx.rows, self.ctx.settings)
        ids_cap = [r.id for r in captured]
        # J-002: dream tier, employer URL, posted comp -> captured and FIRST in queue
        self.assertEqual(ids_cap[0], "J-002")
        for jid in ("J-001", "J-003", "J-006", "J-022", "J-024"):
            self.assertIn(jid, ids_cap)
        # only the comp-TBD row stays pending (its tier is 'hold')
        self.assertEqual([r.id for r in pending], ["J-007"])
        # J-004 (status excluded) and J-008 (closed) leave the queue
        self.assertEqual({"J-004", "J-008"}, {r.id for r in excluded})

    def test_never_tier_is_excluded(self):
        settings = parse_settings_text(
            "```yaml\ndream_companies: []\nnever_work_for:\n  - Broken Table Co\n"
            "tier_overrides: {}\n```")
        _, pending, excluded = vs.classify(self.ctx.rows, settings)
        self.assertNotIn("J-007", [r.id for r in pending])
        self.assertIn("J-007", [r.id for r in excluded])

    def test_conflict_copy_detection(self):
        self.assertTrue(vs.is_conflict_copy(Path("Career Hub - LAPTOP-EXAMPLE.md")))
        self.assertTrue(vs.is_conflict_copy(Path("Career Reference (1).md")))
        self.assertFalse(vs.is_conflict_copy(Path("Slack - Salesforce.md")))
        self.assertFalse(vs.is_conflict_copy(Path("Career Hub.md")))

    def test_dashboard_renders_and_redacts(self):
        out = vs.render_dashboard(self.ctx, {"Example Cloud Co", "Acme Rocket Works"})
        self.assertNotIn("# Career Dashboard", out)      # Obsidian shows the file name as the title
        self.assertIn("[[Example Cloud Co]]", out)
        self.assertIn("## Application queue", out)
        self.assertIn("[[Jobs.base]]", out)
        self.assertNotIn("Job Pipeline", out)
        users_path = "C:" + "/Users"
        for bad in ("@", users_path):
            self.assertNotIn(bad, out)

    def test_dashboard_embeds_focus_only_when_it_exists(self):
        hub = self.vault / "Career Hub.md"
        embed = "![[Career Hub#Focus]]"
        out = vs.render_dashboard(load(self.vault, self.state), set())
        self.assertIn(embed, out)
        self.assertLess(out.index(embed), out.index("## Campaign status"))
        self.assertEqual(out.splitlines()[0], vs.footnote(self.ctx.jobs_hash))   # right after the footnote
        hub.write_text("---\nowner: user\n---\n## Focused notes\n\n```\n## Focus\n```\n", encoding="utf-8")
        self.assertNotIn(embed, vs.render_dashboard(load(self.vault, self.state), set()))
        hub.unlink()
        out = vs.render_dashboard(load(self.vault, self.state), set())
        self.assertNotIn("![[Career Hub", out)
        self.assertIn("[[Career Hub]]", out)             # the Hubs list still names it

    def test_focus_detection_follows_checker_fence_rules(self):
        hub = self.vault / "Career Hub.md"
        cases = [("   ```\n## Focus\n```\n", False), ("```\n## Focus\n", False),
                 ("````\n```\n````\n## Focus\n", True), ("~~~\n## Focus\n~~~\n", False),
                 ("## Focus\n", True), ("## Focus ##\n", True)]
        for body, want in cases:
            with self.subTest(body=body):
                hub.write_text("---\nowner: user\n---\n" + body, encoding="utf-8")
                self.assertEqual(vs._has_focus(self.vault), want)

    def test_dashboard_hubs_cover_old_hub_links(self):
        out = vs.render_dashboard(self.ctx, set())
        for link in ("Find Jobs", "Apply Workflow", "Career Reference", "Career Settings", "Ingest Log", "Jobs.base"):
            self.assertIn(f"[[{link}]]", out)
        self.assertNotIn("[[Career Hub#Apply]]", out)

    def test_dashboard_redacts_job_fields(self):
        note = next((self.vault / "Jobs").glob("J-007 *.md"))
        email = "who" + "@" + "leak.example"
        jobnote.update_note(note, {"next": f"mail {email}"})
        out = vs.render_dashboard(load(self.vault, self.state), set())
        self.assertNotIn("@", out)

    def test_company_block_dry_run_reports_unchanged_when_identical(self):
        block = f"{vs.BEGIN}\nX\n{vs.END}"
        text = f"# Co\n\n{block}\n"
        self.assertEqual(vs.apply_company_block(text, block), (text, "unchanged"))
        self.assertEqual(vs.apply_company_block(text, block.replace("X", "Y"))[1], "updated")

    def test_company_block_wraps_and_is_replaceable(self):
        block = vs.render_company_block(self.ctx, "Example Cloud Co")
        self.assertTrue(block.startswith(vs.BEGIN))
        self.assertIn("[[J-002 Example Cloud Co - Staff Security Engineer\\|J-002]]", block)
        note = (self.vault / "Companies" / "Example Cloud Co.md").read_text("utf-8")
        new_text, what = vs.apply_company_block(note, block)
        self.assertEqual(what, "wrapped")
        again, what2 = vs.apply_company_block(new_text, block)
        self.assertEqual(what2, "unchanged")
        self.assertEqual(again.count(vs.BEGIN), 1)

    def test_company_block_shows_applied_date_and_outcome(self):
        block = vs.render_company_block(self.ctx, "Acme Rocket Works")
        self.assertIn("| 2026-12-02 | Principal Infrastructure Security Engineer ([[J-003 Acme Rocket Works - Principal Infrastructure Security Engineer\\|J-003]]) "
                      "| security | applied | — |", block)
        self.assertIn("| 2026-11-14 | Security Engineer, Cloud ([[J-008 Acme Rocket Works - Security Engineer, Cloud\\|J-008]]) "
                      "| security | closed | not-selected |", block)

    def test_company_without_rows_keeps_noneyet_row(self):
        block = vs.render_company_block(self.ctx, "Empty Rocket Works")
        self.assertIn("| *(none yet)* |", block)

    def test_add_owner_frontmatter(self):
        note = "---\ncompany: Example Cloud Co\n---\n# X\n"
        new, added = vs.add_owner_frontmatter(note, set())
        self.assertTrue(added)
        self.assertIn("owner: user", new)

    def test_jobs_base_is_core_bases_and_matches_template(self):
        base = vs.render_jobs_base()
        self.assertIn("views:", base)
        self.assertIn("name: Active", base)
        self.assertEqual(base, (TEMPLATE_VAULT / "Jobs" / "Jobs.base").read_text("utf-8"))
        self.assertEqual(base, (EXAMPLE_VAULT / "Jobs" / "Jobs.base").read_text("utf-8"))

    # ---- load refusals ----------------------------------------------------------
    def test_load_refuses_malformed_note(self):
        note = next((self.vault / "Jobs").glob("J-001 *.md"))
        note.write_text("no front matter here\n", encoding="utf-8")
        with self.assertRaises(ValueError) as cm:
            load(self.vault, self.state)
        self.assertIn("J-001", str(cm.exception))

    def test_load_refuses_duplicate_ids(self):
        note = next((self.vault / "Jobs").glob("J-001 *.md"))
        shutil.copy(note, note.with_name("J-001 Example Cloud Co - Senior Cloud Security Engineer - LAPTOP-AB1.md"))
        with self.assertRaises(ValueError) as cm:
            load(self.vault, self.state)
        self.assertIn("duplicate id J-001", str(cm.exception))

    def test_load_requires_jobs_dir(self):
        shutil.rmtree(self.vault / "Jobs")
        with self.assertRaises(FileNotFoundError):
            load(self.vault, self.state)

    # ---- file layer ----------------------------------------------------------
    def test_dry_run_default_then_write_and_hand_edit_detection(self):
        log = []
        vs.sync(self.ctx, write=False, log=log)
        self.assertFalse((self.vault / "Career Dashboard.md").exists())
        vs.sync(self.ctx, write=True, log=log)
        dash = self.vault / "Career Dashboard.md"
        self.assertTrue(dash.exists())
        ledger = json.loads((self.state / ".vault-sync.json").read_text("utf-8"))
        files = ledger["vaults"][vaultkey.canonical_key(self.vault)]["files"]
        self.assertIn("Career Dashboard.md", files)
        self.assertIn("Jobs/Jobs.base", files)
        # hand-edit the generated file outside the sync -> next sync must SKIP it
        dash.write_text("# Career Dashboard\nhand-edited\n", encoding="utf-8", newline="\n")
        log2 = []
        skipped = vs.sync(self.ctx, write=True, log=log2)
        self.assertEqual(skipped, 1)
        self.assertTrue(any(l.startswith("SKIP Career Dashboard.md") for l in log2))
        self.assertIn("hand-edited", dash.read_text("utf-8"))  # untouched

    @staticmethod
    def _obsidian_pad(text: str) -> str:
        """What Obsidian does on clicking into a table: aligned columns, widened separators."""
        lines, out, i = text.split("\n"), [], 0
        while i < len(lines):
            if not lines[i].startswith("|"):
                out.append(lines[i]); i += 1; continue
            j = i
            while j < len(lines) and lines[j].startswith("|"):
                j += 1
            rows = [[c.strip() for c in l.strip().strip("|").split(" | ")] for l in lines[i:j]]
            n = max(len(r) for r in rows)
            w = [max(len(r[k]) if k < len(r) else 0 for r in rows if not set(r[0]) <= set("-:")) for k in range(n)]
            for r in rows:
                sep = all(set(c) <= set("-:") and c for c in r)
                cells = [(("-" * max(w[k], 3)) if sep else c.ljust(w[k])) for k, c in enumerate(r)]
                out.append("| " + " | ".join(cells) + " |")
            i = j
        return "\n".join(out)

    def test_obsidian_table_padding_is_not_a_hand_edit(self):
        vs.sync(self.ctx, write=True, log=None)
        dash = self.vault / "Career Dashboard.md"
        original = dash.read_text("utf-8")
        padded = self._obsidian_pad(original)
        self.assertNotEqual(padded, original)
        dash.write_text(padded.replace("\n", "\r\n") + "\n", encoding="utf-8", newline="")
        log = []
        self.assertEqual(vs.sync(self.ctx, write=True, log=log), 0, log)
        self.assertFalse(any(l.startswith("SKIP") for l in log), log)

    def test_padded_then_data_change_regenerates(self):
        vs.sync(self.ctx, write=True, log=None)
        dash = self.vault / "Career Dashboard.md"
        dash.write_text(self._obsidian_pad(dash.read_text("utf-8")), encoding="utf-8", newline="\n")
        note = next((self.vault / "Jobs").glob("J-007 *.md"))
        note.write_text(note.read_text("utf-8") + "\nmore prose\n", encoding="utf-8")
        ctx2 = load(self.vault, self.state)
        log = []
        self.assertEqual(vs.sync(ctx2, write=True, log=log), 0, log)
        self.assertTrue(any(l.startswith("WRITE Career Dashboard.md") for l in log), log)
        self.assertIn(ctx2.jobs_hash[:12], dash.read_text("utf-8"))

    def test_padded_table_with_one_changed_cell_is_skipped(self):
        vs.sync(self.ctx, write=True, log=None)
        dash = self.vault / "Career Dashboard.md"
        padded = self._obsidian_pad(dash.read_text("utf-8"))
        row = next(l for l in padded.split("\n") if l.startswith("|") and "---" not in l and l.count("|") > 2)
        cell = next(c for c in row.split("|") if c.strip())
        dash.write_text(padded.replace(row, row.replace(cell.strip(), cell.strip() + "X", 1), 1),
                        encoding="utf-8", newline="\n")
        log = []
        self.assertEqual(vs.sync(self.ctx, write=True, log=log), 1)
        self.assertTrue(any(l.startswith("SKIP Career Dashboard.md") for l in log), log)

    def test_normalise_md_ignores_formatting_only(self):
        a = "| A | B |\n|---|:--:|\n| x | y |\n"
        b = "| A     | B  |\r\n| ----- | :-: |  \r\n| x     | y  |\r\n\r\n"
        self.assertEqual(vs.normalise_md(a), vs.normalise_md(b))
        self.assertNotEqual(vs.normalise_md(a), vs.normalise_md(a.replace("| y |", "| z |")))
        self.assertNotEqual(vs.normalise_md(a), vs.normalise_md(a + "extra\n"))
        self.assertNotEqual(vs.normalise_md("|:--|\n"), vs.normalise_md("|--:|\n"))
        # data cells and code are content, not formatting
        self.assertNotEqual(vs.normalise_md("| a | - |\n"), vs.normalise_md("| a | -- |\n"))
        self.assertNotEqual(vs.normalise_md("| h | h |\n|---|---|\n| - | - |\n"),
                            vs.normalise_md("| h | h |\n|---|---|\n| -- | - |\n"))
        self.assertNotEqual(vs.normalise_md("| a | b |\n|---|---|\n"), vs.normalise_md("    | a | b |\n    |---|---|\n"))
        self.assertNotEqual(vs.normalise_md("```\n* x\n```\n"), vs.normalise_md("```\n+ x\n```\n"))
        self.assertNotEqual(vs.normalise_md("```\n| a |\n```\n"), vs.normalise_md("```\n|  a  |\n```\n"))

    def test_padding_adopted_stays_stable_and_check_agrees(self):
        vs.sync(self.ctx, write=True, log=None)
        dash = self.vault / "Career Dashboard.md"
        padded = self._obsidian_pad(dash.read_text("utf-8"))
        dash.write_text(padded, encoding="utf-8", newline="\n")
        led = vs.Ledger(self.state / ".vault-sync.json", self.vault)
        self.assertFalse(led.hand_edited("Career Dashboard.md", dash.read_bytes()))
        for _ in range(2):          # idempotent: never rewritten, never skipped
            log = []
            self.assertEqual(vs.sync(self.ctx, write=True, log=log), 0, log)
            self.assertEqual(dash.read_text("utf-8"), padded)
            self.assertFalse(any(l.startswith(("WRITE Career", "SKIP")) for l in log), log)
        dash.write_text(padded.replace("| ", "| Z", 1), encoding="utf-8", newline="\n")
        led = vs.Ledger(self.state / ".vault-sync.json", self.vault)
        self.assertTrue(led.hand_edited("Career Dashboard.md", dash.read_bytes()))

    def test_old_ledger_without_norm_is_seeded_on_unchanged_sync(self):
        vs.sync(self.ctx, write=True, log=None)
        lp = self.state / ".vault-sync.json"
        data = json.loads(lp.read_text("utf-8"))
        for sec in data["vaults"].values():
            sec.pop("norm", None)
        lp.write_text(json.dumps(data), encoding="utf-8")
        vs.sync(self.ctx, write=True, log=None)          # untouched file: seeds the baseline
        self.assertIn("Career Dashboard.md",
                      vs.Ledger(lp, self.vault).section.get("norm", {}))
        dash = self.vault / "Career Dashboard.md"
        dash.write_text(self._obsidian_pad(dash.read_text("utf-8")), encoding="utf-8", newline="\n")
        note = next((self.vault / "Jobs").glob("J-007 *.md"))
        note.write_text(note.read_text("utf-8") + "\nmore prose\n", encoding="utf-8")
        log = []
        self.assertEqual(vs.sync(load(self.vault, self.state), write=True, log=log), 0, log)

    def test_hand_edited_jobs_base_is_kept(self):
        vs.sync(self.ctx, write=True, log=None)
        base = self.vault / "Jobs" / "Jobs.base"
        base.write_text(base.read_text("utf-8") + "  - type: cards\n    name: my own tweak\n", encoding="utf-8")
        log = []
        vs.sync(self.ctx, write=True, log=log)
        self.assertTrue(any(l.startswith("SKIP Jobs/Jobs.base") for l in log))
        self.assertIn("my own tweak", base.read_text("utf-8"))

    def _obsidian_rewrite(self, base: Path, extra_view: bool = False, state: bool = False):
        """What Obsidian does on a view switch: re-serialise with PyYAML (no comments, sorted keys,
        different quoting and indent)."""
        import yaml
        data = yaml.safe_load(base.read_text("utf-8"))
        if extra_view:
            data["views"].append({"type": "table", "name": "Mine"})
        if state:
            data["views"][0]["columnSize"] = {"file.name": 321}
            data["views"][0]["sort"] = [{"property": "company", "direction": "ASC"}]
        base.write_text(yaml.safe_dump(data, sort_keys=True, indent=4, default_style='"'),
                        encoding="utf-8", newline="\n")

    def test_generated_jobs_base_has_no_comments(self):
        self.assertFalse([l for l in vs.render_jobs_base().splitlines() if l.lstrip().startswith("#")])

    def test_obsidian_rewrite_of_jobs_base_is_not_a_skip(self):
        vs.sync(self.ctx, write=True, log=None)
        base = self.vault / "Jobs" / "Jobs.base"
        for state in (False, True):
            self._obsidian_rewrite(base, state=state)
            rewritten = base.read_bytes()
            for _ in range(2):
                log = []
                self.assertEqual(vs.sync(self.ctx, write=True, log=log), 0, log)
                self.assertFalse(any(l.startswith("SKIP") for l in log), log)
            self.assertEqual(base.read_bytes(), rewritten)   # their bytes are kept

    def test_added_view_after_rewrite_is_skipped_and_kept(self):
        vs.sync(self.ctx, write=True, log=None)
        base = self.vault / "Jobs" / "Jobs.base"
        self._obsidian_rewrite(base, extra_view=True)
        mine = base.read_bytes()
        log = []
        self.assertEqual(vs.sync(self.ctx, write=True, log=log), 1)
        self.assertTrue(any(l.startswith("SKIP Jobs/Jobs.base") for l in log))
        self.assertEqual(base.read_bytes(), mine)

    def test_changed_filter_is_a_real_edit(self):
        vs.sync(self.ctx, write=True, log=None)
        base = self.vault / "Jobs" / "Jobs.base"
        base.write_text(base.read_text("utf-8").replace('status != "closed"', 'status != "applied"'),
                        encoding="utf-8")
        log = []
        self.assertEqual(vs.sync(self.ctx, write=True, log=log), 1)

    def test_legacy_jobs_base_with_header_comments_is_migrated(self):
        base = self.vault / "Jobs" / "Jobs.base"
        legacy = ("# Generated by career-hub (career sync-vault) — do not edit; edits are detected and kept.\n"
                  "# Obsidian Bases core-plugin view of the job notes.\n") + base.read_text("utf-8")
        base.write_text(legacy, encoding="utf-8", newline="\n")
        ledger = vs.Ledger(self.state / ".vault-sync.json", self.vault)
        ledger.record("Jobs/Jobs.base", hashlib.sha256(legacy.encode()).hexdigest(), "x", created=True)
        ledger.save()
        log = []
        self.assertEqual(vs.sync(self.ctx, write=True, log=log), 0, log)
        self.assertEqual(base.read_text("utf-8"), vs.render_jobs_base())
        # legacy file Obsidian re-saved afterwards: ledger knows the old bytes, content is the same
        base.write_text(legacy, encoding="utf-8", newline="\n")
        self._obsidian_rewrite(base)
        log = []
        self.assertEqual(vs.sync(self.ctx, write=True, log=log), 0, log)

    def test_user_comment_and_view_state_survive_repeated_syncs(self):
        vs.sync(self.ctx, write=True, log=None)
        base = self.vault / "Jobs" / "Jobs.base"
        self._obsidian_rewrite(base, state=True)
        base.write_text("# my note\n" + base.read_text("utf-8"), encoding="utf-8", newline="\n")
        mine = base.read_bytes()
        for _ in range(3):
            vs.sync(self.ctx, write=True, log=None)
            self.assertEqual(base.read_bytes(), mine)

    def test_second_sync_is_idempotent(self):
        vs.sync(self.ctx, write=True, log=None)
        vs.sync_companies(self.ctx, write=True, log=None)
        snap = {p: p.read_bytes() for p in self.vault.rglob("*") if p.is_file()}
        log = []
        self.assertEqual(vs.sync(self.ctx, write=True, log=log), 0)
        vs.sync_companies(self.ctx, write=True, log=log)
        self.assertEqual(snap, {p: p.read_bytes() for p in self.vault.rglob("*") if p.is_file()})

    def test_wikilinks_point_at_real_job_notes(self):
        import re
        out = vs.render_dashboard(self.ctx, set()) + vs.render_company_block(self.ctx, "Acme Rocket Works")
        stems = {p.stem for p in (self.vault / "Jobs").glob("J-*.md")}
        targets = {m.split("\\|")[0] for m in re.findall(r"\[\[(J-[^\]]*)\]\]", out)}
        self.assertTrue(targets)
        self.assertLessEqual(targets, stems)   # aliases do not resolve links in Obsidian

    def test_link_to_pii_file_name_falls_back_to_plain_id(self):
        email = "person" + "@" + "private.example"
        j = vs.Job(id="J-999", company="Example Co", role="x", stem=f"J-999 Example Co - Contact {email}")
        self.assertEqual(j.link, "J-999")

    def test_unknown_jobs_base_is_not_overwritten_on_first_sync(self):
        base = self.vault / "Jobs" / "Jobs.base"
        base.write_text(base.read_text("utf-8") + "  - type: cards\n    name: tuned before first sync\n", encoding="utf-8")
        log = []
        self.assertEqual(vs.sync(self.ctx, write=True, log=log), 1)
        self.assertTrue(any(l.startswith("SKIP Jobs/Jobs.base") for l in log))
        self.assertIn("tuned before first sync", base.read_text("utf-8"))

    def test_job_pipeline_retired_when_untouched(self):
        pipe = self.vault / "Job Pipeline.md"
        pipe.write_text("# Job Pipeline\nold generated table\n", encoding="utf-8")
        ledger = vs.Ledger(self.state / ".vault-sync.json", self.vault)
        ledger.record("Job Pipeline.md", hashlib.sha256(pipe.read_bytes()).hexdigest(), "x" * 12)
        ledger.save()
        log = []
        vs.sync(self.ctx, write=False, log=log)
        self.assertTrue(pipe.exists())
        self.assertTrue(any(l.startswith("DRY RETIRE Job Pipeline.md") for l in log))
        vs.sync(self.ctx, write=True, log=log)
        self.assertFalse(pipe.exists())
        ledger = json.loads((self.state / ".vault-sync.json").read_text("utf-8"))
        self.assertNotIn("Job Pipeline.md", ledger["vaults"][vaultkey.canonical_key(self.vault)]["files"])

    def test_staleness_follows_the_calendar(self):
        vs.sync(self.ctx, write=True)
        self.assertFalse(vs.staleness(self.vault, self.ctx.jobs_hash))
        with mock.patch.object(vs, "today_local", return_value=date(2026, 12, 19)):
            self.assertTrue(vs.staleness(self.vault, self.ctx.jobs_hash))

    def test_reports_only_sync_touches_nothing_else(self):
        pipe = self.vault / "Job Pipeline.md"
        pipe.write_text("# Job Pipeline\nold generated table\n", encoding="utf-8")
        ledger = vs.Ledger(self.state / ".vault-sync.json", self.vault)
        ledger.record("Job Pipeline.md", hashlib.sha256(pipe.read_bytes()).hexdigest(), "x" * 12)
        ledger.save()
        log = []
        vs.sync(self.ctx, write=True, log=log, only=("Reports/",))
        self.assertTrue(pipe.exists())
        self.assertTrue((self.vault / "Reports" / "pipeline-30d.svg").exists())
        self.assertFalse((self.vault / "Career Dashboard.md").exists())
        self.assertTrue(all(l.split()[1].startswith("Reports/") for l in log), log)

    def test_job_pipeline_kept_when_hand_edited_or_unknown(self):
        pipe = self.vault / "Job Pipeline.md"
        pipe.write_text("# Job Pipeline\nmine\n", encoding="utf-8")
        log = []
        skipped = vs.sync(self.ctx, write=True, log=log)
        self.assertEqual(skipped, 1)
        self.assertTrue(pipe.exists())
        self.assertTrue(any(l.startswith("SKIP Job Pipeline.md") for l in log))

    def test_job_pipeline_is_never_written(self):
        vs.sync(self.ctx, write=True, log=None)
        self.assertFalse((self.vault / "Job Pipeline.md").exists())

    def test_settings_and_job_notes_never_written(self):
        before = {p: p.read_bytes() for p in [self.vault / "Career Settings.md",
                                              *(self.vault / "Jobs").glob("J-*.md")]}
        vs.sync(self.ctx, write=True, log=None)
        vs.sync_companies(self.ctx, write=True, log=None)
        self.assertEqual(before, {p: p.read_bytes() for p in before})

    def test_conflict_copy_reported(self):
        (self.vault / "Career Hub - LAPTOP-EXAMPLE.md").write_text("x", encoding="utf-8")
        (self.vault / "Slack - Salesforce.md").write_text("x", encoding="utf-8")
        log = []
        vs.sync(self.ctx, write=False, log=log)
        self.assertTrue(any("CONFLICT-COPY" in l and "Career Hub - LAPTOP-EXAMPLE.md" in l for l in log))
        self.assertFalse(any("Slack - Salesforce.md" in l for l in log))

    def test_hyphenated_role_in_job_note_is_not_a_conflict_copy(self):
        # "J-009 X - Full-Stack.md" matches the hostname-suffix pattern but is a job note
        (self.vault / "Jobs" / "J-009 Example Co - Full-Stack.md").write_text("x", encoding="utf-8")
        log = []
        vs.sync(self.ctx, write=False, log=log)
        self.assertFalse(any("CONFLICT-COPY" in l and "J-009" in l for l in log))

    def test_staleness_check(self):
        self.assertTrue(vs.staleness(self.vault, self.ctx.jobs_hash))  # nothing generated yet
        vs.sync(self.ctx, write=True, log=None)
        self.assertFalse(vs.staleness(self.vault, self.ctx.jobs_hash))
        self.assertTrue(vs.staleness(self.vault, "deadbeefcafe"))
        # a status change on one job makes the dashboard stale
        jobnote.update_note(next((self.vault / "Jobs").glob("J-001 *.md")), {"status": "tailored"})
        self.assertTrue(vs.staleness(self.vault, vs.jobs_hash(self.vault / "Jobs")))

    def test_ingest_log_mirror_redacts(self):
        self.state.mkdir(parents=True, exist_ok=True)
        sample = ("# Ingest Log\n- thread forwarded from jane" + "@" +
                  "secretcorpx.io about role abc\n")
        (self.state / "ingest-log.md").write_text(sample, encoding="utf-8", newline="\n")
        out = vs.render_ingest_log(load(self.vault, self.state))
        self.assertNotIn("@", out)
        self.assertIn("about role abc", out)

    # ---- CLI -----------------------------------------------------------------
    def _cli(self, *args):
        env = dict(os.environ, CAREER_STATE_DIR=str(self.state))
        return subprocess.run([sys.executable, str(REPO / "career.py"), *args, "--home", str(self.vault)],
                              capture_output=True, text=True, env=env)

    def test_cli_sync_check_roundtrip(self):
        r = self._cli("sync-vault")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("DRY Career Dashboard.md", r.stdout)
        self.assertFalse((self.vault / "Career Dashboard.md").exists())
        self.assertEqual(self._cli("check").returncode, 0)          # never generated: not stale
        r = self._cli("sync-vault", "--write")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("jobs sha256:", (self.vault / "Career Dashboard.md").read_text("utf-8"))
        r = self._cli("check")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("vault-mirror: fresh", r.stdout)
        # a job moves: the mirror is provably stale (exit 3) until the next sync
        self.assertEqual(self._cli("status", "J-001", "tailored").returncode, 0)
        r = self._cli("check")
        self.assertEqual(r.returncode, 3)
        self.assertIn("STALE", r.stdout)
        self._cli("sync-vault", "--write")
        self.assertEqual(self._cli("check").returncode, 0)

    def test_cli_sync_refuses_broken_jobs(self):
        next((self.vault / "Jobs").glob("J-001 *.md")).write_text("junk\n", encoding="utf-8")
        r = self._cli("sync-vault", "--write")
        self.assertEqual(r.returncode, 1)
        self.assertIn("refusing to sync", r.stderr)
        self.assertFalse((self.vault / "Career Dashboard.md").exists())


class GoldenRenderTests(unittest.TestCase):
    """Rendered vault notes from the fictional example vault, byte for byte.

    Regenerate intentionally with UPDATE_GOLDENS=1 and review the diff."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.vault, self.state = make_vault(Path(self._tmp.name))
        for name, value in (("now_local", FROZEN_NOW), ("today_local", FROZEN_TODAY)):
            p = mock.patch.object(vs, name, return_value=value)
            p.start()
            self.addCleanup(p.stop)

    def _rendered(self) -> dict[str, str]:
        ctx = load(self.vault, self.state)
        names = {p.stem for p in (self.vault / "Companies").glob("*.md")}
        out = dict(vs.targets(ctx, names))
        for note in sorted((self.vault / "Companies").glob("*.md")):
            text, _ = vs.apply_company_block(note.read_text("utf-8"),
                                             vs.render_company_block(ctx, note.stem))
            text, _ = vs.add_owner_frontmatter(text, set())      # exactly what sync_companies writes
            out[f"Companies/{note.name}"] = text
        return out

    def test_goldens(self):
        rendered = self._rendered()
        if os.environ.get("UPDATE_GOLDENS") == "1":
            for rel, text in rendered.items():
                dest = GOLDEN / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_text(text, encoding="utf-8", newline="\n")
        for rel, text in rendered.items():
            with self.subTest(rel):
                self.assertEqual((GOLDEN / rel).read_text("utf-8"), text)
        have = {p.relative_to(GOLDEN).as_posix() for p in GOLDEN.rglob("*") if p.is_file()}
        self.assertEqual(have, set(rendered))

    def test_no_pii_in_goldens(self):
        for p in GOLDEN.rglob("*"):
            if p.is_file():
                t = p.read_text("utf-8")
                self.assertEqual(vs.redact(t), t, p.name)


if __name__ == "__main__":
    unittest.main()
