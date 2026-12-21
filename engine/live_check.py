"""check-live: is a tracked job posting still open? (read-only network checks, fail safe)

Verdicts: ``open`` | ``gone`` | ``unknown``. Only a definite 404, or the id being absent from a
successfully parsed board list, is ``gone``. Every network error, timeout, 5xx, 429, odd redirect,
oversize or unparseable answer is ``unknown``. This module never closes a job; it only reports and,
with the caller's ``--write``, records ``live`` / ``live_checked`` on the note. Standard library only.
"""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from engine import jobnote, schema, tracker_ops
from engine.posting_hygiene import ALLOWED_HOSTS

TIMEOUT = 15
MAX_BYTES = 32 * 1024 * 1024       # some Ashby board lists pass 10 MB
USER_AGENT = "career-hub-check-live/1 (job posting liveness check)"
STATE_FILE = "live-check.json"
_SEG = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$")


class FetchError(Exception):
    """Any failure to get a trustworthy answer (network, timeout, 5xx, 429, bad redirect, too big)."""



def _host_ok(host: str) -> bool:
    return any(host == d or host.endswith("." + d) for d in ALLOWED_HOSTS)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """The API endpoints never need a redirect; following one could land on an unrelated posting."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise FetchError(f"redirect to {urlparse(newurl).hostname} not followed")


def default_fetch(url: str) -> tuple[int, bytes]:
    """https + allowlist only; 404 comes back as a status, everything else non-200 raises."""
    p = urlparse(url)
    if p.scheme != "https" or not _host_ok(p.hostname or ""):
        raise FetchError(f"not an allowlisted https URL: {url}")
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(req, timeout=TIMEOUT) as resp:
            data = resp.read(MAX_BYTES + 1)
            status = resp.status
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return 404, b""
        raise FetchError(f"HTTP {e.code}") from e
    except FetchError:
        raise
    except Exception as e:                                    # noqa: BLE001 - fail safe
        raise FetchError(f"{e.__class__.__name__}: {e}") from e
    if len(data) > MAX_BYTES:
        raise FetchError("response over the size cap")
    return status, data


# ---------------------------------------------------------------- URL -> check plan
@dataclass(frozen=True)
class Target:
    ats: str                # greenhouse | ashby | lever | workday | other
    kind: str = ""          # "item" (one request per job) | "list" (one per board) | ""
    board: str = ""
    ident: str = ""
    api_url: str = ""
    reason: str = ""        # why it cannot be checked (kind == "")


def _unchecked(ats: str, reason: str) -> Target:
    return Target(ats=ats, reason=reason)


# only these hosts serve posting pages we know how to read (API hosts etc. stay unknown)
PAGE_HOSTS = {
    "greenhouse": ("boards.greenhouse.io", "job-boards.greenhouse.io", "job-boards.eu.greenhouse.io"),
    "ashby": ("jobs.ashbyhq.com",),
    "lever": ("jobs.lever.co", "jobs.eu.lever.co"),
}


def classify(url: str) -> Target:
    try:
        p = urlparse((url or "").strip())
        host = (p.hostname or "").lower()
        p.port                                            # noqa: B018 - a bad port raises here
    except ValueError:
        return _unchecked("other", "malformed URL: check by hand")
    if p.scheme != "https":
        return _unchecked("other", "not an https URL: check by hand")
    if re.search(r"[\s\x00-\x1f]", (url or "").strip()):
        return _unchecked("other", "malformed URL: check by hand")
    if not _host_ok(host):
        return _unchecked("other", "not a known ATS host: check by hand")
    segs = [s for s in p.path.split("/") if s]
    q = parse_qs(p.query)

    def good(*xs):
        return all(x and _SEG.match(x) for x in xs)

    if host in PAGE_HOSTS["greenhouse"]:
        board = ident = ""
        if segs[:1] == ["embed"]:
            board = (q.get("for") or [""])[0]
            ident = (q.get("token") or [""])[0]
        elif len(segs) >= 3 and segs[1] == "jobs":
            board, ident = segs[0], segs[2]
        elif segs and (q.get("gh_jid") or [""])[0]:
            board, ident = segs[0], q["gh_jid"][0]
        if not good(board, ident) or not ident.isdigit():
            return _unchecked("greenhouse", "cannot derive the Greenhouse board/job id: check by hand")
        return Target("greenhouse", "item", board, ident,
                      f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{ident}")
    if host in PAGE_HOSTS["ashby"]:
        if len(segs) < 2 or not good(segs[0], segs[1]):
            return _unchecked("ashby", "cannot derive the Ashby board/job id: check by hand")
        return Target("ashby", "list", segs[0], segs[1],
                      f"https://api.ashbyhq.com/posting-api/job-board/{segs[0]}")
    if host in PAGE_HOSTS["lever"]:
        if len(segs) < 2 or not good(segs[0], segs[1]):
            return _unchecked("lever", "cannot derive the Lever company/job id: check by hand")
        api = "api.eu.lever.co" if ".eu." in host else "api.lever.co"
        return Target("lever", "item", segs[0], segs[1], f"https://{api}/v0/postings/{segs[0]}/{segs[1]}")
    if host.endswith("myworkdayjobs.com"):
        return _unchecked("workday", "Workday: check by hand")
    return _unchecked("other", "check by hand")


# ---------------------------------------------------------------- verdicts
@dataclass
class Verdict:
    live: str            # open | gone | unknown
    reason: str


def _json(body: bytes):
    try:
        return json.loads(body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None


def _judge_item(t: Target, status: int, body: bytes) -> Verdict:
    if status == 404:
        return Verdict("gone", "404: posting removed")
    if status != 200:
        return Verdict("unknown", f"unexpected HTTP {status}")
    data = _json(body)
    if not isinstance(data, dict) or isinstance(data.get("id"), bool) \
            or not isinstance(data.get("id"), (str, int)):
        return Verdict("unknown", "could not parse the answer")
    if str(data["id"]).lower() != t.ident.lower():
        return Verdict("unknown", "answer is for a different posting")
    return Verdict("open", "posting is up")


def _judge_ashby(t: Target, status: int, body: bytes) -> Verdict:
    if status != 200:
        return Verdict("unknown", f"board list answered HTTP {status}")
    data = _json(body)
    jobs = data.get("jobs") if isinstance(data, dict) else None
    if not isinstance(jobs, list) or not all(isinstance(j, dict) and isinstance(j.get("id"), str) and j["id"]
                                              for j in jobs):
        return Verdict("unknown", "could not parse the board list")
    if any(str(j.get("id", "")).lower() == t.ident.lower() for j in jobs):
        return Verdict("open", "listed on the board")
    return Verdict("gone", "not on the board's job list")


def check_targets(targets: dict[str, Target], fetch=None) -> dict[str, Verdict]:
    """{key: Target} -> {key: Verdict}. One request per board for list endpoints, one per job else."""
    fetch = fetch or default_fetch
    out: dict[str, Verdict] = {}
    list_cache: dict[str, tuple[int, bytes] | FetchError] = {}
    for key, t in targets.items():
        if not t.kind:
            out[key] = Verdict("unknown", t.reason)
            continue
        try:
            if t.kind == "list":
                if t.api_url not in list_cache:
                    try:
                        list_cache[t.api_url] = fetch(t.api_url)
                    except FetchError as e:
                        list_cache[t.api_url] = e
                got = list_cache[t.api_url]
                if isinstance(got, FetchError):
                    raise got
                status, body = got
                out[key] = _judge_ashby(t, status, body)
            else:
                status, body = fetch(t.api_url)
                out[key] = _judge_item(t, status, body)
        except FetchError as e:
            out[key] = Verdict("unknown", f"fetch failed: {e}")
        except Exception as e:                                # noqa: BLE001 - never gone on a surprise
            out[key] = Verdict("unknown", f"error: {e.__class__.__name__}")
    return out


# ---------------------------------------------------------------- vault run
@dataclass
class Row:
    jid: str
    company: str
    role: str
    ats: str
    live: str
    reason: str
    url: str


def open_jobs(vault: Path, only_jid: str | None = None) -> tuple[list[jobnote.Note], int]:
    """(notes to check, count skipped for being closed/excluded or having no URL)."""
    idx = tracker_ops._index(vault)
    if only_jid and idx.by_id(only_jid) is None:
        raise tracker_ops.OpsError(f"{only_jid} not found (have {len(idx.notes)} jobs)")
    keep, skipped = [], 0
    for n in sorted(idx.notes, key=lambda x: x.id):
        if only_jid and n.id != only_jid:
            continue
        if n.fields.get("status") in tracker_ops.TERMINAL or not str(n.fields.get("url") or "").strip():
            skipped += 1
            continue
        keep.append(n)
    return keep, skipped


def run(vault: Path, only_jid: str | None = None, fetch=None) -> tuple[list[Row], int]:
    notes, skipped = open_jobs(vault, only_jid)
    targets = {n.id: classify(str(n.fields["url"])) for n in notes}
    verdicts = check_targets(targets, fetch)
    rows = [Row(n.id, str(n.fields.get("company") or ""), str(n.fields.get("role") or ""),
                targets[n.id].ats, verdicts[n.id].live, verdicts[n.id].reason, str(n.fields["url"]))
            for n in notes]
    return rows, skipped


def state_path(evidence_dir: Path) -> Path:
    return Path(evidence_dir).parent / STATE_FILE


def record(vault: Path, evidence_dir: Path, rows: list[Row], on_date: str | None = None) -> list[str]:
    """Write live / live_checked on each note (nothing else) and the per-vault state file."""
    today = tracker_ops._today(on_date)
    problems, written = [], []
    for r in rows:
        ups = {"live": r.live, "live_checked": today}

        def build(note, ups=ups, r=r):
            if str(note.fields.get("url") or "") != r.url:      # edited while we were checking
                raise tracker_ops.OpsError("URL changed during the check; rerun check-live")
            return ups
        try:
            tracker_ops._update(vault, r.jid, build)
            written.append(r)
        except tracker_ops.OpsError as e:
            problems.append(f"{r.jid}: not written: {e}")
    sp = state_path(evidence_dir)
    try:
        old = json.loads(sp.read_text(encoding="utf-8"))
        if not isinstance(old, dict):
            old = {}
    except (OSError, ValueError):
        old = {}
    for r in written:
        old[r.jid] = {"live": r.live, "checked": today, "reason": r.reason, "ats": r.ats}
    sp.parent.mkdir(parents=True, exist_ok=True)
    tmp = sp.with_name(sp.name + ".tmp")
    tmp.write_text(json.dumps(old, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    os.replace(tmp, sp)
    return problems


def outcome_command(jid: str, home_root) -> str:
    return f'python career.py outcome {jid} not-selected --home "{home_root}"'
