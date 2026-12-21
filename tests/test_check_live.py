"""CH-32/CH-37: check-live reports whether tracked postings are still open (fail safe); closes only
with --write --close-gone, behind guardrails."""
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

import career  # noqa: E402
from engine import jobnote, live_check, paths, schema, tracker_ops  # noqa: E402
from engine.live_check import FetchError, classify  # noqa: E402

ASHBY_LIST = json.dumps({"jobs": [{"id": "aaaa-1111"}, {"id": "bbbb-2222"}]}).encode()
OK_ITEM = json.dumps({"id": 123}).encode()

URLS = {
    "J-001": "https://boards.greenhouse.io/fixco/jobs/111",        # greenhouse open
    "J-002": "https://job-boards.greenhouse.io/fixco/jobs/222",    # greenhouse gone
    "J-003": "https://jobs.ashbyhq.com/fixboard/aaaa-1111",        # ashby open
    "J-004": "https://jobs.ashbyhq.com/fixboard/zzzz-9999",        # ashby gone (same board)
    "J-005": "https://jobs.lever.co/fixlever/abc-123",             # lever open
    "J-006": "https://jobs.lever.co/fixlever/gone-456",            # lever gone
    "J-007": "https://fixco.wd5.myworkdayjobs.com/en-US/Careers/job/Remote/X_R1",
    "J-008": "http://boards.greenhouse.io/fixco/jobs/333",         # http
    "J-022": "https://careers.example.com/jobs/1?gh_jid=5",        # employer page
    "J-024": "https://boards.greenhouse.io/fixco/jobs/500",        # 5xx
}


def fake_fetch_factory(calls):
    def fetch(url):
        calls.append(url)
        if url.endswith("/jobs/111"):
            return 200, json.dumps({"id": 111}).encode()
        if url.endswith("/jobs/222"):
            return 404, b""
        if url.endswith("/jobs/500"):
            raise FetchError("HTTP 503")
        if "posting-api/job-board/fixboard" in url:
            return 200, ASHBY_LIST
        if url.endswith("/abc-123"):
            return 200, json.dumps({"id": "abc-123"}).encode()
        if url.endswith("/gone-456"):
            return 404, b""
        raise AssertionError(f"unexpected request {url}")
    return fetch


class ClassifyTests(unittest.TestCase):
    def test_shapes(self):
        g = classify("https://boards.greenhouse.io/acme/jobs/42")
        self.assertEqual((g.ats, g.kind, g.api_url),
                         ("greenhouse", "item", "https://boards-api.greenhouse.io/v1/boards/acme/jobs/42"))
        self.assertEqual(classify("https://boards.greenhouse.io/embed/job_app?for=acme&token=42").api_url, g.api_url)
        self.assertEqual(classify("https://job-boards.greenhouse.io/acme?gh_jid=42").api_url, g.api_url)
        a = classify("https://jobs.ashbyhq.com/acme/uuid-1?x=1")
        self.assertEqual((a.kind, a.api_url), ("list", "https://api.ashbyhq.com/posting-api/job-board/acme"))
        self.assertEqual(classify("https://jobs.lever.co/acme/id-1").api_url, "https://api.lever.co/v0/postings/acme/id-1")
        self.assertIn("api.eu.lever.co", classify("https://jobs.eu.lever.co/acme/id-1").api_url)

    def test_unknowns(self):
        for u, ats in [("http://boards.greenhouse.io/a/jobs/1", "other"),
                       ("https://careers.example.com/x?gh_jid=1", "other"),
                       ("https://evilgreenhouse.io/a/jobs/1", "other"),
                       ("https://x.myworkdayjobs.com/en/Site/job/1", "workday"),
                       ("https://x.wd5.myworkdayjobs.com/en/Site/job/1", "workday"),
                       ("https://boards.greenhouse.io/acme/jobs/notnum", "greenhouse"),
                       ("https://boards.greenhouse.io/a%2f../jobs/1", "greenhouse"),
                       ("https://api.lever.co/v0/postings/acme/abc-123", "other"),
                       ("https://api.ashbyhq.com/posting-api/job-board/acme", "other"),
                       ("https://boards-api.greenhouse.io/v1/boards/a/jobs/1", "other"),
                       ("https://jobs.lever.co/./abc-123", "lever"),
                       ("https://jobs.lever.co/acme/abc-123\nfoo", "other"),
                       ("", "other")]:
            t = classify(u)
            self.assertEqual((t.kind, t.ats), ("", ats), u)
            self.assertTrue(t.reason, u)
        self.assertIn("check by hand", classify("https://x.myworkdayjobs.com/en/Site/job/1").reason)


