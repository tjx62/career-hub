"""Tests for engine.schema / engine.jobnote (fictional fixtures only)."""
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from engine import jobnote, schema  # noqa: E402
from engine.jobnote import ConflictError, FrontMatterError  # noqa: E402

NOTE = """---
schema: 1
id: J-042
company: Example Cloud Co
role: Staff Security Engineer
lane: platform
comp: "$205-231K"           # as posted
comp_max_k: 231
url: https://boards.example.com/ecc/staff-777
sightings:
  - https://www.linkedin.com/jobs/view/4400000001
status: tailored
reached: tailored
outcome:
found: 2026-12-01
applied:
updated: 2026-12-18
next: apply by Dec 10
source: ingest
jd_flag: clean
my_custom: keep me   # unknown key
aliases: [J-042]
tags: [job]
---
## Notes
free prose, contacts, [[links]]
"""


class Base(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.jobs = Path(self._td.name) / "Jobs"
        self.jobs.mkdir()
        self.locks = Path(self._td.name) / "locks"

    def write(self, name="J-042 Example Cloud Co - Staff Security Engineer.md", text=NOTE):
        p = self.jobs / name
        p.write_bytes(text.encode("utf-8"))
        return p


class ParseTests(Base):
    def test_parse_fields(self):
        f, _ = jobnote.parse_front_matter(NOTE)
        self.assertEqual(f["id"], "J-042")
        self.assertEqual(f["comp"], "$205-231K")
        self.assertEqual(f["comp_max_k"], 231)
        self.assertEqual(f["sightings"], ["https://www.linkedin.com/jobs/view/4400000001"])
        self.assertIsNone(f["outcome"])
        self.assertEqual(f["found"], "2026-12-01")
        self.assertEqual(f["aliases"], ["J-042"])
        self.assertEqual(schema.validate(f), [])

    def test_malformed_reports_file_and_line(self):
        bad = NOTE.replace("status: tailored", "status tailored")
        p = self.write(text=bad)
        with self.assertRaises(FrontMatterError) as cm:
            jobnote.read_note(p)
        self.assertEqual(cm.exception.line, 12)
        self.assertIn(p.name, str(cm.exception))

    def test_fail_closed_cases(self):
        for text in [
            "no front matter\n",
            "---\nid: J-001\n",                     # unclosed
            "---\nid: J-001\nid: J-002\n---\n",      # duplicate
            "---\n  id: J-001\n---\n",               # indent
            "---\nnext: a: b\n---\n",                # unquoted colon
            "---\ncomp: \"oops\n---\n",              # unterminated quote
            "---\ntags: [a, b\n---\n",               # unterminated list
            "---\nx: {a: 1}\n---\n",                 # flow map
            "---\nx:\n  - a\n   nested: 1\n---\n",
        ]:
            with self.assertRaises(FrontMatterError, msg=text):
                jobnote.parse_front_matter(text, "f.md")

    def test_value_roundtrip(self):
        vals = ["plain", "has: colon", "#hash", "123", "true", "null", " pad ", "say \"hi\"",
                "it's", "a, b", "", "multi\nline", "$1,000", "- dash", "[x]", "x # y"]
        for v in vals:
            line = jobnote._render_line("k", v)
            f, _ = jobnote.parse_front_matter(f"---\n{line}\n---\n")
            self.assertEqual(f["k"], v or None, line)
        for lst in (["a", "b, c", "d]"], []):
            line = jobnote._render_line("k", lst)
            f, _ = jobnote.parse_front_matter(f"---\n{line}\n---\n")
            self.assertEqual(f["k"] or [], lst, line)


class SurgeryTests(Base):
    def test_noop_and_untouched_bytes(self):
        self.assertEqual(jobnote.apply_updates(NOTE, {}), NOTE)
        out = jobnote.apply_updates(NOTE, {"status": "applied", "applied": "2026-12-19",
                                           "outcome": "ghosted", "extra_key": 7})
        a, b = NOTE.splitlines(True), out.splitlines(True)
        changed = [l for l in b if l not in a]
        self.assertEqual(sorted(l.split(":")[0] for l in changed),
                         ["applied", "extra_key", "outcome", "status"])
        self.assertIn("my_custom: keep me   # unknown key\n", out)
        self.assertIn('comp: "$205-231K"           # as posted\n', out)
        self.assertTrue(out.endswith("free prose, contacts, [[links]]\n"))
        f, _ = jobnote.parse_front_matter(out)
        self.assertEqual((f["status"], f["applied"], f["outcome"], f["extra_key"]),
                         ("applied", "2026-12-19", "ghosted", 7))

    def test_replace_block_list_and_crlf(self):
        crlf = NOTE.replace("\n", "\r\n")
        out = jobnote.apply_updates(crlf, {"sightings": ["https://x.example/1", "https://x.example/2"]})
        self.assertNotIn("\n-", out.replace("\r\n", "|"))
        self.assertNotIn("\n", out.replace("\r\n", ""))
        f, _ = jobnote.parse_front_matter(out)
        self.assertEqual(len(f["sightings"]), 2)
        self.assertTrue(out.endswith("[[links]]\r\n"))

    def test_roundtrip_new_note(self):
        f, _ = jobnote.parse_front_matter(NOTE)
        text = jobnote.render_new(f, "## Notes\nhi\n")
        f2, _ = jobnote.parse_front_matter(text)
        self.assertEqual(f, f2)
        self.assertEqual(jobnote.apply_updates(text, dict(f2)), text)

    def test_refuses_malformed(self):
        with self.assertRaises(FrontMatterError):
            jobnote.apply_updates("---\nbroken line\n---\nbody\n", {"a": 1}, "x.md")

    def test_monotonic_reached(self):
        self.assertEqual(schema.bump_reached("interview", "screen"), "interview")
        self.assertEqual(schema.bump_reached("tailored", "applied"), "applied")
        self.assertEqual(schema.bump_reached(None, "hold"), None)


class ReviewRegressionTests(Base):
    def test_edit_during_fsync_is_not_lost(self):
        p = self.write()
        n = jobnote.read_note(p)
        real = os.fsync

        def sneaky(fd):
            real(fd)
            p.write_bytes(p.read_bytes() + b"concurrent\n")
        with mock.patch("os.fsync", sneaky):
            with self.assertRaises(ConflictError):
                jobnote.update_note(p, {"status": "applied"}, expected_rev=n.rev)
        self.assertIn("concurrent", p.read_text())
        self.assertNotIn("status: applied", p.read_text())
        self.assertEqual(list(self.jobs.glob("*.tmp-*")), [])

    def test_block_list_with_blank_line_replaced_cleanly(self):
        t = NOTE.replace("  - https://www.linkedin.com/jobs/view/4400000001\n",
                         "  - one\n\n  - two\n")
        out = jobnote.apply_updates(t, {"sightings": ["x"]})
        f, _ = jobnote.parse_front_matter(out)
        self.assertEqual(f["sightings"], ["x"])

    def test_list_items_with_quotes_roundtrip(self):
        for items in (["it's"], ['say "hi", please'], ['a\\"b, c'], ["x]", "[y"], ["", "null", "12"]):
            line = jobnote._render_line("k", items)
            f, _ = jobnote.parse_front_matter(f"---\n{line}\n---\n")
            self.assertEqual(f["k"], items, line)
        f, _ = jobnote.parse_front_matter('---\nnext: "say \\" # now"   # c\n---\n')
        self.assertEqual(f["next"], 'say " # now')

    def test_structural_yaml_rejected(self):
        for v in ["- nested", "a:\tb", "? key"]:
            with self.assertRaises(FrontMatterError, msg=v):
                jobnote.parse_front_matter(f"---\nx: {v}\n---\n")

    def test_schema_types(self):
        bad = {"schema": True, "id": "J-001", "company": 123, "role": ["x"], "status": "matrix"}
        self.assertTrue(schema.validate(bad))
        p = self.write(text=NOTE.replace("company: Example Cloud Co", "company: 123"))
        idx = jobnote.build_index(self.jobs)
        self.assertTrue(idx.problems)
        idx.notes[0].dedupe_key()  # must not raise

    def test_create_fallback_never_overwrites(self):
        f, _ = jobnote.parse_front_matter(NOTE)
        p = self.jobs / "J-042 a.md"
        with mock.patch("os.link", side_effect=OSError("no links")):
            jobnote.create_note(p, f, "one\n")
            with self.assertRaises(jobnote.JobNoteError):
                jobnote.create_note(p, f, "two\n")
        self.assertEqual(jobnote.read_note(p).body, "one\n")


class ReviewRound2Tests(Base):
    def test_comments_between_keys_survive(self):
        t = "---\nstatus: tailored\n  # preserve me\nrole: Engineer\n---\nb\n"
        out = jobnote.apply_updates(t, {"status": "applied"})
        self.assertEqual(out, "---\nstatus: applied\n  # preserve me\nrole: Engineer\n---\nb\n")

    def test_doubled_apostrophes(self):
        f, _ = jobnote.parse_front_matter("---\nnext: 'it''s # fine'\naliases: ['it''s, fine', b]\n---\n")
        self.assertEqual(f["next"], "it's # fine")
        self.assertEqual(f["aliases"], ["it's, fine", "b"])

    def test_unicode_line_separator_roundtrips(self):
        p = self.write()
        n = jobnote.update_note(p, {"next": "apply\u2028tomorrow\x85 ok"})
        self.assertEqual(n.fields["next"], "apply\u2028tomorrow\x85 ok")
        self.assertEqual(n.body, "## Notes\nfree prose, contacts, [[links]]\n")

    def test_index_survives_unreadable_file(self):
        self.write()
        bad = self.write("J-050 gone.md")
        orig = jobnote.read_note

        def flaky(path):
            if Path(path).name.startswith("J-050"):
                raise PermissionError("denied")
            return orig(path)
        with mock.patch.object(jobnote, "read_note", flaky):
            idx = jobnote.build_index(self.jobs)
        self.assertEqual(len(idx.notes), 1)
        self.assertIn("J-050", idx.errors[0])

    def test_floats(self):
        for v in (1e20, 1e-6, 2.5, -3.0):
            f, _ = jobnote.parse_front_matter("---\n" + jobnote._render_line("k", v) + "\n---\n")
            self.assertEqual(f["k"], v)
        with self.assertRaises(jobnote.JobNoteError):
            jobnote.format_value(float("nan"))


class ReviewRound3Tests(Base):
    def test_list_with_interior_comments_and_blanks(self):
        for mid in ("  # keep\n", "# keep\n", "   \n", "\n"):
            t = f"---\nsightings:\n  - old1\n{mid}  - old2\n# after\nrole: R\n---\nb\n"
            out = jobnote.apply_updates(t, {"sightings": ["n"]})
            f, _ = jobnote.parse_front_matter(out)
            self.assertEqual(f["sightings"], ["n"], mid)
            self.assertIn("# after\nrole: R\n---\nb\n", out)


class WriteTests(Base):
    def test_update_roundtrip_on_disk(self):
        p = self.write()
        n = jobnote.update_note(p, {"status": "applied"})
        self.assertEqual(n.fields["status"], "applied")
        self.assertEqual(n.body, "## Notes\nfree prose, contacts, [[links]]\n")
        self.assertEqual([x.name for x in self.jobs.iterdir()], [p.name])  # no temp left

    def test_stale_revision_refused(self):
        p = self.write()
        n = jobnote.read_note(p)
        jobnote.update_note(p, {"next": "someone else edited"})  # concurrent writer
        with self.assertRaises(ConflictError):
            jobnote.update_note(p, {"status": "applied"}, expected_rev=n.rev)
        self.assertEqual(jobnote.read_note(p).fields["next"], "someone else edited")
        # fresh revision works
        jobnote.update_note(p, {"status": "applied"}, expected_rev=jobnote.read_note(p).rev)

    def test_edit_between_read_and_replace_is_reapplied_once_then_refused(self):
        p = self.write()
        real = jobnote.atomic_write
        calls = {"n": 0}
        orig_read = jobnote.read_note

        def sneaky(path):
            n = orig_read(path)
            if calls["n"] < 1:  # concurrent edit lands right after our read
                calls["n"] += 1
                p.write_bytes(p.read_bytes() + b"more body\n")
            return n

        with mock.patch.object(jobnote, "read_note", sneaky):
            n = jobnote.update_note(p, {"status": "applied"})
        self.assertIn("more body", p.read_text())  # concurrent edit preserved
        self.assertEqual(n.fields["status"], "applied")

        def always(path):
            n = orig_read(path)
            p.write_bytes(p.read_bytes() + b"x\n")
            return n
        before = p.read_bytes()
        with mock.patch.object(jobnote, "read_note", always):
            with self.assertRaises(ConflictError):
                jobnote.update_note(p, {"status": "offer"})
        self.assertTrue(p.read_bytes().startswith(before))
        self.assertNotIn("status: offer", p.read_text())

    def test_threads_never_lose_an_edit(self):
        p = self.write()
        errs = []

        def worker(i):
            try:
                jobnote.update_note(p, {f"k{i}": i})
            except ConflictError:
                pass
            except Exception as e:  # noqa
                errs.append(e)
        ts = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(errs, [])
        self.assertEqual(sorted(k for k in jobnote.read_note(p).fields if k.startswith("k")),
                         sorted(f"k{i}" for i in range(8)))  # no lost update, never torn
        self.assertEqual([x.name for x in self.jobs.glob("*.tmp-*")], [])

    def test_crash_mid_write_leaves_original(self):
        p = self.write()
        before = p.read_bytes()
        with mock.patch("os.replace", side_effect=OSError("power cut")):
            with self.assertRaises(OSError):
                jobnote.update_note(p, {"status": "applied"})
        self.assertEqual(p.read_bytes(), before)
        self.assertEqual(list(self.jobs.glob("*.tmp-*")), [])
        # a crash that kills the process leaves a stray temp: the index ignores it
        (self.jobs / "J-042 x.md.tmp-999").write_bytes(b"---\nhalf")
        self.assertEqual(len(jobnote.build_index(self.jobs).notes), 1)
        self.assertEqual(jobnote.build_index(self.jobs).errors, [])

    def test_crash_mid_write_before_fsync(self):
        p = self.write()
        before = p.read_bytes()
        with mock.patch("os.fsync", side_effect=OSError("disk gone")):
            with self.assertRaises(OSError):
                jobnote.update_note(p, {"status": "applied"})
        self.assertEqual(p.read_bytes(), before)

    def test_malformed_note_not_written(self):
        p = self.write(text="---\nnope\n---\nbody\n")
        before = p.read_bytes()
        with self.assertRaises(FrontMatterError):
            jobnote.update_note(p, {"status": "applied"})
        self.assertEqual(p.read_bytes(), before)

    def test_create_refuses_existing(self):
        f, _ = jobnote.parse_front_matter(NOTE)
        p = self.jobs / "J-042 a.md"
        jobnote.create_note(p, f, "body\n")
        with self.assertRaises(jobnote.JobNoteError):
            jobnote.create_note(p, f, "other\n")
        self.assertEqual(jobnote.read_note(p).body, "body\n")
        self.assertEqual(list(self.jobs.glob("*.tmp-*")), [])


class IndexTests(Base):
    def test_index_ids_dupes_and_errors(self):
        self.write()
        self.write("J-043 other.md", NOTE.replace("J-042", "J-043").replace("Staff Security Engineer", "Other Role"))
        self.write("J-044 broken.md", "---\nbad line\n---\n")
        self.write("J-042 conflict copy.md", NOTE)
        (self.jobs / "README.md").write_text("not a job")
        idx = jobnote.build_index(self.jobs)
        self.assertEqual(len(idx.notes), 3)
        self.assertEqual(len(idx.errors), 1)
        self.assertIn("J-044 broken.md:2", idx.errors[0])
        self.assertEqual(list(idx.duplicate_ids), ["J-042"])
        self.assertEqual(idx.max_number(), 43)
        with self.assertRaises(FrontMatterError):
            jobnote.build_index(self.jobs, strict=True)

    def test_schema_problems_reported(self):
        self.write(text=NOTE.replace("status: tailored", "status: pending"))
        self.assertTrue(any("status" in x for x in jobnote.build_index(self.jobs).problems))

    def test_allocate_ids(self):
        self.write()
        idx = jobnote.build_index(self.jobs)
        self.assertEqual(jobnote.allocate_id(idx, self.locks), "J-043")
        self.assertEqual(jobnote.allocate_id(idx, self.locks), "J-044")  # claimed, not reused

    def test_allocate_width_grows(self):
        self.write("J-999 big.md", NOTE.replace("J-042", "J-999"))
        idx = jobnote.build_index(self.jobs)
        self.assertEqual(jobnote.allocate_id(idx, self.locks), "J-1000")

    def test_allocate_concurrent_unique(self):
        idx = jobnote.build_index(self.jobs)
        got, lock = [], threading.Lock()

        def w():
            j = jobnote.allocate_id(idx, self.locks)
            with lock:
                got.append(j)
        ts = [threading.Thread(target=w) for _ in range(12)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(len(set(got)), 12)

    def test_dedupe_key(self):
        self.write()
        idx = jobnote.build_index(self.jobs)
        dup = idx.find_duplicate("EXAMPLE  cloud co.", "staff security engineer",
                                 "https://boards.example.com/ecc/staff-777/")
        self.assertIsNotNone(dup)
        self.assertIsNone(idx.find_duplicate("Example Cloud Co", "Staff Security Engineer",
                                             "https://boards.example.com/ecc/other"))
        self.assertEqual(len(idx.similar("Example Cloud Co", "Staff Security Engineer")), 1)

    def test_filename_cap_and_sanitize(self):
        n = jobnote.note_filename("J-042", "Ex/ample: Co", "Role " * 40)
        self.assertLessEqual(len(n), 80)
        self.assertTrue(n.startswith("J-042 Ex-ample - Co - Role") and n.endswith(".md"))
        self.assertNotIn("/", n)


if __name__ == "__main__":
    unittest.main()
