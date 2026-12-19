"""add / status / outcome over job notes: reached bumping, outcome auto-close, date stamps."""
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from engine import jobnote, schema, tracker_ops as ops  # noqa: E402
from engine.settings import Settings  # noqa: E402


class JobOpsTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.addCleanup(self._t.cleanup)
        self.vault = Path(self._t.name) / "vault"
        self.vault.mkdir()
        self.locks = Path(self._t.name) / "locks"

    def add(self, status="matrix", n=1, **kw):
        return ops.add_job(self.vault, self.locks, f"Example Co {n}", "Engineer", "$150-200K",
                           "platform", f"https://boards.example.com/c{n}/1", status=status,
                           on_date=kw.pop("on_date", "2026-01-05"),
                           settings=kw.pop("settings", Settings()), **kw)[0]

    def note(self, jid):
        return jobnote.build_index(self.vault / "Jobs").by_id(jid)

    def test_add_writes_valid_note(self):
        jid = self.add(notes="seen on two boards")
        n = self.note(jid)
        self.assertEqual(schema.validate(n.fields), [])
        f = n.fields
        self.assertEqual((f["status"], f["reached"], f["found"], f["updated"]),
                         ("matrix", "found", "2026-01-05", "2026-01-05"))
        self.assertEqual(f["comp_max_k"], 200)
        self.assertNotIn("applied", f)
        self.assertIn("seen on two boards", n.body)

    def test_add_at_applied_stamps_applied_and_reached(self):
        f = self.note(self.add("applied")).fields
        self.assertEqual((f["reached"], f["applied"]), ("applied", "2026-01-05"))

    def test_reached_bumps_forward_never_back(self):
        jid = self.add()
        ops.set_status(self.vault, jid, "tailored", "2026-01-06")
        self.assertEqual(self.note(jid).fields["reached"], "tailored")
        ops.set_status(self.vault, jid, "interview", "2026-01-10")
        self.assertEqual(self.note(jid).fields["reached"], "interview")
        ops.set_status(self.vault, jid, "hold", "2026-01-11")       # off the ladder
        ops.set_status(self.vault, jid, "tailored", "2026-01-12")   # backwards
        f = self.note(jid).fields
        self.assertEqual((f["status"], f["reached"], f["updated"]), ("tailored", "interview", "2026-01-12"))

    def test_applied_date_stamped_once(self):
        jid = self.add()
        ops.set_status(self.vault, jid, "applied", "2026-01-06")
        ops.set_status(self.vault, jid, "screen", "2026-01-09")
        f = self.note(jid).fields
        self.assertEqual((f["applied"], f["updated"]), ("2026-01-06", "2026-01-09"))

    def test_status_returns_old_and_new_and_rejects_bad_state(self):
        jid = self.add()
        self.assertEqual(ops.set_status(self.vault, jid, "applied"), ("matrix", "applied"))
        with self.assertRaises(ops.OpsError):
            ops.set_status(self.vault, jid, "user-decide")
        with self.assertRaises(ops.OpsError):
            ops.set_status(self.vault, "J-404", "applied")

    def test_outcome_closes_and_keeps_reached(self):
        jid = self.add("screen")
        old, new = ops.set_outcome(self.vault, jid, "not-selected", "2026-02-01")
        self.assertEqual((old, new), ("screen", "closed"))
        f = self.note(jid).fields
        self.assertEqual((f["outcome"], f["status"], f["closed"], f["reached"], f["updated"]),
                         ("not-selected", "closed", "2026-02-01", "screen", "2026-02-01"))
        self.assertEqual(schema.validate(f), [])

    def test_outcome_on_already_closed_keeps_close_date(self):
        jid = self.add()
        ops.set_status(self.vault, jid, "excluded", "2026-01-07")
        ops.set_outcome(self.vault, jid, "withdrew", "2026-02-01")
        f = self.note(jid).fields
        self.assertEqual((f["status"], f["closed"], f["outcome"]), ("excluded", "2026-01-07", "withdrew"))

    def test_outcome_validation_and_clear(self):
        jid = self.add()
        with self.assertRaises(ops.OpsError):
            ops.set_outcome(self.vault, jid, "bogus")
        ops.set_status(self.vault, jid, "offer", "2026-01-20")
        ops.set_outcome(self.vault, jid, "declined", "2026-02-01")
        ops.set_outcome(self.vault, jid, None, "2026-02-02")
        f = self.note(jid).fields
        self.assertFalse(f.get("outcome"))
        self.assertEqual((f["status"], f["closed"]), ("closed", "2026-02-01"))

    def test_reopening_from_closed_clears_closed_date(self):
        jid = self.add()
        ops.set_status(self.vault, jid, "closed", "2026-01-07")
        self.assertEqual(self.note(jid).fields["closed"], "2026-01-07")
        ops.set_status(self.vault, jid, "applied", "2026-01-08")
        self.assertFalse(self.note(jid).fields.get("closed"))

    def test_status_preserves_body_and_unknown_keys(self):
        jid = self.add(notes="keep me")
        p = self.note(jid).path
        p.write_text(p.read_text(encoding="utf-8").replace("source: manual", "source: manual\nmy_key: hello"),
                     encoding="utf-8")
        ops.set_status(self.vault, jid, "applied")
        text = p.read_text(encoding="utf-8")
        self.assertIn("my_key: hello", text)
        self.assertIn("keep me", text)

    def test_ids_increment_and_malformed_note_blocks(self):
        self.assertEqual([self.add(n=1), self.add(n=2)], ["J-001", "J-002"])
        (self.vault / "Jobs" / "J-009 broken.md").write_text("no front matter\n", encoding="utf-8")
        with self.assertRaises(ops.OpsError):
            self.add(n=3)
        with self.assertRaises(ops.OpsError):
            ops.set_status(self.vault, "J-001", "applied")

    def test_add_refuses_invalid_fields_without_burning_an_id(self):
        with self.assertRaises(ops.OpsError):
            ops.add_job(self.vault, self.locks, "  ", "Engineer", "$1K", "x", "https://b.example.com/1",
                        settings=Settings())
        self.assertEqual(self.add(), "J-001")

    def test_status_refuses_note_failing_schema(self):
        jid = self.add()
        p = self.note(jid).path
        p.write_text(p.read_text(encoding="utf-8").replace("schema: 1", "schema: 2"), encoding="utf-8")
        before = p.read_bytes()
        with self.assertRaises(ops.OpsError):
            ops.set_status(self.vault, jid, "applied")
        with self.assertRaises(ops.OpsError):
            ops.set_outcome(self.vault, jid, "ghosted")
        self.assertEqual(p.read_bytes(), before)

    def test_similar_posting_warns(self):
        self.add()
        _, w = ops.add_job(self.vault, self.locks, "Example Co 1", "Engineer", "$150K",
                           "platform", "https://boards.example.com/other/9",
                           settings=Settings())
        self.assertTrue(any("same company and role" in x for x in w))


if __name__ == "__main__":
    unittest.main()