class JudgeTests(unittest.TestCase):
    def verdict(self, url, fetch):
        return live_check.check_targets({"k": classify(url)}, fetch)["k"]

    def test_failures_are_unknown_never_gone(self):
        gh = "https://boards.greenhouse.io/a/jobs/1"
        for fetch in (mock.Mock(side_effect=FetchError("timeout")),
                      mock.Mock(side_effect=OSError("boom")),
                      lambda u: (500, b""), lambda u: (429, b""), lambda u: (302, b""),
                      lambda u: (200, b"<html>not json"), lambda u: (200, b"[]")):
            self.assertEqual(self.verdict(gh, fetch).live, "unknown")
        ash = "https://jobs.ashbyhq.com/a/x"
        for body in (b"nope", b"{}", b'{"jobs": "x"}', b'{"jobs": [1]}'):
            self.assertEqual(self.verdict(ash, lambda u, b=body: (200, b)).live, "unknown")
        self.assertEqual(self.verdict(ash, lambda u: (503, b"")).live, "unknown")
        self.assertEqual(self.verdict("https://jobs.lever.co/a/b", lambda u: (200, b"{}")).live, "unknown")

    def test_default_fetch_refuses_bad_urls(self):
        for u in ("http://boards-api.greenhouse.io/x", "https://example.com/x", "file:///etc/passwd"):
            with self.assertRaises(FetchError):
                live_check.default_fetch(u)

    def test_redirects_are_not_followed(self):
        with self.assertRaises(FetchError):
            live_check._NoRedirect().redirect_request(mock.Mock(), None, 302, "x", {},
                                                      "https://jobs.lever.co/unrelated/missing")

    def test_wrong_or_malformed_answers_are_unknown(self):
        gh = "https://boards.greenhouse.io/a/jobs/123"
        self.assertEqual(self.verdict(gh, lambda u: (200, b'{"id": 999}')).live, "unknown")
        self.assertEqual(self.verdict(gh, lambda u: (200, b'{"id": 123}')).live, "open")
        self.assertEqual(self.verdict(gh, lambda u: (200, b'{"id": true}')).live, "unknown")
        ash = "https://jobs.ashbyhq.com/a/x"
        for body in (b'{"jobs":[{}]}', b'{"jobs":[{"id":null}]}', b'{"jobs":[{"id":5}]}'):
            self.assertEqual(self.verdict(ash, lambda u, b=body: (200, b)).live, "unknown")
        self.assertEqual(self.verdict(ash, lambda u: (200, b'{"jobs": []}')).live, "gone")

    def test_malformed_url_is_unknown_not_a_crash(self):
        t = classify("https://[broken/jobs/123")
        self.assertEqual((t.kind, t.ats), ("", "other"))
        self.assertEqual(classify("https://boards.greenhouse.io:99999/a/jobs/1").kind, "")


WD = "https://fixco.wd5.myworkdayjobs.com/en-US/Careers/job/Remote-US/Platform-Engineer_R-100"
WD_OK = json.dumps({"jobPostingInfo": {"id": "abc", "title": "Platform Engineer", "jobReqId": "R-100",
                                       "canApply": True, "posted": True, "startDate": "2026-01-01"}}).encode()


