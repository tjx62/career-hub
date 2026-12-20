"""CH-21: one vault key from Windows and WSL (fictional paths only)."""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from engine import paths, vaultkey  # noqa: E402
from engine import vault_sync as vs  # noqa: E402
from tests.test_vault_sync import FROZEN_NOW, FROZEN_TODAY, load, make_vault  # noqa: E402

WIN = r"C:\Work\pat\Vaults\Career"
WSL = "/mnt/c/Work/pat/Vaults/Career"


class KeyTests(unittest.TestCase):
    def test_windows_and_wsl_forms_share_a_key(self):
        keys = {vaultkey.canonical_str(p) for p in
                (WIN, WSL, "c:/Work/Pat/Vaults/Career", "C:\\Work\\Pat\\Vaults\\Career\\",
                 r"\\?\C:\Work\Pat\Vaults\Career", "/mnt/C/Work/PAT/vaults/career/")}
        self.assertEqual(keys, {"win:c:/work/pat/vaults/career"})
        self.assertEqual(vaultkey.vault_id(WIN), vaultkey.vault_id(WSL))

    def test_copy_in_another_folder_differs(self):
        self.assertNotEqual(vaultkey.canonical_str(WSL),
                            vaultkey.canonical_str("/mnt/c/Work/pat/Scratch/Career"))
        self.assertNotEqual(vaultkey.canonical_str(WSL), vaultkey.canonical_str(WIN + "-copy"))

    def test_other_paths_keep_their_path(self):
        for p in ("/home/pat/Career", r"\\wsl$\Ubuntu\home\pat\Career", "/mnt/wsl/x", "/mnt/cc/x", "/Mac/pat/Career"):
            self.assertEqual(vaultkey.canonical_str(p), p)