class WorkdayTests(unittest.TestCase):
    def verdict(self, fetch, url=WD):
        return live_check.check_targets({"k": classify(url)}, fetch)["k"]

    def body(self, **kw):
        info = {"title": "Platform Engineer", "jobReqId": "R-100", "canApply": True, "posted": True}
        info.update(kw)
        return json.dumps({"jobPostingInfo": info}).encode()

    def test_classify_shapes(self):
        api = "https://fixco.wd5.myworkdayjobs.com/wday/cxs/fixco/Careers/job/Remote-US/Platform-Engineer_R-100"
        for u in (WD, "https://fixco.wd5.myworkdayjobs.com/Careers/job/Remote-US/Platform-Engineer_R-100?x=1"):
            t = classify(u)
            self.assertEqual((t.ats, t.kind, t.api_url, t.ident), ("workday", "item", api, "R-100"), u)
        d = classify("https://fixco.wd12.myworkdayjobs.com/en/Careers/details/Platform-Engineer_R-100")
        self.assertEqual(d.api_url, "https://fixco.wd12.myworkdayjobs.com/wday/cxs/fixco/Careers/job/Platform-Engineer_R-100")
        self.assertEqual(classify("https://fixco.wd1.myworkdayjobs.com/Careers/job/Platform-Engineer_R-100").kind, "item")
        t = classify("https://fixco.wd1.myworkdayjobs.com/us/job/Remote-US/Platform-Engineer_R-100")   # site "us"
        self.assertIn("/cxs/fixco/us/job/", t.api_url)
        t = classify("https://fixco.wd1.myworkdayjobs.com/en-US/us/job/Remote-US/Platform-Engineer_R-100")
        self.assertIn("/cxs/fixco/us/job/", t.api_url)

    def test_odd_shapes_are_unknown(self):
        for u in ("https://fixco.wd5.myworkdayjobs.com/en-US/Careers",
                  "https://fixco.wd5.myworkdayjobs.com/en-US/Careers/job/Remote/NoReqId",
                  "https://fixco.wd5.myworkdayjobs.com/Careers/other/Remote/X_R1",
                  "https://fixco.wd5.myworkdayjobs.com/Careers/details/a/b/X_R1",
                  "https://myworkdayjobs.com/Careers/job/Remote/X_R1",
                  "https://fixco.example.myworkdayjobs.com/Careers/job/Remote/X_R1",
                  "https://fixco.wd5.myworkdayjobs.com/Careers/job/../X_R1",
                  "http://fixco.wd5.myworkdayjobs.com/Careers/job/Remote/X_R1"):
            t = classify(u)
            self.assertEqual(t.kind, "", u)
            self.assertTrue(t.reason)
        self.assertEqual(self.verdict(lambda u: self.fail("must not fetch"),
                                      "https://fixco.wd5.myworkdayjobs.com/en-US/Careers").live, "unknown")

    def test_open_gone_and_unknown(self):
        asked = []

        def ok(u):
            asked.append(u)
            return 200, WD_OK
        v = self.verdict(ok)
        self.assertEqual((v.live, v.definite), ("open", False))
        self.assertIn("/wday/cxs/fixco/Careers/job/Remote-US/Platform-Engineer_R-100", asked[0])
        v = self.verdict(lambda u: (404, b""))
        self.assertEqual((v.live, v.definite), ("gone", False))      # never definite: Workday is not auto-closable
        for fetch in (lambda u: (500, b""), lambda u: (429, b""), lambda u: (302, b""), lambda u: (403, b""),
                      mock.Mock(side_effect=FetchError("HTTP 503")), mock.Mock(side_effect=FetchError("timeout")),
                      lambda u: (200, b"<html>"), lambda u: (200, b"[]"), lambda u: (200, b"{}"),
                      lambda u: (200, b'{"jobPostingInfo": {}}'), lambda u: (200, b'{"jobPostingInfo": []}')):
            self.assertEqual(self.verdict(fetch).live, "unknown")

    def test_wrong_posting_is_unknown_and_id_quirks_are_tolerated(self):
        self.assertEqual(self.verdict(lambda u: (200, self.body(jobReqId="R-999"))).live, "unknown")
        self.assertEqual(self.verdict(lambda u: (200, self.body(jobReqId=5))).live, "unknown")
        self.assertEqual(self.verdict(lambda u: (200, self.body(jobReqId="R.100"))).live, "open")
        rep = WD.replace("_R-100", "_R-100-2")
        self.assertEqual(self.verdict(lambda u: (200, self.body()), rep).live, "open")

    def test_closed_markers_only_when_unambiguous(self):
        self.assertEqual(self.verdict(lambda u: (200, self.body(endDate="2020-01-01"))).live, "gone")
        self.assertEqual(self.verdict(lambda u: (200, self.body(canApply=False, posted=False))).live, "gone")
        for kw in ({"canApply": False}, {"endDate": "2999-01-01"}, {"endDate": "soon"}, {"endDate": 5}):
            self.assertEqual(self.verdict(lambda u, kw=kw: (200, self.body(**kw))).live, "open", kw)

    def test_hosts_by_family(self):
        rows = [live_check.Row(f"J-{i}", "c", "r", "x", live, "", url) for i, (live, url) in enumerate([
            ("unknown", "https://jobs.smartrecruiters.com/Acme/1"), ("unknown", "https://acme.icims.com/jobs/1"),
            ("unknown", "https://acme.icims.com/jobs/2"), ("unknown", "https://careers.example.com/a"),
            ("unknown", "https://[broken"), ("open", "https://acme.icims.com/jobs/3")])]
        got = live_check.unknown_hosts(rows)
        self.assertEqual(got["icims"], {"icims": 2})                  # no tenant subdomain is listed
        self.assertEqual(got["smartrecruiters"], {"smartrecruiters": 1})
        self.assertEqual(got["custom"], {"careers.example.com": 1})
        self.assertEqual(got["invalid"], {"": 1})