class LedgerMigration(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.vault, self.state = make_vault(Path(self._tmp.name))
        self.state.mkdir(parents=True, exist_ok=True)
        self.lp = self.state / ".vault-sync.json"
        for name, value in (("now_local", FROZEN_NOW), ("today_local", FROZEN_TODAY)):
            p = mock.patch.object(vs, name, return_value=value)
            p.start()
            self.addCleanup(p.stop)

    def test_two_old_entries_become_one(self):
        # the vault key is canonical for a drive path; simulate the old raw keys of both sides
        f = self.vault / "Career Dashboard.md"
        f.write_text("current\n", encoding="utf-8")
        cur = hashlib.sha256(f.read_bytes()).hexdigest()
        g = self.vault / "Ingest Log.md"
        g.write_text("g\n", encoding="utf-8")
        self.lp.write_text(json.dumps({"version": 2, "vaults": {
            r"C:\Work\Pat\V": {"files": {"Career Dashboard.md": "a" * 64, "Ingest Log.md": "b" * 64},
                                "jobs_hash": "w", "last_sync": "2026-12-18T09:00:00+00:00"},
            "/mnt/c/Work/pat/V": {"files": {"Career Dashboard.md": cur},
                                   "jobs_hash": "l", "last_sync": "2026-12-17T09:00:00+00:00"},
        }}), encoding="utf-8")
        with mock.patch.object(vaultkey, "canonical_key", return_value="win:c:/work/pat/v"):
            led = vs.Ledger(self.lp, self.vault)
        self.assertEqual(list(led.data["vaults"]), ["win:c:/work/pat/v"])
        files = led.section["files"]
        self.assertEqual(files["Career Dashboard.md"], cur)      # hash matching the disk wins over newer
        self.assertEqual(files["Ingest Log.md"], "b" * 64)
        self.assertEqual(led.section["last_sync"], "2026-12-18T09:00:00+00:00")
        self.assertEqual(sorted(led.section["aliases"]), sorted([r"C:\Work\Pat\V", "/mnt/c/Work/pat/V"]))

    def test_file_written_by_other_side_is_not_hand_edited(self):
        ctx = load(self.vault, self.state)
        self.assertEqual(vs.sync(ctx, write=True), 0)
        # rewrite the ledger as the "other side" would have left it: keyed by a raw path form
        data = json.loads(self.lp.read_text("utf-8"))
        (k, sec), = data["vaults"].items()
        data["vaults"] = {"/mnt/c/some/where/raw": sec}
        self.lp.write_text(json.dumps(data), encoding="utf-8")
        real = vaultkey.canonical_key
        with mock.patch.object(vaultkey, "canonical_key", return_value=real(self.vault)), \
                mock.patch.object(vaultkey, "canonical_str", side_effect=lambda s: real(self.vault) if s == "/mnt/c/some/where/raw" else s):
            log = []
            self.assertEqual(vs.sync(load(self.vault, self.state), write=True, log=log), 0, log)
            self.assertFalse([l for l in log if l.startswith("SKIP")])


class StateDirMerge(unittest.TestCase):
    def test_merge_and_conflict(self):
        with tempfile.TemporaryDirectory() as t:
            vdir = Path(t)
            vault = WSL
            old_w = hashlib.sha256(WIN.encode()).hexdigest()[:10]
            old_l = hashlib.sha256(WSL.encode()).hexdigest()[:10]
            new = vaultkey.vault_id(vault)
            self.assertIn(old_w, vaultkey.legacy_ids(vault))
            (vdir / old_w / "jd-evidence" / "J-1").mkdir(parents=True)
            (vdir / old_l / "jd-evidence" / "J-2").mkdir(parents=True)
            (vdir / old_w / "jd-evidence" / "J-1" / "a.json").write_text("win")
            (vdir / old_l / "jd-evidence" / "J-2" / "b.json").write_text("lin")
            (vdir / old_l / "jd-evidence" / "J-1").mkdir()
            (vdir / old_l / "jd-evidence" / "J-1" / "a.json").write_text("different")
            rep = vaultkey.merge_state_dirs(vdir, vault)
            tgt = vdir / new / "jd-evidence"
            self.assertEqual((tgt / "J-2" / "b.json").read_text(), "lin")
            self.assertTrue((tgt / "J-1" / "a.json").exists())
            others = list((tgt / "J-1").glob("a.json.other-*"))
            self.assertEqual(len(others), 1)
            texts = {(tgt / "J-1" / "a.json").read_text(), others[0].read_text()}
            self.assertEqual(texts, {"win", "different"})
            self.assertEqual(len(rep), 1)
            self.assertEqual(vaultkey.merge_state_dirs(vdir, vault), [])   # idempotent

    def test_case_variant_spelling_found_via_ledger_keys(self):
        with tempfile.TemporaryDirectory() as t:
            vdir = Path(t)
            odd = r"C:\Work\PAT\Vaults\Career"
            old = hashlib.sha256(odd.encode()).hexdigest()[:10]
            (vdir / old).mkdir()
            (vdir / old / "x.txt").write_text("x")
            self.assertNotIn(old, vaultkey.legacy_ids(WSL))
            vaultkey.merge_state_dirs(vdir, WSL, [odd])
            self.assertEqual((vdir / vaultkey.vault_id(WSL) / "x.txt").read_text(), "x")

    def test_aliases_survive_ledger_save_for_evidence_merge(self):
        with tempfile.TemporaryDirectory() as t:
            vault, state = make_vault(Path(t))
            key = vaultkey.canonical_key(vault)
            odd = "/mnt/c/Odd/Spelling"
            real = vaultkey.canonical_str
            state.mkdir(parents=True, exist_ok=True)
            lp = state / ".vault-sync.json"
            lp.write_text(json.dumps({"version": 2, "vaults": {odd: {"files": {}}}}), encoding="utf-8")
            old = hashlib.sha256(odd.encode()).hexdigest()[:10]
            (state / "vaults" / old).mkdir(parents=True)
            (state / "vaults" / old / "x.txt").write_text("x")
            with mock.patch.object(vaultkey, "canonical_str", side_effect=lambda s: key if s == odd else real(s)):
                led = vs.Ledger(lp, vault)
                led.save()                       # raw key now gone from the ledger
                paths.as_home(vault, state).merge_legacy_state()
                new = vaultkey.vault_id(vault)
            self.assertEqual((state / "vaults" / new / "x.txt").read_text(), "x")

    def test_reading_evidence_dir_does_not_touch_state(self):
        with tempfile.TemporaryDirectory() as t:
            vault, state = make_vault(Path(t))
            old = state / "vaults" / "aaaaaaaaaa"
            old.mkdir(parents=True)
            (old / "x.txt").write_text("x")
            h = paths.as_home(vault, state)
            with mock.patch.object(vaultkey, "legacy_ids", return_value=["aaaaaaaaaa"]):
                h.evidence_dir
                self.assertTrue((old / "x.txt").exists())
                h.merge_legacy_state()
            self.assertEqual((h.evidence_dir.parent / "x.txt").read_text(), "x")

    def test_evidence_dir_uses_canonical_id(self):
        with tempfile.TemporaryDirectory() as t:
            vault, state = make_vault(Path(t))
            h = paths.as_home(vault, state)
            self.assertEqual(h.evidence_dir.parent.name, vaultkey.vault_id(vault))


class WriteCommandsMergeState(unittest.TestCase):
    """CH-22: every write command folds old raw-path state dirs in; read-only ones never do."""
    ODD = "/mnt/c/Odd/Spelling"      # an old spelling, learned from the ledger's aliases

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.vault, self.state = make_vault(Path(self._tmp.name))
        self.state.mkdir(parents=True, exist_ok=True)
        key = vaultkey.canonical_key(self.vault)
        (self.state / ".vault-sync.json").write_text(json.dumps(
            {"version": 2, "vaults": {key: {"files": {}, "aliases": [self.ODD]}}}), encoding="utf-8")
        self.old = self.state / "vaults" / hashlib.sha256(self.ODD.encode()).hexdigest()[:10]
        (self.old / "jd-evidence").mkdir(parents=True)
        (self.old / "jd-evidence" / "x").write_text("x", encoding="utf-8")
        self.new = self.state / "vaults" / vaultkey.vault_id(self.vault)
        self.env = {**os.environ, "CAREER_STATE_DIR": str(self.state)}

    def cli(self, *args):
        return subprocess.run([sys.executable, str(REPO / "career.py"), *args, "--home", str(self.vault)],
                              capture_output=True, text=True, env=self.env)

    def assertMerged(self):
        self.assertEqual((self.new / "jd-evidence" / "x").read_text(encoding="utf-8"), "x")
        self.assertFalse(self.old.exists())

    def assertUntouched(self):
        self.assertTrue((self.old / "jd-evidence" / "x").is_file())
        self.assertFalse((self.new / "jd-evidence" / "x").exists())

    def test_read_only_commands_leave_old_dir(self):
        for args in (("check",), ("sync-vault",), ("report",), ("rename-unsafe",), ("backup", "--dry-run")):
            self.cli(*args)
            self.assertUntouched()

    def test_sync_vault_write_merges(self):
        r = self.cli("sync-vault", "--write")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertMerged()

    def test_add_merges(self):
        r = self.cli("add", "--company", "Fictional Co", "--role", "Engineer", "--comp", "150K", "--lane", "security", "--url", "https://boards.example.com/x/1")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertMerged()

    def test_status_and_outcome_merge(self):
        for args in (("status", "J-001", "applied"), ("outcome", "J-001", "ghosted")):
            self.cli(*args)
            self.assertMerged()
            (self.old / "jd-evidence").mkdir(parents=True)
            (self.old / "jd-evidence" / "x").write_text("x", encoding="utf-8")
            (self.new / "jd-evidence" / "x").unlink()

    def test_report_and_rename_write_merge(self):
        for args in (("report", "--write"), ("rename-unsafe", "--write")):
            self.cli(*args)
            self.assertMerged()
            (self.old / "jd-evidence").mkdir(parents=True)
            (self.old / "jd-evidence" / "x").write_text("x", encoding="utf-8")
            (self.new / "jd-evidence" / "x").unlink()

    def test_backup_merges_but_dry_run_does_not(self):
        self.cli("backup", "--dry-run", "--no-push")
        self.assertUntouched()
        self.cli("backup", "--no-push")
        self.assertMerged()

    def test_second_run_is_a_no_op(self):
        self.cli("sync-vault", "--write")
        r = self.cli("sync-vault", "--write")
        self.assertEqual(r.stderr, "")
        self.assertMerged()


if __name__ == "__main__":
    unittest.main()