class VaultBase(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.addCleanup(self._t.cleanup)
        root = Path(self._t.name)
        self.vault = root / "vault"
        shutil.copytree(REPO / "examples" / "vault", self.vault)
        self.state = root / "state"
        self.state.mkdir()
        p = mock.patch.dict(os.environ, {"CAREER_STATE_DIR": str(self.state)})
        p.start()
        self.addCleanup(p.stop)
        os.environ.pop("CAREER_VAULT", None)
        jobs = self.vault / "Jobs"
        for f in jobs.glob("J-*.md"):
            jid = f.name[:5]
            jobnote.update_note(f, {"url": URLS[jid], "status": "tailored"})
        # a closed job that has a live-looking URL must be skipped
        src = next(jobs.glob("J-001 *.md"))
        self.closed = jobs / src.name.replace("J-001", "J-030")
        self.closed.write_bytes(src.read_bytes())
        jobnote.update_note(self.closed, {"id": "J-030", "url": "https://boards.greenhouse.io/fixco/jobs/999",
                                          "status": "closed"})
        self.calls = []
        self.fetch = fake_fetch_factory(self.calls)

    def notes(self):
        return {n.id: n for n in jobnote.build_index(self.vault / "Jobs").notes}

    def raw(self):
        return {f.name: f.read_bytes() for f in (self.vault / "Jobs").glob("J-*.md")}

    def cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch("engine.live_check.default_fetch", self.fetch), \
                redirect_stdout(out), redirect_stderr(err):
            rc = career.main(["check-live", *argv, "--home", str(self.vault)])
        return rc, out.getvalue(), err.getvalue()


class VaultRunTests(VaultBase):
    def test_verdicts_and_skips(self):
        rows, skipped = live_check.run(self.vault / "Jobs" / "..", fetch=self.fetch)
        got = {r.jid: r.live for r in rows}
        self.assertEqual(got, {"J-001": "open", "J-002": "gone", "J-003": "open", "J-004": "gone",
                               "J-005": "open", "J-006": "gone", "J-007": "unknown", "J-008": "unknown",
                               "J-022": "unknown", "J-024": "unknown"})
        self.assertNotIn(self.closed.name[:5], got)
        self.assertTrue(skipped >= 1)
        self.assertFalse(any("/999" in c for c in self.calls))
        # one request per Ashby board, however many jobs share it
        self.assertEqual(sum("posting-api/job-board/fixboard" in c for c in self.calls), 1)

    def test_dry_run_writes_nothing_and_prints_close_command(self):
        before = self.raw()
        rc, out, _ = self.cli()
        self.assertEqual(rc, 0)
        self.assertEqual(self.raw(), before)
        self.assertFalse(list(self.state.rglob("live-check.json")))
        self.assertIn("open 3, gone 3, unknown 4", out)
        self.assertIn("J-002", out)
        self.assertIn('python career.py outcome J-002 not-selected --home', out)
        self.assertNotIn("outcome J-001", out)

    def test_jid_filter(self):
        rc, out, _ = self.cli("--jid", "J-002")
        self.assertEqual(rc, 0)
        self.assertEqual(self.calls, ["https://boards-api.greenhouse.io/v1/boards/fixco/jobs/222"])
        self.assertNotIn("J-001 ", out)
        rc, _, err = self.cli("--jid", "J-777")
        self.assertEqual(rc, 1)
        self.assertEqual(self.cli("--jid", "nope")[0], 2)

    def test_json(self):
        rc, out, _ = self.cli("--json")
        d = json.loads(out)
        self.assertEqual(d["counts"], {"open": 3, "gone": 3, "unknown": 4})
        self.assertEqual(len(d["close_commands"]), 3)
        self.assertEqual(sum(sum(h.values()) for h in d["unknown_hosts"].values()), 4)

    def test_hosts_flag_prints_families_without_company_or_role(self):
        rc, out, _ = self.cli("--hosts")
        self.assertEqual(rc, 0)
        self.assertIn("unknown by ATS family", out)
        self.assertIn("workday: 1", out)
        self.assertIn("careers.example.com 1", out)
        tail = out.split("unknown by ATS family")[1]
        self.assertNotIn("Example Cloud Co", tail)

    def test_write_sets_only_the_two_fields_and_never_closes(self):
        before_notes, before_raw = self.notes(), self.raw()
        rc, out, err = self.cli("--write")
        self.assertEqual(rc, 0, out + err)
        after = self.notes()
        for jid, n in after.items():
            old = before_notes[jid]
            if jid in URLS:
                self.assertIn(n.fields["live"], schema.LIVE_ENUM)
                self.assertTrue(schema.valid_date(n.fields["live_checked"]))
                rest = {k: v for k, v in n.fields.items() if k not in ("live", "live_checked")}
                was = {k: v for k, v in old.fields.items() if k not in ("live", "live_checked")}
                self.assertEqual(rest, was)                      # status/outcome/next/updated untouched
                self.assertEqual(schema.validate(n.fields), [])
            else:
                self.assertEqual(n.raw, old.raw)                 # closed note not touched at all
        self.assertEqual(after["J-002"].fields["live"], "gone")
        self.assertEqual(after["J-002"].fields["status"], "tailored")
        # byte-level: only two lines added to a note
        f = next(self.vault.joinpath("Jobs").glob("J-002 *.md"))
        added = set(f.read_text("utf-8").splitlines()) - set(before_raw[f.name].decode().splitlines())
        self.assertEqual({a.split(":")[0] for a in added}, {"live", "live_checked"})
        state = json.loads(next(self.state.rglob("live-check.json")).read_text("utf-8"))
        self.assertEqual(state["J-002"]["live"], "gone")
        # idempotent second run
        self.assertEqual(self.cli("--write")[0], 0)

    def test_url_changed_during_check_is_not_written(self):
        rows, _ = live_check.run(self.vault, fetch=self.fetch)
        f = next((self.vault / "Jobs").glob("J-002 *.md"))
        jobnote.update_note(f, {"url": "https://boards.greenhouse.io/fixco/jobs/12345"})
        problems = live_check.record(self.vault, paths.find_home(None, str(self.vault)).evidence_dir, rows)
        self.assertEqual(len(problems), 1)
        self.assertIn("J-002", problems[0])
        self.assertNotIn("live", self.notes()["J-002"].fields)
        self.assertEqual(self.notes()["J-001"].fields["live"], "open")

    def test_fields_registered_in_schema(self):
        self.assertIn("live", schema.FIELD_ORDER)
        self.assertIn("live_checked", schema.FIELD_ORDER)
        self.assertTrue(schema.validate({"schema": 1, "id": "J-001", "company": "a", "role": "b",
                                         "status": "matrix", "live": "maybe"}))
        self.assertTrue(schema.validate({"schema": 1, "id": "J-001", "company": "a", "role": "b",
                                         "status": "matrix", "live_checked": "2026-13-01"}))


GH_BOARD = json.dumps({"jobs": [{"id": 111}, {"id": 500}]}).encode()
LEVER_BOARD = json.dumps([{"id": "abc-123"}]).encode()


class CloseGoneTests(VaultBase):
    GH_LIST = "boards-api.greenhouse.io/v1/boards/fixco/jobs"

    def setUp(self):
        super().setUp()
        self.over = {}                      # url suffix/substring -> callable(url) or (status, body)
        base = self.fetch

        def fetch(url):
            for k, v in self.over.items():
                if url.endswith(k):
                    self.calls.append(url)
                    if isinstance(v, Exception):
                        raise v
                    return v(url) if callable(v) else v
            if url.endswith("/v1/boards/fixco/jobs"):
                self.calls.append(url)
                return 200, GH_BOARD
            if url.endswith("/v0/postings/fixlever"):
                self.calls.append(url)
                return 200, LEVER_BOARD
            return base(url)
        self.fetch = fetch
        self.home = paths.find_home(None, str(self.vault))
        self.sp = live_check.state_path(self.home.evidence_dir)

    def seed(self, hours=25, *jids):
        st = {}
        for j in jids:
            ts = (datetime.now(timezone.utc) - timedelta(hours=hours)).strftime(live_check.STAMP)
            st[j] = {"live": "gone", "checked": "2026-01-01", "reason": "x", "ats": "x", "first_gone": ts}
        self.sp.parent.mkdir(parents=True, exist_ok=True)
        self.sp.write_text(json.dumps(st), encoding="utf-8")

    def status(self, jid):
        return self.notes()[jid].fields["status"]

    def close_run(self, *extra):
        return self.cli("--write", "--close-gone", *extra)

    def assertHeld(self, jid, guardrail, text=""):
        rc, out, err = self.close_run()
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(self.status(jid), "tailored")
        line = next(ln for ln in out.splitlines() if ln.startswith(f"held back {jid} "))
        self.assertIn(f"[{guardrail}]", line)
        self.assertIn(text, line)
        return out

    def test_closes_after_two_sightings_20h_apart(self):
        self.seed(25, "J-002", "J-006")
        before = self.notes()
        rc, out, err = self.close_run()
        self.assertEqual(rc, 0, out + err)
        today = __import__("datetime").date.today().isoformat()
        for jid in ("J-002", "J-006"):
            f = self.notes()[jid].fields
            self.assertEqual((f["status"], f["closed"], f["updated"]), ("closed", today, today))
            self.assertNotIn("outcome", f)
            self.assertEqual(f["next"], f"auto-closed {today}: posting gone (check-live, confirmed twice); "
                                        f"reopen with: python career.py status {jid} tailored")
            self.assertEqual(schema.validate(f), [])
            keep = ("status", "closed", "updated", "next", "live", "live_checked", "reached")
            self.assertEqual({k: v for k, v in f.items() if k not in keep},
                             {k: v for k, v in before[jid].fields.items() if k not in keep})
            self.assertIn(f"closed {jid} (was tailored); reopen: python career.py status {jid} tailored --home", out)
        self.assertIn("closed now 2", out)
        for jid in ("J-001", "J-003", "J-004", "J-005"):             # open / ashby: untouched status
            self.assertEqual(self.status(jid), "tailored")
        st = json.loads(self.sp.read_text("utf-8"))
        self.assertEqual(st["J-002"]["closed_from"], "tailored")
        # reopened by the person: never auto-closed again, even though the posting is still gone
        tracker_ops.set_status(self.vault, "J-002", "tailored")
        self.assertEqual(self.close_run()[0], 0)
        self.assertEqual(self.status("J-002"), "tailored")
        self.assertIn("[reopened]", self.close_run()[1])

    def test_dry_run_would_close_writes_nothing(self):
        self.seed(25, "J-002")
        before = self.raw()
        rc, out, _ = self.cli("--close-gone")
        self.assertEqual(rc, 0)
        self.assertEqual(self.raw(), before)
        self.assertIn("would close J-002", out)
        self.assertIn("would close 1", out)
        self.assertIn("held back J-004 [signal]", out)
        d = json.loads(self.cli("--close-gone", "--json")[1])
        self.assertEqual(d["close_gone"]["would_close"], ["J-002"])

    def test_no_close_gone_flag_never_changes_status(self):
        self.seed(25, "J-002", "J-006")
        before = {j: n.fields["status"] for j, n in self.notes().items()}
        self.assertEqual(self.cli("--write")[0], 0)
        self.assertEqual(self.cli()[0], 0)
        self.assertEqual({j: n.fields["status"] for j, n in self.notes().items()}, before)

    def test_first_sighting_then_under_20h(self):
        out = self.assertHeld("J-002", "history", "first sighting")
        self.assertIn("gone but held back", out)
        self.assertIn("first_gone", json.loads(self.sp.read_text("utf-8"))["J-002"])
        self.assertHeld("J-002", "history", "needs 20h")                 # immediately again
        self.seed(19, "J-002")
        self.assertHeld("J-002", "history", "19.")

    def test_ashby_list_absence_never_closes(self):
        self.seed(25, "J-004")
        self.assertHeld("J-004", "signal")

    def test_workday_gone_never_closes(self):
        self.seed(25, "J-007")                                     # even gone twice, 20 h apart
        self.over = {"/X_R1": (404, b"")}
        out = self.assertHeld("J-007", "signal", "Workday never auto-closes")
        self.assertEqual(self.notes()["J-007"].fields["live"], "gone")   # still Possibly closed
        self.assertIn("python career.py outcome J-007", out)

    def test_errors_never_close(self):
        self.seed(25, "J-002")
        for ans in (FetchError("HTTP 503"), FetchError("HTTP 429"), FetchError("timed out"), (500, b"")):
            self.over = {"/jobs/222": ans}
            rc, out, _ = self.close_run()
            self.assertEqual(self.status("J-002"), "tailored", ans)
            self.assertEqual(self.notes()["J-002"].fields["live"], "unknown")
            self.assertNotIn("held back J-002", out)               # unknown is not gone at all

    def test_board_not_alive_never_closes(self):
        self.seed(25, "J-002")
        for ans, text in (((404, b""), "unreachable/moved"), ((200, b'{"jobs": []}'), "unreachable/moved"),
                          ((200, b"<html>"), "unreachable/moved"), (FetchError("HTTP 503"), "unreachable/moved"),
                          ((200, json.dumps({"jobs": [{"id": 222}]}).encode()), "still on the board")):
            self.over = {self.GH_LIST: ans}
            self.seed(25, "J-002")
            self.assertHeld("J-002", "board", text)
        self.seed(25, "J-006")
        self.over = {"/v0/postings/fixlever": (200, b"[]")}
        self.assertHeld("J-006", "board", "unreachable/moved")

    def test_mass_event_closes_none_of_that_board(self):
        for jid, n in (("J-001", 223), ("J-024", 224)):
            f = next((self.vault / "Jobs").glob(f"{jid} *.md"))
            jobnote.update_note(f, {"url": f"https://boards.greenhouse.io/fixco/jobs/{n}"})
        self.over = {"/jobs/223": (404, b""), "/jobs/224": (404, b"")}
        self.seed(25, "J-001", "J-002", "J-024", "J-006")
        out = self.assertHeld("J-002", "mass", "3 of 3")
        self.assertIn("migration", out)
        self.assertEqual(self.status("J-001"), "tailored")
        self.assertEqual(self.status("J-006"), "closed")             # other board unaffected

    def test_applied_or_later_and_hold_never_close(self):
        f = next((self.vault / "Jobs").glob("J-002 *.md"))
        for st in ("applied", "interview", "hold"):
            jobnote.update_note(f, {"status": st})
            self.seed(25, "J-002")
            self.assertEqual(self.close_run()[0], 0)
            self.assertEqual(self.status("J-002"), st)
            self.assertIn(f"held back J-002 [status]", self.close_run()[1])

    def test_live_pin_keep_never_closes(self):
        f = next((self.vault / "Jobs").glob("J-002 *.md"))
        jobnote.update_note(f, {"live_pin": "keep"})
        self.assertEqual(schema.validate(self.notes()["J-002"].fields), [])
        self.seed(25, "J-002")
        self.assertHeld("J-002", "pin")
        self.assertTrue(schema.validate({"schema": 1, "id": "J-001", "company": "a", "role": "b",
                                         "status": "matrix", "live_pin": "yes"}))

    def test_open_result_resets_the_streak(self):
        self.seed(25, "J-002")
        self.over = {"/jobs/222": (200, json.dumps({"id": 222}).encode())}
        self.assertEqual(self.close_run()[0], 0)
        self.assertEqual(self.notes()["J-002"].fields["live"], "open")
        self.assertNotIn("first_gone", json.loads(self.sp.read_text("utf-8"))["J-002"])
        self.over = {}
        self.assertHeld("J-002", "history", "first sighting")

    def test_close_gone_refuses_jid(self):
        self.assertEqual(self.cli("--close-gone", "--jid", "J-002")[0], 2)

    def test_note_changed_during_check_is_not_closed(self):
        self.seed(25, "J-002")
        rows, _ = live_check.run(self.vault, fetch=self.fetch)
        dec = live_check.decide_closes(rows, live_check.load_state(self.home.evidence_dir), self.fetch)
        self.assertTrue(dec["J-002"].close)
        f = next((self.vault / "Jobs").glob("J-002 *.md"))
        jobnote.update_note(f, {"status": "applied"})
        done, problems = live_check.close_gone(self.vault, self.home.evidence_dir, rows, dec)
        self.assertEqual((done, len(problems)), ([], 1))
        self.assertEqual(self.status("J-002"), "applied")

    def test_history_from_another_posting_url_is_ignored(self):
        self.seed(25, "J-002")
        st = json.loads(self.sp.read_text("utf-8"))
        st["J-002"]["url"] = "https://boards.greenhouse.io/fixco/jobs/999"      # recorded for an older URL
        self.sp.write_text(json.dumps(st), encoding="utf-8")
        self.assertHeld("J-002", "history", "first sighting")

    def test_mass_event_is_per_board_endpoint_not_per_slug(self):
        def row(jid, host, live, i):
            return live_check.Row(jid, "c", "r", "lever", live, "x", f"u{i}", status="tailored", board="lever/s",
                                  board_url=f"https://{host}/v0/postings/s", ident=f"i{i}", definite=True)
        rows = [row(f"J-00{i}", "api.eu.lever.co", "gone", i) for i in (1, 2, 3)]
        rows += [row(f"J-01{i}", "api.lever.co", "open", i + 10) for i in (1, 2, 3)]
        ts = (datetime.now(timezone.utc) - timedelta(hours=30)).strftime(live_check.STAMP)
        state = {r.jid: {"url": r.url, "first_gone": ts, "live": "gone"} for r in rows}
        dec = live_check.decide_closes(rows, state, lambda u: (200, b'[{"id": "zz"}]'))
        self.assertEqual({d.guardrail for d in dec.values()}, {"mass"})
        self.assertEqual(len(dec), 3)

    def test_close_revalidates_history_after_a_parallel_open(self):
        self.seed(25, "J-002")
        rows, _ = live_check.run(self.vault, fetch=self.fetch)
        dec = live_check.decide_closes(rows, live_check.load_state(self.home.evidence_dir), self.fetch)
        self.assertTrue(dec["J-002"].close)
        self.sp.write_text(json.dumps({"J-002": {"live": "open"}}), encoding="utf-8")
        done, problems = live_check.close_gone(self.vault, self.home.evidence_dir, rows, dec)
        self.assertEqual((done, len(problems)), ([], 1))

    def test_failed_close_does_not_restore_stale_history_and_respects_reopen_marker(self):
        self.seed(25, "J-002")
        rows, _ = live_check.run(self.vault, fetch=self.fetch)
        dec = live_check.decide_closes(rows, live_check.load_state(self.home.evidence_dir), self.fetch)
        url = next(r.url for r in rows if r.jid == "J-002")
        # a parallel run saw it open again: refused, and the open stays recorded afterwards
        self.sp.write_text(json.dumps({"J-002": {"live": "open", "url": url}}), encoding="utf-8")
        self.assertEqual(live_check.close_gone(self.vault, self.home.evidence_dir, rows, dec)[0], [])
        self.assertEqual(json.loads(self.sp.read_text("utf-8"))["J-002"]["live"], "open")
        # a parallel run already auto-closed and the person reopened it: not closed again
        self.seed(25, "J-002")
        st = json.loads(self.sp.read_text("utf-8"))
        st["J-002"].update({"url": url, "auto_closed": "2026-01-01T00:00:00Z"})
        self.sp.write_text(json.dumps(st), encoding="utf-8")
        self.assertEqual(live_check.close_gone(self.vault, self.home.evidence_dir, rows, dec)[0], [])
        self.assertEqual(self.status("J-002"), "tailored")

    def test_stale_run_cannot_overwrite_marker_or_close_after_state_change(self):
        self.seed(25, "J-002")
        rows, _ = live_check.run(self.vault, fetch=self.fetch)
        dec = live_check.decide_closes(rows, live_check.load_state(self.home.evidence_dir), self.fetch)
        url = next(r.url for r in rows if r.jid == "J-002")
        # another run auto-closed and the person reopened: its marker must survive this stale run
        st = json.loads(self.sp.read_text("utf-8"))
        st["J-002"].update({"url": url, "auto_closed": "2026-01-01T00:00:00Z", "closed_from": "tailored"})
        self.sp.write_text(json.dumps(st), encoding="utf-8")
        done, problems = live_check.close_gone(self.vault, self.home.evidence_dir, rows, dec)
        self.assertEqual((done, len(problems)), ([], 1))
        self.assertEqual(json.loads(self.sp.read_text("utf-8"))["J-002"]["auto_closed"], "2026-01-01T00:00:00Z")
        self.assertEqual(self.status("J-002"), "tailored")
        # a state change landing between the history check and the note write rolls the marker back
        self.seed(25, "J-002")
        st = json.loads(self.sp.read_text("utf-8"))
        st["J-002"]["url"] = url
        self.sp.write_text(json.dumps(st), encoding="utf-8")
        f = next((self.vault / "Jobs").glob("J-002 *.md"))
        jobnote.update_note(f, {"live": "open"})            # note flipped by a parallel run before the write
        done, problems = live_check.close_gone(self.vault, self.home.evidence_dir, rows, dec)
        self.assertEqual((done, len(problems)), ([], 1))
        self.assertNotIn("auto_closed", json.loads(self.sp.read_text("utf-8"))["J-002"])
        self.assertEqual(self.status("J-002"), "tailored")


if __name__ == "__main__":
    unittest.main()
